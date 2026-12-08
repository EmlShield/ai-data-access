// Shared by the tests that need the real, loaded mock database (see README).
// Without a database those tests are skipped, so the other tests still run locally.
// With REQUIRE_DB=1 (set in CI) they fail instead, so CI can't go green without the database.

import { connectionSettings, createPool } from "../src/db.js";

async function whyNoDatabase(): Promise<string | undefined> {
  try {
    const pool = createPool({ ...connectionSettings(), connectionTimeoutMillis: 5000 });
    await pool.query("SELECT 1");
    await pool.end();
    return undefined;
  } catch (error) {
    return String(error);
  }
}

/** Why the database can't be reached, or undefined when it can. */
export const databaseProblem = await whyNoDatabase();

if (databaseProblem && process.env.REQUIRE_DB === "1") {
  throw new Error(`Database required (REQUIRE_DB=1) but not reachable: ${databaseProblem}`);
}
