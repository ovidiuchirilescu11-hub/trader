// Test doubles shared by the functions-lib tests (not a test file itself; never bundled by Pages).

/** Map-backed KV namespace recording every call. */
export function fakeKV(init = {}) {
  const map = new Map(Object.entries(init));
  const kv = {
    map,
    gets: [],
    puts: [],
    deletes: [],
    async get(key) {
      kv.gets.push(key);
      return map.has(key) ? map.get(key) : null;
    },
    async put(key, value, options) {
      kv.puts.push({ key, value, options });
      map.set(key, String(value));
    },
    async delete(key) {
      kv.deletes.push(key);
      map.delete(key);
    },
  };
  return kv;
}

/** A KV binding that fails the test on any use (proves a code path does no KV operation). */
export function forbiddenKV() {
  return new Proxy(
    {},
    {
      get(_target, prop) {
        throw new Error(`KV must not be used here (accessed .${String(prop)})`);
      },
    },
  );
}

/** Map-backed stand-in for globalThis.caches. mode: "ok" | "throw" (every call throws) | "drop" (put ignored). */
export function fakeCaches(mode = "ok") {
  const store = new Map();
  const calls = [];
  const use = (op, key) => {
    calls.push([op, String(key)]);
    if (mode === "throw") throw new Error(`cache ${op} unavailable`);
  };
  return {
    store,
    calls,
    default: {
      async match(key) {
        use("match", key);
        const hit = store.get(String(key));
        return hit ? new Response(hit.body, { headers: hit.headers }) : undefined;
      },
      async put(key, res) {
        use("put", key);
        if (mode === "drop") return;
        store.set(String(key), { body: await res.text(), headers: Object.fromEntries(res.headers) });
      },
      async delete(key) {
        use("delete", key);
        return store.delete(String(key));
      },
    },
  };
}
