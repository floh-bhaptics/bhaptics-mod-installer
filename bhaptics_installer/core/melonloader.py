"""MelonLoader detection and installation.

Mirrors what LavaGang/MelonLoader.Installer does (MLManager.cs / MLVersion.cs):
version from MelonLoader.dll FileVersion, remove old proxy DLLs before
installing, keep the user folders (Mods, Plugins, UserLibs, UserData).
"""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Callable

from . import net, paths, pe_info, receipt
from .util import clear_readonly, norm_version, retry_on_lock, safe_extract

REPO = "LavaGang/MelonLoader"
PROXY_NAMES = ["version.dll", "winmm.dll", "winhttp.dll"]
EXTRA_FILES = ["NOTICE.txt", "README.txt", "dobby.dll"]
USER_DIRS = ["Mods", "Plugins", "UserLibs", "UserData"]

Progress = Callable[[float, str], None]


def installed_version(game_dir: Path) -> str | None:
    ml = game_dir / "MelonLoader"
    if not ml.is_dir():
        return None
    for rel in ("net6/MelonLoader.dll", "net35/MelonLoader.dll", "MelonLoader.dll", "MelonLoader.ModHandler.dll"):
        p = ml / rel
        if p.exists():
            return norm_version(pe_info.read_file_version(p)) or "unknown"
    return "unknown"


def _asset_prefixes(arch: str) -> tuple[str, ...]:
    return (f"melonloader.{arch}", f"melonloader.windows.{arch}")


def latest(arch: str = "x64") -> net.ReleaseAsset:
    try:
        return net.resolve_github_asset(REPO, asset_prefixes=_asset_prefixes(arch))
    except RuntimeError:
        return net.ReleaseAsset(None, f"https://github.com/{REPO}/releases/latest/download/MelonLoader.{arch}.zip", None)


def _remove_old(game_dir: Path) -> None:
    if (game_dir / "MelonLoader").exists():
        retry_on_lock(lambda: shutil.rmtree(game_dir / "MelonLoader"))
    for name in PROXY_NAMES:
        p = game_dir / name
        if not p.exists():
            continue
        # Never delete a genuine Microsoft DLL that a game ships itself.
        if "Microsoft" in pe_info.read_string_info(p).get("LegalCopyright", ""):
            continue
        clear_readonly(p)
        retry_on_lock(p.unlink)
    for name in EXTRA_FILES:
        (game_dir / name).unlink(missing_ok=True)


def install(game_dir: Path, arch: str, progress: Progress, source: dict | None = None) -> str:
    """`source` is the loader's index entry source; if it is pinned, the build for `arch`
    is downloaded from the pinned URL and checked against its SHA-256."""
    if source and source.get("pinned"):
        assets = net.resolve_source(source)
        if arch not in assets:
            raise RuntimeError(f"The index has no pinned MelonLoader build for {arch}.")
        asset = assets[arch]
    else:
        asset = latest(arch)
    progress(0.0, "Downloading MelonLoader…")
    zip_path = paths.cache_dir() / f"MelonLoader.{arch}.{asset.version or 'latest'}.zip"
    net.download(asset.url, zip_path, lambda f: progress(f * 0.7, "Downloading MelonLoader…"),
                 sha256=asset.sha256)
    if asset.sha256 and pe_info.sha256(zip_path) != asset.sha256:
        zip_path.unlink(missing_ok=True)
        raise RuntimeError("MelonLoader download is corrupted (checksum mismatch). Please try again.")

    progress(0.7, "Removing previous MelonLoader files…")
    _remove_old(game_dir)
    progress(0.75, "Installing MelonLoader…")
    safe_extract(zip_path, game_dir, progress=lambda f: progress(0.75 + f * 0.25, "Installing MelonLoader…"))
    for d in USER_DIRS:
        (game_dir / d).mkdir(exist_ok=True)

    version = installed_version(game_dir)
    receipt.record_loader(game_dir, "melonloader", version)
    return version or "unknown"
