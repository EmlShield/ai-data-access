// When the model writes a tool call that can't be read (ADR-010 Amendment 2).
//
// Groq checks a tool call before we get it, and answers with an error if it is broken. That is the model's
// mistake, so the run must end with a log and count, not crash and be asked again. Any other error (no
// connection, rate limit, API key) is not the model's mistake and still stops the run.

import { APICallError } from "ai";

export type ModelError = { message: string; statusCode: number | null; responseBody: string | null };

/** The messages Groq has sent for this (25 Dec 2026), and the error code in its API reference. */
const UNREADABLE = /failed to parse tool call arguments|tool call validation failed|output that could not be parsed|tool_use_failed/i;

/** The error, if it came from what the model wrote; undefined for every other error. */
export function modelErrorFrom(error: unknown): ModelError | undefined {
  if (!APICallError.isInstance(error)) return undefined;
  if (!UNREADABLE.test(`${error.message} ${error.responseBody ?? ""}`)) return undefined;
  return { message: error.message, statusCode: error.statusCode ?? null, responseBody: error.responseBody ?? null };
}
