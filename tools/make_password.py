"""Generate the site password and the Pages secrets derived from it.

Usage: python tools/make_password.py
Prints the password (for the owner) and writes var/cloud_secrets.json (gitignored) with
AUTH_SALT, AUTH_PASSWORD_HASH = sha256(salt + password) hex, and AUTH_SECRET (HMAC key).
"""
from __future__ import annotations

import hashlib
import json
import secrets
from pathlib import Path

ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"     # no 0/o, 1/l/i confusion
ROOT = Path(__file__).resolve().parents[1]


def make_password(groups: int = 4, size: int = 4) -> str:
    return "-".join("".join(secrets.choice(ALPHABET) for _ in range(size)) for _ in range(groups))


def derive(password: str) -> dict:
    salt = secrets.token_hex(16)
    return {
        "password": password,
        "AUTH_SALT": salt,
        "AUTH_PASSWORD_HASH": hashlib.sha256((salt + password).encode("utf-8")).hexdigest(),
        "AUTH_SECRET": secrets.token_hex(32),
    }


def main() -> None:
    out = ROOT / "var" / "cloud_secrets.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    data = derive(make_password())
    out.write_text(json.dumps(data, indent=2), "utf-8")
    print(f"Parola: {data['password']}")
    print(f"Secretele sunt salvate in {out}")


if __name__ == "__main__":
    main()
