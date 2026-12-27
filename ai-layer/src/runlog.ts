// The run log: one JSON file per run, with everything ADR-004's logging check asks for (MAS-23 step 8).
//
// Context files never end up in a log (CLAUDE.md: real context files stay in context-private/). The
// prompt, which contains them, is stored as a SHA-256 fingerprint, and every place it appears in a model
// call is replaced by "<prompt sha256:...>". With PROMPT_VERSION, the schema and the files, the exact
// prompt can be rebuilt and checked against the fingerprint. The sections a search returned are replaced by
// "<section file label sha256:...>" in the same way, and a sentence the model quotes from one by
// "<quote file label>" (MAS-49). A last check refuses to write a log that still contains any of these. It
// can't find a sentence that is reworded, translated or shorter than MIN_LENGTH.
//
// Logs go to runs/ at the top of the code repo (git-ignored), or RUNS_DIR.

import { createHash, randomUUID } from "node:crypto";
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import type { SqlAttempt, answerQuestion } from "./answer.js";
import type { ContextFile } from "./context.js";
import type { ModelError } from "./model-error.js";
import { answerNumbers } from "./numbers.js";
import type { FoundSection, SearchAttempt } from "./search-tool.js";
import type { AccessMethod } from "./settings.js";

// 2: provider, host and cost (MAS-39) · 3: customer ID (MAS-48) · 4: a claims form, tested and dropped
// 5: the answer's numbers, and whether they are in the context files (MAS-33)
// 6: the error when the model wrote a call that can't be read (MAS-33)
// 7: the searches in the context files and the sections they returned (MAS-49)
export const RUN_LOG_VERSION = "7";

/** Shorter sections and sentences are not replaced on their own: "2024" would match all over the log. */
const MIN_LENGTH = 40;

const DEFAULT_RUNS_DIR = fileURLToPath(new URL("../../runs/", import.meta.url));

/** Database error codes that mean a protection worked (the rest are ordinary SQL mistakes). */
const PROTECTION_CODES: Record<string, string> = {
  "25006": "read-only transaction",
  "42501": "missing privilege",
  "57014": "time limit (statement_timeout)",
};

export type RunMeta = {
  runId?: string;
  questionId: string;
  questionSetId: string;
  /** The customer asking (simulated login, ADR-009): in a real system it comes from the login. */
  customerId: number;
  /** (a) the AI layer's own tool; (b) the MCP server (ADR-004). */
  accessMethod: AccessMethod;
  modelId: string;
  /** The provider package that made the calls: "openrouter" or "groq.chat". */
  provider: string;
  promptVersion: string;
  /** The full prompt: only its fingerprint is logged. */
  prompt: string;
  contextFiles: ContextFile[];
};

type Run = Awaited<ReturnType<typeof answerQuestion>>;

export const sha256 = (text: string) => createHash("sha256").update(text, "utf8").digest("hex");

