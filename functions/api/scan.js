// /api/scan exists only in local mode (python -m trader.serve); the cloud scan runs in GitHub Actions.
import { json } from "../../functions-lib/auth.js";

export function onRequest() {
  return json({ error: "doar local" }, 404);
}
