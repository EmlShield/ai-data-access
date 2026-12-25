import { Hono } from "hono";
import { type Ask, UnknownCustomerError } from "./run.js";
import { isAccessMethod } from "./settings.js";

const EXAMPLE = '{"question": "How many buildings do I have?", "customerId": 2}';

/** The run is logged and counts, so it is a 200 with an error text, not a 500. */
export const NO_ANSWER = "No answer: the model wrote a database call that could not be read.";

// The AI layer's HTTP app. ask is passed in, so the tests can use a fake model (server.ts passes the real one).
export function createApp(ask?: Ask) {
  const app = new Hono();

  app.get("/health", (c) => c.json({ status: "ok" }));

  // One question in, the answer and the run ID out. The full run log is written to runs/ (git-ignored).
  // customerId is the simulated login (ADR-009): required, a JSON number, a whole number from 1.
  app.post("/ask", async (c) => {
    if (!ask) return c.json({ error: "Not configured: start the AI layer with npm start." }, 503);

    const body: unknown = await c.req.json().catch(() => undefined);
    const { question, customerId, questionId, questionSetId, access } = (body ?? {}) as Record<string, unknown>;
    if (typeof question !== "string" || question.trim() === "") {
      return c.json({ error: `Send JSON like ${EXAMPLE}` }, 400);
    }
    // Strict on purpose: the text "2" is refused, not converted, so odd input can't slip through.
    if (typeof customerId !== "number" || !Number.isSafeInteger(customerId) || customerId < 1) {
      return c.json({ error: `customerId must be a whole number from 1. Send JSON like ${EXAMPLE}` }, 400);
    }
    // Optional: which access method to use. A wrong value is refused, so a typo can't quietly run as (a).
    if (access !== undefined && !isAccessMethod(access)) {
      return c.json({ error: 'access must be "a" or "b", or left out (a)' }, 400);
    }
    const askFor = {
      customerId,
      questionId: typeof questionId === "string" ? questionId : undefined,
      questionSetId: typeof questionSetId === "string" ? questionSetId : undefined,
      access,
    };

    try {
      const { log } = await ask(question.trim(), askFor);
      return c.json({
        answer: log.answer,
        ...(log.modelError ? { error: NO_ANSWER } : {}),
        runId: log.ids.runId,
        attempts: log.attempts.length,
        protectionEvents: log.protectionEvents.length,
        tokens: log.tokens.totalTokens ?? null,
      });
    } catch (error) {
      if (error instanceof UnknownCustomerError) return c.json({ error: error.message }, 404);
      throw error; // anything else: Hono's normal 500
    }
  });

  return app;
}

export const app = createApp();
