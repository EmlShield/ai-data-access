// The real model: gpt-oss-20b on Groq (ADR-003). Zero data retention is a setting on the Groq account,
// not in this code: check it is on before sending real context files.

import { createGroq } from "@ai-sdk/groq";
import type { LanguageModel } from "ai";
import { readSetting } from "./env.js";
import { MODEL_ID } from "./settings.js";

export function groqModel(apiKey: string | undefined = readSetting("GROQ_API_KEY")): LanguageModel {
  if (!apiKey) {
    throw new Error("GROQ_API_KEY is not set. Put your Groq API key in .env (see .env.example).");
  }
  return createGroq({ apiKey })(MODEL_ID);
}