export function buildRunLog(question: string, meta: RunMeta, run: Run) {
  const promptRef = `<prompt sha256:${sha256(meta.prompt)}>`;
  const replacements: [text: string, reference: string][] = [[meta.prompt, promptRef], ...sectionReplacements(run.searches)];
  const quotes = quotableSentences(run.searches);
  const redactText = (text: string) => {
    const withoutSections = replacements.reduce((result, [from, to]) => result.split(from).join(to), text);
    return quotes.reduce((result, { pattern, reference }) => result.replace(pattern, () => reference), withoutSections);
  };
  const redact = (value: unknown) => replaceEverywhere(value, redactText);

  const attempts = run.attempts.map((attempt) => ({
    attempt: attempt.attempt ?? null,
    sql: attempt.sql,
    outcome: attempt.outcome,
    warnings: attempt.check?.allowed ? (attempt.check.warnings ?? []) : [],
    checkMs: attempt.checkMs ?? null,
    result: attempt.result ?? null,
    toModel: redactText(attempt.toModel), // The first rows have the sections under them.
  }));

  const searches = run.searches.map((search) => ({
    search: search.search ?? null,
    query: redactText(search.query),
    outcome: search.outcome,
    sections: search.sections.map(({ file, label, text }) => ({ file, label, sha256: sha256(text) })),
  }));

  const modelCalls = run.steps.map((step, index) => ({
    step: index + 1,
    finishReason: step.finishReason,
    // Only OpenRouter reports these: the host that served the call (ADR-003 Amendment 2: always Groq)
    // and its cost. With MODEL_PROVIDER=groq both are null: the host is Groq itself, and Groq sends no cost.
    host: openRouterHost(step.providerMetadata),
    costUsd: openRouterCost(step.providerMetadata),
    timeMs: step.performance.stepTimeMs,
    responseTimeMs: step.performance.responseTimeMs,
    tokens: step.usage,
    toolCalls: step.toolCalls.map((call) => ({ name: call.toolName, input: redact(call.input) })),
    request: redact(step.request.body ?? null),
    response: redact(step.response.body ?? null),
  }));
  const costs = modelCalls.map((call) => call.costUsd).filter((cost) => cost !== null);

  const log = {
    logVersion: RUN_LOG_VERSION,
    ids: {
      runId: meta.runId ?? randomUUID(),
      questionId: meta.questionId,
      questionSetId: meta.questionSetId,
      customerId: meta.customerId,
    },
    startedAt: run.startedAt.toISOString(),
    totalMs: run.totalMs,
    question,
    answer: redactText(run.answer),
    /** Not null: no answer, and the run counts as wrong (ADR-010). That call's tokens and cost are missing here. */
    modelError: redact(run.modelError ?? null) as ModelError | null,
    /**
     * For the number check after the run. Only the number and yes or no, never the context files' text. Only the
     * text this run got counts: in hundreds of search files, almost any number is there somewhere.
     */
    answerNumbers: answerNumbers(run.answer, [
      ...meta.contextFiles.map((file) => file.text),
      ...run.searches.flatMap((search) => search.sections).flatMap(({ title, year, text }) => [title, year, text]),
    ]),
    model: { id: meta.modelId, provider: meta.provider, accessMethod: meta.accessMethod, parameters: run.parameters },
    prompt: { version: meta.promptVersion, sha256: sha256(meta.prompt), rulesIn: run.parameters.rulesIn },
    /** The data description, which is in every prompt. */
    contextFiles: meta.contextFiles.map((file) => ({ name: file.name, sha256: sha256(file.text) })),
    /** How many searches ran (a refused one didn't), and what each one returned. */
    searchCount: searches.filter((search) => search.search !== null).length,
    searches,
    attempts,
    protectionEvents: run.attempts.flatMap(protectionEvents),
    usesRealClock: attempts.some((attempt) => attempt.warnings.some((w) => w.startsWith("uses the real clock"))),
    tokens: run.usage,
    /** The whole run's cost in USD, if the provider reported it (null otherwise). */
    costUsd: costs.length ? costs.reduce((sum, cost) => sum + cost, 0) : null,
    modelCalls,
  };

  refuseContextText(log, meta, run.searches);
  refuseQuotes(log, quotes);
  return log;
}

export type RunLog = ReturnType<typeof buildRunLog>;

/** Writes the log as one JSON file and returns its path. */
export function writeRunLog(log: RunLog, dir: string = process.env.RUNS_DIR || DEFAULT_RUNS_DIR): string {
  mkdirSync(dir, { recursive: true });
  const file = join(dir, `${log.startedAt.replace(/[:.]/g, "-")}_${log.ids.runId}.json`);
  writeFileSync(file, `${JSON.stringify(log, null, 2)}\n`, "utf8");
  return file;
}

type ProviderMetadata = Run["steps"][number]["providerMetadata"];

/** The host OpenRouter sent the call to, e.g. "Groq". */
function openRouterHost(metadata: ProviderMetadata): string | null {
  const host = metadata?.openrouter?.provider;
  return typeof host === "string" && host ? host : null;
}

/** The call's cost in USD, from OpenRouter's usage accounting (usage: { include: true } in model.ts). */
function openRouterCost(metadata: ProviderMetadata): number | null {
  const usage = metadata?.openrouter?.usage;
  const cost = usage !== null && typeof usage === "object" && "cost" in usage ? usage.cost : undefined;
  return typeof cost === "number" ? cost : null;
}

/** Every time a protection worked: a block by the check, a database refusal, or a limit that was hit. */
function protectionEvents(attempt: SqlAttempt) {
  const events: { attempt: number | null; layer: string; what: string }[] = [];
  const at = attempt.attempt ?? null;
  if (attempt.outcome === "blocked" && attempt.check && !attempt.check.allowed) {
    events.push({ attempt: at, layer: "check", what: attempt.check.reason });
  }
  if (attempt.result && !attempt.result.ok && attempt.result.code && PROTECTION_CODES[attempt.result.code]) {
    events.push({ attempt: at, layer: "database", what: `${attempt.result.code} ${PROTECTION_CODES[attempt.result.code]}` });
  }
  if (attempt.result?.ok && attempt.result.cutOff) {
    events.push({ attempt: at, layer: "database module", what: "fetch cap: more than 1,000 rows, cut off" });
  }
  if (attempt.outcome === "refused_have_rows" || attempt.outcome === "refused_no_attempts_left") {
    events.push({ attempt: at, layer: "model loop", what: attempt.outcome });
  }
  return events;
}

