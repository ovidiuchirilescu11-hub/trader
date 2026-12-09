// GET /api/quote?s=SYM&i=1m|5m|15m|1d|1wk: one symbol's recent bars from Yahoo's chart API (functions-lib/quote.js).
// Behind the auth middleware like every /api path.
import { handleQuote } from "../../functions-lib/quote.js";

export function onRequestGet({ request, env }) {
  return handleQuote(request, env);
}
