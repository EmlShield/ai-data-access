// What happens when the model searches the context files: count the search -> give each section points ->
// the best sections back as text (ADR-011). Keyword search in our own code: the files are not sent
// anywhere, only the sections that are returned go to the model.

import { z } from "zod";
import type { SearchFile } from "./context.js";
import { MAX_SEARCHES, SEARCHED_LABELS, SECTIONS_PER_SEARCH } from "./settings.js";

/** What the model is told about the tool. */
export const SEARCH_CONTEXT_DESCRIPTION =
  "Search the context files (domain knowledge) by keywords. Returns the sections that match best.";
export const SEARCH_CONTEXT_INPUT = { query: z.string().describe("2 to 5 English keywords in the singular") };

/** A section that went to the model. The run log must never contain its text. */
export type FoundSection = { file: string; title: string; year: string; label: string; text: string };

/** What happened to one search, in order. */
export type SearchAttempt = {
  /** 1, 2 for counted searches; undefined for a refused one. */
  search: number | undefined;
  query: string;
  outcome: "sections" | "none" | "refused_no_searches_left";
  sections: FoundSection[];
  /** Exactly what went back to the model. */
  toModel: string;
};

export type SearchSession = {
  /** Every search so far, in order (for the run log). */
  searches: SearchAttempt[];
  /** Handles one search from the model and returns the text that goes back to it. */
  execute: (query: string) => string;
};

/** One session per question: it remembers the searches. */
export function createSearchSession(files: SearchFile[]): SearchSession {
  const searches: SearchAttempt[] = [];
  const record = (attempt: SearchAttempt) => {
    searches.push(attempt);
    return attempt.toModel;
  };

  const execute = (query: string) => {
    const counted = searches.filter((s) => s.search !== undefined).length;
    if (counted >= MAX_SEARCHES) {
      return record({ search: undefined, query, outcome: "refused_no_searches_left", sections: [],
        toModel: `Not run: all ${MAX_SEARCHES} searches are used. Answer with what you have.` });
    }
    const search = counted + 1;
    const sections = findSections(files, query);
    if (sections.length === 0) {
      return record({ search, query, outcome: "none", sections,
        toModel: "No sections found. Try other English words, or say that the context files don't cover this." });
    }
    return record({ search, query, outcome: "sections", sections, toModel: formatSections(sections) });
  };

  return { searches, execute };
}

/**
 * The best sections for a search. Points: how many of the different search words are in the section. A tie goes
 * to the file with most of them in its KEYWORDS, then to the file name, so the same search gives the same result.
 */
export function findSections(files: SearchFile[], query: string): FoundSection[] {
  const words = searchWords(query);
  const points = (text: string) => words.filter((word) => word.test(text)).length;

  return files
    .flatMap(({ name, title, year, sections }) => {
      const keywords = points(sections.find((section) => section.label === "KEYWORDS")?.text ?? "");
      return sections
        .filter((section) => SEARCHED_LABELS.includes(section.label))
        .map(({ label, text }) => ({ found: { file: name, title, year, label, text }, points: points(text), keywords }));
    })
    .filter((section) => section.points > 0)
    .sort((a, b) => b.points - a.points || b.keywords - a.keywords || compare(a.found.file, b.found.file))
    .slice(0, SECTIONS_PER_SEARCH)
    .map((section) => section.found);
}

/** Each different word of 3 characters or more. It also matches the start of a longer word: "home" finds "homes". */
function searchWords(query: string): RegExp[] {
  const words = new Set(query.toLowerCase().match(/[\p{L}\d]{3,}/gu) ?? []);
  return [...words].map((word) => new RegExp(`(?<![\\p{L}\\d])${word}`, "iu"));
}

const compare = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0);

/** Title and year, so the model can see what the section is about (ADR-011 Amendment 2). */
function formatSections(sections: FoundSection[]): string {
  return sections
    .map(({ title, year, label, text }, index) =>
      `Section ${index + 1} of ${sections.length}: ${label} from "${title || "no title"}"${year ? ` (${year})` : ""}\n${text}`)
    .join("\n\n");
}
