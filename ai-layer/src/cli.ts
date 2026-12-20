// Asks one question from the command line: npm run ask -- "How many buildings are there?"
// Optional: --id <question id> --set <question set id>. Prints the answer, the tokens and the log file.

import { parseArgs } from "node:util";
import { createPool } from "./db.js";
import { createModel } from "./model.js";
import { createAsk } from "./run.js";

const { values, positionals } = parseArgs({
  allowPositionals: true,
  options: { id: { type: "string" }, set: { type: "string" } },
});
const question = positionals.join(" ").trim();
if (!question) {
  console.error('Usage: npm run ask -- "How many buildings are there?" [--id dev-01] [--set dev]');
  process.exit(2);
}

const pool = createPool();
try {
  const ask = createAsk({ pool, model: createModel() });
  const { log, file } = await ask(question, { questionId: values.id, questionSetId: values.set });

  console.log(`\n${log.answer}\n`);
  for (const attempt of log.attempts) {
    console.log(`  attempt ${attempt.attempt ?? "-"}: ${attempt.outcome}${attempt.warnings.length ? ` (${attempt.warnings.join(", ")})` : ""}`);
  }
  console.log(`  model calls: ${log.modelCalls.length} · tokens: ${log.tokens.totalTokens ?? "?"} · ${log.totalMs} ms`);
  console.log(`  run log: ${file}`);
} catch (error) {
  console.error(`Failed: ${error instanceof Error ? error.message : String(error)}`);
  process.exitCode = 1;
} finally {
  await pool.end();
}
