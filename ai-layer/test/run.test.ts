// createAsk end to end with the real mock database (schema + customer lookup) and a fake model (no tokens).
// The run log is kept in memory, not written. Skipped without a database (see needs-database.ts).

import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { LanguageModelV4GenerateResult } from "@ai-sdk/provider";
import { MockLanguageModelV4 } from "ai/test";
import type { Pool } from "pg";
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { connectionSettings, createPool } from "../src/db.js";
import { type RunLog } from "../src/runlog.js";
import { UnknownCustomerError, createAsk } from "../src/run.js";
import { databaseProblem } from "./needs-database.js";

const answerStep = (text: string): LanguageModelV4GenerateResult => ({
  content: [{ type: "text", text }],
  finishReason: { unified: "stop", raw: undefined },
  usage: {
    inputTokens: { total: 100, noCache: 100, cacheRead: undefined, cacheWrite: undefined },
    outputTokens: { total: 20, text: 20, reasoning: undefined },
  },
  warnings: [],
});

const searchStep: LanguageModelV4GenerateResult = {
  ...answerStep(""),
  content: [{ type: "tool-call", toolCallId: "2", toolName: "search_context", input: JSON.stringify({ query: "mould" }) }],
  finishReason: { unified: "tool-calls", raw: undefined },
};

const sqlStep = (sql: string): LanguageModelV4GenerateResult => ({
  ...answerStep(""),
  content: [{ type: "tool-call", toolCallId: "1", toolName: "run_sql", input: JSON.stringify({ sql, search_words: "damp" }) }],
  finishReason: { unified: "tool-calls", raw: undefined },
});

describe.skipIf(databaseProblem !== undefined)("createAsk (real database, fake model)", () => {
  let pool: Pool;
  beforeAll(() => {
    pool = createPool({ ...connectionSettings(), max: 1 });
  });
  afterAll(() => pool?.end());
  afterEach(() => vi.unstubAllEnvs());

  function setUp() {
    const model = new MockLanguageModelV4({ doGenerate: [answerStep("You have 3 buildings.")] });
    const written: RunLog[] = [];
    const ask = createAsk({ pool, model, writeLog: (log) => (written.push(log), "in-memory") });
    return { model, written, ask };
  }

  it("tells the model which customer is asking and logs the customer", async () => {
    const { model, written, ask } = setUp();

    const { log } = await ask("Hvor mange bygninger har jeg?", { customerId: 2, questionId: "dev-01", questionSetId: "dev" });

    expect(JSON.stringify(model.doGenerateCalls[0]?.prompt)).toContain("You answer for customer 2 (customer.customer_id = 2)");
    expect(log.ids).toMatchObject({ questionId: "dev-01", questionSetId: "dev", customerId: 2 });
    expect(written).toHaveLength(1);
  });

  it.each([[undefined, "a"], ["a", "a"], ["b", "b"]] as const)("access %s: runs and logs the question as (%s)", async (access, expected) => {
    const model = new MockLanguageModelV4({
      doGenerate: [sqlStep("SELECT count(*) AS n FROM building WHERE customer_id = 2"), searchStep, answerStep("Done.")],
    });
    const ask = createAsk({ pool, model, writeLog: () => "in-memory" });

    const { log } = await ask("Hvor mange bygninger har jeg?", { customerId: 2, access });

    expect(log.model.accessMethod).toBe(expected);
    expect(log.answer).toBe("Done.");
    expect(log.attempts).toMatchObject([{ attempt: 1, outcome: "rows" }]);
    // What was used, not only what was logged: an MCP result reaches the model as content parts, our own as text.
    const toolMessage = JSON.stringify(model.doGenerateCalls[1]?.prompt.find((m) => m.role === "tool"));
    expect(toolMessage).toContain(expected === "b" ? '"type":"content"' : '"type":"text"');
    expect(toolMessage.includes('"type":"content"')).toBe(expected === "b");
  });

  it("searches the files in CONTEXT_DIR, loaded once at start, and keeps them out of the prompt", async () => {
    const dir = mkdtempSync(join(tmpdir(), "context-"));
    writeFileSync(join(dir, "a.md"), "title: Damp homes\nyear: 2021\n\nTLDR\nMould needs moisture. Dry a wet wall within two days of the leak.\n");
    vi.stubEnv("CONTEXT_DIR", dir);
    const model = new MockLanguageModelV4({ doGenerate: [searchStep, answerStep("Dry a wet wall within two days of the leak.")] });
    const ask = createAsk({ pool, model, writeLog: () => "in-memory" });
    rmSync(dir, { recursive: true }); // gone before the question: they are already loaded

    const { answer, log } = await ask("Hvad skal jeg gøre?", { customerId: 2 });

    const [first, second] = model.doGenerateCalls.map((call) => JSON.stringify(call.prompt));
    expect(first).toContain("--- domain-notes.md ---"); // the data description is always there
    expect(first).not.toContain("Mould needs moisture.");
    expect(second).toContain("Mould needs moisture.");
    // The person asking gets the answer as it is; only the log has the quote replaced.
    expect(answer).toBe("Dry a wet wall within two days of the leak.");
    expect(log.answer).toBe("<quote a.md TLDR>.");
  });

  it("stops an unknown customer before the model is called, and writes no log", async () => {
    const { model, written, ask } = setUp();

    await expect(ask("Hvor mange bygninger har jeg?", { customerId: 999 })).rejects.toBeInstanceOf(UnknownCustomerError);

    expect(model.doGenerateCalls).toHaveLength(0);
    expect(written).toHaveLength(0);
  });
});
