"""Loading the mod/game index.

Order of preference:
  1. Remote index (GitHub), so new or updated manifests arrive without a new installer build
  2. Last successfully downloaded copy in the local cache (offline use)
  3. The copy bundled with the installer

Every mod declares `requires_schema`. If it is higher than SCHEMA_VERSION, this
installer build doesn't know all the step types it needs, so the mod is shown
as "needs a newer installer" instead of being half-installed.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

import requests

from . import paths

SCHEMA_VERSION = 2

DEFAULT_INDEX_URL = (
    "https://raw.githubusercontent.com/floh-bhaptics/bhaptics-mod-installer/main/manifests/index.json"
)
INDEX_URL = os.environ.get("BHMI_INDEX_URL", DEFAULT_INDEX_URL)


@dataclass
class GameDef:
    id: str
    name: str
    engine: str = "unity"
    stores: dict = field(default_factory=dict)       # {"steam": 123, "meta": "canonical-name"}
    unity: dict | None = None                         # {"company": ..., "product": ...}
    folder_names: list[str] = field(default_factory=list)
    exe_names: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, d: dict) -> "GameDef":
        return cls(
            id=d["id"],
            name=d.get("name", d["id"]),
            engine=d.get("engine", "unity"),
            stores=d.get("stores", {}),
            unity=d.get("unity"),
            folder_names=d.get("folder_names", []),
            exe_names=d.get("exe_names", []),
        )


@dataclass
class ModDef:
    id: str
    name: str
    game: str
    raw: dict
    author: str = ""
    description: str = ""
    homepage: str = ""
    requires_schema: int = 1

    @property
    def supported(self) -> bool:
        return self.requires_schema <= SCHEMA_VERSION

    @classmethod
    def from_dict(cls, d: dict) -> "ModDef":
        return cls(
            id=d["id"],
            name=d.get("name", d["id"]),
            game=d["game"],
            raw=d,
            author=d.get("author", ""),
            description=d.get("description", ""),
            homepage=d.get("homepage", ""),
            requires_schema=int(d.get("requires_schema", 1)),
        )


@dataclass
class Index:
    games: dict[str, GameDef]
    mods: list[ModDef]
    origin: str  # "remote" | "cache" | "bundled" | "local"
    loaders: dict[str, dict] = field(default_factory=dict)  # loader id -> definition

    def mods_for(self, game_id: str) -> list[ModDef]:
        return [m for m in self.mods if m.game == game_id]


def _parse(data: dict, origin: str) -> Index:
    games = {g["id"]: GameDef.from_dict(g) for g in data.get("games", [])}
    mods = [ModDef.from_dict(m) for m in data.get("mods", []) if m.get("game") in games]
    return Index(games=games, mods=mods, origin=origin, loaders=data.get("loaders", {}))


def load_index(local_override: str | None = None, timeout: float = 6.0) -> Index:
    """Load the index. `local_override` (path) is for developing manifests."""
    if local_override:
        p = Path(local_override)
        if p.is_dir():
            p = p / "index.json"
        return _parse(json.loads(p.read_text(encoding="utf-8")), "local")

    cache_file = paths.cache_dir() / "index.json"
    etag_file = paths.cache_dir() / "index.etag"

    # 1. remote (conditional request, so an unchanged index costs almost nothing)
    try:
        headers = {}
        if cache_file.exists() and etag_file.exists():
            headers["If-None-Match"] = etag_file.read_text().strip()
        r = requests.get(INDEX_URL, headers=headers, timeout=timeout)
        if r.status_code == 304 and cache_file.exists():
            return _parse(json.loads(cache_file.read_text(encoding="utf-8")), "remote")
        r.raise_for_status()
        data = r.json()
        cache_file.write_text(json.dumps(data), encoding="utf-8")
        if r.headers.get("ETag"):
            etag_file.write_text(r.headers["ETag"])
        return _parse(data, "remote")
    except (requests.RequestException, ValueError):
        pass

    # 2. cache
    try:
        return _parse(json.loads(cache_file.read_text(encoding="utf-8")), "cache")
    except (OSError, ValueError):
        pass

    # 3. bundled
    bundled = paths.bundled_manifests_dir() / "index.json"
    return _parse(json.loads(bundled.read_text(encoding="utf-8")), "bundled")
