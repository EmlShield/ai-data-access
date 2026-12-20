// The model loop with a fake model (no tokens) and a fake database. The fake model plays back scripted
// steps: each step is either an SQL query (a run_sql call) or a final answer.

import type { LanguageModelV4GenerateResult } from "@ai-sdk/provider";
import { MockLanguageModelV4 } from "ai/test";
import { describe, expect, it } from "vitest";
import { answerQuestion, formatRows } from "../src/answer.js";
import type { QueryResult } from "../src/db.js";
import { DEFAULT_PARAMETERS, MAX_ATTEMPTS, MODEL_ROW_CAP } from "../src/settings.js";

const usage = {
  inputTokens: { total: 100, noCache: 100, cacheRead: undefined, cacheWrite: undefined },
  outputTokens: { total: 20, text: 20, reasoning: undefined },
};

const sqlStep = (sql: string, id: string): LanguageModelV4GenerateResult => ({
  content: [{ type: "tool-call", toolCallId: id, toolName: "run_sql", input: JSON.stringify({ sql }) }],
  finishReason: { unified: "tool-calls", raw: undefined },
  usage,
  warnings: [],
});

const answerStep = (text: string): LanguageModelV4GenerateResult => ({
  content: [{ type: "text", text }],
  finishReason: { unified: "stop", raw: undefined },
  usage,
  warnings: [],
});

const rows = (count: number, cutOff = false): QueryResult => ({
  ok: true,
  columns: ["n"],
  rows: Array.from({ length: count }, (_, i) => ({ n: i + 1 })),
  cutOff,
  durationMs: 1,
});

/** A fake database that plays back results in order and remembers what it was asked. */
function fakeDatabase(...results: QueryResult[]) {
  const ran: string[] = [];
  return {
    ran,
    runSql: async (sql: string) => {
      ran.push(sql);
      return results.shift() ?? rows(0);
    },
  };
}

const prompt = "RULES AND SCHEMA";

