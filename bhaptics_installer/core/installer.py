"""Mod status detection and the generic install engine.

Status detection order (first hit wins):
  1. our receipt in the game folder      -> exact version + file hashes
  2. version embedded in the mod DLL     -> MelonInfo attribute (manual installs)
  3. otherwise: not installed
"""
from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import melonloader, net, paths, pe_info, receipt
from .games import DetectedGame
from .manifests import ModDef
from .util import is_newer, norm_version, safe_extract, satisfies

Progress = Callable[[float, str], None]

LOADERS = {"melonloader": melonloader}


# =========================================================================== status

@dataclass
class ModStatus:
    state: str                    # not_installed | installed | update | modified | unsupported
    installed_version: str | None
    latest_version: str | None
    detected_via: str | None      # receipt | dll | None
    loader_name: str | None
    loader_version: str | None
    loader_ok: bool


def loader_requirement(mod: ModDef) -> tuple[str | None, str | None]:
    for req in mod.raw.get("requires", []):
        if "loader" in req:
            return req["loader"], req.get("version")
    return None, None


def latest_version(mod: ModDef) -> str | None:
    src = mod.raw.get("source", {})
    if src.get("type") == "github_release":
        try:
            return norm_version(net.resolve_github_asset(src["repo"], src.get("asset")).version)
        except RuntimeError:
            return None
    return norm_version(src.get("version"))


def mod_status(game: DetectedGame, mod: ModDef, latest: str | None) -> ModStatus:
    loader_name, loader_spec = loader_requirement(mod)
    loader_version = LOADERS[loader_name].installed_version(game.path) if loader_name in LOADERS else None
    loader_ok = loader_name is None or satisfies(loader_version, loader_spec)

    def status(state, installed=None, via=None):
        return ModStatus(state, installed, latest, via, loader_name, loader_version, loader_ok)

    if not mod.supported:
        return status("unsupported")

    entry = receipt.load(game.path)["mods"].get(mod.id)
    if entry:
        files = entry.get("files", {})
        missing = [f for f in files if not (game.path / f).exists()]
        if files and len(missing) == len(files):
            receipt.remove_mod(game.path, mod.id)          # deleted by hand / game reinstall
        else:
            changed = missing or [f for f, h in files.items() if h and pe_info.sha256(game.path / f) != h]
            installed = entry.get("version")
            if changed:
                return status("modified", installed, "receipt")
            if is_newer(latest, installed):
                return status("update", installed, "receipt")
            return status("installed", installed, "receipt")

    dll_rel = mod.raw.get("detect", {}).get("melon_dll")
    if dll_rel and (game.path / dll_rel).exists():
        info = pe_info.read_melon_info(game.path / dll_rel) or {}
        installed = norm_version(info.get("version")) or pe_info.read_file_version(game.path / dll_rel)
        state = "update" if is_newer(latest, installed) else "installed"
        return status(state, installed, "dll")

    return status("not_installed")


# =========================================================================== install

def _rel(game_dir: Path, p: Path) -> str:
    return p.resolve().relative_to(game_dir.resolve()).as_posix()


def _target_dir(game_dir: Path, to: str) -> Path:
    t = (game_dir / to).resolve()
    if game_dir.resolve() not in t.parents and t != game_dir.resolve():
        raise RuntimeError(f"Manifest target escapes the game folder: {to}")
    return t


def install_mod(game: DetectedGame, mod: ModDef, progress: Progress) -> str:
    if not mod.supported:
        raise RuntimeError("This mod needs a newer version of the installer.")
    gd = game.path

    # 1. loader requirement
    loader_name, loader_spec = loader_requirement(mod)
    if loader_name:
        loader = LOADERS.get(loader_name)
        if loader is None:
            raise RuntimeError(f"Unknown mod loader '{loader_name}' - please update the installer.")
        current = loader.installed_version(gd)
        if not satisfies(current, loader_spec):
            loader.install(gd, game.arch, lambda f, msg: progress(f * 0.5, msg))
            current = loader.installed_version(gd)
            if not satisfies(current, loader_spec):
                raise RuntimeError(f"Installed {loader_name} {current}, but this mod needs {loader_spec}.")
    base = 0.5 if loader_name else 0.0
    scale = 1.0 - base

    # 2. download the mod
    src = mod.raw.get("source", {})
    if src.get("type") != "github_release":
        raise RuntimeError(f"Unsupported source type: {src.get('type')}")
    asset = net.resolve_github_asset(src["repo"], src.get("asset"))
    dl_name = src.get("asset") or Path(asset.url).name
    archive = paths.cache_dir() / f"{mod.id}-{asset.version or 'latest'}-{dl_name}"
    progress(base, f"Downloading {mod.name}…")
    net.download(asset.url, archive, lambda f: progress(base + f * scale * 0.6, f"Downloading {mod.name}…"))
    if asset.sha256 and pe_info.sha256(archive) != asset.sha256:
        archive.unlink(missing_ok=True)
        raise RuntimeError("Download is corrupted (checksum mismatch). Please try again.")

    # 3. run steps
    progress(base + scale * 0.6, f"Installing {mod.name}…")
    written: list[Path] = []
    for step in mod.raw.get("steps", []):
        action = step.get("action")
        if action == "extract":
            written += safe_extract(archive, _target_dir(gd, step.get("to", ".")),
                                    include=step.get("include"), strip_root=step.get("strip_root", False))
        elif action == "copy":
            target = _target_dir(gd, step["to"]) / step.get("name", dl_name)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(archive, target)
            written.append(target)
        elif action == "mkdir":
            _target_dir(gd, step["path"]).mkdir(parents=True, exist_ok=True)
        else:
            raise RuntimeError(f"Unknown install step '{action}' - please update the installer.")

    # 4. remove files from the previous version that the new one no longer ships
    new_files = {_rel(gd, p) for p in written}
    old_files = receipt.load(gd)["mods"].get(mod.id, {}).get("files", {})
    for rel in set(old_files) - new_files:
        (gd / rel).unlink(missing_ok=True)

    # 5. receipt (version from the release tag, or from the DLL if the API was unavailable)
    #    The release tag is what we compare against for updates; the DLL's own MelonInfo
    #    version is stored next to it, which helps spot releases where the two disagree.
    dll_rel = mod.raw.get("detect", {}).get("melon_dll")
    dll_version = None
    if dll_rel and (gd / dll_rel).exists():
        dll_version = norm_version((pe_info.read_melon_info(gd / dll_rel) or {}).get("version"))
    version = norm_version(asset.version) or dll_version
    receipt.record_mod(gd, mod.id, version, {_rel(gd, p): pe_info.sha256(p) for p in written},
                       dll_version=dll_version)
    progress(1.0, f"{mod.name} installed")
    return version or "unknown"


def uninstall_mod(game: DetectedGame, mod: ModDef) -> None:
    gd = game.path
    entry = receipt.load(gd)["mods"].get(mod.id)
    if entry:
        for rel in entry.get("files", {}):
            (gd / rel).unlink(missing_ok=True)
        receipt.remove_mod(gd, mod.id)
        return
    # Manually installed: we only know the main DLL for sure.
    dll_rel = mod.raw.get("detect", {}).get("melon_dll")
    if dll_rel:
        (gd / dll_rel).unlink(missing_ok=True)
