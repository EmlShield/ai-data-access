// The prompt's building blocks: the dataset window and the prompt itself.
// No database and no model needed.

import { describe, expect, it } from "vitest";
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

  it("sends the model to the context files for what longer periods mean (ADR-010 Amendment 3)", () => {
    expect(prompt).toMatch(/What longer periods mean .* is defined in the context files below/);
    expect(prompt).not.toContain("and so on");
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
    expect(prompt).toContain("at most 2 searches");
  });

  it("says what a query must fetch (MAS-42)", () => {
    expect(prompt).toContain("fetch the rows themselves with their IDs, not only a count");
    expect(prompt).toContain("fetch every step in the period, not only the first and the last");
    expect(prompt).toContain("Give shares in percent, from 0 to 100");
    expect(prompt).toContain("This applies to every part of a query, also subqueries and WITH.");
  });

  it("asks for the answer in the question's language (ADR-008 Amendment 1)", () => {
    expect(prompt).toContain("Answer in the language of the question.");
  });

  it("says when to search the context files, and not to mention the source (ADR-011)", () => {
    expect(prompt).toMatch(/With every query, also give search_words/);
    expect(prompt).toMatch(/Base every judgement and all advice on the data, the context files below or the sections/);
    expect(prompt).toContain("Don't mention the sections or their titles, unless the question asks for the source.");
  });

  it("has a version", () => {
    expect(PROMPT_VERSION).toMatch(/^\d+$/);
  });
});
