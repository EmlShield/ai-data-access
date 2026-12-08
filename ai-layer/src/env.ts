// Reads a setting: environment variables first (CI), then the .env file at the top of the repo (local),
// the same order as the Python side (eval/src/mockdata/load.py). Used for passwords and the API key.

import { readFileSync } from "node:fs";
import { parseEnv } from "node:util";

const ENV_FILE = new URL("../../.env", import.meta.url);

export function readSetting(
  name: string,
  env: NodeJS.ProcessEnv = process.env,
  envFile: URL | string = ENV_FILE,
): string | undefined {
  if (env[name]) return env[name];
  try {
    return parseEnv(readFileSync(envFile, "utf8"))[name] || undefined;
  } catch {
    return undefined; // No .env file: only the environment variables count (as in CI).
  }
}
