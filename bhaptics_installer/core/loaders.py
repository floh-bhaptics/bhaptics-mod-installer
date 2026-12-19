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

DOORSTOP_INI = "doorstop_config.ini"


def _ini_value(ini: str, section: str, key: str) -> str | None:
    """Value of `key` in [section] of an ini text (case-insensitive), or None."""
    current = None
    for raw in ini.splitlines():
        line = raw.strip()
        if not line or line[0] in ";#":
            continue
        if line.startswith("[") and line.endswith("]"):
            current = line[1:-1].strip().lower()
        elif current == section.lower() and "=" in line:
            k, v = line.split("=", 1)
            if k.strip().lower() == key.lower():
                return v.strip().strip('"')
    return None


def doorstop_problem(base: Path) -> str | None:
    """A doorstop_config.ini that keeps BepInEx from starting, silently.

    1. Doorstop 4 proxy DLL next to a Doorstop 3 config. BepInEx 5.4.23+ and 6 ship Doorstop 4
       (".doorstop_version" = 4.x), which reads [General] target_assembly. The Doorstop 3 config
       of BepInEx <= 5.4.22 uses [UnityDoorstop] targetAssembly - Doorstop 4 then looks for
       "Doorstop.dll", doesn't find it and disables itself: no console, no log, no mods. The old
       config alone is fine (it belongs to an old, working BepInEx), so check both files.
    2. The config points to a target assembly that doesn't exist, e.g. the BepInEx 5 config left
       behind after switching the game to BepInEx 6 (or the other way round).
    A config the user switched off on purpose (enabled = false) is left alone.
    """
    try:
        ini = (base / DOORSTOP_INI).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    try:
        version = (base / ".doorstop_version").read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        version = ""
    if version.startswith("4") and re.search(r"^\s*\[UnityDoorstop\]", ini, re.M | re.I):
        return ("doorstop_config.ini is from an older BepInEx and doesn't match the installed one, "
                "so BepInEx doesn't start")
    if version.startswith("4"):
        section, key = "General", "target_assembly"
    else:
        section, key = "UnityDoorstop", "targetAssembly"
    if (_ini_value(ini, section, "enabled") or "true").lower() == "false":
        return None
    target = _ini_value(ini, section, key)
    if not target or "%" in target:  # missing key or environment variables: don't guess
        return None
    t = Path(target.replace("\\", "/"))
    if not t.is_absolute() and not (base / t).is_file():
        return (f"doorstop_config.ini points to {target}, which doesn't exist (left over from another "
                "BepInEx version?), so BepInEx doesn't start")
    return None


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

    # -- health ----------------------------------------------------------------
    def problem(self, base: Path) -> str | None:
        """Something that keeps an installed loader from starting, even though its version is fine."""
        return doorstop_problem(base)

    def fix_before_reinstall(self, base: Path) -> None:
        """Remove files that a reinstall must replace even if the index lists them under "keep"."""
        if doorstop_problem(base):
            (base / DOORSTOP_INI).unlink(missing_ok=True)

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
    def problem(self, base: Path) -> str | None:
        return None

    def fix_before_reinstall(self, base: Path) -> None:
        pass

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