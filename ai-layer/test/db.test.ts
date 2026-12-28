// Tests for the database module. The runQuery tests need the real, loaded mock database
// (skipped without it, required in CI: see needs-database.ts).

import type { Pool } from "pg";
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { FETCH_CAP, connectionSettings, createPool, customerExists, runQuery } from "../src/db.js";
import { databaseProblem } from "./needs-database.js";

afterEach(() => vi.unstubAllEnvs());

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

describe.skipIf(databaseProblem !== undefined)("runQuery (real database)", () => {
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

  it("gives dates as PostgreSQL wrote them, whatever the computer's time zone (MAS-42)", async () => {
    vi.stubEnv("TZ", "Europe/Copenhagen"); // In UTC, as in CI, a shifted date would look right.
    expect(new Date(2026, 6, 1).getTimezoneOffset()).toBe(-120);
    const result = await runQuery(
      pool,
      `SELECT DATE '2026-07-01' AS day, TIMESTAMP '2026-07-01 00:00:00' AS no_zone,
              TIMESTAMPTZ '2026-07-01 00:00:00+00' AS with_zone,
              ARRAY[DATE '2026-07-01'] AS days, ARRAY[TIMESTAMP '2026-07-01 00:00:00'] AS no_zones`,
    );
    expect(result).toMatchObject({
      rows: [{
        day: "2026-07-01",
        no_zone: "2026-07-01 00:00:00",
        with_zone: new Date("2026-07-01T00:00:00Z"),
        days: ["2026-07-01"],
        no_zones: ["2026-07-01 00:00:00"],
      }],
    });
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

  it("throws when the connection is lost, and works again with a new one", async () => {
    // The query ends its own connection, like a database that stops in the middle of a question.
    await expect(runQuery(pool, "SELECT pg_terminate_backend(pg_backend_pid())")).rejects.toThrow(/terminating connection/);
    expect(await runQuery(pool, "SELECT 1 AS n")).toMatchObject({ ok: true, rows: [{ n: 1 }] });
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

describe.skipIf(databaseProblem !== undefined)("customerExists (real database)", () => {
  let pool: Pool;
  beforeAll(() => {
    pool = createPool({ ...connectionSettings(), max: 1 });
  });
  afterAll(() => pool?.end());

  it("finds a customer in the mock data", async () => {
    expect(await customerExists(pool, 2)).toBe(true);
  });

  it("doesn't find a customer that isn't there", async () => {
    expect(await customerExists(pool, 999)).toBe(false);
  });

  it.each([0, -1, 1.5])("answers false for %s without asking the database", async (id) => {
    expect(await customerExists(pool, id)).toBe(false);
  });
});
