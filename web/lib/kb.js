// Knowledge base (Romanian explanations), served as /data/kb/<name>.json.
// Each getter resolves with the file's JSON exactly as published, or an empty
// default ({} or []) when the file is missing, so views never have to null-check.
import { getKB } from "./api.js";

async function load(name, empty) {
  const d = await getKB(name);
  return d ?? empty;
}

/** ui.json: verdict/confidence/mood/risk-flag explanations, onboarding steps, disclaimer. */
export const ui = () => load("ui", {});
/** patterns.json: candlestick patterns keyed by id. */
export const patterns = () => load("patterns", {});
/** signals.json: signal explanations keyed by signal id. */
export const signals = () => load("signals", {});
/** indicators.json */
export const indicators = () => load("indicators", {});
/** events.json: economic calendar events. */
export const events = () => load("events", {});
/** news_categories.json */
export const newsCategories = () => load("news_categories", {});
/** glossary.json */
export const glossary = () => load("glossary", []);
/** execution.json: dated XTB facts, the execution tips, the leverage texts and the lessons (lib/tips.js reads it). */
export const execution = () => load("execution", {});

/** Disclaimer text from ui.json with the spec's wording as fallback. */
export const DEFAULT_DISCLAIMER =
  "Analiză automată, cu scop educațional. Nu este consultanță financiară autorizată. Deciziile și riscul îți aparțin.";

export async function disclaimer() {
  const u = await ui();
  const d = u?.disclaimer ?? u?.disclaimer_ro;
  if (typeof d === "string" && d.trim()) return d;
  if (d && typeof d === "object" && typeof (d.text_ro ?? d.text) === "string") return d.text_ro ?? d.text;
  return DEFAULT_DISCLAIMER;
}
