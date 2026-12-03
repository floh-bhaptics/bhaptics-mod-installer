"""Per-game install receipt: what we installed, which version, and which files.

Stored in the game folder so it survives reinstalling the installer and is
easy to inspect when helping someone with support.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

RECEIPT_NAME = "bhaptics-installer.json"
RECEIPT_SCHEMA = 1


def _path(game_dir: Path) -> Path:
    return game_dir / RECEIPT_NAME


def load(game_dir: Path) -> dict:
    try:
        data = json.loads(_path(game_dir).read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("mods", {})
            data.setdefault("loaders", {})
            return data
    except (OSError, ValueError):
        pass
    return {"schema": RECEIPT_SCHEMA, "mods": {}, "loaders": {}}


def save(game_dir: Path, data: dict) -> None:
    data["schema"] = RECEIPT_SCHEMA
    _path(game_dir).write_text(json.dumps(data, indent=2), encoding="utf-8")


def record_mod(game_dir: Path, mod_id: str, version: str | None, files: dict[str, str],
               dll_version: str | None = None, lines: list[dict] | None = None, dirs: list[str] | None = None,
               backups: list[str] | None = None) -> None:
    data = load(game_dir)
    data["mods"][mod_id] = {
        "version": version,          # release tag
        "dll_version": dll_version,  # MelonInfo version inside the DLL
        "installed_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "files": files,  # relative path -> sha256
        "lines": lines or [],
        "dirs": dirs or [],
        "backups": backups or [],  # files that existed before and were overwritten (restored on uninstall)    # folders created by the install, removed on uninstall if empty  # lines added to text files (e.g. UE4SS mods.txt), removed on uninstall
    }
    save(game_dir, data)


def remove_mod(game_dir: Path, mod_id: str) -> None:
    data = load(game_dir)
    data["mods"].pop(mod_id, None)
    save(game_dir, data)


def record_loader(game_dir: Path, loader: str, version: str | None) -> None:
    data = load(game_dir)
    data["loaders"][loader] = {"version": version, "installed_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    save(game_dir, data)
