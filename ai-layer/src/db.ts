// Runs the model's SQL on the mock database as the read-only user ai_reader (ADR-004).
//
// Protection layers here (MAS-23):
// - ai_reader has no write privileges: the database refuses every write (the real guarantee).
// - Every query runs in its own transaction: BEGIN -> SET LOCAL statement_timeout -> the SQL -> ROLLBACK.
//   SET LOCAL sets the 10 s limit again for each query, so a query that switched it off earlier
//   (e.g. SELECT set_config('statement_timeout', '0', false)) can't affect the next one (learnings L-011).
//   ROLLBACK, not COMMIT: nothing is ever saved, and settings the query changed are undone too.
// - The rows are read with a cursor, at most FETCH_CAP (+1 to know the result was cut off).
//   The SQL is sent unchanged (no LIMIT added), and the cursor's protocol refuses several statements.
//
// The SQL check (allow/block, MAS-23 step 5) runs before this module; this module never decides.

import pg from "pg";
import Cursor from "pg-cursor";
import { readSetting } from "./env.js";

/** The most rows read from one result (memory). What the model sees is cut further (MODEL_ROW_CAP). */
export const FETCH_CAP = 1000;

/** The time limit for one query, set again by this module before every query. */
export const STATEMENT_TIMEOUT = "10s";

/**
 * How the values PostgreSQL sends as text are read. A date, or a time without a time zone, stays text: pg would make
 * a JavaScript date of it in the computer's time zone, and in Denmark 1 July became 30 June 22:00 UTC (MAS-42).
 * Everything else is read as pg does it. The numbers are PostgreSQL's type IDs.
 */
const { DATE, TIMESTAMP } = pg.types.builtins;
const DATE_LIST = 1182;
const TIMESTAMP_LIST = 1115;
const TEXT_LIST: number = 1009;
const valueReaders: pg.CustomTypesConfig = {
  getTypeParser: ((type: number, format?: "text") => {
    if (type === DATE || type === TIMESTAMP) return (value: string) => value;
    if (type === DATE_LIST || type === TIMESTAMP_LIST) return pg.types.getTypeParser(TEXT_LIST, format);
    return pg.types.getTypeParser(type, format);
  }) as pg.CustomTypesConfig["getTypeParser"],
};

export type QueryResult =
  | {
      ok: true;
      columns: string[];
      rows: Record<string, unknown>[];
      /** true when the result had more than FETCH_CAP rows and only the first FETCH_CAP are here */
      cutOff: boolean;
      durationMs: number;
    }
  | {
      ok: false;
      /** Which layer stopped the query, for the log. Only "database" here; the SQL check adds its own. */
      layer: "database";
      /** PostgreSQL's error code, e.g. 25006 (read-only), 42501 (no privilege), 57014 (time limit) */
      code: string | undefined;
      message: string;
      durationMs: number;
    };

/** Settings for connecting as ai_reader (environment variables first, then .env: see env.ts). */
export function connectionSettings(
  env: NodeJS.ProcessEnv = process.env,
  envFile?: URL | string,
): pg.PoolConfig {
  const setting = (name: string) => readSetting(name, env, envFile);

  const password = setting("READER_PASSWORD");
  if (!password) {
    throw new Error("READER_PASSWORD is not set. Copy .env.example to .env (see README).");
  }
  return {
    host: setting("DB_HOST") ?? "localhost",
    port: Number(setting("DB_PORT") ?? "5432"),
    database: "mockdb",
    user: "ai_reader",
    password,
  };
}

export function createPool(settings: pg.PoolConfig = connectionSettings()): pg.Pool {
  return new pg.Pool(settings);
}

/** Runs one SQL string, unchanged, as ai_reader. Never throws for an SQL error: it returns it. */
export async function runQuery(pool: pg.Pool, sql: string): Promise<QueryResult> {
  const started = performance.now();
  const durationMs = () => Math.round(performance.now() - started);
  const client = await pool.connect();
  let brokenConnection: Error | undefined;

  try {
    await client.query("BEGIN");
    await client.query(`SET LOCAL statement_timeout = '${STATEMENT_TIMEOUT}'`);
    const { rows, columns } = await readRows(client, sql, FETCH_CAP + 1);
    return {
      ok: true,
      columns,
      rows: rows.slice(0, FETCH_CAP),
      cutOff: rows.length > FETCH_CAP,
      durationMs: durationMs(),
    };
  } catch (error) {
    if (!(error instanceof pg.DatabaseError) || isConnectionLoss(error.code)) {
      // Not an answer from the database (e.g. the connection broke): don't reuse this connection.
      brokenConnection = error instanceof Error ? error : new Error(String(error));
      throw error;
    }
    return { ok: false, layer: "database", code: error.code, message: error.message, durationMs: durationMs() };
  } finally {
    if (!brokenConnection) {
      await client.query("ROLLBACK").catch((error: Error) => (brokenConnection = error));
    }
    client.release(brokenConnection);
  }
}

/**
 * Does the customer exist? Checked before the model is called (simulated login, ADR-009), so an unknown
 * customer costs no model call. Our own fixed query, not the model's SQL, so not runQuery: the ID is sent
 * as a parameter ($1), separate from the SQL text. Not a positive whole number -> false, without asking.
 */
export async function customerExists(pool: pg.Pool, customerId: number): Promise<boolean> {
  if (!Number.isSafeInteger(customerId) || customerId < 1) return false;
  const result = await pool.query("SELECT 1 FROM customer WHERE customer_id = $1", [customerId]);
  return result.rowCount === 1;
}

/** PostgreSQL closed the connection (08...: connection errors, 57P0x: the server is stopping or starting). */
function isConnectionLoss(code: string | undefined): boolean {
  return code !== undefined && (code.startsWith("08") || code.startsWith("57P0"));
}

/** Reads at most maxRows rows of the result with a cursor, then closes it. */
function readRows(
  client: pg.PoolClient,
  sql: string,
  maxRows: number,
): Promise<{ rows: Record<string, unknown>[]; columns: string[] }> {
  const cursor = client.query(new Cursor(sql, [], { types: valueReaders }));
  return new Promise((resolve, reject) => {
    cursor.read(maxRows, (error, rows, result) => {
      if (error) {
        reject(error);
        return;
      }
      const columns = result.fields.map((field) => field.name);
      cursor.close(() => resolve({ rows, columns }));
    });
  });
}
