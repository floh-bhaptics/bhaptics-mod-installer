"""Turn on immutable releases for every mod repo in manifests/index.json (+ this installer repo).

    $env:GITHUB_TOKEN = "<token>"
    python scripts/enable_immutable_releases.py --dry-run            # only show the current state
    python scripts/enable_immutable_releases.py                       # enable for all repos
    python scripts/enable_immutable_releases.py --republish --only floh-bhaptics/RDR_bhaptics
                                                                      # also lock the current latest release

Token: a fine-grained personal access token for your account with access to the repos and
  - "Administration: Read and write"  (enable immutable releases)
  - "Contents: Read and write"        (only needed for --republish)
Delete the token again when you're done.

Enabling only affects releases published afterwards. Releases that already exist stay editable
unless they are published again; --republish does that for the latest release of each repo by
switching it to draft and straight back to published. Tag and files stay the same, so the pinned
hashes in index.json stay valid - but for a moment the release is a draft and its download links
don't work. Try it on one repo first (--only), and check the release page afterwards.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
INSTALLER_REPO = "floh-bhaptics/bhaptics-mod-installer"

S = requests.Session()
S.headers.update({"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})


def repos_from_index() -> list[str]:
    idx = json.loads((ROOT / "manifests" / "index.json").read_text(encoding="utf-8"))
    repos = {m["source"]["repo"] for m in idx["mods"] if m.get("source", {}).get("repo")}
    repos.add(INSTALLER_REPO)
    return sorted(r for r in repos if r.lower().startswith("floh-bhaptics/"))


def is_enabled(repo: str) -> bool | None:
    r = S.get(f"https://api.github.com/repos/{repo}/immutable-releases", timeout=20)
    if r.status_code == 404:
        return False
    if r.ok:
        try:
            return bool(r.json().get("enabled", True))
        except ValueError:
            return True
    print(f"  {repo}: can't read setting (HTTP {r.status_code}: {r.text[:120]})")
    return None


def enable(repo: str) -> bool:
    r = S.put(f"https://api.github.com/repos/{repo}/immutable-releases", timeout=20)
    if r.status_code in (200, 204):
        return True
    print(f"  {repo}: enabling failed (HTTP {r.status_code}: {r.text[:160]})")
    return False


def republish_latest(repo: str) -> None:
    r = S.get(f"https://api.github.com/repos/{repo}/releases/latest", timeout=20)
    if r.status_code == 404:
        print(f"  {repo}: no release to republish")
        return
    r.raise_for_status()
    rel = r.json()
    if rel.get("immutable"):
        print(f"  {repo}: {rel['tag_name']} is already immutable")
        return
    url = f"https://api.github.com/repos/{repo}/releases/{rel['id']}"
    S.patch(url, json={"draft": True}, timeout=20).raise_for_status()
    time.sleep(1)
    p = S.patch(url, json={"draft": False, "make_latest": "true"}, timeout=20)
    if not p.ok:
        print(f"  !! {repo}: {rel['tag_name']} is now a DRAFT and could not be published again "
              f"(HTTP {p.status_code}: {p.text[:160]}). Publish it by hand on GitHub!")
        return
    state = "immutable" if p.json().get("immutable") else "published again, but NOT immutable"
    print(f"  {repo}: {rel['tag_name']} {state}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="only show which repos have it enabled")
    ap.add_argument("--republish", action="store_true", help="also lock each repo's current latest release")
    ap.add_argument("--only", nargs="*", help="owner/repo names to limit to")
    args = ap.parse_args()

    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        sys.exit("Set GITHUB_TOKEN first (see the top of this file).")
    S.headers["Authorization"] = f"Bearer {token}"

    repos = [r for r in repos_from_index() if not args.only or r in args.only]
    print(f"{len(repos)} repo(s)")
    for repo in repos:
        state = is_enabled(repo)
        if args.dry_run:
            print(f"  {repo}: {'enabled' if state else 'not enabled' if state is False else '?'}")
            continue
        if not state and enable(repo):
            print(f"  {repo}: enabled")
        elif state:
            print(f"  {repo}: already enabled")
        if args.republish:
            republish_latest(repo)


if __name__ == "__main__":
    main()
