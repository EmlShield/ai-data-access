// The schema is read from the database once, the first time it is needed, and then reused.

import type pg from "pg";
import { loadSchema } from "./schema.js";

export function schemaLoader(pool: pg.Pool): () => Promise<string> {
  let schema: Promise<string> | undefined;
  return () => {
    schema ??= loadSchema(pool).catch((error: unknown) => {
      schema = undefined; // don't keep a failure: try again next time
      throw error;
    });
    return schema;
  };
}
