// The run log: one JSON file per run, with everything ADR-004's logging check asks for (MAS-23 step 8).
//
// Context files never end up in a log (CLAUDE.md: real context files stay in context-private/). The
// prompt, which contains them, is stored as a SHA-256 fingerprint, and every place it appears in a model
// call is replaced by "<prompt sha256:...>". With PROMPT_VERSION, the schema and the files, the exact
// prompt can be rebuilt and checked against the fingerprint. A last check refuses to write a log that
// still contains a context file's text.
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
import type { AccessMethod } from "./settings.js";

// 2: provider, host and cost (MAS-39) · 3: customer ID (MAS-48) · 4: a claims form, tested and dropped
// 5: the answer's numbers, and whether they are in the context files (MAS-33)
// 6: the error when the model wrote a call that can't be read (MAS-33)
export const RUN_LOG_VERSION = "6";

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
  const redact = (value: unknown) => replaceEverywhere(value, meta.prompt, promptRef);

  const attempts = run.attempts.map((attempt) => ({
    attempt: attempt.attempt ?? null,
    sql: attempt.sql,
    outcome: attempt.outcome,
    warnings: attempt.check?.allowed ? (attempt.check.warnings ?? []) : [],
    checkMs: attempt.checkMs ?? null,
    result: attempt.result ?? null,
    toModel: attempt.toModel,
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
    toolCalls: step.toolCalls.map((call) => ({ name: call.toolName, input: call.input })),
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
    answer: run.answer,
    /** Not null: no answer, and the run counts as wrong (ADR-010). That call's tokens and cost are missing here. */
    modelError: redact(run.modelError ?? null) as ModelError | null,
    /** For the number check after the run. Only the number and yes or no, never the context files' text. */
    answerNumbers: answerNumbers(run.answer, meta.contextFiles.map((file) => file.text)),
    model: { id: meta.modelId, provider: meta.provider, accessMethod: meta.accessMethod, parameters: run.parameters },
    prompt: { version: meta.promptVersion, sha256: sha256(meta.prompt), rulesIn: run.parameters.rulesIn },
    contextFiles: meta.contextFiles.map((file) => ({ name: file.name, sha256: sha256(file.text) })),
    attempts,
    protectionEvents: run.attempts.flatMap(protectionEvents),
    usesRealClock: attempts.some((attempt) => attempt.warnings.some((w) => w.startsWith("uses the real clock"))),
    tokens: run.usage,
    /** The whole run's cost in USD, if the provider reported it (null otherwise). */
    costUsd: costs.length ? costs.reduce((sum, cost) => sum + cost, 0) : null,
    modelCalls,
  };

  refuseContextText(log, meta);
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

/** Replaces the text everywhere in a value; JSON text inside strings is parsed first, so nothing hides. */
function replaceEverywhere(value: unknown, text: string, replacement: string): unknown {
  if (typeof value === "string") {
    if (/^\s*[[{]/.test(value)) {
      try {
        return replaceEverywhere(JSON.parse(value), text, replacement);
      } catch {
        // Not JSON after all: treat it as plain text.
      }
    }
    return value.split(text).join(replacement);
  }
  if (Array.isArray(value)) return value.map((item) => replaceEverywhere(item, text, replacement));
  if (value !== null && typeof value === "object") {
    return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, replaceEverywhere(item, text, replacement)]));
  }
  return value;
}

/** The last check before writing: no context file's text and no full prompt may be in the log. */
function refuseContextText(log: object, meta: RunMeta): void {
  const written = JSON.stringify(log);
  const asWritten = (text: string) => JSON.stringify(text).slice(1, -1);
  for (const file of meta.contextFiles) {
    if (file.text.trim() && written.includes(asWritten(file.text.trim()))) {
      throw new Error(`Run log not written: it contains the text of the context file ${file.name}.`);
    }
  }
  if (written.includes(asWritten(meta.prompt))) {
    throw new Error("Run log not written: it contains the full prompt.");
  }
}
