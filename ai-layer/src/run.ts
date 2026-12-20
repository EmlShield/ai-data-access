// Puts the pieces together for one question: prompt -> model loop -> run log. Used by the CLI and the
// HTTP endpoint, so both do exactly the same.

import type { LanguageModel } from "ai";
import type pg from "pg";
import { answerQuestion } from "./answer.js";
import { loadContextFiles } from "./context.js";
import { loadDatasetWindow } from "./dataset.js";
import { runQuery } from "./db.js";
import { PROMPT_VERSION, buildSystemPrompt } from "./prompt.js";
import { type RunLog, buildRunLog, writeRunLog } from "./runlog.js";
import { schemaLoader } from "./schema-cache.js";
import { MODEL_ID } from "./settings.js";

export type AskIds = { questionId?: string; questionSetId?: string };
export type Ask = (question: string, ids?: AskIds) => Promise<{ log: RunLog; file: string }>;

export function createAsk({ pool, model, writeLog = writeRunLog }: {
  pool: pg.Pool;
  model: LanguageModel;
  writeLog?: (log: RunLog) => string;
}): Ask {
  const schema = schemaLoader(pool);

  return async (question, ids = {}) => {
    const contextFiles = loadContextFiles();
    const prompt = buildSystemPrompt({ window: loadDatasetWindow(), schema: await schema(), contextFiles });

    const run = await answerQuestion({ question, prompt, model, runSql: (sql) => runQuery(pool, sql) });

    const log = buildRunLog(question, {
      questionId: ids.questionId ?? "adhoc",
      questionSetId: ids.questionSetId ?? "adhoc",
      accessMethod: "a",
      modelId: MODEL_ID,
      provider: typeof model === "string" ? model : model.provider,
      promptVersion: PROMPT_VERSION,
      prompt,
      contextFiles,
    }, run);
    return { log, file: writeLog(log) };
  };
}
