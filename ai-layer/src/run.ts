// Puts the pieces together for one question: customer check -> prompt -> model loop -> run log. Used by the
// CLI and the HTTP endpoint, so both do exactly the same.

import type { LanguageModel } from "ai";
import type pg from "pg";
import { answerQuestion } from "./answer.js";
import { loadContextFiles, loadSearchFiles } from "./context.js";
import { loadDatasetWindow } from "./dataset.js";
import { customerExists, runQuery } from "./db.js";
import { PROMPT_VERSION, buildSystemPrompt } from "./prompt.js";
import { type RunLog, buildRunLog, writeRunLog } from "./runlog.js";
import { schemaLoader } from "./schema-cache.js";
import { type AccessMethod, DEFAULT_ACCESS_METHOD, MODEL_ID } from "./settings.js";

/** Who is asking (simulated login, ADR-009: in a real system the customer comes from the login) + the IDs. */
export type AskFor = {
  customerId: number;
  questionId?: string;
  questionSetId?: string;
  /** How the model reaches the database: (a) our own tool (default), (b) the MCP server. */
  access?: AccessMethod;
};
export type Ask = (question: string, askFor: AskFor) => Promise<{
  /** For the person who asked. In the log, quotes from the context files are replaced. */
  answer: string;
  log: RunLog;
  file: string;
}>;

/** The customer isn't in the database: nothing was sent to the model and no run log was written. */
export class UnknownCustomerError extends Error {
  constructor(readonly customerId: number) {
    super(`Unknown customer: ${customerId}`);
    this.name = "UnknownCustomerError";
  }
}

export function createAsk({ pool, model, writeLog = writeRunLog }: {
  pool: pg.Pool;
  model: LanguageModel;
  writeLog?: (log: RunLog) => string;
}): Ask {
  const schema = schemaLoader(pool);
  const searchFiles = loadSearchFiles(); // Once, at start: there can be hundreds.

  return async (question, { customerId, questionId, questionSetId, access = DEFAULT_ACCESS_METHOD }) => {
    // First, before anything costs: an unknown customer never reaches the model.
    if (!(await customerExists(pool, customerId))) throw new UnknownCustomerError(customerId);

    const contextFiles = loadContextFiles();
    const prompt = buildSystemPrompt({
      customerId,
      window: loadDatasetWindow(),
      schema: await schema(),
      contextFiles,
    });

    const run = await answerQuestion({ question, prompt, model, runSql: (sql) => runQuery(pool, sql), searchFiles, accessMethod: access });

    const log = buildRunLog(question, {
      questionId: questionId ?? "adhoc",
      questionSetId: questionSetId ?? "adhoc",
      customerId,
      accessMethod: access,
      modelId: MODEL_ID,
      provider: typeof model === "string" ? model : model.provider,
      promptVersion: PROMPT_VERSION,
      prompt,
      contextFiles,
    }, run);
    return { answer: run.answer, log, file: writeLog(log) };
  };
}
