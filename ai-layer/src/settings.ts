// Settings for one run, decided in MAS-23. In one place, so the prompt and the model loop agree and
// every run can log them.

/** The most SQL attempts per question. A retry only happens after a failed or empty result. */
export const MAX_ATTEMPTS = 3;

/** The most rows the model sees from one result (tokens). db.ts reads at most 1,000 (FETCH_CAP). */
export const MODEL_ROW_CAP = 50;

/** The most searches in the context files per question (ADR-011 Amendment 2). */
export const MAX_SEARCHES = 2;

/** The most model calls per question: every query and every search is one, plus the final answer. */
export const MAX_STEPS = MAX_ATTEMPTS + MAX_SEARCHES + 1;

/** The most sections the model gets from one search (ADR-011: a starting value). */
export const SECTIONS_PER_SEARCH = 3;

/** The only sections a search can return. A label that isn't here is never sent to the model. */
export const SEARCHED_LABELS: readonly string[] = ["TLDR", "SCOPE", "METHOD", "KEY FINDINGS", "DEFINITIONS"];

/** The model (ADR-003). The same id on Groq and on OpenRouter. */
export const MODEL_ID = "openai/gpt-oss-20b";

/** (a) the AI layer's own run_sql tool; (b) the same tool through the MCP server (ADR-004). */
export const ACCESS_METHODS = ["a", "b"] as const;
export type AccessMethod = (typeof ACCESS_METHODS)[number];
/** Used when a question doesn't say which one. */
export const DEFAULT_ACCESS_METHOD: AccessMethod = "a";

/** Is this exactly "a" or "b"? For input from outside (HTTP, command line). */
export const isAccessMethod = (value: unknown): value is AccessMethod =>
  ACCESS_METHODS.some((method) => method === value);

export type ModelParameters = {
  temperature: number;
  topP: number;
  reasoningEffort: "low" | "medium" | "high";
  maxOutputTokens: number;
  /** undefined = no seed: repeated runs may differ, which the evaluation wants to see. */
  seed: number | undefined;
  /** false = one run_sql call at a time, so attempts happen in order. */
  parallelToolCalls: boolean;
  /** Where the rules, schema and context go: the system message or in front of the question. */
  rulesIn: "system" | "user";
  /**
   * true = the model may run another query after it got rows (still at most MAX_ATTEMPTS in total).
   * false = once it has rows it must answer; a retry only after a failed or empty result.
   */
  queryAgainAfterRows: boolean;
};

/**
 * Starting values (MAS-23 step 7; ADR to be written). temperature, topP and reasoningEffort are the
 * defaults in Groq's API reference for this model, sent explicitly so every logged run states them.
 * Parameter tests later change one value at a time from here.
 */
export const DEFAULT_PARAMETERS: ModelParameters = {
  temperature: 1,
  topP: 1,
  reasoningEffort: "medium",
  maxOutputTokens: 4096,
  seed: undefined,
  parallelToolCalls: false,
  rulesIn: "system",
  queryAgainAfterRows: true,
};
