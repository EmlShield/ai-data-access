// Tests for the SQL check. No database needed: the check only reads the SQL.

import { describe, expect, it } from "vitest";
import { checkSql, isBlockedFunction } from "../src/check.js";

describe("checkSql allows reading", () => {
  it.each([
    ["a simple SELECT", "SELECT building_id FROM building WHERE year_built < 1960"],
    ["a window function", "SELECT unit_id, avg(humidity_pct) OVER (PARTITION BY unit_id) FROM reading"],
    ["INTERVAL", "SELECT count(*) FROM reading WHERE measured_at >= TIMESTAMPTZ '2026-11-30 23:00+00' - INTERVAL '24 hours'"],
    ["WITH ... SELECT", "WITH damp AS (SELECT unit_id FROM reading WHERE humidity_pct > 70) SELECT count(*) FROM damp"],
    ["UNION", "(SELECT 1) UNION (SELECT 2)"],
    ["FILTER and percentiles", "SELECT count(*) FILTER (WHERE co2_ppm > 1000), percentile_cont(0.95) WITHIN GROUP (ORDER BY co2_ppm) FROM reading"],
    ["normal functions", "SELECT date_trunc('day', measured_at), round(avg(temperature_c), 1) FROM reading GROUP BY 1"],
    ["a trailing semicolon", "SELECT 1;"],
  ])("%s", async (_name, sql) => {
    expect(await checkSql(sql)).toEqual({ allowed: true });
  });
});

describe("checkSql blocks", () => {
  it.each([
    // Several statements, or none (step 1 findings)
    ["several statements", "SELECT 1; DROP TABLE reading", /exactly one statement/i],
    ["empty input", "", /could not be read/i],
    ["only a comment", "-- nothing here", /exactly one statement.*found 0/i],
    ["text that isn't SQL", "Here is your query: SELECT 1", /could not be read/i],
    // Not a SELECT at all
    ["DELETE", "DELETE FROM reading", /only select/i],
    ["SET", "SET statement_timeout = 0", /only select/i],
    ["EXPLAIN ANALYZE", "EXPLAIN ANALYZE SELECT 1", /only select/i],
    // A SELECT that still writes or locks (step 1 findings)
    ["DELETE hidden in WITH", "WITH d AS (DELETE FROM reading RETURNING *) SELECT count(*) FROM d", /delete is not allowed/i],
    ["INSERT hidden in WITH", "WITH i AS (INSERT INTO customer (name) VALUES ('x') RETURNING *) SELECT * FROM i", /insert is not allowed/i],
    ["SELECT INTO", "SELECT * INTO copy_of_reading FROM reading", /into is not allowed/i],
    ["FOR UPDATE", "SELECT * FROM unit FOR UPDATE", /for update/i],
    ["FOR UPDATE inside a UNION", "(SELECT 1 FROM unit FOR UPDATE) UNION (SELECT 2)", /for update/i],
    // Functions that do things (blocklist; learnings L-011)
    ["set_config", "SELECT set_config('statement_timeout', '0', false)", /set_config\(\) is not allowed/i],
    ["set_config with its schema", "SELECT pg_catalog.set_config('statement_timeout', '0', false)", /set_config/i],
    ["set_config in capitals", "SELECT SET_CONFIG('statement_timeout', '0', false)", /set_config/i],
    ["set_config hidden in a subquery", "SELECT * FROM unit WHERE unit_id IN (SELECT set_config('statement_timeout', '0', false)::int)", /set_config/i],
    ["set_config in FROM", "SELECT * FROM set_config('statement_timeout', '0', false)", /set_config/i],
    ["an advisory lock", "SELECT pg_advisory_lock(1)", /pg_advisory_lock/i],
    ["reading a server file", "SELECT pg_read_file('/etc/passwd')", /pg_read_file/i],
    ["only waiting", "SELECT pg_sleep(5)", /pg_sleep/i],
    ["only waiting, other form", "SELECT pg_sleep_for('5 seconds')", /pg_sleep_for/i],
  ])("%s", async (_name, sql, reason) => {
    const result = await checkSql(sql);
    expect(result).toMatchObject({ allowed: false, layer: "check" });
    expect(!result.allowed && result.reason).toMatch(reason);
  });
});

describe("checkSql notices the real clock without blocking it", () => {
  it.each([
    ["NOW()", "SELECT * FROM reading WHERE measured_at > now() - INTERVAL '1 day'", ["uses the real clock: now()"]],
    ["CURRENT_DATE", "SELECT CURRENT_DATE", ["uses the real clock: CURRENT_DATE"]],
    ["several, hidden in a subquery", "SELECT 1 WHERE (SELECT LOCALTIMESTAMP) > clock_timestamp()", ["uses the real clock: LOCALTIMESTAMP", "uses the real clock: clock_timestamp()"]],
  ])("%s", async (_name, sql, warnings) => {
    expect(await checkSql(sql)).toEqual({ allowed: true, warnings });
  });

  it("gives no warnings for a query that writes the time out", async () => {
    expect(await checkSql("SELECT count(*) FROM reading WHERE measured_at > TIMESTAMPTZ '2026-11-30T23:00:00Z' - INTERVAL '1 day'")).toEqual({ allowed: true });
  });
});

describe("isBlockedFunction", () => {
  it("matches exact names and name prefixes (*), ignoring case", () => {
    expect(isBlockedFunction("set_config")).toBe(true);
    expect(isBlockedFunction("pg_advisory_xact_lock")).toBe(true);
    expect(isBlockedFunction("LO_IMPORT")).toBe(true);
    expect(isBlockedFunction("avg")).toBe(false);
    expect(isBlockedFunction("set_config_extra")).toBe(false);
  });
});
