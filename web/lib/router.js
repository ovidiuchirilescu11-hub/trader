// Hash router: "#/<name>/<param>/<param>?k=v". parse/href/hrefQ are pure (safe in node);
// start/go/current touch window only when called.

const BAD_KEYS = new Set(["__proto__", "constructor", "prototype"]);

function dec(s) {
  try {
    return decodeURIComponent(s.replace(/\+/g, " "));
  } catch {
    return s;
  }
}

function decPath(s) {
  try {
    return decodeURIComponent(s);
  } catch {
    return s;
  }
}

/** "" or "#/" -> {name:"azi", params:[], query:{}}; "#/i/GC%3DF?tf=W" -> {name:"i", params:["GC=F"], query:{tf:"W"}} */
export function parse(hash) {
  let s = String(hash ?? "");
  if (s.startsWith("#")) s = s.slice(1);
  const qi = s.indexOf("?");
  const path = qi >= 0 ? s.slice(0, qi) : s;
  const qs = qi >= 0 ? s.slice(qi + 1) : "";
  const params = path.split("/").filter(Boolean).map(decPath);
  const name = (params.shift() || "azi").toLowerCase();
  const query = {};
  for (const pair of qs.split("&")) {
    if (!pair) continue;
    const eq = pair.indexOf("=");
    const k = dec(eq >= 0 ? pair.slice(0, eq) : pair);
    if (!k || BAD_KEYS.has(k)) continue;
    query[k] = eq >= 0 ? dec(pair.slice(eq + 1)) : "";
  }
  return { name, params, query };
}

/** href("i", "GC=F") -> "#/i/GC%3DF" */
export function href(name, ...params) {
  return "#/" + [name, ...params].map((p) => encodeURIComponent(String(p))).join("/");
}

/** hrefQ("top", [], {c:"stock_us", v:"B"}) -> "#/top?c=stock_us&v=B" (null/undefined/"" values skipped). */
export function hrefQ(name, params = [], query = {}) {
  const qs = Object.entries(query ?? {})
    .filter(([, v]) => v != null && v !== "")
    .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(String(v))}`)
    .join("&");
  return href(name, ...(params ?? [])) + (qs ? `?${qs}` : "");
}

let handler = null;
let listening = false;

function emit() {
  if (handler) handler(parse(location.hash));
}

/** Calls onRoute(parse(location.hash)) now and on every hash change. */
export function start(onRoute) {
  handler = onRoute;
  if (!listening) {
    window.addEventListener("hashchange", emit);
    listening = true;
  }
  emit();
}

/** The current route. */
export function current() {
  return parse(typeof location === "undefined" ? "" : location.hash);
}

/**
 * Navigate to a hash. {replace:true} replaces the history entry (no new Back step);
 * {silent:true} also skips re-rendering (use it to mirror view state, e.g. filters, in the URL).
 */
export function go(hash, { replace = false, silent = false } = {}) {
  if (replace || silent) {
    if (location.hash !== hash) history.replaceState(history.state, "", hash);
    if (!silent) emit();
    return;
  }
  if (location.hash === hash) emit();
  else location.hash = hash;
}
