// The search in the context files. All files here are made up.

import { describe, expect, it } from "vitest";
import type { SearchFile } from "../src/context.js";
import { createSearchSession, findSections } from "../src/search-tool.js";
import { MAX_SEARCHES, SECTIONS_PER_SEARCH } from "../src/settings.js";

const file = (name: string, sections: Record<string, string>, title = `About ${name}`, year = "2021"): SearchFile => ({
  name, title, year, sections: Object.entries(sections).map(([label, text]) => ({ label, text })),
});
const found = (files: SearchFile[], query: string) => findSections(files, query).map((s) => `${s.file} ${s.label}`);

describe("findSections", () => {
  it("puts the section with most of the search words first, and a tie goes to the file's KEYWORDS", () => {
    const files = [
      file("a", { "KEY FINDINGS": "Mould grows with humidity.", KEYWORDS: "mould" }),
      file("b", { TLDR: "Mould in the bathroom.", KEYWORDS: "mould, humidity, bathroom" }),
      file("c", { SCOPE: "Humidity in homes.", "OUT OF SCOPE": "Mould, humidity, bathroom." }),
    ];
    expect(found(files, "mould humidity bathroom")).toEqual(["b TLDR", "a KEY FINDINGS", "c SCOPE"]);
  });

  it("counts each different word once", () => {
    const files = [file("a", { TLDR: "Mould, mould, mould." }), file("b", { TLDR: "Mould and damp." })];
    expect(found(files, "mould MOULD damp")).toEqual(["b TLDR", "a TLDR"]);
  });

  it("never returns the other sections, not even one with an unknown label", () => {
    const labels = ["KEYWORDS", "RELATED", "OUT OF SCOPE", "DATA INDEX", "CURRENCY", "WHO"];
    expect(found([file("a", Object.fromEntries(labels.map((label) => [label, "mould"])))], "mould")).toEqual([]);
  });

  it(`returns at most ${SECTIONS_PER_SEARCH}, in the same order whatever order the files come in`, () => {
    const files = ["d", "b", "a", "c"].map((name) => file(name, { TLDR: "Mould." }));
    expect(found(files, "mould")).toEqual(["a TLDR", "b TLDR", "c TLDR"]);
    expect(found(files.toReversed(), "mould")).toEqual(["a TLDR", "b TLDR", "c TLDR"]);
  });

  it("matches the start of a word, not the middle", () => {
    const files = [file("a", { TLDR: "Bathrooms" }), file("b", { TLDR: "Overheating" })];
    expect(found(files, "bathroom")).toEqual(["a TLDR"]);
    expect(found(files, "heating")).toEqual([]);
  });

  it("ignores words under 3 characters and signs that mean something in a pattern", () => {
    const files = [file("a", { TLDR: "It is in the home, with CO2." })];
    expect(found(files, "is in .* (")).toEqual([]);
    expect(found(files, "(CO2)+")).toEqual(["a TLDR"]);
  });
});

describe("createSearchSession", () => {
  it("gives the model the text with label, title and year, but not the file name", () => {
    const session = createSearchSession([
      file("a.md", { TLDR: "Mould and damp." }, "Damp homes", "2019"),
      file("b.md", { SCOPE: "Mould." }, "", ""),
    ]);
    const text = 'Section 1 of 2: TLDR from "Damp homes" (2019)\nMould and damp.\n\nSection 2 of 2: SCOPE from "no title"\nMould.';

    expect(session.execute("mould damp")).toBe(text);
    expect(session.searches).toMatchObject([
      { search: 1, query: "mould damp", outcome: "sections", toModel: text, sections: [{ file: "a.md", label: "TLDR" }, { file: "b.md", label: "SCOPE" }] },
    ]);
  });

  it("says so when nothing is found, also without any files", () => {
    for (const files of [[], [file("a", { TLDR: "Mould." })]]) {
      const session = createSearchSession(files);
      expect(session.execute("ventilation")).toMatch(/^No sections found/);
      expect(session.searches).toMatchObject([{ search: 1, outcome: "none", sections: [] }]);
    }
  });

  it(`refuses a search after ${MAX_SEARCHES}, and a search that found nothing counts`, () => {
    const session = createSearchSession([file("a", { TLDR: "Mould." })]);
    session.execute("ventilation");
    for (let i = 1; i < MAX_SEARCHES; i++) session.execute("mould");

    expect(session.execute("mould")).toMatch(/^Not run: all \d+ searches are used/);
    expect(session.searches.at(-1)).toMatchObject({ search: undefined, outcome: "refused_no_searches_left", sections: [] });
  });
});
