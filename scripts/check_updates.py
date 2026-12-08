"""Which mods (and loaders) have a newer release than the one pinned in manifests/index.json?

Read-only: nothing is changed. Use it now and then to notice releases a modder forgot to mention.

    python scripts\\check_updates.py                 # mods with something new
    python scripts\\check_updates.py --all           # also list everything that is up to date
    python scripts\\check_updates.py --author yuiver # only one author's mods (part of the name is enough)
    python scripts\\check_updates.py --loaders       # also MelonLoader / BepInEx / UE4SS

What counts as "new":
    - GitHub: a newer published release than the pinned tag (for repos with the releases of several
      mods, e.g. yuiver's, the newest one with the mod's tag prefix). Pre-releases and drafts are
      listed separately, as a hint only.
    - GitHub: the same tag, but its file was replaced (different hash) - only possible without
      immutable releases.
    - bHaptics' download service: it serves a different file than the pinned one.
Fixed sources (a "tag" pinned on purpose, plain URLs like Notion attachments) are not checked.

Without a GitHub token it reads github.com's public pages instead of the API (the API allows only
60 requests per hour without a token - not enough for ~100 repos). That finds new releases too,
but no replaced files and no pre-releases. With GITHUB_TOKEN set (any token, no permissions
needed) it uses the API and finds everything:
    set GITHUB_TOKEN=github_pat_...
Force a mode with --api or --web.

To take an update over: python scripts\\update_index.py --only <mod id>, test, sign, push.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
import update_index as ui  # noqa: E402  (shares the GitHub session, token and helpers)

ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "manifests" / "index.json"

_releases: dict[str, list[dict]] = {}


def releases(repo: str) -> list[dict]:
    """All releases of a repo, newest first (one API call per 100 releases, cached per run)."""
    if repo not in _releases:
        out, page = [], 1
        while True:
            r = ui.S.get(f"https://api.github.com/repos/{repo}/releases",
                         params={"per_page": 100, "page": page}, timeout=20)
            if r.status_code == 404:
                raise RuntimeError("repository or releases not found (renamed, deleted or private?)")
            r.raise_for_status()
            batch = r.json()
            out += batch
            if len(batch) < 100:
                break
            page += 1
        _releases[repo] = sorted(out, key=lambda x: x.get("published_at") or x.get("created_at") or "",
                                 reverse=True)
    return _releases[repo]


# ---------------------------------------------------------------- without a token: github.com pages
WEB = requests.Session()
WEB.headers["User-Agent"] = "bHapticsModInstaller-check_updates"
_feeds: dict[str, list[tuple[str, str]]] = {}


def web_latest_tag(repo: str) -> str | None:
    """github.com/<repo>/releases/latest redirects to the newest published release (no pre-releases)."""
    import time
    time.sleep(0.3)  # be gentle with github.com - ~100 repos take about half a minute
    r = WEB.head(f"https://github.com/{repo}/releases/latest", allow_redirects=True, timeout=20)
    if r.status_code == 404:
        raise RuntimeError("repository not found (renamed, deleted or private?)")
    r.raise_for_status()
    path = requests.utils.urlparse(r.url).path
    return requests.utils.unquote(path.split("/releases/tag/", 1)[1]) if "/releases/tag/" in path else None


def web_feed(repo: str) -> list[tuple[str, str]]:
    """(tag, updated) of the 10 newest releases, from the repo's Atom feed."""
    if repo not in _feeds:
        import re
        r = WEB.get(f"https://github.com/{repo}/releases.atom", timeout=20)
        r.raise_for_status()
        _feeds[repo] = [(requests.utils.unquote(tag), upd) for upd, tag in
                        re.findall(r"<updated>([^<]+)</updated>\s*<link[^>]*/releases/tag/([^\"]+)\"", r.text)]
    return _feeds[repo]


