// The schema the model sees, read from the database itself when the AI layer starts, so it always
// matches the real database (MAS-23 step 6). Explanations of what the data means go in the context
// files, not here.

import type pg from "pg";

/** Tables, columns and constraints of the public schema, as plain text for the prompt. */
export async function loadSchema(pool: pg.Pool): Promise<string> {
  // pg_catalog, not information_schema: information_schema hides constraints from a user that only
  // has SELECT, and ai_reader only has SELECT.
  const columns = await pool.query<{ table_name: string; column_name: string; data_type: string; not_null: boolean }>(`
    SELECT c.relname AS table_name, a.attname AS column_name,
           format_type(a.atttypid, a.atttypmod) AS data_type, a.attnotnull AS not_null
    FROM pg_catalog.pg_attribute a
    JOIN pg_catalog.pg_class c ON c.oid = a.attrelid
    WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'r'
      AND a.attnum > 0 AND NOT a.attisdropped
    ORDER BY c.relname, a.attnum`);

  const constraints = await pool.query<{ table_name: string; definition: string }>(`
    SELECT c.relname AS table_name, pg_get_constraintdef(k.oid) AS definition
    FROM pg_catalog.pg_constraint k
    JOIN pg_catalog.pg_class c ON c.oid = k.conrelid
    WHERE c.relnamespace = 'public'::regnamespace AND k.contype IN ('p', 'f', 'u', 'c')
    ORDER BY c.relname, k.contype, k.conname`);

  const tables = new Map<string, string[]>();
  const linesOf = (table: string) => tables.get(table) ?? tables.set(table, []).get(table)!;
  for (const row of columns.rows) {
    linesOf(row.table_name).push(`  ${row.column_name} ${row.data_type}${row.not_null ? " NOT NULL" : ""}`);
  }
  for (const row of constraints.rows) {
    linesOf(row.table_name).push(`  ${row.definition}`);
  }

  return [...tables].map(([table, lines]) => `Table ${table}:\n${lines.join("\n")}`).join("\n\n");
}
