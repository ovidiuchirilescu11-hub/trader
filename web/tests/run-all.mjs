// Entry point used by `node --test web/tests/` (see package.json): imports every
// *.test.mjs file in this folder so their node:test cases run. Files run in one
// process, so a test that mocks a global (fetch, localStorage, location) restores it.
import { readdirSync } from "node:fs";

const dir = new URL("./", import.meta.url);
for (const file of readdirSync(dir).filter((f) => f.endsWith(".test.mjs")).sort()) {
  await import(new URL(file, dir));
}