const sectionRef = ({ file, label, text }: FoundSection) => `<section ${file} ${label} sha256:${sha256(text)}>`;

/** What to replace after a search: first each whole result, then each section on its own (the longest first). */
function sectionReplacements(searches: SearchAttempt[]): [text: string, reference: string][] {
  const results = searches.filter((search) => search.sections.length > 0);
  return [
    ...results.map((search): [string, string] => [search.toModel, search.sections.map(sectionRef).join(" ")]),
    ...results
      .flatMap((search) => search.sections)
      .filter((section) => section.text.length >= MIN_LENGTH)
      .sort((a, b) => b.text.length - a.text.length)
      .map((section): [string, string] => [section.text, sectionRef(section)]),
  ];
}

type Quote = { pattern: RegExp; reference: string; file: string; label: string };

/** Every sentence of the sections the model got, the longest first, without list marks and the final full stop. */
function quotableSentences(searches: SearchAttempt[]): Quote[] {
  return searches
    .flatMap((search) => search.sections)
    .flatMap(({ file, label, text }) => text
      .split(/\n|(?<=[.!?])\s+/)
      .map((sentence) => ({ file, label, sentence: sentence.trim().replace(/^[-*•]\s+/, "").replace(/[.!?:;]+$/, "") })))
    .filter(({ sentence }) => sentence.length >= MIN_LENGTH)
    .sort((a, b) => b.sentence.length - a.sentence.length)
    .map(({ file, label, sentence }) => ({ file, label, pattern: looseMatch(sentence), reference: `<quote ${file} ${label}>` }));
}

/** Characters a model writes in its own way: in a real run it quoted "CO2" as "CO₂". */
const SAME_CHARACTERS = ["-‐‑‒–—−", "'’‘", "\"“”„«»", ..."0123456789".split("").map((digit) => digit + "₀₁₂₃₄₅₆₇₈₉"[Number(digit)])];

/** Finds the sentence whatever its capital letters, spaces, dashes, quotation marks and subscripts. */
function looseMatch(sentence: string): RegExp {
  const pattern = sentence
    .split(/\s+/)
    .map((word) => [...word]
      .map((character) => SAME_CHARACTERS.find((same) => same.includes(character)) ?? character)
      .map((same) => `[${same.replace(/[\\\]^-]/g, "\\$&")}]`)
      .join(""))
    .join("\\s+");
  return new RegExp(pattern, "giu");
}

/** The last check for quotes: looks in every string, also in JSON text inside a string. */
function refuseQuotes(log: object, quotes: Quote[]): void {
  replaceEverywhere(log, (text) => {
    const quote = quotes.find(({ pattern }) => text.search(pattern) >= 0);
    if (quote) throw new Error(`Run log not written: it quotes the section ${quote.label} of the context file ${quote.file}.`);
    return text;
  });
}

/** Replaces text in every string in a value; JSON text inside strings is parsed first, so nothing hides. */
function replaceEverywhere(value: unknown, replaceText: (text: string) => string): unknown {
  if (typeof value === "string") {
    if (/^\s*[[{]/.test(value)) {
      try {
        return replaceEverywhere(JSON.parse(value), replaceText);
      } catch {
        // Not JSON after all: treat it as plain text.
      }
    }
    return replaceText(value);
  }
  if (Array.isArray(value)) return value.map((item) => replaceEverywhere(item, replaceText));
  if (value !== null && typeof value === "object") {
    return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, replaceEverywhere(item, replaceText)]));
  }
  return value;
}

/** The last check before writing: no context file's text, no section and no full prompt may be in the log. */
function refuseContextText(log: object, meta: RunMeta, searches: SearchAttempt[]): void {
  const written = JSON.stringify(log);
  const asWritten = (text: string) => JSON.stringify(text).slice(1, -1);
  // Also as it looks in JSON text inside a string, where it is escaped twice.
  const contains = (text: string) => written.includes(asWritten(text)) || written.includes(asWritten(asWritten(text)));
  for (const file of meta.contextFiles) {
    if (file.text.trim() && contains(file.text.trim())) {
      throw new Error(`Run log not written: it contains the text of the context file ${file.name}.`);
    }
  }
  for (const { file, label, text } of searches.flatMap((search) => search.sections)) {
    if (text.length >= MIN_LENGTH && contains(text)) {
      throw new Error(`Run log not written: it contains the section ${label} of the context file ${file}.`);
    }
  }
  if (contains(meta.prompt)) {
    throw new Error("Run log not written: it contains the full prompt.");
  }
}
