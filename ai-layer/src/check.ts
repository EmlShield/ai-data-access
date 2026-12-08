// The SQL check: decides whether the model's SQL may be sent to the database (ADR-004).
//
// The parser (libpg-query, PostgreSQL's own parser) only reads the SQL into a tree; this code walks
// the whole tree and decides. It is a filter, not the guarantee: what slips past it is stopped by the
// read-only user, SET LOCAL and ROLLBACK in db.ts. When it blocks, the reason goes back to the model
// so it can try again, and the block is logged as a protection event.

import { parse } from "libpg-query";

export type CheckResult =
  | {
      allowed: true;
      /**
       * Things that are allowed but worth logging. Only present when there are any. So far: the real
       * clock (NOW(), CURRENT_DATE, ...), which the prompt tells the model not to use (MAS-23 step 6:
       * told, not blocked, so the model is measured and not the list).
       */
      warnings?: string[];
    }
  | {
      allowed: false;
      /** Which layer stopped the query, for the log. */
      layer: "check";
      /** Short and readable, because it goes back to the model. */
      reason: string;
    };

// Functions blocked anywhere in the query (blocklist, ADR-004 Amendment 3). The rule: block a function
// if it (1) changes something (settings, locks, sequences, other sessions), (2) reaches outside the
// mock data (server files, other databases), or (3) only uses time or resources. Harmless but useless
// functions are allowed; the log shows if the model uses them.
// A name ending in "*" blocks every function starting with it. A risky function missing from this
// list still meets the layers in db.ts.
export const BLOCKED_FUNCTIONS: readonly string[] = [
  "set_config", // changes settings, e.g. switches the time limit off (learnings L-011)
  "pg_advisory_*", // locks
  "pg_try_advisory_*", // locks
  "nextval", // changes a sequence
  "setval", // changes a sequence
  "pg_cancel_backend", // stops another session's query
  "pg_terminate_backend", // ends another session
  "pg_reload_conf", // reloads the server's settings
  "pg_read_file", // reads files on the server
  "pg_read_binary_file", // reads files on the server
  "pg_ls_dir", // lists folders on the server
  "pg_stat_file", // reads file details on the server
  "lo_*", // large objects: can read and write server files
  "pg_notify", // sends messages to other sessions
  "dblink*", // connects to other databases
  "pg_sleep*", // only waits: uses time and a connection (pg_sleep, pg_sleep_for, pg_sleep_until)
];

// Statement types that write, wherever they appear (e.g. hidden in WITH ... SELECT).
const WRITING_STATEMENTS: Record<string, string> = {
  InsertStmt: "INSERT",
  UpdateStmt: "UPDATE",
  DeleteStmt: "DELETE",
  MergeStmt: "MERGE",
};

const blocked = (reason: string): CheckResult => ({ allowed: false, layer: "check", reason });

/** Checks one SQL string. Never throws: an SQL string it can't read is blocked, with the reason. */
export async function checkSql(sql: string): Promise<CheckResult> {
  let tree: Awaited<ReturnType<typeof parse>>;
  try {
    tree = await parse(sql);
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    return blocked(`The SQL could not be read: ${message}. Send one PostgreSQL SELECT statement, nothing else.`);
  }

  const statements = tree.stmts ?? [];
  if (statements.length !== 1) {
    return blocked(`Exactly one statement is allowed, found ${statements.length}.`);
  }
  const statement = statements[0]?.stmt;
  const kind = (statement && Object.keys(statement)[0]) ?? "unknown";
  if (kind !== "SelectStmt") {
    return blocked(`Only SELECT is allowed, this is ${kind.replace(/Stmt$/, "")}.`);
  }

  const problem = findProblem(statement);
  if (problem) return problem;

  const clock = findRealClock(statement);
  return clock.length === 0 ? { allowed: true } : { allowed: true, warnings: clock.map((name) => `uses the real clock: ${name}`) };
}

// The real clock instead of the dataset's fixed "now". CURRENT_DATE and friends are their own node
// type in the tree (SQLValueFunction); NOW() and the others are ordinary function calls.
const CLOCK_FUNCTIONS = new Set(["now", "statement_timestamp", "transaction_timestamp", "clock_timestamp", "timeofday"]);

/** Every use of the real clock in the tree, e.g. ["now()", "CURRENT_DATE"]. Never blocks. */
function findRealClock(node: unknown, found: string[] = []): string[] {
  if (Array.isArray(node)) {
    for (const item of node) findRealClock(item, found);
  } else if (node !== null && typeof node === "object") {
    for (const [key, value] of Object.entries(node)) {
      if (key === "SQLValueFunction") {
        const op = (value as { op?: unknown }).op;
        if (typeof op === "string") found.push(op.replace(/^SVFOP_/, "").replace(/_N$/, ""));
      }
      if (key === "funcname") {
        const name = functionName(value);
        if (name && CLOCK_FUNCTIONS.has(name)) found.push(`${name}()`);
      }
      findRealClock(value, found);
    }
  }
  return found;
}

/** Walks every node of the tree; returns the first thing that isn't plain reading. */
function findProblem(node: unknown): CheckResult | undefined {
  if (Array.isArray(node)) {
    for (const item of node) {
      const problem = findProblem(item);
      if (problem) return problem;
    }
    return undefined;
  }
  if (node === null || typeof node !== "object") return undefined;

  for (const [key, value] of Object.entries(node)) {
    const writes = WRITING_STATEMENTS[key];
    if (writes) return blocked(`${writes} is not allowed, not even inside a SELECT (e.g. in WITH).`);
    if (key === "intoClause") return blocked("SELECT ... INTO is not allowed (it creates a table).");
    if (key === "lockingClause") return blocked("FOR UPDATE / FOR SHARE is not allowed (it locks rows).");
    if (key === "funcname") {
      const name = functionName(value);
      if (name && isBlockedFunction(name)) return blocked(`The function ${name}() is not allowed.`);
    }
    const problem = findProblem(value);
    if (problem) return problem;
  }
  return undefined;
}

/** "pg_catalog.set_config" in the tree is [{String: {sval: "pg_catalog"}}, {String: {sval: "set_config"}}]. */
function functionName(parts: unknown): string | undefined {
  if (!Array.isArray(parts)) return undefined;
  const last: unknown = parts.at(-1);
  const sval = (last as { String?: { sval?: unknown } } | undefined)?.String?.sval;
  return typeof sval === "string" ? sval.toLowerCase() : undefined;
}

export function isBlockedFunction(name: string): boolean {
  const lower = name.toLowerCase();
  return BLOCKED_FUNCTIONS.some((entry) =>
    entry.endsWith("*") ? lower.startsWith(entry.slice(0, -1)) : lower === entry,
  );
}
