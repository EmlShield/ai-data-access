// What happens when the model sends SQL: count the attempt -> SQL check -> database -> a short text back.
// One place for both access methods (ADR-004): (a) the AI layer's own run_sql tool and (b) the MCP server
// call the same session, so both get the same protection, the same limits and the same record.

import { z } from "zod";
import { type CheckResult, checkSql } from "./check.js";
import type { QueryResult } from "./db.js";
import { MAX_ATTEMPTS, MODEL_ROW_CAP } from "./settings.js";

/** What the model is told about the tool. Shared, so (a) and (b) describe it in the same words. */
export const RUN_SQL_DESCRIPTION =
  "Run one PostgreSQL SELECT statement on the database. Returns the rows, or why it failed.";
export const RUN_SQL_INPUT = {
  sql: z.string().describe("One PostgreSQL SELECT statement"),
  // Asked for here and not in a call of its own: the model always writes SQL, but almost never searched (MAS-49).
  search_words: z.string().describe("2 to 5 English keywords in the singular, to search the context files with"),
};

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

export type SqlSession = {
  /** Every call so far, in order (for the run log). */
  attempts: SqlAttempt[];
  /** Handles one run_sql call from the model and returns the text that goes back to it. */
  execute: (sql: string, searchWords: string) => Promise<string>;
  /**
   * Set when the database couldn't be reached (not an SQL error: those go back to the model). The run must
   * then stop as failed, or an answer without data would look like the model's mistake.
   */
  failure: () => Error | undefined;
};

/** One session per question: it remembers the attempts and whether the model already has rows. */
export function createSqlSession({ runSql, queryAgainAfterRows, afterRows = () => "" }: {
  runSql: (sql: string) => Promise<QueryResult>;
  queryAgainAfterRows: boolean;
  /** Text to add under the rows, or "" for none. Gets the search words the model wrote. */
  afterRows?: (searchWords: string) => string;
}): SqlSession {
  const attempts: SqlAttempt[] = [];
  let haveRows = false;
  let failure: Error | undefined;

  const record = (attempt: SqlAttempt) => {
    attempts.push(attempt);
    return attempt.toModel;
  };

  const execute = async (sql: string, searchWords: string) => {
    if (haveRows && !queryAgainAfterRows) {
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

    let result: QueryResult;
    try {
      result = await runSql(sql);
    } catch (error) {
      failure = error instanceof Error ? error : new Error(String(error));
      throw failure;
    }
    if (!result.ok) {
      return record({ attempt, sql, outcome: "database_error", check, checkMs, result,
        toModel: `The database refused the query (error ${result.code ?? "unknown"}): ${result.message}` });
    }
    if (result.rows.length === 0) {
      return record({ attempt, sql, outcome: "empty", check, checkMs, result,
        toModel: "The query ran but returned 0 rows. Check the filters, joins and times, and try again." });
    }
    haveRows = true;
    return record({ attempt, sql, outcome: "rows", check, checkMs, result,
      toModel: [formatRows(result), afterRows(searchWords)].filter(Boolean).join("\n\n") });
  };

  return { attempts, execute, failure: () => failure };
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
