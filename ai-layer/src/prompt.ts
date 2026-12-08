// The system prompt: the rules, the dataset's fixed "now", the schema and the context files.
// PROMPT_VERSION goes up whenever the text changes, so every logged run says which prompt it used.

import type { ContextFile } from "./context.js";
import type { DatasetWindow } from "./dataset.js";
import { MAX_ATTEMPTS, MODEL_ROW_CAP } from "./settings.js";

export const PROMPT_VERSION = "1";

export type PromptInput = {
  window: DatasetWindow;
  schema: string;
  contextFiles: ContextFile[];
};

export function buildSystemPrompt({ window, schema, contextFiles }: PromptInput): string {
  const now = window.datasetNow.toISOString();
  const start = window.readingsStart.toISOString();

  const context =
    contextFiles.length === 0
      ? "(no context files)"
      : contextFiles.map((file) => `--- ${file.name} ---\n${file.text.trim()}`).join("\n\n");

  return `You answer questions about indoor climate data by writing PostgreSQL queries.

## How to work
- Use the run_sql tool to run one SQL query. It returns the rows, or an error message.
- Only one SELECT statement per call. You can only read; any change to the data is refused.
- You have at most ${MAX_ATTEMPTS} attempts. If a query fails or returns no rows, read the message and try again.
- You see at most ${MODEL_ROW_CAP} rows of a result. Prefer queries that aggregate (count, avg, ...) over listing rows.
- When you have the result, answer the question in plain words and say which numbers the answer is based on.

## Time
- The data covers ${start} to ${now}. All times are UTC.
- "Now" is ${now}. Use this exact time for "today", "yesterday", "the last 24 hours" and so on.
- Never use NOW(), CURRENT_DATE, CURRENT_TIMESTAMP, LOCALTIMESTAMP or similar: they give the real clock,
  not the data's "now". Write the time out, e.g. TIMESTAMPTZ '${now}'.

## Database schema
${schema}

## Context files
${context}`;
}
