// The prompt's building blocks: the dataset window, the context files and the prompt itself.
// No database and no model needed.

import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { loadContextFiles } from "../src/context.js";
import { loadDatasetWindow, utcTime } from "../src/dataset.js";
import { PROMPT_VERSION, buildSystemPrompt } from "../src/prompt.js";

describe("loadDatasetWindow", () => {
  it("reads the same fixed window as the Python generator (eval/tests/test_dataset_window.py)", () => {
    // Written out here on purpose: if dataset.json changes, this test and the Python one both fail.
    const window = loadDatasetWindow();
    expect(window.readingsStart.toISOString()).toBe("2026-06-01T00:00:00.000Z");
    expect(window.datasetNow.toISOString()).toBe("2026-11-30T23:00:00.000Z");
  });

  it.each([
    ["another time zone", "2026-11-30T23:00:00+01:00"],
    ["no time zone (JavaScript would read it as local time)", "2026-11-30T23:00:00"],
    ["not a time", "yesterday"],
  ])("refuses %s", (_name, text) => {
    expect(() => utcTime(text)).toThrow(/UTC/);
  });
});

describe("loadContextFiles", () => {
  it("uses the made-up sample files by default", () => {
    const names = loadContextFiles().map((file) => file.name);
    expect(names).toContain("domain-notes.md");
  });

  it("reads only .md and .txt files, sorted by name", () => {
    const dir = mkdtempSync(join(tmpdir(), "context-"));
    writeFileSync(join(dir, "b.md"), "B");
    writeFileSync(join(dir, "a.txt"), "A");
    writeFileSync(join(dir, "ignore.json"), "{}");
    expect(loadContextFiles(dir)).toEqual([
      { name: "a.txt", text: "A" },
      { name: "b.md", text: "B" },
    ]);
  });
});

describe("buildSystemPrompt", () => {
  const prompt = buildSystemPrompt({
    customerId: 15,
    window: loadDatasetWindow(),
    schema: "Table building:\n  building_id integer NOT NULL",
    contextFiles: [{ name: "notes.md", text: "Mould risk above 70 % is high." }],
  });

  it("gives the dataset's fixed now and forbids the real clock", () => {
    expect(prompt).toContain('"Now" is 2026-11-30T23:00:00.000Z');
    expect(prompt).toMatch(/Never use NOW\(\), CURRENT_DATE/);
  });

  it("names the customer asking, the filter and the comparison exception (ADR-009)", () => {
    expect(prompt).toContain("You answer for customer 15 (customer.customer_id = 15)");
    expect(prompt).toContain("every query must be limited to customer_id = 15");
    expect(prompt).toMatch(/Exception: when the question compares this customer's buildings with similar buildings/);
  });

  it("contains the schema and the context files with their names", () => {
    expect(prompt).toContain("building_id integer NOT NULL");
    expect(prompt).toContain("--- notes.md ---\nMould risk above 70 % is high.");
  });

  it("states the limits from settings.ts", () => {
    expect(prompt).toContain("at most 3 attempts");
    expect(prompt).toContain("at most 50 rows");
  });

  it("asks for the answer in the question's language (ADR-008 Amendment 1)", () => {
    expect(prompt).toContain("Answer in the language of the question.");
  });

  it("has a version", () => {
    expect(PROMPT_VERSION).toMatch(/^\d+$/);
  });
});
