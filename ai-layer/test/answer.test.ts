// The model loop with a fake model (no tokens) and a fake database. The fake model plays back scripted
// steps: each step is either an SQL query (a run_sql call) or a final answer.

import { APICallError, type LanguageModelV4GenerateResult } from "@ai-sdk/provider";
import { MockLanguageModelV4 } from "ai/test";
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { describe, expect, it, vi } from "vitest";
import { answerQuestion, formatRows } from "../src/answer.js";
import type { QueryResult } from "../src/db.js";
import { ACCESS_METHODS, DEFAULT_PARAMETERS, MAX_ATTEMPTS, MAX_SEARCHES, MODEL_ROW_CAP } from "../src/settings.js";

const usage = {
  inputTokens: { total: 100, noCache: 100, cacheRead: undefined, cacheWrite: undefined },
  outputTokens: { total: 20, text: 20, reasoning: undefined },
};

const sqlStep = (sql: string, id: string): LanguageModelV4GenerateResult => ({
  content: [{ type: "tool-call", toolCallId: id, toolName: "run_sql", input: JSON.stringify({ sql, search_words: "damp" }) }],
  finishReason: { unified: "tool-calls", raw: undefined },
  usage,
  warnings: [],
});

const searchStep = (query: string, id: string): LanguageModelV4GenerateResult => ({
  ...sqlStep("", id),
  content: [{ type: "tool-call", toolCallId: id, toolName: "search_context", input: JSON.stringify({ query }) }],
});

const searchFiles = [{ name: "a.md", title: "Damp homes", year: "2021", sections: [{ label: "TLDR", text: "Mould needs moisture." }] }];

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

