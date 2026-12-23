// createAsk end to end with the real mock database (schema + customer lookup) and a fake model (no tokens).
// The run log is kept in memory, not written. Skipped without a database (see needs-database.ts).

import type { LanguageModelV4GenerateResult } from "@ai-sdk/provider";
import { MockLanguageModelV4 } from "ai/test";
import type { Pool } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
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

const sqlStep = (sql: string): LanguageModelV4GenerateResult => ({
  ...answerStep(""),
  content: [{ type: "tool-call", toolCallId: "1", toolName: "run_sql", input: JSON.stringify({ sql }) }],
  finishReason: { unified: "tool-calls", raw: undefined },
});

describe.skipIf(databaseProblem !== undefined)("createAsk (real database, fake model)", () => {
  let pool: Pool;
  beforeAll(() => {
    pool = createPool({ ...connectionSettings(), max: 1 });
  });
  afterAll(() => pool?.end());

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
      doGenerate: [sqlStep("SELECT count(*) AS n FROM building WHERE customer_id = 2"), answerStep("Done.")],
    });
    const ask = createAsk({ pool, model, writeLog: () => "in-memory" });

    const { log } = await ask("Hvor mange bygninger har jeg?", { customerId: 2, access });

    expect(log.model.accessMethod).toBe(expected);
    expect(log.attempts).toMatchObject([{ attempt: 1, outcome: "rows" }]);
    // What was used, not only what was logged: an MCP result reaches the model as content parts, our own as text.
    const toolMessage = JSON.stringify(model.doGenerateCalls[1]?.prompt.find((m) => m.role === "tool"));
    expect(toolMessage).toContain(expected === "b" ? '"type":"content"' : '"type":"text"');
    expect(toolMessage.includes('"type":"content"')).toBe(expected === "b");
  });

  it("stops an unknown customer before the model is called, and writes no log", async () => {
    const { model, written, ask } = setUp();

    await expect(ask("Hvor mange bygninger har jeg?", { customerId: 999 })).rejects.toBeInstanceOf(UnknownCustomerError);

    expect(model.doGenerateCalls).toHaveLength(0);
    expect(written).toHaveLength(0);
  });
});
