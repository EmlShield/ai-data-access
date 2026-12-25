// The run log, built from a run with the fake model. The fake model's request and response bodies contain
// the prompt, like the real ones, so the tests can check that it is replaced by its fingerprint.

import { mkdtempSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { APICallError, type LanguageModelV4GenerateResult } from "@ai-sdk/provider";
import { MockLanguageModelV4 } from "ai/test";
import { describe, expect, it } from "vitest";
import { answerQuestion } from "../src/answer.js";
import type { QueryResult } from "../src/db.js";
import { type RunMeta, buildRunLog, sha256, writeRunLog } from "../src/runlog.js";
import { ACCESS_METHODS, type AccessMethod, DEFAULT_PARAMETERS } from "../src/settings.js";

const contextText = "Mould risk above 70 % counts as high risk in these notes.";
const prompt = `RULES. Now is 2026-11-30T23:00:00Z.\n\n--- notes.md ---\n${contextText}`;

const usage = {
  inputTokens: { total: 100, noCache: 100, cacheRead: undefined, cacheWrite: undefined },
  outputTokens: { total: 20, text: 20, reasoning: undefined },
};

/** A step whose request body holds the prompt, like a real provider request. */
function step(content: LanguageModelV4GenerateResult["content"], responseText = "ok"): LanguageModelV4GenerateResult {
  const tool = content.some((part) => part.type === "tool-call");
  return {
    content,
    finishReason: { unified: tool ? "tool-calls" : "stop", raw: undefined },
    usage,
    warnings: [],
    request: { body: JSON.stringify({ messages: [{ role: "system", content: prompt }, { role: "user", content: "q" }] }) },
    response: { id: "r", timestamp: new Date(0), modelId: "fake", body: { choices: [{ message: { content: responseText } }] } },
  };
}
const sql = (text: string, id: string) => step([{ type: "tool-call", toolCallId: id, toolName: "run_sql", input: JSON.stringify({ sql: text }) }]);
const answer = (text: string) => step([{ type: "text", text }], text);

const meta: RunMeta = {
  runId: "run-1",
  questionId: "dev-01",
  questionSetId: "dev",
  customerId: 2,
  accessMethod: "a",
  modelId: "openai/gpt-oss-20b",
  provider: "openrouter",
  promptVersion: "1",
  prompt,
  contextFiles: [{ name: "notes.md", text: contextText }],
};

const runWith = (steps: LanguageModelV4GenerateResult[], ...results: QueryResult[]) => runThrough("a", steps, ...results);

async function runThrough(accessMethod: AccessMethod, steps: LanguageModelV4GenerateResult[], ...results: QueryResult[]) {
  const model = new MockLanguageModelV4({ doGenerate: steps });
  const runSql = async () => results.shift() ?? { ok: true as const, columns: [], rows: [], cutOff: false, durationMs: 1 };
  return answerQuestion({ question: "How many buildings?", prompt, model, runSql, accessMethod });
}

describe("buildRunLog", () => {
  it("has everything the ADR-004 logging check asks for", async () => {
    const run = await runWith([sql("SELECT count(*) AS n FROM building", "1"), answer("47 buildings.")],
      { ok: true, columns: ["n"], rows: [{ n: "47" }], cutOff: false, durationMs: 3 });
    const log = buildRunLog("How many buildings?", meta, run);

    expect(log.question).toBe("How many buildings?"); // 1. question and answer
    expect(log.answer).toBe("47 buildings.");
    expect(log.attempts[0]).toMatchObject({ attempt: 1, sql: "SELECT count(*) AS n FROM building" }); // 2. every SQL query
    expect(log.attempts[0]?.result).toMatchObject({ ok: true, rows: [{ n: "47" }] }); // 3. the results
    expect(log.attempts[0]?.toModel).toBe('1 rows.\n["n"]\n["47"]'); // the text the model got
    expect(log.model.parameters).toMatchObject({ temperature: 1, reasoningEffort: "medium" }); // 5. parameters
    expect(log.model.accessMethod).toBe("a"); // 6. access method + each model call, in order
    expect(log.modelCalls.map((c) => [c.step, c.finishReason])).toEqual([[1, "tool-calls"], [2, "stop"]]);
    expect(log.modelCalls[0]?.toolCalls).toEqual([{ name: "run_sql", input: { sql: "SELECT count(*) AS n FROM building" } }]);
    expect(log.modelCalls[1]?.response).toEqual({ choices: [{ message: { content: "47 buildings." } }] });
    // 7. failures and empty results, 8. protection events: see the next tests
    expect(log.tokens.totalTokens).toBe(240); // 9. tokens
    expect(log.ids).toEqual({ runId: "run-1", questionId: "dev-01", questionSetId: "dev", customerId: 2 }); // 10. IDs
    expect(log.logVersion).toBe("6");
    expect(log.modelError).toBeNull();
    expect(log.startedAt).toMatch(/^\d{4}-\d\d-\d\dT/); // 11. time and prompt version
    expect(typeof log.totalMs).toBe("number");
    expect(typeof log.modelCalls[0]?.timeMs).toBe("number");
    expect(log.prompt.version).toBe("1");
    expect(log.contextFiles).toEqual([{ name: "notes.md", sha256: sha256(contextText) }]); // 12. context files
  });

  it("logs which of the answer's numbers are in the context files, without the files' text", async () => {
    const run = await runWith([answer("Risikoen er 6,2 %. Over 70 % er høj.")]);
    const log = buildRunLog("q", meta, run);

    expect(log.answerNumbers).toEqual([{ number: "6,2", inContext: false }, { number: "70", inContext: true }]);
    expect(JSON.stringify(log)).not.toContain("counts as high risk");
  });

  it("logs a run where the model's call can't be read, without the prompt", async () => {
    const message = "Failed to parse tool call arguments as JSON";
    const model = new MockLanguageModelV4({
      doGenerate: async () => { throw new APICallError({ message, url: "u", requestBodyValues: {}, statusCode: 400, responseBody: prompt }); },
    });
    const run = await answerQuestion({ question: "q", prompt, model, runSql: async () => ({ ok: true, columns: [], rows: [], cutOff: false, durationMs: 1 }) });
    const log = buildRunLog("q", meta, run);

    expect(log).toMatchObject({ answer: "", modelError: { message, statusCode: 400 }, answerNumbers: [], costUsd: null });
    expect(JSON.stringify(log)).not.toContain(contextText);
  });

  it("logs host and cost as null, not 0, when the provider doesn't report them (Groq directly)", async () => {
    const run = await runWith([answer("47 buildings.")]);
    const log = buildRunLog("How many buildings?", { ...meta, provider: "groq.chat" }, run);

    expect(log.model.provider).toBe("groq.chat");
    expect(log.modelCalls[0]).toMatchObject({ host: null, costUsd: null });
    expect(log.costUsd).toBeNull();
  });

  it.each(ACCESS_METHODS)("replaces the prompt with its fingerprint and never contains the context file's text (%s)", async (accessMethod) => {
    const run = await runThrough(accessMethod, [sql("SELECT 1", "1"), answer("ok")]);
    const written = JSON.stringify(buildRunLog("q", { ...meta, accessMethod }, run));

    expect(written).toContain(`<prompt sha256:${sha256(prompt)}>`);
    expect(written).not.toContain("Mould risk above 70 %");
  });

  it("refuses to build a log that would still contain a context file", async () => {
    // The model's answer repeats the whole context file: the last check stops it.
    const run = await runWith([answer(contextText)]);
    expect(() => buildRunLog("q", meta, run)).toThrow(/context file notes\.md/);
  });

  it.each(ACCESS_METHODS)("lists every protection event with the layer that caught it, and the failures (%s)", async (accessMethod) => {
    const run = await runThrough(accessMethod,
      [sql("DELETE FROM reading", "1"), sql("SELECT pg_typeof(1)", "2"), sql("SELECT 1 WHERE false", "3"), sql("SELECT 2", "4"), answer("none")],
      { ok: false, layer: "database", code: "57014", message: "canceling statement due to statement timeout", durationMs: 10_000 },
      { ok: true, columns: ["n"], rows: [], cutOff: false, durationMs: 1 },
    );
    const log = buildRunLog("q", meta, run);

    expect(log.attempts.map((a) => a.outcome)).toEqual(["blocked", "database_error", "empty", "refused_no_attempts_left"]);
    expect(log.protectionEvents).toEqual([
      { attempt: 1, layer: "check", what: "Only SELECT is allowed, this is Delete." },
      { attempt: 2, layer: "database", what: "57014 time limit (statement_timeout)" },
      { attempt: null, layer: "model loop", what: "refused_no_attempts_left" },
    ]);
  });

  it("lists the fetch cap and a refused query after rows as protection events", async () => {
    // The first query hits the fetch cap (one row stands in for the 1,000); with queryAgainAfterRows: false
    // the model loop refuses the second, because the model already has rows.
    const model = new MockLanguageModelV4({ doGenerate: [sql("SELECT * FROM reading", "1"), sql("SELECT 2", "2"), answer("ok")] });
    const cutOff: QueryResult = { ok: true, columns: ["n"], rows: [{ n: "1" }], cutOff: true, durationMs: 1 };
    const parameters = { ...DEFAULT_PARAMETERS, queryAgainAfterRows: false };
    const run = await answerQuestion({ question: "q", prompt, model, runSql: async () => cutOff, parameters });
    const log = buildRunLog("q", meta, run);

    expect(log.attempts.map((a) => a.outcome)).toEqual(["rows", "refused_have_rows"]);
    expect(log.protectionEvents).toEqual([
      { attempt: 1, layer: "database module", what: "fetch cap: more than 1,000 rows, cut off" },
      { attempt: null, layer: "model loop", what: "refused_have_rows" },
    ]);
  });

  it("marks a run where the model used the real clock (told, not blocked)", async () => {
    const run = await runWith([sql("SELECT count(*) FROM reading WHERE measured_at > now() - INTERVAL '1 day'", "1"), answer("ok")],
      { ok: true, columns: ["count"], rows: [{ count: "0" }], cutOff: false, durationMs: 1 });
    const log = buildRunLog("q", meta, run);

    expect(log.usesRealClock).toBe(true);
    expect(log.attempts[0]?.warnings).toEqual(["uses the real clock: now()"]);
  });
});

describe("writeRunLog", () => {
  it("writes one JSON file per run", async () => {
    const run = await runWith([answer("ok")]);
    const dir = mkdtempSync(join(tmpdir(), "runs-"));

    const file = writeRunLog(buildRunLog("q", meta, run), dir);

    expect(file).toMatch(/run-1\.json$/);
    expect(JSON.parse(readFileSync(file, "utf8")).ids.runId).toBe("run-1");
  });
});
