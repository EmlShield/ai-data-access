import { describe, expect, it } from "vitest";
import { app, createApp } from "../src/app.js";
import type { Ask } from "../src/run.js";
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
    const log = {
      answer: "47 buildings.",
      ids: { runId: "run-1" },
      attempts: [{}],
      protectionEvents: [],
      tokens: { totalTokens: 240 },
    } as unknown as RunLog;
    return { log, file: "runs/run-1.json" };
  };
  const post = (body: unknown) =>
    createApp(fakeAsk).request("/ask", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: typeof body === "string" ? body : JSON.stringify(body),
    });

  it("answers a question and returns the run ID, without the log's file path", async () => {
    const res = await post({ question: "  How many buildings?  ", questionId: "dev-01", questionSetId: "dev" });

    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ answer: "47 buildings.", runId: "run-1", attempts: 1, protectionEvents: 0, tokens: 240 });
    expect(asked.at(-1)).toEqual({ question: "How many buildings?", ids: { questionId: "dev-01", questionSetId: "dev" } });
  });

  it.each([
    ["no question", {}],
    ["an empty question", { question: "  " }],
    ["not JSON", "How many buildings?"],
  ])("refuses %s with 400", async (_name, body) => {
    expect((await post(body)).status).toBe(400);
  });

  it("says when it isn't set up with a model and a database", async () => {
    const res = await app.request("/ask", { method: "POST", body: JSON.stringify({ question: "q" }) });
    expect(res.status).toBe(503);
  });
});