def check_github_web(src: dict) -> dict:
    pinned = src.get("pinned") or {}
    if src.get("tag"):
        return {"state": "skip", "why": f"fixed to tag {src['tag']}"}
    cur = pinned.get("tag")
    prefix = src.get("tag_prefix")
    url = f"https://github.com/{src['repo']}/releases/tag/"
    if not prefix:
        tag = web_latest_tag(src["repo"])
        if tag is None:
            return {"state": "skip", "why": "no published release found"}
    else:  # several mods in one repo: newest release with the prefix among the 10 in the feed
        hits = sorted((e for e in web_feed(src["repo"]) if e[0].startswith(prefix)), key=lambda e: e[1], reverse=True)
        if not hits:  # its last release is older than the repo's 10 newest - so nothing new
            return {"state": "ok", "pinned_tag": cur}
        tag = hits[0][0]
    if tag == cur:
        return {"state": "ok", "pinned_tag": cur}
    return {"state": "update", "pinned_tag": cur,
            "newest": {"tag_name": tag, "html_url": url + tag, "published_at": ""}}


def asset_digest(release: dict, name: str | None) -> str | None:
    for a in release.get("assets", []):
        if a.get("name") == name and (a.get("digest") or "").startswith("sha256:"):
            return a["digest"][7:].lower()
    return None


def check_github(src: dict) -> dict:
    """{"state": "update"|"replaced"|"ok"|"skip", ...}"""
    pinned = src.get("pinned") or {}
    if src.get("tag"):
        return {"state": "skip", "why": f"fixed to tag {src['tag']}"}
    prefix = src.get("tag_prefix", "")
    rels = [r for r in releases(src["repo"]) if r.get("tag_name", "").startswith(prefix)]
    published = [r for r in rels if not r.get("draft") and not r.get("prerelease")]
    pre = [r for r in rels if r.get("prerelease") and not r.get("draft")]
    if not published:
        return {"state": "skip", "why": "no published release found"}
    newest = published[0]
    cur_tag = pinned.get("tag")
    res = {"newest": newest, "pinned_tag": cur_tag}
    if newest.get("tag_name") != cur_tag:
        # pinned tag older than the newest one?
        res["state"] = "update"
        res["missing_tag"] = cur_tag is not None and cur_tag not in [r.get("tag_name") for r in published]
    else:
        # same tag: was its file replaced?
        main = next(iter((pinned.get("assets") or {}).values()), {})
        digest = asset_digest(newest, main.get("name"))
        res["state"] = "replaced" if digest and main.get("sha256") and digest != main["sha256"].lower() else "ok"
    newer_pre = [r for r in pre if (r.get("published_at") or "") > (newest.get("published_at") or "")]
    if newer_pre:
        res["prerelease"] = newer_pre[0]
    return res


def check_bhaptics(src: dict) -> dict:
    tag, fname, _ = ui.bhaptics_latest(src["name"])
    cur = (src.get("pinned") or {}).get("tag")
    return {"state": "ok" if tag == cur else "update", "pinned_tag": cur,
            "newest": {"tag_name": tag, "html_url": "", "published_at": ""}}


USE_API = True


def check(src: dict) -> dict:
    t = src.get("type")
    if t == "github_release" and src.get("repo"):
        return check_github(src) if USE_API else check_github_web(src)
    if t == "bhaptics_release":
        return check_bhaptics(src)
    return {"state": "skip", "why": "fixed URL" if t == "url" else f"source type {t!r}"}


