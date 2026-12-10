// Oracle for engine/tests/test_serve.py: runs the Cloudflare function functions/api/dayplan.js, whose answer GET /api/dayplan of
// the local server must equal, on KV contents read from stdin, so that Azi gets the same {eu, us, recent} on the laptop and in the cloud.
// Input: a JSON array of cases, each an object {KV key: stored text} (a key that is not there is a missing key).
// Output: a JSON array with the function's answer for each case.
import { onRequestGet } from "../../functions/api/dayplan.js";

process.stdin.setEncoding("utf8");
let text = "";
for await (const chunk of process.stdin) text += chunk;
console.error = () => {}; // the function logs a damaged value (by key); the test compares the answers only
const answers = [];
for (const kv of JSON.parse(text)) {
  const env = { TRADER_KV: { get: async (key) => (key in kv ? kv[key] : null) } };
  answers.push(await (await onRequestGet({ env })).json());
}
process.stdout.write(JSON.stringify(answers));