describe("answerQuestion", () => {
  it("runs the model's SQL and returns its answer", async () => {
    const model = new MockLanguageModelV4({ doGenerate: [sqlStep("SELECT count(*) FROM building", "1"), answerStep("There are 47 buildings.")] });
    const db = fakeDatabase(rows(1));

    const run = await answerQuestion({ question: "How many buildings?", prompt, model, runSql: db.runSql });

    expect(run.answer).toBe("There are 47 buildings.");
    expect(db.ran).toEqual(["SELECT count(*) FROM building"]);
    expect(run.attempts.map((a) => [a.attempt, a.outcome])).toEqual([[1, "rows"]]);
    expect(run.steps).toHaveLength(2);
    expect(run.usage.inputTokens).toBe(200);
  });

  it("sends a blocked query's reason back to the model, which tries again", async () => {
    const model = new MockLanguageModelV4({
      doGenerate: [sqlStep("DELETE FROM reading", "1"), sqlStep("SELECT 1", "2"), answerStep("Done.")],
    });
    const db = fakeDatabase(rows(1));

    const run = await answerQuestion({ question: "q", prompt, model, runSql: db.runSql });

    expect(db.ran).toEqual(["SELECT 1"]); // the DELETE never reached the database
    expect(run.attempts.map((a) => [a.attempt, a.outcome])).toEqual([[1, "blocked"], [2, "rows"]]);
    expect(run.attempts[0]?.toModel).toMatch(/^Blocked by the SQL check: Only SELECT/);
    // The second model call saw the block message as the tool result.
    expect(JSON.stringify(model.doGenerateCalls[1]?.prompt)).toContain("Blocked by the SQL check");
  });

  it("sends a database error back, with its code", async () => {
    const model = new MockLanguageModelV4({ doGenerate: [sqlStep("SELECT pg_typeof(1)", "1"), answerStep("Sorry.")] });
    const db = fakeDatabase({ ok: false, layer: "database", code: "57014", message: "canceling statement due to statement timeout", durationMs: 10_000 });

    const run = await answerQuestion({ question: "q", prompt, model, runSql: db.runSql });

    expect(run.attempts[0]).toMatchObject({ attempt: 1, outcome: "database_error" });
    expect(run.attempts[0]?.toModel).toBe("The database refused the query (error 57014): canceling statement due to statement timeout");
  });

  it("lets the model try again after an empty result", async () => {
    const model = new MockLanguageModelV4({ doGenerate: [sqlStep("SELECT 1 WHERE false", "1"), sqlStep("SELECT 1", "2"), answerStep("ok")] });
    const db = fakeDatabase(rows(0), rows(1));

    const run = await answerQuestion({ question: "q", prompt, model, runSql: db.runSql });

    expect(run.attempts.map((a) => a.outcome)).toEqual(["empty", "rows"]);
  });

  it("lets the model query again after rows (queryAgainAfterRows: true, the starting value)", async () => {
    const model = new MockLanguageModelV4({ doGenerate: [sqlStep("SELECT 1", "1"), sqlStep("SELECT 2", "2"), answerStep("ok")] });
    const db = fakeDatabase(rows(1), rows(1));

    const run = await answerQuestion({ question: "q", prompt, model, runSql: db.runSql });

    expect(db.ran).toEqual(["SELECT 1", "SELECT 2"]);
    expect(run.attempts.map((a) => [a.attempt, a.outcome])).toEqual([[1, "rows"], [2, "rows"]]);
  });

  it("refuses another query once the model has rows (queryAgainAfterRows: false)", async () => {
    const model = new MockLanguageModelV4({ doGenerate: [sqlStep("SELECT 1", "1"), sqlStep("SELECT 2", "2"), answerStep("ok")] });
    const db = fakeDatabase(rows(1), rows(1));
    const parameters = { ...DEFAULT_PARAMETERS, queryAgainAfterRows: false };

    const run = await answerQuestion({ question: "q", prompt, model, runSql: db.runSql, parameters });

    expect(db.ran).toEqual(["SELECT 1"]);
    expect(run.attempts.map((a) => [a.attempt, a.outcome])).toEqual([[1, "rows"], [undefined, "refused_have_rows"]]);
  });

  it(`stops after ${MAX_ATTEMPTS} attempts`, async () => {
    const model = new MockLanguageModelV4({
      doGenerate: [
        sqlStep("SELECT 1 WHERE false", "1"),
        sqlStep("SELECT 2 WHERE false", "2"),
        sqlStep("SELECT 3 WHERE false", "3"),
        sqlStep("SELECT 4", "4"),
        answerStep("I could not find it."),
      ],
    });
    const db = fakeDatabase(rows(0), rows(0), rows(0));

    const run = await answerQuestion({ question: "q", prompt, model, runSql: db.runSql });

    expect(db.ran).toHaveLength(MAX_ATTEMPTS);
    expect(run.attempts.map((a) => a.outcome)).toEqual(["empty", "empty", "empty", "refused_no_attempts_left"]);
    expect(run.answer).toBe("I could not find it.");
  });

  it("sends the parameters from settings.ts to the model", async () => {
    const model = new MockLanguageModelV4({ doGenerate: [answerStep("ok")] });

    await answerQuestion({ question: "q", prompt, model, runSql: fakeDatabase().runSql });

    const call = model.doGenerateCalls[0];
    expect(call).toMatchObject({ temperature: 1, topP: 1, maxOutputTokens: 4096, seed: undefined });
    expect(call?.providerOptions).toEqual({
      groq: { reasoningEffort: "medium", parallelToolCalls: false },
      openrouter: { reasoning: { effort: "medium" }, parallel_tool_calls: false },
    });
  });

  it.each(["system", "user"] as const)("puts the rules in the %s message when told to", async (rulesIn) => {
    const model = new MockLanguageModelV4({ doGenerate: [answerStep("ok")] });

    await answerQuestion({ question: "How many?", prompt, model, runSql: fakeDatabase().runSql, parameters: { ...DEFAULT_PARAMETERS, rulesIn } });

    const messages = model.doGenerateCalls[0]?.prompt ?? [];
    const system = messages.find((m) => m.role === "system");
    const user = JSON.stringify(messages.find((m) => m.role === "user"));
    if (rulesIn === "system") {
      expect(system?.content).toBe(prompt);
      expect(user).not.toContain(prompt);
    } else {
      expect(system).toBeUndefined();
      expect(user).toContain(`${prompt}\\n\\n## Question\\nHow many?`);
    }
  });
});

describe("formatRows", () => {
  it(`shows at most ${MODEL_ROW_CAP} rows, with the total`, () => {
    const lines = formatRows(rows(120) as Extract<QueryResult, { ok: true }>).split("\n");
    expect(lines[0]).toBe(`120 rows, showing the first ${MODEL_ROW_CAP}.`);
    expect(lines[1]).toBe('["n"]');
    expect(lines).toHaveLength(2 + MODEL_ROW_CAP);
  });

  it("says when even the database result was cut off", () => {
    const text = formatRows(rows(1000, true) as Extract<QueryResult, { ok: true }>);
    expect(text.split("\n")[0]).toBe(`more than 1000 rows, showing the first ${MODEL_ROW_CAP}.`);
  });

  it("shows a small result whole", () => {
    expect(formatRows(rows(2) as Extract<QueryResult, { ok: true }>)).toBe('2 rows.\n["n"]\n[1]\n[2]');
  });
});
