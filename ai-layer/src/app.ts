import { Hono } from "hono";
import type { Ask } from "./run.js";

// The AI layer's HTTP app. ask is passed in, so the tests can use a fake model (server.ts passes the real one).
export function createApp(ask?: Ask) {
  const app = new Hono();

  app.get("/health", (c) => c.json({ status: "ok" }));

  // One question in, the answer and the run ID out. The full run log is written to runs/ (git-ignored).
  app.post("/ask", async (c) => {
    if (!ask) return c.json({ error: "Not configured: start the AI layer with npm start." }, 503);

    const body: unknown = await c.req.json().catch(() => undefined);
    const { question, questionId, questionSetId } = (body ?? {}) as Record<string, unknown>;
    if (typeof question !== "string" || question.trim() === "") {
      return c.json({ error: 'Send JSON like {"question": "How many buildings are there?"}' }, 400);
    }
    const ids = {
      questionId: typeof questionId === "string" ? questionId : undefined,
      questionSetId: typeof questionSetId === "string" ? questionSetId : undefined,
    };

    const { log } = await ask(question.trim(), ids);
    return c.json({
      answer: log.answer,
      runId: log.ids.runId,
      attempts: log.attempts.length,
      protectionEvents: log.protectionEvents.length,
      tokens: log.tokens.totalTokens ?? null,
    });
  });

  return app;
}

export const app = createApp();
