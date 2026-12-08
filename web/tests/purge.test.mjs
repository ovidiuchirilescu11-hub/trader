// lib/purge.js: what logout leaves behind on the device (nothing of TRADER's).
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { purgeLocalData, CACHE_PREFIX } from "../lib/purge.js";

function fakeDevice() {
  const log = [];
  const cacheNames = new Set(["trader-shell-v1", "trader-shell-v0", "other-app"]);
  const env = {
    caches: {
      keys: async () => [...cacheNames],
      delete: async (name) => { log.push(`cache ${name}`); return cacheNames.delete(name); },
    },
    navigator: {
      serviceWorker: {
        getRegistrations: async () => [1, 2].map((i) => ({ unregister: async () => { log.push(`sw ${i}`); return true; } })),
      },
    },
    localStorage: { clear: () => log.push("localStorage") },
    sessionStorage: { clear: () => log.push("sessionStorage") },
  };
  return { env, log, cacheNames };
}

test("purgeLocalData removes the service workers, the trader-shell caches and both storages", async () => {
  const { env, log, cacheNames } = fakeDevice();
  await purgeLocalData(env);
  assert.deepEqual([...cacheNames], ["other-app"], "only TRADER's caches go");
  assert.deepEqual(log.filter((x) => x.startsWith("sw ")).sort(), ["sw 1", "sw 2"]);
  assert.ok(log.includes("localStorage") && log.includes("sessionStorage"));
  assert.ok(log.indexOf("sw 2") < log.indexOf("cache trader-shell-v1"), "workers are unregistered before their caches go");
});

test("purgeLocalData never throws and still does every step it can", async () => {
  const log = [];
  const boom = () => { throw new Error("blocked"); };
  await purgeLocalData({
    caches: { keys: async () => ["trader-shell-v1", "trader-shell-v2"], delete: async (n) => { if (n.endsWith("1")) throw new Error("busy"); log.push(n); } },
    navigator: { serviceWorker: { getRegistrations: async () => [{ unregister: boom }, { unregister: async () => log.push("sw") }] } },
    localStorage: { clear: boom },
    sessionStorage: { clear: () => log.push("sessionStorage") },
  });
  assert.deepEqual(log.sort(), ["sessionStorage", "sw", "trader-shell-v2"]);
  await purgeLocalData({});                                   // nothing available at all
  await purgeLocalData({ navigator: {}, caches: { keys: boom } });
});

test("purge.js and sw.js agree on the cache name prefix", () => {
  const sw = readFileSync(new URL("../sw.js", import.meta.url), "utf8");
  assert.match(sw, new RegExp(`const CACHE_PREFIX = "${CACHE_PREFIX}";`));
});
