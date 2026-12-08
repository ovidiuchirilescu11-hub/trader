"""Cloudflare wiring for the site: one-time setup, and a check that runs after every deploy.

Usage:
  python tools/cloud.py setup    one-time and idempotent: KV namespace, Pages project, fail closed,
                                 the AUTH_* secrets (production only), wrangler.toml filled in
  python tools/cloud.py check    fails (exit 1) unless production and preview are fail closed and
                                 production has the three AUTH_* secrets

The API token comes from the CLOUDFLARE_API_TOKEN environment variable, else from var/cloud_secrets.json
(gitignored), where make_password.py also keeps the password-derived secrets. The token needs
Account > Cloudflare Pages > Edit, Account > Workers KV Storage > Edit and Account > Account Settings > Read.
Nothing secret is ever printed.

Why "fail closed" matters: with fail open, once the daily free Functions quota is used up, Pages serves
static files (including /data/*) without the password middleware.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "var" / "cloud_secrets.json"
WRANGLER = ROOT / "wrangler.toml"
API = "https://api.cloudflare.com/client/v4"
KV_TITLE = "TRADER_KV"
AUTH_KEYS = ("AUTH_SALT", "AUTH_PASSWORD_HASH", "AUTH_SECRET")


def load_state() -> dict:
    return json.loads(STATE.read_text("utf-8")) if STATE.is_file() else {}


def save_state(state: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, indent=2), "utf-8", newline="\n")


def token(state: dict) -> str:
    tok = os.environ.get("CLOUDFLARE_API_TOKEN") or state.get("CLOUDFLARE_API_TOKEN")
    if not tok:
        sys.exit("No Cloudflare API token: set CLOUDFLARE_API_TOKEN or put it in var/cloud_secrets.json.")
    return tok


def api(tok: str, method: str, path: str, body: dict | None = None):
    req = urllib.request.Request(API + path, method=method,
                                 data=None if body is None else json.dumps(body).encode("utf-8"),
                                 headers={"Authorization": "Bearer " + tok, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            doc = json.loads(resp.read())
    except urllib.error.HTTPError as e:
        with e:
            try:
                doc = json.loads(e.read())
            except ValueError:
                doc = {"success": False, "errors": [{"message": f"HTTP {e.code}"}]}
    if not doc.get("success"):
        msgs = "; ".join(str(x.get("message", x)) for x in doc.get("errors") or []) or "unknown error"
        raise RuntimeError(f"{method} {path.split('?')[0]}: {msgs}")
    return doc.get("result")


def account_id(tok: str, state: dict) -> str:
    acc = os.environ.get("CLOUDFLARE_ACCOUNT_ID") or state.get("CLOUDFLARE_ACCOUNT_ID")
    if acc:
        return acc
    accounts = api(tok, "GET", "/accounts?per_page=50") or []
    if len(accounts) != 1:
        names = ", ".join(a.get("name", "?") for a in accounts) or "none"
        sys.exit(f"Expected exactly one Cloudflare account for this token, found: {names}.")
    return accounts[0]["id"]


def kv_namespace(tok: str, acc: str) -> str:
    for ns in api(tok, "GET", f"/accounts/{acc}/storage/kv/namespaces?per_page=100") or []:
        if ns.get("title") == KV_TITLE:
            return ns["id"]
    return api(tok, "POST", f"/accounts/{acc}/storage/kv/namespaces", {"title": KV_TITLE})["id"]


def pages_project(tok: str, acc: str, name: str) -> dict:
    try:
        return api(tok, "GET", f"/accounts/{acc}/pages/projects/{name}")
    except RuntimeError:
        return api(tok, "POST", f"/accounts/{acc}/pages/projects", {"name": name, "production_branch": "main"})


def problems(project: dict) -> list[str]:
    """What keeps the project from being safe to deploy /data to (empty = safe)."""
    configs = project.get("deployment_configs") or {}
    out = [f"{env} is not fail closed" for env in ("production", "preview")
           if (configs.get(env) or {}).get("fail_open") is not False]
    env_vars = (configs.get("production") or {}).get("env_vars") or {}
    out += [f"production lacks the secret {k}" for k in AUTH_KEYS
            if (env_vars.get(k) or {}).get("type") != "secret_text"]
    return out


def fill_wrangler(name: str, kv_id: str) -> None:
    text = WRANGLER.read_text("utf-8")
    text = re.sub(r'(?m)^name = ".*"$', f'name = "{name}"', text, count=1)
    text = re.sub(r'(?m)^id = ".*"$', f'id = "{kv_id}"', text, count=1)
    WRANGLER.write_text(text, "utf-8", newline="\n")


def setup() -> None:
    state = load_state()
    missing = [k for k in AUTH_KEYS if not state.get(k)]
    if missing:
        sys.exit(f"Run python tools/make_password.py first (missing {', '.join(missing)}).")
    tok = token(state)
    acc = account_id(tok, state)
    kv_id = kv_namespace(tok, acc)
    name = state.get("PAGES_PROJECT") or "trader-" + "".join(secrets.choice("abcdefghijkmnpqrstuvwxyz") for _ in range(4))
    project = pages_project(tok, acc, name)
    api(tok, "PATCH", f"/accounts/{acc}/pages/projects/{name}", {"deployment_configs": {
        "production": {"fail_open": False,
                       "env_vars": {k: {"type": "secret_text", "value": state[k]} for k in AUTH_KEYS}},
        "preview": {"fail_open": False},
    }})
    project = api(tok, "GET", f"/accounts/{acc}/pages/projects/{name}")
    bad = problems(project)
    if bad:
        sys.exit("Cloudflare did not keep the settings: " + "; ".join(bad))
    host = project.get("subdomain") or f"{name}.pages.dev"
    state.update({"CLOUDFLARE_ACCOUNT_ID": acc, "KV_NAMESPACE_ID": kv_id, "PAGES_PROJECT": name,
                  "TRADER_BASE_URL": f"https://{host}"})
    save_state(state)
    fill_wrangler(name, kv_id)
    print(f"OK: project {name} (https://{host}), KV {KV_TITLE}, fail closed, AUTH secrets on production.")
    print("wrangler.toml is filled in; commit it. The ids are now in var/cloud_secrets.json.")


def check() -> None:
    state = load_state()
    tok = token(state)
    acc = account_id(tok, state)
    name = os.environ.get("PAGES_PROJECT") or state.get("PAGES_PROJECT")
    if not name:
        sys.exit("No PAGES_PROJECT.")
    bad = problems(api(tok, "GET", f"/accounts/{acc}/pages/projects/{name}"))
    if bad:
        print("UNSAFE: " + "; ".join(bad))
        sys.exit(1)
    print(f"OK: {name} is fail closed and production has its AUTH secrets.")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "setup":
        setup()
    elif cmd == "check":
        check()
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
