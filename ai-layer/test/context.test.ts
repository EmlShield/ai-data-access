// The context files: the data description for the prompt, and the search files split into sections.
// All text here is made up.

import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";
import { loadContextFiles, loadSearchFiles, splitAtLabels } from "../src/context.js";

const newFolder = () => mkdtempSync(join(tmpdir(), "context-"));

const FILE = `title: Mould in made-up homes
title_en: Another title
year: 2021
pages: 12

TLDR
Damp homes have more mould.

KEY FINDINGS
- Risk rose above 75 % humidity
- CO2 made no difference
RELATED
ventilation, heating
KEYWORDS
mould, humidity
`;

afterEach(() => vi.unstubAllEnvs());

describe("loadContextFiles (the data description)", () => {
  it("uses the made-up sample files, also when CONTEXT_DIR is set", () => {
    vi.stubEnv("CONTEXT_DIR", newFolder());
    expect(loadContextFiles().map((file) => file.name)).toContain("domain-notes.md");
  });

  it.each([
    '"online"', '"virker ikke"', '"skimmelrisiko"', '"samme type og alder"', '"slags bygninger"', '"mangler data"',
    '"dårligste indeklima"', '"hvordan har indeklimaet været"', '"seneste døgn"', '"seneste måned"',
    '"sidste tre måneder"', '"generelt"',
  ])("says what %s means (ADR-010 Amendment 3)", (word) => {
    expect(loadContextFiles().map((file) => file.text).join()).toContain(`(${word}):**`);
  });

  it("leaves out what to prioritise: that would point to an answer (ADR-010 Amendment 3)", () => {
    expect(loadContextFiles().map((file) => file.text).join()).not.toMatch(/priorit/i);
  });

  it("reads only .md and .txt files, sorted by name", () => {
    const dir = newFolder();
    writeFileSync(join(dir, "b.md"), "B");
    writeFileSync(join(dir, "a.txt"), "A");
    writeFileSync(join(dir, "ignore.json"), "{}");
    expect(loadContextFiles(dir)).toEqual([
      { name: "a.txt", text: "A" },
      { name: "b.md", text: "B" },
    ]);
  });
});

describe("splitAtLabels", () => {
  const split = {
    name: "mould.md",
    title: "Mould in made-up homes",
    year: "2021",
    sections: [
      { label: "TLDR", text: "Damp homes have more mould." },
      { label: "KEY FINDINGS", text: "- Risk rose above 75 % humidity\n- CO2 made no difference" },
      { label: "RELATED", text: "ventilation, heating" },
      { label: "KEYWORDS", text: "mould, humidity" },
    ],
  };

  it("splits at the labels, also without a blank line between, and keeps title and year", () => {
    expect(splitAtLabels("mould.md", FILE)).toEqual(split);
  });

  it("gives the same result with Windows line endings and a byte order mark", () => {
    expect(splitAtLabels("mould.md", `\uFEFF${FILE.replaceAll("\n", "\r\n")}`)).toEqual(split);
  });

  it("doesn't take a line inside a section for a label", () => {
    const text = "TLDR\nCO2\nMould and damp\n- WHO\nHUMIDITY: 60\nMOULD, DAMP";
    expect(splitAtLabels("x.md", text).sections).toEqual([
      { label: "TLDR", text: "CO2\nMould and damp\n- WHO\nHUMIDITY: 60\nMOULD, DAMP" },
    ]);
  });

  it("leaves out empty sections, and gives none for a file without labels", () => {
    expect(splitAtLabels("x.md", "TLDR\n\nSCOPE\nHomes").sections).toEqual([{ label: "SCOPE", text: "Homes" }]);
    expect(splitAtLabels("x.md", "Just text")).toEqual({ name: "x.md", title: "", year: "", sections: [] });
  });
});

describe("loadSearchFiles", () => {
  it("reads subfolders too, sorted by path", () => {
    const dir = newFolder();
    mkdirSync(join(dir, "homes", "damp"), { recursive: true });
    writeFileSync(join(dir, "z.md"), FILE);
    writeFileSync(join(dir, "homes", "damp", "a.txt"), FILE);
    writeFileSync(join(dir, "homes", "ignore.pdf"), FILE);
    vi.stubEnv("CONTEXT_DIR", dir);
    expect(loadSearchFiles().map((file) => file.name)).toEqual(["homes/damp/a.txt", "z.md"]);
  });

  it("has no files when CONTEXT_DIR isn't set", () => {
    vi.stubEnv("CONTEXT_DIR", undefined);
    expect(loadSearchFiles()).toEqual([]);
  });

  it("stops with a clear error when the folder doesn't exist", () => {
    expect(() => loadSearchFiles(join(newFolder(), "typo"))).toThrow(/CONTEXT_DIR can't be read/);
  });
});
