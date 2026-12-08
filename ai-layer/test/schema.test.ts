// The schema is read from the real database (skipped without it, required in CI: see needs-database.ts).

import type { Pool } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { createPool } from "../src/db.js";
import { loadSchema } from "../src/schema.js";
import { databaseProblem } from "./needs-database.js";

describe.skipIf(databaseProblem !== undefined)("loadSchema (real database)", () => {
  let pool: Pool;
  let schema: string;
  beforeAll(async () => {
    pool = createPool();
    schema = await loadSchema(pool);
  });
  afterAll(() => pool?.end());

  it("lists all five tables", () => {
    for (const table of ["building", "customer", "reading", "sensor", "unit"]) {
      expect(schema).toContain(`Table ${table}:`);
    }
  });

  it("lists the columns with their types", () => {
    expect(schema).toContain("measured_at timestamp with time zone NOT NULL");
    expect(schema).toContain("renovation_year integer\n"); // no NOT NULL: NULL = never renovated
  });

  it("includes the joins and the allowed values, even though ai_reader only has SELECT", () => {
    expect(schema).toContain("FOREIGN KEY (sensor_id) REFERENCES sensor(sensor_id)");
    expect(schema).toMatch(/CHECK \(\(building_type = ANY/);
  });
});
