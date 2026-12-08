// POST /api/login {password} -> session cookie.
// Throttled per IP bucket (10 failures / 15 min, then 429) through functions-lib/throttle.js.
// No KV operation on this unauthenticated path, so failed logins cannot burn the KV quota.
import { checkPassword, cookieHeader, json, readBodyText, signSession } from "../../functions-lib/auth.js";
import {
  LOGIN_WINDOW_SEC,
  beginLoginAttempt,
  ipBucket,
  loginFailed,
  loginSucceeded,
} from "../../functions-lib/throttle.js";

const SESSION_DAYS = 180;
const MAX_BODY_BYTES = 4096;

export async function onRequestPost({ request, env }) {
  const text = await readBodyText(request, MAX_BODY_BYTES);
  if (text === null) return json({ error: "cerere prea mare" }, 413);
  let password;
  try {
    const body = JSON.parse(text);
    password = body !== null && typeof body === "object" ? body.password : undefined;
  } catch {
    return json({ error: "cerere invalidă" }, 400);
  }
  if (typeof password !== "string" || password.length === 0) return json({ error: "cerere invalidă" }, 400);

  const bucket = ipBucket(request.headers.get("CF-Connecting-IP") || "unknown");
  // counts this attempt synchronously (before any await), so parallel guesses are all counted
  const { failures, blocked } = await beginLoginAttempt(bucket, env);
  if (blocked) {
    return json({ error: "prea multe încercări" }, 429, { "Retry-After": String(LOGIN_WINDOW_SEC) });
  }

  if (await checkPassword(password, env)) {
    const token = await signSession(env, SESSION_DAYS); // throws without AUTH_SECRET: fails closed (500)
    await loginSucceeded(bucket, failures, env);
    return json({ ok: true }, 200, { "Set-Cookie": cookieHeader(token, SESSION_DAYS * 86400) });
  }

  await loginFailed(bucket, failures, env);
  return json({ error: "parolă greșită" }, 401);
}
