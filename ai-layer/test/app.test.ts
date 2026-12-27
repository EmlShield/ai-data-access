import { describe, expect, it } from "vitest";
import { NO_ANSWER, app, createApp } from "../src/app.js";
import { type Ask, UnknownCustomerError } from "../src/run.js";
import type { RunLog } from "../src/runlog.js";

describe("GET /health", () => {
  it("returns 200 with status ok", async () => {
    const res = await app.request("/health");

    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ status: "ok" });
  });
});

describe("POST /ask", () => {
  // A fake ask: no model, no database. It remembers what it was asked.
  const asked: { question: string; ids: unknown }[] = [];
  const fakeAsk: Ask = async (question, ids) => {
    asked.push({ question, ids });
    if (ids.customerId === 999) throw new UnknownCustomerError(999);
    const answer = question === "broken" ? "" : "47 buildings.";
    const log = {
      answer: "the logged answer, which can have references instead of quotes",
      modelError: question === "broken" ? { message: "Failed to parse" } : null,
      ids: { runId: "run-1" },
      attempts: [{}],
      protectionEvents: [],
      tokens: { totalTokens: 240 },
    } as unknown as RunLog;
    return { answer, log, file: "runs/run-1.json" };
  };
  const post = (body: unknown) =>
    createApp(fakeAsk).request("/ask", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: typeof body === "string" ? body : JSON.stringify(body),
    });

  it("answers a question and returns the run ID, without the log's file path", async () => {
    const res = await post({ question: "  How many buildings?  ", customerId: 2, questionId: "dev-01", questionSetId: "dev" });

    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ answer: "47 buildings.", runId: "run-1", attempts: 1, protectionEvents: 0, tokens: 240 });
    expect(asked.at(-1)).toEqual({ question: "How many buildings?", ids: { customerId: 2, questionId: "dev-01", questionSetId: "dev" } });
  });

  it("says there is no answer, with the run ID, when the model wrote a call that can't be read", async () => {
    const res = await post({ question: "broken", customerId: 2 });

    expect(res.status).toBe(200); // the run is logged and counts: the evaluation must not ask it again
    expect(await res.json()).toMatchObject({ answer: "", error: NO_ANSWER, runId: "run-1" });
  });

  it("passes the access method on", async () => {
    expect((await post({ question: "q", customerId: 2, access: "b" })).status).toBe(200);
    expect(asked.at(-1)?.ids).toMatchObject({ access: "b" });
  });

  it.each([
    ["no question", { customerId: 2 }],
    ["an empty question", { question: "  ", customerId: 2 }],
    ["not JSON", "How many buildings?"],
    ["no customer", { question: "q" }],
    ["the customer as text", { question: "q", customerId: "2" }],
    ["customer 0", { question: "q", customerId: 0 }],
    ["a customer that isn't a whole number", { question: "q", customerId: 1.5 }],
    ["an unknown access method", { question: "q", customerId: 2, access: "c" }],
    ["an access method in capitals", { question: "q", customerId: 2, access: "B" }],
    ["an empty access method", { question: "q", customerId: 2, access: null }],
  ])("refuses %s with 400, before asking", async (_name, body) => {
    const before = asked.length;
    expect((await post(body)).status).toBe(400);
    expect(asked.length).toBe(before);
  });

  it("answers 404 for a customer that doesn't exist", async () => {
    const res = await post({ question: "q", customerId: 999 });
    expect(res.status).toBe(404);
    expect(await res.json()).toEqual({ error: "Unknown customer: 999" });
  });

  it("says when it isn't set up with a model and a database", async () => {
    const res = await app.request("/ask", { method: "POST", body: JSON.stringify({ question: "q" }) });
    expect(res.status).toBe(503);
  });
});
