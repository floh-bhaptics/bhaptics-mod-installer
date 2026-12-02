"""HTTP helpers: GitHub release lookup (cached) and downloads with progress."""
from __future__ import annotations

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
                         asset_prefixes: tuple[str, ...] = ()) -> ReleaseAsset:
    rel = github_latest_release(repo)
    if rel:
        for a in rel.get("assets", []):
            n = a.get("name", "")
            if (asset_name and n == asset_name) or (asset_prefixes and n.lower().startswith(asset_prefixes)):
                digest = a.get("digest") or ""
                return ReleaseAsset(
                    _strip_v(rel.get("tag_name", "")) or None,
                    a["browser_download_url"],
                    digest.split(":", 1)[1] if digest.startswith("sha256:") else None,
                )
    if asset_name:  # API unavailable: GitHub's stable "latest" redirect still works
        return ReleaseAsset(None, f"https://github.com/{repo}/releases/latest/download/{asset_name}", None)
    raise RuntimeError(f"Could not find a matching release asset in {repo}")


def download(url: str, dest: Path, progress: Callable[[float], None] | None = None) -> Path:
    with _SESSION.get(url, stream=True, timeout=30) as r:
        r.raise_for_status()
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        tmp = dest.with_suffix(dest.suffix + ".part")
        with open(tmp, "wb") as f:
            for chunk in r.iter_content(1 << 16):
                f.write(chunk)
                done += len(chunk)
                if progress and total:
                    progress(done / total)
        tmp.replace(dest)
    return dest
