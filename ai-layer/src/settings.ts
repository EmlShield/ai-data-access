// Settings for one run, decided in MAS-23. In one place, so the prompt and the model loop agree and
// every run can log them.

/** The most SQL attempts per question. A retry only happens after a failed or empty result. */
export const MAX_ATTEMPTS = 3;

/** The most rows the model sees from one result (tokens). db.ts reads at most 1,000 (FETCH_CAP). */
export const MODEL_ROW_CAP = 50;

/** The model (ADR-003). The same id on Groq and on OpenRouter. */
export const MODEL_ID = "openai/gpt-oss-20b";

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
