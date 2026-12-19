"""MelonLoader detection and installation.

Mirrors what LavaGang/MelonLoader.Installer does (MLManager.cs / MLVersion.cs):
version from MelonLoader.dll FileVersion, remove old proxy DLLs before
installing, keep the user folders (Mods, Plugins, UserLibs, UserData).
"""
from __future__ import annotations

import logging
import shutil
import zipfile
from pathlib import Path
from typing import Callable

from . import net, paths, pe_info, receipt
from .util import clear_readonly, norm_version, retry_on_lock, safe_extract

REPO = "LavaGang/MelonLoader"
PROXY_NAMES = ["version.dll", "winmm.dll", "winhttp.dll"]
EXTRA_FILES = ["NOTICE.txt", "README.txt", "dobby.dll"]
USER_DIRS = ["Mods", "Plugins", "UserLibs", "UserData"]

Progress = Callable[[float, str], None]
log = logging.getLogger("bhaptics_installer")

# MelonLoader hooks into the game as a proxy DLL. Up to 0.7.3 it shipped as version.dll, but newer
# Windows versions no longer load version.dll from the game folder for some games - winhttp.dll
# still works everywhere (BepInEx uses it). MelonLoader accepts either name, so we rename it.
# Since 0.7.4 the zip already contains winhttp.dll; if the game has another winhttp.dll
# (BepInEx), MelonLoader's is written as version.dll instead of overwriting it.
PROXY_TARGET = "winhttp.dll"
BOTH_LOADERS_WARNING = (
    "This game has both MelonLoader and BepInEx (or another mod using winhttp.dll). They normally "
    "don't belong together, so MelonLoader was left as version.dll - on some Windows versions it "
    "may then not start. You may want to ask the mod's creator which mod loader the game should use.")


def is_ml_proxy(p: Path, game_dir: Path) -> bool:
    """Is this proxy DLL MelonLoader's (not BepInEx's doorstop or a game's own DLL)?"""
    if not p.is_file():
        return False
    info = pe_info.read_string_info(p)
    text = " ".join(str(v) for v in info.values()).lower()
    if "microsoft" in text:
        return False
    if "melonloader" in text or "lava gang" in text:
        return True
    if info:  # some other product (e.g. UnityDoorstop)
        return False
    # MelonLoader 0.6.0's proxy has no version info at all
    if p.name.lower() == "version.dll":
        return (game_dir / "MelonLoader").is_dir()
    return receipt.load(game_dir)["loaders"].get("melonloader", {}).get("proxy") == p.name


def check_proxy(game_dir: Path) -> list[str]:
    """Move MelonLoader's proxy to winhttp.dll if possible. Returns warnings for the user."""
    if not (game_dir / "MelonLoader").is_dir():
        return []
    v, w = game_dir / "version.dll", game_dir / PROXY_TARGET
    if w.exists():
        if is_ml_proxy(w, game_dir):
            return []
        log.warning("%s: winhttp.dll is not MelonLoader's (BepInEx?) - keeping MelonLoader as version.dll", game_dir)
        return [BOTH_LOADERS_WARNING]
    if is_ml_proxy(v, game_dir):
        clear_readonly(v)
        retry_on_lock(lambda: v.rename(w))
        data = receipt.load(game_dir)
        data["loaders"].setdefault("melonloader", {})["proxy"] = PROXY_TARGET
        receipt.save(game_dir, data)
        log.info("%s: MelonLoader proxy renamed version.dll -> winhttp.dll", game_dir)
    return []


def release_winhttp(game_dir: Path) -> None:
    """Before another loader (BepInEx) is installed: give winhttp.dll back, MelonLoader goes
    back to version.dll - otherwise the other loader would overwrite it."""
    w, v = game_dir / PROXY_TARGET, game_dir / "version.dll"
    if is_ml_proxy(w, game_dir) and not v.exists():
        retry_on_lock(lambda: w.rename(v))
        data = receipt.load(game_dir)
        data["loaders"].setdefault("melonloader", {}).pop("proxy", None)
        receipt.save(game_dir, data)
        log.info("%s: MelonLoader proxy moved back to version.dll for another mod loader", game_dir)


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
        # winhttp.dll may well be BepInEx's - only remove it if it is MelonLoader's own
        if name == PROXY_TARGET and not is_ml_proxy(p, game_dir):
            continue
        clear_readonly(p)
        retry_on_lock(p.unlink)
    for name in EXTRA_FILES:
        (game_dir / name).unlink(missing_ok=True)


def _zip_proxy(zip_path: Path) -> str | None:
    """Name of the winhttp.dll entry at the top level of a MelonLoader zip (0.7.4+), if any."""
    with zipfile.ZipFile(zip_path) as z:
        for n in z.namelist():
            if n.replace("\\", "/").lower() == PROXY_TARGET:
                return n
    return None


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
    _remove_old(game_dir)  # keeps a winhttp.dll that isn't MelonLoader's
    progress(0.75, "Installing MelonLoader…")
    foreign = (game_dir / PROXY_TARGET).exists()
    zip_proxy = _zip_proxy(zip_path) if foreign else None
    safe_extract(zip_path, game_dir, exclude=[zip_proxy] if zip_proxy else None,
                 progress=lambda f: progress(0.75 + f * 0.25, "Installing MelonLoader…"))
    if zip_proxy:  # don't overwrite BepInEx's winhttp.dll - MelonLoader also loads as version.dll
        log.warning("%s: winhttp.dll is not MelonLoader's (BepInEx?) - installing MelonLoader as version.dll",
                    game_dir)
        with zipfile.ZipFile(zip_path) as z:
            (game_dir / "version.dll").write_bytes(z.read(zip_proxy))
    for d in USER_DIRS:
        (game_dir / d).mkdir(exist_ok=True)

    version = installed_version(game_dir)
    receipt.record_loader(game_dir, "melonloader", version)
    return version or "unknown"