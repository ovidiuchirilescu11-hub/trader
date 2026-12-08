"""Publish a snapshot of the integration branch to the public GitHub repo, without the private history.

Usage: python tools/publish.py [--ref m1-engine] [--push]

The public repo's main gets one commit per publish, whose tree is exactly the tree of --ref, so the
development history (worktree branches, reviews, drafts) never leaves the laptop. Before committing,
the tree is searched for:
  * the private markers listed one per line in var/publish_markers.txt (names, e-mail, local paths).
    That file is gitignored, so the markers themselves never reach the public repo;
  * secret-shaped strings (bot tokens, private keys, GitHub tokens).
Any hit aborts the publish. The snapshot commit is kept on the local branch "public" and pushed to
origin/main with --push. A keepalive commit made on GitHub is fetched first and becomes the parent.
"""
from __future__ import annotations

import argparse
import datetime as dt
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MARKERS = ROOT / "var" / "publish_markers.txt"
BRANCH = "public"
REMOTE = "origin"
SECRET_SHAPES = (
    r"[0-9]{8,10}:AA[0-9A-Za-z_-]{30,}",        # Telegram bot token
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    r"gh[pousr]_[0-9A-Za-z]{30,}",              # GitHub token
    r"github_pat_[0-9A-Za-z_]{30,}",
)


def git(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=check)


def rev(name: str) -> str | None:
    r = git("rev-parse", "--verify", "--quiet", name + "^{commit}", check=False)
    return r.stdout.strip() or None


def tree_of(name: str) -> str:
    return git("rev-parse", name + "^{tree}").stdout.strip()


def audit(tree: str) -> list[str]:
    """Lines of the tree that match a private marker or a secret shape (empty = clean)."""
    if not MARKERS.is_file():
        sys.exit(f"Missing {MARKERS}: list the private markers there, one per line, before publishing.")
    markers = [m.strip() for m in MARKERS.read_text("utf-8").splitlines() if m.strip()]
    if not markers:
        sys.exit(f"{MARKERS} is empty.")
    hits = []
    found = git("grep", "-I", "-n", "-i", "-F", *[a for m in markers for a in ("-e", m)], tree, check=False)
    hits += found.stdout.splitlines()
    found = git("grep", "-I", "-n", "-E", *[a for s in SECRET_SHAPES for a in ("-e", s)], tree, check=False)
    hits += found.stdout.splitlines()
    return hits


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")      # hits may hold Romanian text; a cp1252 console would crash
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--ref", default="m1-engine")
    ap.add_argument("--push", action="store_true")
    args = ap.parse_args()

    tree = tree_of(args.ref)
    hits = audit(tree)
    if hits:
        print("Publish aborted, private or secret-looking content found:")
        for line in hits[:50]:
            print("  " + line.split(":", 1)[-1][:200])
        sys.exit(1)

    git("fetch", "--quiet", REMOTE, "main", check=False)        # absent before the first push
    parent = rev(f"{REMOTE}/main") or rev(BRANCH)
    if parent and tree_of(parent) == tree:
        print(f"Nothing new: {args.ref} is already published.")
    else:
        stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        cmd = ["commit-tree", tree, "-m", f"TRADER update {stamp}"]
        if parent:
            cmd[2:2] = ["-p", parent]
        commit = git(*cmd).stdout.strip()
        git("branch", "-f", BRANCH, commit)
        print(f"Snapshot {commit[:7]} of {args.ref} on branch {BRANCH}.")
    if args.push:
        git("push", "--quiet", REMOTE, f"{BRANCH}:main")
        print(f"Pushed {BRANCH} to {REMOTE}/main.")


if __name__ == "__main__":
    main()
