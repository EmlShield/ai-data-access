// The model loop: one question in, one answer out (MAS-23).
//
// The model gets one tool, run_sql: our own (access method a) or from the MCP server (b, mcp.ts). What
// happens to each call (SQL check -> database -> a short result back, at most MAX_ATTEMPTS attempts) is the
// same for both and is in sql-tool.ts; whether the model may query again after it got rows is the setting
// queryAgainAfterRows (settings.ts).
// The model and the database are passed in, so the tests can use a fake model and spend no tokens.

import { type LanguageModel, type ModelMessage, generateText, isStepCount, tool } from "ai";
import { z } from "zod";
import type { QueryResult } from "./db.js";
import { connectSqlMcp } from "./mcp.js";
import { type AccessMethod, DEFAULT_ACCESS_METHOD, DEFAULT_PARAMETERS, MAX_ATTEMPTS, type ModelParameters } from "./settings.js";
import { RUN_SQL_DESCRIPTION, RUN_SQL_INPUT, createSqlSession } from "./sql-tool.js";

export { type SqlAttempt, formatRows } from "./sql-tool.js";

export type AnswerInput = {
  question: string;
  /** The system prompt from prompt.ts (rules, now, schema, context). */
  prompt: string;
  model: LanguageModel;
  runSql: (sql: string) => Promise<QueryResult>;
  parameters?: ModelParameters;
  /** How the model reaches the database: (a) our own tool, (b) the MCP server. */
  accessMethod?: AccessMethod;
};

export async function answerQuestion({
  question, prompt, model, runSql, parameters = DEFAULT_PARAMETERS, accessMethod = DEFAULT_ACCESS_METHOD,
}: AnswerInput) {
  const startedAt = new Date();
  const started = performance.now();
  const session = createSqlSession({ runSql, queryAgainAfterRows: parameters.queryAgainAfterRows });

  const ownTools = {
    run_sql: tool({
      description: RUN_SQL_DESCRIPTION,
      inputSchema: z.object(RUN_SQL_INPUT),
      execute: ({ sql }) => session.execute(sql),
    }),
  };
  const mcp = accessMethod === "b" ? await connectSqlMcp(session) : undefined;

  const messages: ModelMessage[] =
    parameters.rulesIn === "system"
      ? [{ role: "user", content: question }]
      : [{ role: "user", content: `${prompt}\n\n## Question\n${question}` }];

  const result = await generateText({
    model,
    system: parameters.rulesIn === "system" ? prompt : undefined,
    messages,
    tools: mcp?.tools ?? ownTools,
    // Every attempt is a step, refused calls too, plus the final answer.
    // A broken database connection stops the loop at once: no more model calls.
    stopWhen: [isStepCount(MAX_ATTEMPTS + 3), () => session.failure() !== undefined],
    temperature: parameters.temperature,
    topP: parameters.topP,
    maxOutputTokens: parameters.maxOutputTokens,
    seed: parameters.seed,
    // Keep the exact request and response of every model call, for the run log (ADR-004 logging check).
    include: { requestBody: true, responseBody: true },
    // The same parameters for each provider, in its own format; each provider reads only its own key.
    // OpenRouter copies its entry into the request as is, so it uses the API's names (snake_case).
    providerOptions: {
      groq: { reasoningEffort: parameters.reasoningEffort, parallelToolCalls: parameters.parallelToolCalls },
      openrouter: {
        reasoning: { effort: parameters.reasoningEffort },
        parallel_tool_calls: parameters.parallelToolCalls,
      },
    },
  }).finally(() => mcp?.close());

  // The run failed, so there is no answer to give: POST /ask answers 500 and the evaluation asks again.
  const failure = session.failure();
  if (failure) throw new Error(`The database could not be reached: ${failure.message}`, { cause: failure });

  return {
    answer: result.text,
    startedAt,
    totalMs: Math.round(performance.now() - started),
    attempts: session.attempts,
    /** Every model call with what it sent and got back, in order (for the run log, step 8). */
    steps: result.steps,
    usage: result.totalUsage,
    parameters,
  };
}
