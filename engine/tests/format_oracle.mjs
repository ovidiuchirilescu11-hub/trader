// Oracle for engine/tests/test_fmt.py: runs web/lib/format.js, whose rules trader.fmt follows, on calls read from stdin
// and prints the results as JSON, so that the engine's texts can be compared with what the app shows.
// Input: a JSON array of [name, ...args], where name is an export of format.js (num, pct, money, price).
// Output: a JSON array with one result per call.
import * as format from "../../web/lib/format.js";

process.stdin.setEncoding("utf8");
let text = "";
for await (const chunk of process.stdin) text += chunk;
process.stdout.write(JSON.stringify(JSON.parse(text).map(([name, ...args]) => format[name](...args))));
