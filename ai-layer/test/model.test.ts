// The model providers, with no network and no real API key. fetch is replaced by a fake that records the
// request and plays back a made-up OpenRouter answer, so the tests see exactly what would be sent.

import { afterEach, describe, expect, it, vi } from "vitest";
import { answerQuestion } from "../src/answer.js";
import { OPENROUTER_ROUTING, createModel, groqModel, openRouterModel } from "../src/model.js";
import { buildRunLog } from "../src/runlog.js";
import { MODEL_ID } from "../src/settings.js";

afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

/** A made-up OpenRouter answer: served by Groq, with a cost, as with usage: { include: true }. */
const openRouterAnswer = {
  id: "gen-1",
  model: MODEL_ID,
  provider: "Groq",
  choices: [{ index: 0, finish_reason: "stop", message: { role: "assistant", content: "47 buildings." } }],
  usage: { prompt_tokens: 100, completion_tokens: 20, total_tokens: 120, cost: 0.0002 },
};

/** Replaces fetch: records each request body and answers with openRouterAnswer. */
function fakeOpenRouter() {
  const requests: { url: string; body: Record<string, unknown> }[] = [];
  vi.stubGlobal("fetch", async (url: string | URL, init?: RequestInit) => {
    requests.push({ url: String(url), body: JSON.parse(String(init?.body)) as Record<string, unknown> });
    return new Response(JSON.stringify(openRouterAnswer), { status: 200, headers: { "content-type": "application/json" } });
  });
  return requests;
}

describe("openRouterModel", () => {
  it("pins Groq as the only host, with no fallbacks and zero data retention only", () => {
    expect(OPENROUTER_ROUTING).toEqual({ only: ["groq"], allow_fallbacks: false, zdr: true });
  });

  it("sends the routing, the cost request and the ADR-007 parameters, and logs the host and the cost", async () => {
    const requests = fakeOpenRouter();
    const model = openRouterModel("test-key");
    const runSql = async () => ({ ok: true as const, columns: [], rows: [], cutOff: false, durationMs: 1 });

    const run = await answerQuestion({ question: "How many buildings?", prompt: "RULES", model, runSql });

    expect(requests).toHaveLength(1);
    expect(requests[0]?.url).toBe("https://openrouter.ai/api/v1/chat/completions");
    expect(requests[0]?.body).toMatchObject({
      model: MODEL_ID,
      provider: { only: ["groq"], allow_fallbacks: false, zdr: true },
      usage: { include: true },
      reasoning: { effort: "medium" },
      parallel_tool_calls: false,
    });

    const log = buildRunLog("How many buildings?", {
      questionId: "t", questionSetId: "t", customerId: 2, accessMethod: "a", modelId: MODEL_ID, provider: "openrouter",
      promptVersion: "1", prompt: "RULES", contextFiles: [],
    }, run);
    expect(log.answer).toBe("47 buildings.");
    expect(log.modelCalls[0]).toMatchObject({ host: "Groq", costUsd: 0.0002 });
    expect(log.costUsd).toBe(0.0002);
  });

  it("refuses to start without an API key", () => {
    expect(() => openRouterModel("")).toThrow("OPENROUTER_API_KEY is not set");
  });
});

describe("createModel", () => {
  it("uses OpenRouter when MODEL_PROVIDER is not set", () => {
    vi.stubEnv("OPENROUTER_API_KEY", "test-key");
    expect(createModel("")).toMatchObject({ provider: "openrouter", modelId: MODEL_ID });
  });

  it("uses Groq directly with MODEL_PROVIDER=groq", () => {
    vi.stubEnv("GROQ_API_KEY", "test-key");
    expect(createModel("groq")).toMatchObject({ provider: "groq.chat", modelId: MODEL_ID });
  });

  it("stops on a provider it doesn't know, before anything is sent", () => {
    expect(() => createModel("gemini")).toThrow('MODEL_PROVIDER "gemini" is not known. Use one of: openrouter, groq.');
  });

  it("refuses Groq without an API key", () => {
    expect(() => groqModel("")).toThrow("GROQ_API_KEY is not set");
  });
});
