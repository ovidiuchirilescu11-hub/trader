import test from "node:test";
import assert from "node:assert/strict";
import { stateProblem, isValidState, positionProblem, isValidPosition, MAX_STARS } from "../lib/statecheck.js";

const pos = (over = {}) => ({ id: "p1", symbol: "NVDA", entry: 138.4, qty: 1.5, date: "2026-12-01", stop: null, ...over });
const doc = (over = {}) => ({
  v: 1, settings: { account: 1000, currency: "EUR", risk_pct: 1 }, positions: [pos()], stars: ["NVDA"], updated_at: null, ...over,
});

test("a schema-shaped document passes", () => {
  assert.equal(stateProblem(doc()), null);
  assert.equal(isValidState(doc({ updated_at: "2026-12-08T10:00:00Z", positions: [pos({ t1: 156.8, stop: 129.9 })] })), true);
  assert.equal(isValidState(doc({ positions: [], stars: [] })), true);
  const noUpdatedAt = doc();
  delete noUpdatedAt.updated_at;
  assert.equal(isValidState(noUpdatedAt), true, "updated_at is optional");
});

test("top-level rules", () => {
  assert.match(stateProblem(null), /obiect/);
  assert.match(stateProblem([]), /obiect/);
  assert.match(stateProblem(doc({ v: 2 })), /versiunea/);
  assert.match(stateProblem(doc({ v: "1" })), /versiunea/);
  assert.match(stateProblem(doc({ settings: null })), /setările/);
  assert.match(stateProblem(doc({ settings: [] })), /setările/);
  assert.match(stateProblem(doc({ positions: {} })), /poziții/);
  assert.match(stateProblem(doc({ stars: "NVDA" })), /favorite/);
  assert.match(stateProblem(doc({ stars: [1] })), /simboluri/);
  assert.match(stateProblem(doc({ evil: 1 })), /necunoscut: evil/);
  assert.match(stateProblem(doc({ updated_at: 5 })), /updated_at/);
});

test("stars: at most 500", () => {
  const stars = Array.from({ length: MAX_STARS }, (_, i) => `S${i}`);
  assert.equal(isValidState(doc({ stars })), true);
  assert.match(stateProblem(doc({ stars: [...stars, "ONE-MORE"] })), /prea multe favorite/);
});

test("position rules", () => {
  assert.equal(isValidPosition(pos()), true);
  assert.equal(isValidPosition(pos({ stop: 129.9, t1: null })), true);
  assert.match(positionProblem(pos({ id: "" })), /id/);
  assert.match(positionProblem(pos({ id: 7 })), /id/);
  assert.match(positionProblem(pos({ symbol: "" })), /simbol/);
  assert.match(positionProblem(pos({ entry: "138,4" })), /intrare/);
  assert.match(positionProblem(pos({ entry: NaN })), /intrare/);
  assert.match(positionProblem(pos({ entry: null })), /intrare/);
  assert.match(positionProblem(pos({ qty: Infinity })), /cantitatea/);
  const noStop = pos();
  delete noStop.stop;
  assert.match(positionProblem(noStop), /stop/, "stop must be present");
  assert.match(positionProblem(pos({ stop: "x" })), /stop/);
  assert.match(positionProblem(pos({ date: null })), /data/);
  assert.match(positionProblem(pos({ t1: "156" })), /ținta/);
  assert.match(positionProblem("p1"), /obiect/);
  assert.match(stateProblem(doc({ positions: [pos(), pos({ id: "p2", qty: null })] })), /NVDA: cantitatea/);
});

test("at most 100 KB", () => {
  const big = Array.from({ length: 60 }, (_, i) => pos({ id: `p${i}`, note: "x".repeat(2000) }));
  assert.match(stateProblem(doc({ positions: big })), /100 KB/);
});
