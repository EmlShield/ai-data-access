// The mock dataset's fixed time window, read from dataset.json at the top of the repo - the same file
// the Python generator reads (ADR-005 Amendments 1 and 3). "Now" is datasetNow, never the database's NOW().

import { readFileSync } from "node:fs";

const DATASET_FILE = new URL("../../dataset.json", import.meta.url);

export type DatasetWindow = {
  readingsStart: Date;
  datasetNow: Date;
};

export function loadDatasetWindow(file: URL | string = DATASET_FILE): DatasetWindow {
  const window = JSON.parse(readFileSync(file, "utf8")) as Record<string, unknown>;
  return {
    readingsStart: utcTime(window.readings_start),
    datasetNow: utcTime(window.dataset_now),
  };
}

/**
 * Reads one time and refuses anything that isn't UTC, like the Python side. JavaScript would read a
 * time without a time zone as local (Danish) time, which would move "now" by an hour without an error.
 */
export function utcTime(text: unknown): Date {
  if (typeof text !== "string" || !/(Z|[+-]00:00)$/.test(text)) {
    throw new Error(`dataset.json: ${JSON.stringify(text)} must be a time in UTC (end it with Z)`);
  }
  const time = new Date(text);
  if (Number.isNaN(time.getTime())) {
    throw new Error(`dataset.json: ${JSON.stringify(text)} is not a valid time`);
  }
  return time;
}
