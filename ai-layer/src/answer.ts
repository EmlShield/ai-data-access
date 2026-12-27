// The model loop: one question in, one answer out (MAS-23).
//
// The model gets two tools. search_context searches the context files and is the same for both access methods
// (search-tool.ts). run_sql is our own (access method a) or from the MCP server (b, mcp.ts). What
// happens to each run_sql call (SQL check -> database -> a short result back, at most MAX_ATTEMPTS attempts) is the
// same for both and is in sql-tool.ts; whether the model may query again after it got rows is the setting
// queryAgainAfterRows (settings.ts).
// The model and the database are passed in, so the tests can use a fake model and spend no tokens.

import { type LanguageModel, type LanguageModelUsage, type ModelMessage, type StepResult, type ToolSet, generateText, isStepCount, tool } from "ai";
import { z } from "zod";
import type { SearchFile } from "./context.js";
import type { QueryResult } from "./db.js";
import { connectSqlMcp } from "./mcp.js";
import { type ModelError, modelErrorFrom } from "./model-error.js";
import { SEARCH_CONTEXT_DESCRIPTION, SEARCH_CONTEXT_INPUT, createSearchSession } from "./search-tool.js";
import { type AccessMethod, DEFAULT_ACCESS_METHOD, DEFAULT_PARAMETERS, MAX_STEPS, type ModelParameters } from "./settings.js";
import { RUN_SQL_DESCRIPTION, RUN_SQL_INPUT, createSqlSession } from "./sql-tool.js";

export { type SqlAttempt, formatRows } from "./sql-tool.js";

export type AnswerInput = {
  question: string;
  /** The system prompt from prompt.ts (rules, now, schema, data description). */
  prompt: string;
  model: LanguageModel;
  runSql: (sql: string) => Promise<QueryResult>;
  /** What search_context searches. None = every search finds nothing. */
  searchFiles?: SearchFile[];
  parameters?: ModelParameters;
  /** How the model reaches the database: (a) our own tool, (b) the MCP server. */
  accessMethod?: AccessMethod;
};

export async function answerQuestion({
  question, prompt, model, runSql, searchFiles = [], parameters = DEFAULT_PARAMETERS, accessMethod = DEFAULT_ACCESS_METHOD,
}: AnswerInput) {
  const startedAt = new Date();
  const started = performance.now();
  const search = createSearchSession(searchFiles);
  const session = createSqlSession({
    runSql,
    queryAgainAfterRows: parameters.queryAgainAfterRows,
    // The first rows bring the sections with them. After that, the model can search itself.
    afterRows: (words) => (search.searches.length === 0 ? `Context files, search "${words}":\n${search.execute(words)}` : ""),
  });

  const ownTools = {
    run_sql: tool({
      description: RUN_SQL_DESCRIPTION,
      inputSchema: z.object(RUN_SQL_INPUT),
      execute: ({ sql, search_words }) => session.execute(sql, search_words),
    }),
  };
  const searchTool = {
    search_context: tool({
      description: SEARCH_CONTEXT_DESCRIPTION,
      inputSchema: z.object(SEARCH_CONTEXT_INPUT),
      execute: ({ query }) => search.execute(query),
    }),
  };
  const mcp = accessMethod === "b" ? await connectSqlMcp(session) : undefined;

  const messages: ModelMessage[] =
    parameters.rulesIn === "system"
      ? [{ role: "user", content: question }]
      : [{ role: "user", content: `${prompt}\n\n## Question\n${question}` }];

  // Kept here as they finish, so a run that ends with a model error still has them.
  const steps: StepResult<ToolSet>[] = [];
  let modelError: ModelError | undefined;

  const result = await generateText({
    model,
    system: parameters.rulesIn === "system" ? prompt : undefined,
    messages,
    tools: { ...(mcp?.tools ?? ownTools), ...searchTool },
    // Every query and search is a step, refused calls too, plus the final answer.
    // A broken database connection stops the loop at once: no more model calls.
    stopWhen: [isStepCount(MAX_STEPS), () => session.failure() !== undefined],
    temperature: parameters.temperature,
    topP: parameters.topP,
    maxOutputTokens: parameters.maxOutputTokens,
    seed: parameters.seed,
    onStepEnd: (step) => void steps.push(step as unknown as StepResult<ToolSet>),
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
  }).catch((error: unknown) => {
    modelError = modelErrorFrom(error);
    if (!modelError) throw error;
    return undefined;
  }).finally(() => mcp?.close());

  // The run failed, so there is no answer to give: POST /ask answers 500 and the evaluation asks again.
  const failure = session.failure();
  if (failure) throw new Error(`The database could not be reached: ${failure.message}`, { cause: failure });

  return {
    /** Empty when there is a modelError. */
    answer: result?.text ?? "",
    /** Set when the model wrote a call that can't be read. That call isn't in steps, usage or cost. */
    modelError,
    startedAt,
    totalMs: Math.round(performance.now() - started),
    attempts: session.attempts,
    searches: search.searches,
    /** Every model call with what it sent and got back, in order (for the run log, step 8). */
    steps,
    usage: sumUsage(steps),
    parameters,
  };
}

/** The tokens of all steps together: the SDK's totalUsage, which a run with a model error doesn't have. */
function sumUsage(steps: StepResult<ToolSet>[]): Pick<LanguageModelUsage, "inputTokens" | "outputTokens" | "totalTokens"> {
  const sum = (key: "inputTokens" | "outputTokens" | "totalTokens") =>
    steps.reduce((total, step) => total + (step.usage[key] ?? 0), 0);
  return { inputTokens: sum("inputTokens"), outputTokens: sum("outputTokens"), totalTokens: sum("totalTokens") };
}
