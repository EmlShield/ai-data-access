// Tests for the database module against the real, loaded mock database (see README).
// Without a database they are skipped, so the other tests still run locally.
// With REQUIRE_DB=1 (set in CI) they fail instead, so CI can't go green without the database.

import type { Pool } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { FETCH_CAP, connectionSettings, createPool, runQuery } from "../src/db.js";

describe("connectionSettings", () => {
  const noFile = "this-file-does-not-exist.env";

  it("connects as ai_reader with the password from the environment", () => {
    const settings = connectionSettings({ READER_PASSWORD: "from-env" }, noFile);
    expect(settings).toMatchObject({ user: "ai_reader", database: "mockdb", password: "from-env", port: 5432 });
  });

  it("refuses to start without a password", () => {
    expect(() => connectionSettings({}, noFile)).toThrow(/READER_PASSWORD/);
  });
});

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

const problem = await whyNoDatabase();
if (problem && process.env.REQUIRE_DB === "1") {
  throw new Error(`Database required (REQUIRE_DB=1) but not reachable: ${problem}`);
}

describe.skipIf(problem !== undefined)("runQuery (real database)", () => {
  // One connection, so every test also checks that nothing carries over from the query before.
  // Created in beforeAll, not here: this block also runs when the tests are skipped.
  let pool: Pool;
  beforeAll(() => {
    pool = createPool({ ...connectionSettings(), max: 1 });
  });
  afterAll(() => pool?.end());

  it("returns the rows and the column names", async () => {
    const result = await runQuery(pool, "SELECT count(*) AS buildings FROM building");
    expect(result).toMatchObject({ ok: true, columns: ["buildings"], cutOff: false });
    // pg returns bigint (count) as text; the evaluation must allow for that.
    expect(result.ok && result.rows).toEqual([{ buildings: "47" }]);
  });

  it(`reads at most ${FETCH_CAP} rows and says when the result was cut off`, async () => {
    const long = await runQuery(pool, "SELECT generate_series(1, 5000) AS i");
    expect(long.ok && long.rows.length).toBe(FETCH_CAP);
    expect(long.ok && long.cutOff).toBe(true);

    const exact = await runQuery(pool, `SELECT generate_series(1, ${FETCH_CAP}) AS i`);
    expect(exact.ok && exact.rows.length).toBe(FETCH_CAP);
    expect(exact.ok && exact.cutOff).toBe(false);
  });

  it("returns a refused write as a database error, not a crash", async () => {
    const result = await runQuery(pool, "DELETE FROM reading");
    expect(result).toMatchObject({ ok: false, layer: "database", code: "25006" });
  });

  it("refuses several statements in one string (the cursor's protocol)", async () => {
    const result = await runQuery(pool, "SELECT 1; SELECT 2");
    expect(result).toMatchObject({ ok: false, layer: "database", code: "42601" });
  });

  it("stops a query after 10 seconds", { timeout: 20_000 }, async () => {
    const result = await runQuery(pool, "SELECT pg_sleep(11)");
    expect(result).toMatchObject({ ok: false, layer: "database", code: "57014" });
  });

  describe("a query can't switch the time limit off for the next one (learnings L-011)", () => {
    const switchOff = "SELECT set_config('statement_timeout', '0', false)";

    it("every query gets the 10 s limit, even if the connection had it switched off (SET LOCAL)", async () => {
      // Switched off directly on the connection, so ROLLBACK can't be what puts it back.
      await pool.query("SET statement_timeout = 0");
      try {
        const result = await runQuery(pool, "SELECT current_setting('statement_timeout') AS limit");
        expect(result.ok && result.rows).toEqual([{ limit: "10s" }]);
      } finally {
        await pool.query("RESET statement_timeout");
      }
    });

    it("the change is undone on the connection itself (ROLLBACK)", async () => {
      await runQuery(pool, switchOff);
      // Outside runQuery, so no SET LOCAL: this shows what the connection itself was left with.
      const { rows } = await pool.query("SHOW statement_timeout");
      expect(rows).toEqual([{ statement_timeout: "10s" }]);
    });
  });
});
