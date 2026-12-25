// The numbers in an answer, and whether they are in the context files. No database and no model needed.

import { describe, expect, it } from "vitest";
import { answerNumbers } from "../src/numbers.js";

const context = ["Temperature 20–24 °C, humidity 40–60 %, CO2 below 1,000 ppm, factor 0.25."];

describe("answerNumbers", () => {
  it.each([
    ["20–24 °C", { "20": true, "24": true }],
    ["1.000 ppm", { "1.000": true }], // Danish thousands against English ones
    ["1 000 ppm", { "1000": true }],
    ["1\u202f000 ppm", { "1000": true }], // the narrow space models write
    ["0,25", { "0,25": true }],
    ["35–40 %", { "35": false, "40": true }], // each number on its own
    ["6,2 % og igen 6,2 %", { "6,2": false }], // a repeated number once
    ["CO2 og CO₂", {}], // the 2 in CO2 is not a number, in the answer or the context
    ["2 sensorer", { "2": false }],
    ["tre dage", {}],
  ])("%s", (answer, expected) => {
    expect(Object.fromEntries(answerNumbers(answer, context).map((n) => [n.number, n.inContext]))).toEqual(expected);
  });
});
