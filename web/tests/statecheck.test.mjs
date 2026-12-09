import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import * as statecheck from "../lib/statecheck.js";

const { stateProblem, isValidState, positionProblem, isValidPosition, MAX_STARS, settingProblem, settingsProblem, SETTING_CCYS } = statecheck;

// One fixture drives the three validators: this mirror, functions-lib/auth.js (cloud) and engine/trader/serve.py.
const OWNER_CASES = JSON.parse(readFileSync(new URL("../../engine/tests/fixtures/owner_state_cases.json", import.meta.url)));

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

test("optional settings: every invalid case of the shared fixture is caught, with the message of its key", () => {
  for (const { settings, key } of OWNER_CASES.settings_invalid) {
    const problem = stateProblem(doc({ settings }));
    assert.notEqual(problem, null, JSON.stringify(settings));
    assert.equal(problem, settingProblem(key, settings[key]), JSON.stringify(settings));
    assert.equal(settingsProblem(settings), problem);
  }
});

test("optional settings: every valid case of the shared fixture passes", () => {
  for (const settings of OWNER_CASES.settings_valid) {
    assert.equal(stateProblem(doc({ settings })), null, JSON.stringify(settings));
    assert.equal(stateProblem(doc({ settings: { ...doc().settings, ...settings } })), null, JSON.stringify(settings));
    assert.equal(settingsProblem(settings), null, JSON.stringify(settings));
  }
});

test("settingProblem: one owner message per key, null for valid values and for other keys", () => {
  assert.equal(settingProblem("max_lev", 1.5), null);
  assert.equal(settingProblem("max_lev", true), "Setări: levierul maxim trebuie să fie 1, 1,5 sau 2");
  assert.equal(settingProblem("note", 5), null);
  assert.equal(settingProblem("account", "x"), null, "only the five optional keys are checked here");
  assert.equal(settingProblem("cfd_ok", "true"), "Setări: alegerea pentru CFD-uri nu e validă");
  assert.equal(settingProblem("cfd_ok", false), null);
  assert.equal(settingProblem("acc_ccys", ["EUR", "EUR"]), "Setări: lista de subconturi nu e validă");
  assert.equal(settingProblem("acc_ccys", ["USD"]), null);
  assert.equal(settingProblem("first_trade", "2026-02-29"), "Setări: data nu e validă");
  assert.equal(settingProblem("cfd_ok_at", "2024-02-29"), null);
  assert.equal(settingProblem("cfd_ok_at", undefined), "Setări: data nu e validă");
  assert.deepEqual([...SETTING_CCYS], ["EUR", "USD", "RON", "GBP", "CHF", "PLN", "SEK", "NOK"]);
});

test("the dates are real calendar days, years 0001–9999 as in Python's date.fromisoformat", () => {
  for (const day of ["2024-02-29", "2026-12-31", "0001-01-01", "0099-12-31", "9999-12-31"]) {
    assert.equal(settingProblem("first_trade", day), null, day);
  }
  const notDays = [
    "2026-02-29", "2026-04-31", "2026-00-10", "2026-12-00", "0000-01-01", "2026-12-08T00:00:00Z", " 2026-12-08", "2026-12-08\n",
    "+02026-12-08", "20261208", "2026-W50-2", "２０２６-１２-０８", "٢٠٢٦-١٢-٠٨",
  ];
  for (const day of notDays) {
    assert.equal(settingProblem("first_trade", day), "Setări: data nu e validă", JSON.stringify(day));
  }
});

test("an optional setting left undefined is absent, as JSON will send it", () => {
  assert.equal(settingsProblem({ account: 1000, cfd_ok: undefined, max_lev: undefined }), null);
  assert.equal(stateProblem(doc({ settings: { account: 1000, cfd_ok_at: undefined } })), null);
});

test("position vehicle: optional, real or cfd", () => {
  for (const vehicle of OWNER_CASES.vehicle_valid) assert.equal(positionProblem(pos({ vehicle })), null, vehicle);
  for (const vehicle of OWNER_CASES.vehicle_invalid) {
    assert.match(positionProblem(pos({ vehicle })) ?? "", /tipul poziției/, JSON.stringify(vehicle));
  }
  assert.equal(positionProblem(pos({ vehicle: "CFD" })), "NVDA: tipul poziției trebuie să fie real sau CFD");
  assert.match(stateProblem(doc({ positions: [pos(), pos({ id: "p2", vehicle: "CFD" })] })) ?? "", /tipul poziției/);
  assert.equal(positionProblem(pos({ vehicle: undefined })), null, "undefined is absent, as JSON will send it");
});