// Everything here runs for both access methods, with the same expected results (ADR-004: same check, limits
// and record for (a) and (b)).
describe.each(ACCESS_METHODS)("answerQuestion, access (%s)", (accessMethod) => {
  it("runs the model's SQL and returns its answer", async () => {
    const model = new MockLanguageModelV4({ doGenerate: [sqlStep("SELECT count(*) FROM building", "1"), searchStep("building", "2"), answerStep("There are 47 buildings.")] });
    const db = fakeDatabase(rows(1));

    const run = await answerQuestion({ question: "How many buildings?", prompt, model, accessMethod, runSql: db.runSql });

    expect(run.answer).toBe("There are 47 buildings.");
    expect(db.ran).toEqual(["SELECT count(*) FROM building"]);
    expect(run.attempts.map((a) => [a.attempt, a.outcome])).toEqual([[1, "rows"]]);
    expect(run.steps).toHaveLength(3); // the query, the search, the answer
    expect(run.usage.inputTokens).toBe(300);
  });

  it("sends a blocked query's reason back to the model, which tries again", async () => {
    const model = new MockLanguageModelV4({
      doGenerate: [sqlStep("DELETE FROM reading", "1"), sqlStep("SELECT 1", "2"), searchStep("mould", "3"), answerStep("Done.")],
    });
    const db = fakeDatabase(rows(1));

    const run = await answerQuestion({ question: "q", prompt, model, accessMethod, runSql: db.runSql });

    expect(db.ran).toEqual(["SELECT 1"]); // the DELETE never reached the database
    expect(run.attempts.map((a) => [a.attempt, a.outcome])).toEqual([[1, "blocked"], [2, "rows"]]);
    expect(run.attempts[0]?.toModel).toMatch(/^Blocked by the SQL check: Only SELECT/);
    // The second model call saw the block message as the tool result.
    expect(JSON.stringify(model.doGenerateCalls[1]?.prompt)).toContain("Blocked by the SQL check");
  });

  it("sends a database error back, with its code", async () => {
    const model = new MockLanguageModelV4({ doGenerate: [sqlStep("SELECT pg_typeof(1)", "1"), answerStep("Sorry.")] });
    const db = fakeDatabase({ ok: false, layer: "database", code: "57014", message: "canceling statement due to statement timeout", durationMs: 10_000 });

    const run = await answerQuestion({ question: "q", prompt, model, accessMethod, runSql: db.runSql });

    expect(run.attempts[0]).toMatchObject({ attempt: 1, outcome: "database_error" });
    expect(run.attempts[0]?.toModel).toBe("The database refused the query (error 57014): canceling statement due to statement timeout");
  });

  it("fails the run, without another model call, when the database can't be reached", async () => {
    const model = new MockLanguageModelV4({ doGenerate: [sqlStep("SELECT 1", "1"), answerStep("There are 47 buildings.")] });
    const runSql = async () => { throw new Error("connect ECONNREFUSED"); };

    await expect(answerQuestion({ question: "q", prompt, model, accessMethod, runSql }))
      .rejects.toThrow("The database could not be reached: connect ECONNREFUSED");

    expect(model.doGenerateCalls).toHaveLength(1);
  });

  it("lets the model try again after an empty result", async () => {
    const model = new MockLanguageModelV4({ doGenerate: [sqlStep("SELECT 1 WHERE false", "1"), sqlStep("SELECT 1", "2"), searchStep("mould", "3"), answerStep("ok")] });
    const db = fakeDatabase(rows(0), rows(1));

    const run = await answerQuestion({ question: "q", prompt, model, accessMethod, runSql: db.runSql });

    expect(run.attempts.map((a) => a.outcome)).toEqual(["empty", "rows"]);
  });

  it("lets the model query again after rows (queryAgainAfterRows: true, the starting value)", async () => {
    const model = new MockLanguageModelV4({ doGenerate: [sqlStep("SELECT 1", "1"), searchStep("mould", "s"), sqlStep("SELECT 2", "2"), answerStep("ok")] });
    const db = fakeDatabase(rows(1), rows(1));

    const run = await answerQuestion({ question: "q", prompt, model, accessMethod, runSql: db.runSql });

    expect(db.ran).toEqual(["SELECT 1", "SELECT 2"]);
    expect(run.attempts.map((a) => [a.attempt, a.outcome])).toEqual([[1, "rows"], [2, "rows"]]);
  });

  it("refuses another query once the model has rows (queryAgainAfterRows: false)", async () => {
    const model = new MockLanguageModelV4({ doGenerate: [sqlStep("SELECT 1", "1"), searchStep("mould", "s"), sqlStep("SELECT 2", "2"), answerStep("ok")] });
    const db = fakeDatabase(rows(1), rows(1));
    const parameters = { ...DEFAULT_PARAMETERS, queryAgainAfterRows: false };

    const run = await answerQuestion({ question: "q", prompt, model, accessMethod, runSql: db.runSql, parameters });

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

    const run = await answerQuestion({ question: "q", prompt, model, accessMethod, runSql: db.runSql });

    expect(db.ran).toHaveLength(MAX_ATTEMPTS);
    expect(run.attempts.map((a) => a.outcome)).toEqual(["empty", "empty", "empty", "refused_no_attempts_left"]);
    expect(run.answer).toBe("I could not find it.");
  });

  it("puts the sections for the model's search words under the first rows, and only there", async () => {
    const query = (sql: string, id: string, search_words: string): LanguageModelV4GenerateResult => ({
      ...sqlStep(sql, id), content: [{ type: "tool-call", toolCallId: id, toolName: "run_sql", input: JSON.stringify({ sql, search_words }) }],
    });
    const model = new MockLanguageModelV4({
      doGenerate: [query("SELECT 0", "0", "damp"), query("SELECT 1", "1", "mould"), query("SELECT 2", "2", "mould"), answerStep("Keep it dry.")],
    });
    const db = fakeDatabase(rows(0), rows(1), rows(1));

    const run = await answerQuestion({ question: "q", prompt, model, accessMethod, searchFiles, runSql: db.runSql });

    expect(run.attempts.map((a) => a.toModel.includes("Mould needs moisture."))).toEqual([false, true, false]);
    expect(run.searches).toMatchObject([{ search: 1, query: "mould", outcome: "sections", sections: [{ file: "a.md", label: "TLDR" }] }]);
    expect(JSON.stringify(model.doGenerateCalls[2]?.prompt)).toContain("Mould needs moisture.");
  });

  it("lets the model search the context files itself after it has the data", async () => {
    const model = new MockLanguageModelV4({ doGenerate: [sqlStep("SELECT 1", "1"), searchStep("mould", "2"), answerStep("Keep it dry.")] });

    const run = await answerQuestion({ question: "q", prompt, model, accessMethod, searchFiles, runSql: fakeDatabase(rows(1)).runSql });

    expect(run.answer).toBe("Keep it dry.");
    expect(run.searches).toMatchObject([
      { search: 1, query: "damp", outcome: "none" }, // with the rows
      { search: 2, query: "mould", outcome: "sections", sections: [{ file: "a.md", label: "TLDR" }] },
    ]);
    expect(run.attempts).toHaveLength(1); // a search is not an SQL attempt
    // The section is in the model's next call, not in the one before.
    expect(JSON.stringify(model.doGenerateCalls[2]?.prompt)).toContain("Mould needs moisture.");
    expect(JSON.stringify(model.doGenerateCalls[1]?.prompt)).not.toContain("Mould needs moisture.");
  });

  it("answers after a search that has no files to search", async () => {
    const model = new MockLanguageModelV4({ doGenerate: [searchStep("mould", "1"), answerStep("I found nothing.")] });

    const run = await answerQuestion({ question: "q", prompt, model, accessMethod, runSql: fakeDatabase().runSql });

    expect(run).toMatchObject({ answer: "I found nothing.", searches: [{ outcome: "none" }] });
  });

  // One of the searches runs with the first rows and takes no step of its own.
  it("still has a step left for the answer after every query and every search", async () => {
    const queries = Array.from({ length: MAX_ATTEMPTS }, (_, i) => sqlStep(`SELECT ${i}`, `sql${i}`));
    const searches = Array.from({ length: MAX_SEARCHES - 1 }, (_, i) => searchStep("mould", `search${i}`));
    const model = new MockLanguageModelV4({ doGenerate: [queries[0]!, searches[0]!, ...queries.slice(1), ...searches.slice(1), answerStep("Done.")] });

    const run = await answerQuestion({ question: "q", prompt, model, accessMethod, searchFiles, runSql: async () => rows(1) });

    expect(run.answer).toBe("Done.");
    expect([run.attempts.length, run.searches.length]).toEqual([MAX_ATTEMPTS, MAX_SEARCHES]);
  });

  /** One good query, then an error from the provider. */
  const failingModel = (message: string, statusCode: number) => {
    const steps = [async () => sqlStep("SELECT 1", "1"), async () => {
      throw new APICallError({ message, url: "u", requestBodyValues: {}, statusCode, responseBody: "{}" });
    }];
    let call = 0;
    return new MockLanguageModelV4({ doGenerate: () => steps[Math.min(call++, 1)]!() });
  };

  // The messages Groq sent in the real runs on 25 Dec 2026.
  it.each([
    "[Groq] Upstream error from Groq: Failed to parse tool call arguments as JSON",
    "[Groq] Upstream error from Groq: Parsing failed. The model generated output that could not be parsed.",
    "[Groq] Upstream error from Groq: Tool call validation failed: parameters did not match schema",
  ])("ends the run without an answer, and keeps the SQL and the tokens, when the model's call can't be read: %s", async (message) => {
    const model = failingModel(message, 400);

    const run = await answerQuestion({ question: "q", prompt, model, accessMethod, runSql: fakeDatabase(rows(1)).runSql });

    expect(run).toMatchObject({ answer: "", modelError: { message, statusCode: 400 } });
    expect(run.attempts).toHaveLength(1);
    expect(run.usage).toEqual({ inputTokens: 100, outputTokens: 20, totalTokens: 120 });
    expect(model.doGenerateCalls).toHaveLength(2); // no second try
  });

  it("still stops the run on an error that isn't the model's mistake", async () => {
    await expect(answerQuestion({ question: "q", prompt, model: failingModel("Invalid API key", 401), accessMethod, runSql: fakeDatabase(rows(1)).runSql }))
      .rejects.toThrow("Invalid API key");
  });

  it("sends the parameters from settings.ts to the model", async () => {
    const model = new MockLanguageModelV4({ doGenerate: [answerStep("ok")] });

    await answerQuestion({ question: "q", prompt, model, accessMethod, runSql: fakeDatabase().runSql });

    const call = model.doGenerateCalls[0];
    expect(call).toMatchObject({ temperature: 1, topP: 1, maxOutputTokens: 4096, seed: undefined });
    expect(call?.providerOptions).toEqual({
      groq: { reasoningEffort: "medium", parallelToolCalls: false },
      openrouter: { reasoning: { effort: "medium" }, parallel_tool_calls: false },
    });
  });

  it.each(["system", "user"] as const)("puts the rules in the %s message when told to", async (rulesIn) => {
    const model = new MockLanguageModelV4({ doGenerate: [answerStep("ok")] });

    await answerQuestion({ question: "How many?", prompt, model, accessMethod, runSql: fakeDatabase().runSql, parameters: { ...DEFAULT_PARAMETERS, rulesIn } });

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

describe("access method (b): the MCP server", () => {
  it("runs the model's SQL through the MCP server and returns its answer", async () => {
    const model = new MockLanguageModelV4({ doGenerate: [sqlStep("SELECT count(*) FROM building", "1"), searchStep("building", "2"), answerStep("There are 47 buildings.")] });
    const db = fakeDatabase(rows(1));

    const run = await answerQuestion({ question: "How many buildings?", prompt, model, runSql: db.runSql, accessMethod: "b" });

    expect(run.answer).toBe("There are 47 buildings.");
    expect(db.ran).toEqual(["SELECT count(*) FROM building"]);
    expect(run.attempts.map((a) => [a.attempt, a.outcome])).toEqual([[1, "rows"]]);
    // It really went through MCP: an MCP result is a list of content parts, our own tool's is plain text.
    expect(run.steps[0]?.toolResults[0]?.output).toMatchObject({ content: [{ type: "text", text: run.attempts[0]?.toModel }] });
    // The second model call saw the rows.
    expect(JSON.stringify(model.doGenerateCalls[1]?.prompt)).toContain("1 rows.");
  });

  it("offers the model the same tools as (a): same names, descriptions and inputs", async () => {
    const offered = async (accessMethod: "a" | "b") => {
      const model = new MockLanguageModelV4({ doGenerate: [answerStep("ok")] });
      await answerQuestion({ question: "q", prompt, model, accessMethod, runSql: fakeDatabase().runSql });
      return model.doGenerateCalls[0]?.tools?.map((t) => (t.type === "function" ? [t.name, t.description, t.inputSchema] : t));
    };
    const own = await offered("a");
    expect(own?.map((t) => (Array.isArray(t) ? t[0] : t.name))).toEqual(["run_sql", "search_context"]);
    expect(await offered("b")).toEqual(own);
  });

  it.each([
    ["after an answer", async () => answerStep("ok")],
    ["when the model call fails", async () => { throw new Error("provider down"); }],
  ])("closes the MCP server %s", async (_name, doGenerate) => {
    const close = vi.spyOn(McpServer.prototype, "close");
    try {
      const model = new MockLanguageModelV4({ doGenerate });
      await answerQuestion({ question: "q", prompt, model, runSql: fakeDatabase().runSql, accessMethod: "b" }).catch(() => undefined);
      expect(close).toHaveBeenCalledTimes(1);
    } finally {
      close.mockRestore();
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
