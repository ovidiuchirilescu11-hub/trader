// Oracle for engine/tests/test_positions.py: runs web/lib/positions.js, the source of truth that trader.positions
// ports, on calls read from stdin and prints the results as JSON, so the port can be compared with the real thing.
// Input: a JSON array of [name, ...args], where name is an export of positions.js, or "explain" for
// adviceExplain(advisePosition(pos, inst), pos.entry, inst.last, kb), the way the Poziții view calls it.
// Output: a JSON array with one result per call (JSON.stringify writes NaN and the infinities as null).
import * as positions from "../../web/lib/positions.js";

function run([name, ...args]) {
  if (name === "explain") {
    const [pos, inst, kb] = args;
    return positions.adviceExplain(positions.advisePosition(pos, inst), pos?.entry, inst?.last, kb);
  }
  return positions[name](...args);
}

process.stdin.setEncoding("utf8");
let text = "";
for await (const chunk of process.stdin) text += chunk;
process.stdout.write(JSON.stringify(JSON.parse(text).map(run)));
