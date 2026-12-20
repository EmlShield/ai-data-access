// The model loop: one question in, one answer out (MAS-23).
//
// The model gets one tool, run_sql. Every call goes: SQL check -> database -> a short result back to the
// model. At most MAX_ATTEMPTS attempts; whether the model may query again after it got rows is the
// setting queryAgainAfterRows (settings.ts).
// The model and the database are passed in, so the tests can use a fake model and spend no tokens.

import { type LanguageModel, type ModelMessage, generateText, isStepCount, tool } from "ai";
import { z } from "zod";
import { type CheckResult, checkSql } from "./check.js";
import type { QueryResult } from "./db.js";
import { DEFAULT_PARAMETERS, MAX_ATTEMPTS, MODEL_ROW_CAP, type ModelParameters } from "./settings.js";

/** What happened to one run_sql call, in order. Becomes part of the run log (step 8). */
export type SqlAttempt = {
  /** 1, 2, 3 for counted attempts; undefined for calls refused before anything ran. */
  attempt: number | undefined;
  sql: string;
  outcome: "rows" | "empty" | "blocked" | "database_error" | "refused_have_rows" | "refused_no_attempts_left";
  check?: CheckResult;
  result?: QueryResult;
  /** Exactly what went back to the model. */
  toModel: string;
  /** How long the SQL check took (the database time is in result.durationMs). */
  checkMs?: number;
};

export type AnswerInput = {
  question: string;
  /** The system prompt from prompt.ts (rules, now, schema, context). */
  prompt: string;
  model: LanguageModel;
  runSql: (sql: string) => Promise<QueryResult>;
  parameters?: ModelParameters;
};

export async function answerQuestion({ question, prompt, model, runSql, parameters = DEFAULT_PARAMETERS }: AnswerInput) {
  const startedAt = new Date();
  const started = performance.now();
  const attempts: SqlAttempt[] = [];
  let haveRows = false;

  const record = (attempt: SqlAttempt) => {
    attempts.push(attempt);
    return attempt.toModel;
  };

  const runSqlTool = tool({
    description: "Run one PostgreSQL SELECT statement on the database. Returns the rows, or why it failed.",
    inputSchema: z.object({ sql: z.string().describe("One PostgreSQL SELECT statement") }),
    execute: async ({ sql }) => {
      if (haveRows && !parameters.queryAgainAfterRows) {
        return record({ attempt: undefined, sql, outcome: "refused_have_rows",
          toModel: "Not run: you already have a result. Answer the question from it now." });
      }
      const counted = attempts.filter((a) => a.attempt !== undefined).length;
      if (counted >= MAX_ATTEMPTS) {
        return record({ attempt: undefined, sql, outcome: "refused_no_attempts_left",
          toModel: `Not run: all ${MAX_ATTEMPTS} attempts are used. Answer with what you have, and say what is missing.` });
      }
      const attempt = counted + 1;

      const checkStarted = performance.now();
      const check = await checkSql(sql);
      const checkMs = Math.round(performance.now() - checkStarted);
      if (!check.allowed) {
        return record({ attempt, sql, outcome: "blocked", check, checkMs,
          toModel: `Blocked by the SQL check: ${check.reason}` });
      }

      const result = await runSql(sql);
      if (!result.ok) {
        return record({ attempt, sql, outcome: "database_error", check, checkMs, result,
          toModel: `The database refused the query (error ${result.code ?? "unknown"}): ${result.message}` });
      }
      if (result.rows.length === 0) {
        return record({ attempt, sql, outcome: "empty", check, checkMs, result,
          toModel: "The query ran but returned 0 rows. Check the filters, joins and times, and try again." });
      }
      haveRows = true;
      return record({ attempt, sql, outcome: "rows", check, checkMs, result, toModel: formatRows(result) });
    },
  });

  const messages: ModelMessage[] =
    parameters.rulesIn === "system"
      ? [{ role: "user", content: question }]
      : [{ role: "user", content: `${prompt}\n\n## Question\n${question}` }];

  const result = await generateText({
    model,
    system: parameters.rulesIn === "system" ? prompt : undefined,
    messages,
    tools: { run_sql: runSqlTool },
    // Every attempt is a step, refused calls too, plus the final answer.
    stopWhen: isStepCount(MAX_ATTEMPTS + 3),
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
  });

  return {
    answer: result.text,
    startedAt,
    totalMs: Math.round(performance.now() - started),
    attempts,
    /** Every model call with what it sent and got back, in order (for the run log, step 8). */
    steps: result.steps,
    usage: result.totalUsage,
    parameters,
  };
}

/** Rows as arrays under one header line, which costs fewer tokens than repeating column names. */
export function formatRows(result: Extract<QueryResult, { ok: true }>): string {
  const shown = result.rows.slice(0, MODEL_ROW_CAP);
  const total = result.cutOff ? `more than ${result.rows.length}` : String(result.rows.length);
  const lines = [
    `${total} rows${shown.length < result.rows.length || result.cutOff ? `, showing the first ${shown.length}` : ""}.`,
    JSON.stringify(result.columns),
    ...shown.map((row) => JSON.stringify(result.columns.map((column) => row[column]))),
  ];
  return lines.join("\n");
}
