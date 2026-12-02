"""Mod loaders (MelonLoader, BepInEx, UE4SS, ...).

MelonLoader has its own code (melonloader.py) because of architecture
selection and proxy-DLL cleanup. Every other loader is described as data in
the index ("loaders" section), so adding e.g. another BepInEx flavour needs
no new installer build:

    "bepinex5": {
      "name": "BepInEx 5",
      "source": { "type": "github_release", "repo": "BepInEx/BepInEx",
                  "asset_pattern": "BepInEx_win_x64_5.*.zip",
                  "fallback_url": "...", "fallback_version": "5.4.23.6" },
      "detect": "BepInEx/core/BepInEx.dll",     # relative to the loader's base folder
      "version_from": "file_version",            # or "changelog" or omitted
      "keep": ["Mods/mods.txt"]                  # existing files never overwritten
    }

A mod's requirement says where the loader lives (default: game folder):
    { "loader": "ue4ss", "version": "==3.0.1", "path": "BHM/Binaries/Win64" }
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Callable

from . import melonloader, net, paths, pe_info, receipt
from .util import norm_version, safe_extract

Progress = Callable[[float, str], None]


class Loader:
    def __init__(self, loader_id: str, d: dict):
        self.id = loader_id
        self.d = d
        self.name = d.get("name", loader_id)

    # -- version -------------------------------------------------------------
    def installed_version(self, base: Path, game_dir: Path | None = None) -> str | None:
        detect = self.d.get("detect")
        if not detect or not (base / detect).exists():
            return None
        if game_dir is not None:  # version we recorded when we installed it ourselves
            rec = receipt.load(game_dir)["loaders"].get(self.id)
            if rec and rec.get("version"):
                return rec["version"]
        how = self.d.get("version_from")
        if how == "file_version":
            return norm_version(pe_info.read_file_version(base / detect)) or "unknown"
        if how == "changelog":
            try:
                first = (base / "Changelog.md").read_text(encoding="utf-8", errors="replace").splitlines()[0]
                m = re.search(r"\d+(\.\d+)+", first)
                return m.group(0) if m else "unknown"
            except (OSError, IndexError):
                return "unknown"
        return "unknown"

    # -- install ---------------------------------------------------------------
    def install(self, base: Path, arch: str, progress: Progress, game_dir: Path | None = None) -> str:
        asset = net.resolve_source(self.d["source"])["main"]
        progress(0.0, f"Downloading {self.name}…")
        zip_path = paths.cache_dir() / f"loader-{self.id}-{asset.version or 'latest'}.zip"
        net.download(asset.url, zip_path, lambda f: progress(f * 0.7, f"Downloading {self.name}…"),
                     sha256=asset.sha256)
        if asset.sha256 and pe_info.sha256(zip_path) != asset.sha256:
            zip_path.unlink(missing_ok=True)
            raise RuntimeError(f"{self.name} download is corrupted (checksum mismatch). Please try again.")
        progress(0.75, f"Installing {self.name}…")
        base.mkdir(parents=True, exist_ok=True)
        safe_extract(zip_path, base, skip_existing=self.d.get("keep", []),
                     progress=lambda f: progress(0.75 + f * 0.25, f"Installing {self.name}…"))
        version = norm_version(asset.version)
        if game_dir is not None:
            receipt.record_loader(game_dir, self.id, version)
        return version or self.installed_version(base) or "unknown"


class MelonLoaderLoader(Loader):
    def installed_version(self, base: Path, game_dir: Path | None = None) -> str | None:
        return melonloader.installed_version(base)

    def install(self, base: Path, arch: str, progress: Progress, game_dir: Path | None = None) -> str:
        return melonloader.install(base, arch, progress, self.d.get("source"))


def get_loader(loader_id: str, definitions: dict[str, dict]) -> Loader:
    d = definitions.get(loader_id)
    if loader_id == "melonloader" or (d and d.get("type") == "melonloader"):
        return MelonLoaderLoader("melonloader", d or {"name": "MelonLoader"})
    if d is None:
        raise RuntimeError(f"Unknown mod loader '{loader_id}' - please update the installer.")
    return Loader(loader_id, d)
