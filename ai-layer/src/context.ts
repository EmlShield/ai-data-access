// Context files: plain text files that explain things to the model (ADR-001). Two kinds (ADR-011):
//
// 1. The data description in context-sample/: what the words and columns in the database mean. Small and
//    needed for every question, so it is always in the prompt, like the schema.
// 2. Search files: domain knowledge, too much for the prompt. They are split into sections, and the model
//    searches them. They come from the folder in CONTEXT_DIR (e.g. context-private/, git-ignored). Without
//    CONTEXT_DIR there are none, so real files are only used when someone chooses to.
//
// The text of a search file is never logged.

import { type Dirent, readdirSync, readFileSync } from "node:fs";
import { join, relative } from "node:path";
import { fileURLToPath } from "node:url";

const DESCRIPTION_DIR = fileURLToPath(new URL("../../context-sample/", import.meta.url));

const isTextFile = (name: string) => /\.(md|txt)$/i.test(name);

export type ContextFile = { name: string; text: string };

/** The data description: every .md and .txt file in the folder, sorted by name, so the prompt is the same each run. */
export function loadContextFiles(dir: string = DESCRIPTION_DIR): ContextFile[] {
  return readdirSync(dir)
    .filter(isTextFile)
    .sort()
    .map((name) => ({ name, text: readFileSync(join(dir, name), "utf8") }));
}

export type SearchSection = { label: string; text: string };
export type SearchFile = {
  /** The path inside the folder, with "/" on every system. */
  name: string;
  /** From the file's header; empty if the header doesn't have it. */
  title: string;
  year: string;
  sections: SearchSection[];
};

/** A label is a line of its own with only capital letters and spaces: "TLDR", "KEY FINDINGS". */
const LABEL = /^[A-Z]{3,}(?: [A-Z]+)*$/;

/** Every .md and .txt file in the folder and its subfolders, split at the labels and sorted by name. */
export function loadSearchFiles(dir: string | undefined = process.env.CONTEXT_DIR): SearchFile[] {
  if (!dir) return [];
  let entries: Dirent[];
  try {
    entries = readdirSync(dir, { recursive: true, withFileTypes: true });
  } catch (error) {
    // Stop: a typo in the folder's name must not look like a search that finds nothing.
    throw new Error(`CONTEXT_DIR can't be read: ${dir}`, { cause: error });
  }
  return entries
    .filter((entry) => entry.isFile() && isTextFile(entry.name))
    .map((entry) => join(entry.parentPath, entry.name))
    .map((path) => splitAtLabels(relative(dir, path).replaceAll("\\", "/"), readFileSync(path, "utf8")))
    .sort((a, b) => (a.name < b.name ? -1 : 1));
}

/** The header is everything before the first label. A section runs to the next label; empty ones are left out. */
export function splitAtLabels(name: string, text: string): SearchFile {
  const header: string[] = [];
  const sections: { label: string; lines: string[] }[] = [];
  for (const line of text.replace(/^\uFEFF/, "").split(/\r?\n/)) {
    if (LABEL.test(line.trim())) sections.push({ label: line.trim(), lines: [] });
    else (sections.at(-1)?.lines ?? header).push(line);
  }
  return {
    name,
    title: headerField(header, "title"),
    year: headerField(header, "year"),
    sections: sections
      .map(({ label, lines }) => ({ label, text: lines.join("\n").trim() }))
      .filter((section) => section.text !== ""),
  };
}

/** The value of a header line like "title: Mould in homes", without quotes around it. */
function headerField(header: string[], field: string): string {
  const line = header.find((candidate) => candidate.startsWith(`${field}:`)) ?? "";
  return line.slice(field.length + 1).trim().replace(/^(["'])(.*)\1$/, "$2");
}
