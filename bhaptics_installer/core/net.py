"""HTTP helpers: GitHub release lookup (cached) and downloads with progress."""
from __future__ import annotations

import fnmatch
import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import requests

from . import paths

USER_AGENT = "bHapticsModInstaller/0.1 (+https://github.com/floh-bhaptics)"
_SESSION = requests.Session()
_SESSION.headers["User-Agent"] = USER_AGENT

RELEASE_CACHE_SECONDS = 3600  # keep well below GitHub's 60 req/h anonymous limit


@dataclass
class ReleaseAsset:
    version: str | None     # tag without leading "v"; None if unknown (API unavailable)
    url: str
    sha256: str | None      # GitHub provides "digest": "sha256:..." for release assets
    name: str | None = None  # file name (pinned assets); else taken from the URL


# bHaptics' own download service (used by the guides on bhaptics.notion.site). Always serves the
# latest upload of an app - so these sources must be pinned (version + SHA-256) by update_index.py.
BHAPTICS_RELEASE_URL = ("https://sdk-apis.bhaptics.com/api/v1/release-files/"
                        "download-latest-by-application-name?name={name}")


def bhaptics_release_url(app_name: str) -> str:
    from urllib.parse import quote
    return BHAPTICS_RELEASE_URL.format(name=quote(app_name, safe=""))


def _strip_v(tag: str) -> str:
    return tag[1:] if tag[:1] in ("v", "V") else tag


def github_latest_release(repo: str) -> dict | None:
    cache = paths.cache_dir() / f"release_{repo.replace('/', '_')}.json"
    try:
        if time.time() - cache.stat().st_mtime < RELEASE_CACHE_SECONDS:
            return json.loads(cache.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    try:
        r = _SESSION.get(f"https://api.github.com/repos/{repo}/releases/latest",
                         headers={"Accept": "application/vnd.github+json"}, timeout=8)
        r.raise_for_status()
        data = r.json()
        cache.write_text(json.dumps(data), encoding="utf-8")
        return data
    except (requests.RequestException, ValueError):
        # Rate-limited or offline: an expired cache entry is still better than nothing.
        try:
            return json.loads(cache.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None


def resolve_github_asset(repo: str, asset_name: str | None = None,
                         asset_prefixes: tuple[str, ...] = (), asset_pattern: str | None = None) -> ReleaseAsset:
    """Find one asset of the latest release by exact name, prefix(es) or glob pattern."""
    rel = github_latest_release(repo)
    if rel:
        for a in rel.get("assets", []):
            n = a.get("name", "")
            if ((asset_name and n == asset_name)
                    or (asset_prefixes and n.lower().startswith(asset_prefixes))
                    or (asset_pattern and fnmatch.fnmatch(n.lower(), asset_pattern.lower()))):
                digest = a.get("digest") or ""
                return ReleaseAsset(
                    _strip_v(rel.get("tag_name", "")) or None,
                    a["browser_download_url"],
                    digest.split(":", 1)[1] if digest.startswith("sha256:") else None,
                )
    if asset_name:  # API unavailable: GitHub's stable "latest" redirect still works
        return ReleaseAsset(None, f"https://github.com/{repo}/releases/latest/download/{asset_name}", None)
    raise RuntimeError(f"Could not look up the latest release of {repo} (GitHub API unavailable or "
                       f"rate-limited). Please try again later.")


def resolve_source(src: dict) -> dict[str, ReleaseAsset]:
    """Resolve a manifest `source` block to {asset key: ReleaseAsset}.

    pinned:         {"version", "assets": {key: {"url", "sha256"}}} - used whenever present; the
                    installer then never asks GitHub what "latest" is and checks every hash
    github_release: "asset" (exact), "asset_pattern" (glob, needs the API) or "assets" (list of names)
                    optional "fallback_url"/"fallback_version" if the API is unavailable
    url:            fixed "url" (+ "version"), e.g. a pinned loader build or a Notion attachment
    bhaptics_release: "name" = application name on bHaptics' download service (always "latest",
                    so the index pins it; unpinned it is downloaded without a hash check)
    The key is the asset name (or the pattern / "main") - steps refer to it with "asset".
    """
    pinned = src.get("pinned")
    if pinned:  # exact version, URL and SHA-256 written by scripts/update_index.py
        out = {}
        for key, a in pinned.get("assets", {}).items():
            if not a.get("sha256"):
                raise RuntimeError("Pinned asset without SHA-256 in the index - refusing to download.")
            out[key] = ReleaseAsset(pinned.get("version"), a["url"], a["sha256"].lower(), a.get("name"))
        if not out:
            raise RuntimeError("Pinned source without assets in the index.")
        return out
    t = src.get("type")
    if t == "url":
        return {"main": ReleaseAsset(src.get("version"), src["url"], src.get("sha256"))}
    if t == "github_release" and src.get("tag_prefix"):
        # a repo with the releases of several mods: "latest" would be some other mod
        raise RuntimeError(f"{src.get('repo')}: this entry must be pinned (run update_index.py)")
    if t == "bhaptics_release":
        return {"main": ReleaseAsset(None, bhaptics_release_url(src["name"]), None)}
    if t != "github_release":
        raise RuntimeError(f"Unsupported source type: {t}")
    repo = src["repo"]
    try:
        if "assets" in src:
            return {n: resolve_github_asset(repo, n) for n in src["assets"]}
        if "asset_pattern" in src:
            return {"main": resolve_github_asset(repo, asset_pattern=src["asset_pattern"])}
        return {"main": resolve_github_asset(repo, src.get("asset"))}
    except RuntimeError:
        if src.get("fallback_url"):
            return {"main": ReleaseAsset(src.get("fallback_version"), src["fallback_url"], None)}
        raise


def download(url: str, dest: Path, progress: Callable[[float], None] | None = None,
             sha256: str | None = None) -> Path:
    """Download url to dest. If dest already exists with the expected SHA-256 (cache hit),
    nothing is downloaded - this also avoids overwriting a file an antivirus is still scanning."""
    import hashlib
    import os
    from .util import retry_on_lock
    if sha256 and dest.exists():
        h = hashlib.sha256(dest.read_bytes()).hexdigest()
        if h == sha256.lower():
            if progress:
                progress(1.0)
            return dest
    with _SESSION.get(url, stream=True, timeout=30) as r:
        r.raise_for_status()
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        tmp = dest.with_name(f"{dest.name}.{os.getpid()}.{int(time.time() * 1000)}.part")
        with open(tmp, "wb") as f:
            for chunk in r.iter_content(1 << 16):
                f.write(chunk)
                done += len(chunk)
                if progress and total:
                    progress(done / total)
    retry_on_lock(lambda: tmp.replace(dest))
    return dest