def line(name: str, who: str, res: dict) -> str:
    new = res.get("newest") or {}
    date = (new.get("published_at") or "")[:10]
    url = new.get("html_url") or ""
    if res["state"] == "update":
        extra = "  (pinned tag no longer exists!)" if res.get("missing_tag") else ""
        return (f"  {name}  [{who}]\n      {res.get('pinned_tag')} -> {new.get('tag_name')}  {date}{extra}"
                + (f"\n      {url}" if url else ""))
    if res["state"] == "replaced":
        return (f"  {name}  [{who}]\n      {new.get('tag_name')}: the file was replaced (different hash) "
                f"- take it over with --force\n      {url}")
    if res["state"] == "ok":
        return f"  {name}  [{who}]  {res.get('pinned_tag')}"
    return f"  {name}  [{who}]  not checked: {res.get('why')}"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--all", action="store_true", help="also show up-to-date and unchecked entries")
    ap.add_argument("--author", help="only mods whose author contains this text")
    ap.add_argument("--loaders", action="store_true", help="also check the mod loaders")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--api", action="store_true", help="use the GitHub API even without a token")
    mode.add_argument("--web", action="store_true", help="use github.com pages even with a token")
    args = ap.parse_args()

    global USE_API
    import os
    USE_API = args.api or (bool(os.environ.get("GITHUB_TOKEN")) and not args.web)
    if not USE_API:
        print("No GITHUB_TOKEN set - checking github.com pages (new releases only; set a token to "
              "also see replaced files and pre-releases).")

    idx = json.loads(INDEX.read_text(encoding="utf-8"))
    entries = [(m["id"], m.get("author", ""), m.get("source", {})) for m in idx["mods"]
               if not args.author or args.author.lower() in m.get("author", "").lower()]
    if args.loaders:
        entries += [(f"loader: {lid}", "loader", l.get("source", {})) for lid, l in idx.get("loaders", {}).items()]

    groups: dict[str, list[str]] = {"update": [], "replaced": [], "prerelease": [], "error": [], "ok": [], "skip": []}
    print(f"Checking {len(entries)} entries…\n", flush=True)
    width = len(str(len(entries)))
    for n, (mid, who, src) in enumerate(entries, 1):
        print(f"[{n:>{width}}/{len(entries)}] {mid:<45} ", end="", flush=True)
        try:
            res = check(src)
        except (requests.RequestException, RuntimeError, KeyError) as ex:
            msg = str(ex)
            if isinstance(ex, requests.HTTPError) and ex.response is not None and ex.response.status_code == 403:
                msg = ("GitHub refused (rate limit? set GITHUB_TOKEN)" if USE_API
                       else "github.com refused the request (too many in a short time? try again later)")
            print(f"ERROR: {msg}")
            groups["error"].append(f"  {mid}  [{who}]  {msg}")
            continue
        new_tag = (res.get("newest") or {}).get("tag_name")
        print({"update": f"NEW: {res.get('pinned_tag')} -> {new_tag}",
               "replaced": f"FILE REPLACED under {new_tag}",
               "ok": f"up to date ({res.get('pinned_tag')})",
               "skip": f"not checked ({res.get('why')})"}[res["state"]]
              + (f"  (+ pre-release {res['prerelease'].get('tag_name')})" if res.get("prerelease") else ""))
        groups[res["state"]].append(line(mid, who, res))
        if res.get("prerelease"):
            p = res["prerelease"]
            groups["prerelease"].append(f"  {mid}  [{who}]  {p.get('tag_name')}  {(p.get('published_at') or '')[:10]}"
                                        f"\n      {p.get('html_url')}")

    titles = {"update": "NEW RELEASES (not in the index yet)",
              "replaced": "SAME TAG, NEW FILE",
              "prerelease": "Newer pre-releases (for information)",
              "error": "Could not check",
              "ok": "Up to date",
              "skip": "Not checked"}
    shown = ["update", "replaced", "prerelease", "error"] + (["ok", "skip"] if args.all else [])
    print("\n" + "=" * 70 + "\nSUMMARY")
    for key in shown:
        if groups[key]:
            print(f"\n{titles[key]} ({len(groups[key])}):")
            print("\n".join(groups[key]))
    n = len(groups["update"]) + len(groups["replaced"])
    print(f"\n{n} update(s) found, {len(groups['ok'])} up to date, {len(groups['skip'])} not checked, "
          f"{len(groups['error'])} error(s).")
    if n:
        print("Take one over with:  python scripts\\update_index.py --only <mod id>   (then test, sign, push)")


if __name__ == "__main__":
    main()
