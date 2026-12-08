// Context files: plain text files that explain the data to the model (ADR-001). The made-up samples in
// context-sample/ are used unless CONTEXT_DIR points somewhere else (e.g. context-private/, git-ignored).
// Only the file names are logged, never their content.

import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const SAMPLE_DIR = fileURLToPath(new URL("../../context-sample/", import.meta.url));

export type ContextFile = { name: string; text: string };

/** Every .md and .txt file in the folder, sorted by name, so the prompt is the same each run. */
export function loadContextFiles(dir: string = process.env.CONTEXT_DIR || SAMPLE_DIR): ContextFile[] {
  return readdirSync(dir)
    .filter((name) => /\.(md|txt)$/i.test(name))
    .sort()
    .map((name) => ({ name, text: readFileSync(join(dir, name), "utf8") }));
}
