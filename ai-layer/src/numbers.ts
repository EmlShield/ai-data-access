// The numbers in an answer, and whether each one is in the context files the model got (MAS-33).
//
// After the run, a script checks the answer's numbers against the fetched rows. Numbers from the context
// files (e.g. guide values) are not in those rows. The context files' text is never logged, so the script
// can't look there: it is checked here, during the run, and only yes or no is logged (ADR-012).

export type AnswerNumber = {
  /** As written in the answer, without spaces between thousands: "6,2", "14545". */
  number: string;
  inContext: boolean;
};

/** Each different number in the answer once. It only sees that a number is there, not that it is used right. */
export function answerNumbers(answer: string, contextTexts: string[]): AnswerNumber[] {
  const known = new Set(contextTexts.flatMap(numbersIn).flatMap(valuesOf));
  return [...new Set(numbersIn(answer))].map((number) => ({
    number,
    inContext: valuesOf(number).some((value) => known.has(value)),
  }));
}

/** Spaces between thousands (also the narrow ones models write) are removed: "14 545" is one number. */
const SPACED_THOUSANDS = /(?<![\d.,])\d{1,3}(?:[ \u00a0\u2009\u202f]\d{3})+(?!\d)/g;

/** The numbers as written. A digit inside a word (CO2) is not a number. */
function numbersIn(text: string): string[] {
  const joined = text.replace(SPACED_THOUSANDS, (number) => number.replace(/\D/g, ""));
  return joined.match(/(?<![\p{L}\d])\d+(?:[.,]\d+)*/gu) ?? [];
}

/**
 * Every value a written number can have: "1.000" is 1000 in Danish and 1 in English, and the answer and the
 * context files can be written in different ways.
 */
function valuesOf(number: string): number[] {
  const parts = number.split(/[.,]/);
  const whole = Number(parts.join(""));
  if (parts.length === 1) return [whole];
  const decimal = Number(`${parts.slice(0, -1).join("")}.${parts.at(-1)}`);
  const canBeThousands = parts[0]!.length <= 3 && parts.slice(1).every((part) => part.length === 3);
  return canBeThousands ? [decimal, whole] : [decimal];
}
