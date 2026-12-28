// Prompt lock v1 (MAS-42, 28 December 2026): what the model is sent must stay the same until the evaluation is done.
// Otherwise nobody can say which version the results belong to. If a test here fails, something the model sees has
// changed. Undo the change; don't update the fingerprint to make the test pass. A new lock is a decision (lock v2).
//
// The model itself is not part of the lock: another model can be tested with exactly the same prompt.
// Not covered here: the files in CONTEXT_DIR (not in this repo) and the texts the model gets back after a call
// (rows, error messages). The git tag prompt-lock-v1 covers the code behind those.

import { describe, expect, it } from "vitest";
import { z } from "zod";
import { loadContextFiles } from "../src/context.js";
import { loadDatasetWindow } from "../src/dataset.js";
import { createPool, FETCH_CAP, STATEMENT_TIMEOUT } from "../src/db.js";
import { PROMPT_VERSION, buildSystemPrompt } from "../src/prompt.js";
import { sha256 } from "../src/runlog.js";
import { loadSchema } from "../src/schema.js";
import { SEARCH_CONTEXT_DESCRIPTION, SEARCH_CONTEXT_INPUT } from "../src/search-tool.js";
import {
  DEFAULT_PARAMETERS, MAX_ATTEMPTS, MAX_SEARCHES, MAX_STEPS, MODEL_ROW_CAP, SEARCHED_LABELS, SECTIONS_PER_SEARCH,
} from "../src/settings.js";
import { RUN_SQL_DESCRIPTION, RUN_SQL_INPUT } from "../src/sql-tool.js";
import { databaseProblem } from "./needs-database.js";

/** The prompt for customer 1, as the AI layer builds it. */
const promptWith = (schema: string) =>
  buildSystemPrompt({ customerId: 1, window: loadDatasetWindow(), schema, contextFiles: loadContextFiles() });

describe("prompt lock v1", () => {
  it("is prompt version 12", () => {
    expect(PROMPT_VERSION).toBe("12");
  });

  it("has the locked prompt rules (the schema is checked below, with the database)", () => {
    expect(sha256(promptWith("(schema)"))).toBe("c6aaab181e0a401e1a1bdfd8de5cc9b320e5bbb529cd933c4e4229ee928d9345");
  });

  it("has the locked data description", () => {
    expect(loadContextFiles().map(({ name, text }) => [name, sha256(text)])).toEqual([
      ["domain-notes.md", "303eae034d8a1273dfc75421f502e50d8f68a54a48311ace8632861eb3eb41b3"],
    ]);
  });

  it("describes the tools in the locked words", () => {
    const tools = [
      [RUN_SQL_DESCRIPTION, z.toJSONSchema(z.object(RUN_SQL_INPUT))],
      [SEARCH_CONTEXT_DESCRIPTION, z.toJSONSchema(z.object(SEARCH_CONTEXT_INPUT))],
    ];
    expect(sha256(JSON.stringify(tools))).toBe("4b3437f00e2adef08c60f248d0a6a892af3409be131f240b722503d15ecf9a51");
  });

  it("has the locked limits", () => {
    expect({ MAX_ATTEMPTS, MAX_SEARCHES, MAX_STEPS, SECTIONS_PER_SEARCH, MODEL_ROW_CAP, FETCH_CAP, STATEMENT_TIMEOUT }).toEqual({
      MAX_ATTEMPTS: 3, MAX_SEARCHES: 2, MAX_STEPS: 6, SECTIONS_PER_SEARCH: 3, MODEL_ROW_CAP: 50, FETCH_CAP: 1000,
      STATEMENT_TIMEOUT: "10s",
    });
    expect(SEARCHED_LABELS).toEqual(["TLDR", "SCOPE", "METHOD", "KEY FINDINGS", "DEFINITIONS"]);
  });

  it("has the locked model parameters", () => {
    expect(DEFAULT_PARAMETERS).toStrictEqual({
      temperature: 1, topP: 1, reasoningEffort: "medium", maxOutputTokens: 4096, seed: undefined,
      parallelToolCalls: false, rulesIn: "system", queryAgainAfterRows: true,
    });
  });

  it.skipIf(databaseProblem !== undefined)("has the whole locked prompt, with the real schema", async () => {
    const pool = createPool();
    try {
      // The same fingerprint as in the run logs from the last tuning run with version 12.
      expect(sha256(promptWith(await loadSchema(pool)))).toBe("2481ac9dbbc032e72dd87cbb9fa66bbabdc0d741686f7da2e647af06c598637d");
    } finally {
      await pool.end();
    }
  });
});
