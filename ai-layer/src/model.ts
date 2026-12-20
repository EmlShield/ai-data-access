// The real model: gpt-oss-20b (ADR-003), on one of two providers, chosen with MODEL_PROVIDER in .env:
// - "openrouter" (default): OpenRouter, pinned to Groq as the only host, no fallbacks, zero data retention
//   only (ADR-003 Amendment 2). The evaluation runs here.
// - "groq": Groq directly. Its free tier is enough to try the AI layer.
// Zero data retention is also a setting on each account (OpenRouter: "ZDR only", logging off; Groq: ZDR),
// not only in this code: check it is on before sending real context files.

import { createGroq } from "@ai-sdk/groq";
import { createOpenRouter } from "@openrouter/ai-sdk-provider";
import type { LanguageModel } from "ai";
import { readSetting } from "./env.js";
import { MODEL_ID } from "./settings.js";

export const PROVIDERS = ["openrouter", "groq"] as const;
export type ProviderName = (typeof PROVIDERS)[number];

/**
 * OpenRouter's routing for every call: Groq only (the host the tuning and the evaluation run on), no
 * fallback to another host if Groq fails, and only endpoints with zero data retention.
 */
export const OPENROUTER_ROUTING = { only: ["groq"], allow_fallbacks: false, zdr: true };

/** Picks the provider from MODEL_PROVIDER (default: openrouter) and creates the model. */
export function createModel(provider: string | undefined = readSetting("MODEL_PROVIDER")): LanguageModel {
  const name = provider?.trim() || "openrouter";
  if (name === "openrouter") return openRouterModel();
  if (name === "groq") return groqModel();
  throw new Error(`MODEL_PROVIDER "${name}" is not known. Use one of: ${PROVIDERS.join(", ")}.`);
}

export function openRouterModel(apiKey: string | undefined = readSetting("OPENROUTER_API_KEY")): LanguageModel {
  if (!apiKey) {
    throw new Error("OPENROUTER_API_KEY is not set. Put your OpenRouter API key in .env (see .env.example).");
  }
  return createOpenRouter({ apiKey, compatibility: "strict" }).chat(MODEL_ID, {
    provider: OPENROUTER_ROUTING,
    usage: { include: true }, // The response then states the cost of the call.
  });
}

export function groqModel(apiKey: string | undefined = readSetting("GROQ_API_KEY")): LanguageModel {
  if (!apiKey) {
    throw new Error("GROQ_API_KEY is not set. Put your Groq API key in .env (see .env.example).");
  }
  return createGroq({ apiKey })(MODEL_ID);
}
