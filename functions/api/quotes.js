// GET /api/quotes?s=A,B,C (at most 20): last price, time, day change and delay of each symbol, for the live status
// lines on Azi, Pozițiile mele and the instrument page (functions-lib/quote.js). Behind the auth middleware.
import { handleQuotes } from "../../functions-lib/quote.js";

export function onRequestGet({ request, env }) {
  return handleQuotes(request, env);
}
