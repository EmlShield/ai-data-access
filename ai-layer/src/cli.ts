// Asks one question from the command line: npm run ask -- "How many buildings do I have?" --customer 2
// --customer is required: the customer asking (simulated login, ADR-009).
// Optional: --access a|b (default a; b = through the MCP server), --id <question id> --set <question set id>.
// Prints the answer, the tokens and the log file.

import { parseArgs } from "node:util";
import { NO_ANSWER } from "./app.js";
import { createPool } from "./db.js";
import { createModel } from "./model.js";
import { createAsk } from "./run.js";
import { isAccessMethod } from "./settings.js";

const USAGE = 'Usage: npm run ask -- "How many buildings do I have?" --customer 2 [--access a|b] [--id dev-01] [--set dev]';

const { values, positionals } = parseArgs({
  allowPositionals: true,
  options: { customer: { type: "string" }, access: { type: "string" }, id: { type: "string" }, set: { type: "string" } },
});
const question = positionals.join(" ").trim();
// Everything on a command line is text, so the CLI converts it: digits only, from 1.
const customerId = /^\d+$/.test(values.customer ?? "") ? Number(values.customer) : NaN;
const access = values.access;
if (!question || !Number.isSafeInteger(customerId) || customerId < 1 || (access !== undefined && !isAccessMethod(access))) {
  console.error(USAGE);
  process.exit(2);
}

const pool = createPool();
try {
  const ask = createAsk({ pool, model: createModel() });
  const { answer, log, file } = await ask(question, { customerId, questionId: values.id, questionSetId: values.set, access });

  console.log(`\n${log.modelError ? `${NO_ANSWER}\n  ${log.modelError.message}` : answer}\n`);
  for (const attempt of log.attempts) {
    console.log(`  attempt ${attempt.attempt ?? "-"}: ${attempt.outcome}${attempt.warnings.length ? ` (${attempt.warnings.join(", ")})` : ""}`);
  }
  for (const { search, query, outcome, sections } of log.searches) {
    const result = sections.map((section) => `${section.file} ${section.label}`).join(", ") || outcome;
    console.log(`  search ${search ?? "-"}: "${query}" -> ${result}`);
  }
  console.log(`  access: (${log.model.accessMethod})`);
  console.log(`  model calls: ${log.modelCalls.length} · tokens: ${log.tokens.totalTokens ?? "?"} · ${log.totalMs} ms`);
  console.log(`  run log: ${file}`);
} catch (error) {
  console.error(`Failed: ${error instanceof Error ? error.message : String(error)}`);
  process.exitCode = 1;
} finally {
  await pool.end();
}
