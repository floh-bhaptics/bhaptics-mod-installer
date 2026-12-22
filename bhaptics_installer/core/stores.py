"""Find installed games in Steam and Meta (Oculus) libraries.

Detection approach borrowed from LavaGang/MelonLoader.Installer
(GameLaunchers/SteamLauncher.cs and MetaLauncher.cs).
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

import logging
import re

import vdf

log = logging.getLogger("bhaptics_installer")

if sys.platform == "win32":
    import winreg
else:  # keeps the module importable for testing on Linux
    winreg = None


@dataclass
class InstallCandidate:
    path: Path
    store: str               # "steam" | "meta" | "manual"
    store_id: str | None     # Steam app id / Meta canonical folder name
    name: str | None = None  # display name from the store, if known


# --------------------------------------------------------------------------- Steam

def _reg_value(root, key: str, value: str) -> str | None:
    if winreg is None:
        return None
    try:
        with winreg.OpenKey(root, key) as k:
            return str(winreg.QueryValueEx(k, value)[0])
    except OSError:
        return None


def steam_root() -> Path | None:
    override = os.environ.get("BHMI_STEAM_PATH")
    candidates: list[str | None] = [override]
    if winreg is not None:
        candidates += [
            _reg_value(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
            _reg_value(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
            _reg_value(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath"),
            r"C:\Program Files (x86)\Steam",
        ]
    else:
        candidates += [str(Path.home() / ".steam" / "steam"), str(Path.home() / ".local/share/Steam")]
    for c in candidates:
        if c and Path(c).is_dir():
            return Path(c)
    return None


def _steam_libraries(root: Path) -> list[Path]:
    libs = [root]
    lf = root / "steamapps" / "libraryfolders.vdf"
    if not lf.exists():
        lf = root / "config" / "libraryfolders.vdf"
    try:
        data = vdf.loads(lf.read_text(encoding="utf-8", errors="replace"))
        folders = data.get("libraryfolders") or data.get("LibraryFolders") or {}
        for v in folders.values():
            p = v.get("path") if isinstance(v, dict) else v  # new vs. very old format
            if p and Path(p).is_dir() and Path(p) not in libs:
                libs.append(Path(p))
    except (OSError, SyntaxError, ValueError, AttributeError) as ex:
        log.warning("Steam: could not read %s: %s", lf, ex)
    return libs


def _read_acf(acf: Path) -> dict:
    """AppState of an appmanifest. Falls back to a plain regex if the VDF parser chokes."""
    text = acf.read_text(encoding="utf-8-sig", errors="replace")
    try:
        app = vdf.loads(text).get("AppState")
        if isinstance(app, dict) and app.get("appid"):
            return app
        log.warning("Steam: %s has no AppState/appid", acf.name)
    except (SyntaxError, ValueError, KeyError, TypeError) as ex:
        log.warning("Steam: could not parse %s (%s), falling back to a simple scan", acf.name, ex)
    app = {}
    for key in ("appid", "name", "installdir"):
        m = re.search(r'^\s*"' + key + r'"\s+"([^"]*)"', text, re.M | re.I)
        if m:
            app[key] = m.group(1)
    return app


def scan_steam() -> list[InstallCandidate]:
    root = steam_root()
    if not root:
        return []
    found = []
    libs = _steam_libraries(root)
    log.info("Steam root %s, libraries: %s", root, ", ".join(map(str, libs)))
    for lib in libs:
        steamapps = lib / "steamapps"
        n = 0
        for acf in steamapps.glob("appmanifest_*.acf"):
            n += 1
            try:
                app = _read_acf(acf)
            except OSError as ex:
                log.warning("Steam: could not read %s: %s", acf, ex)
                continue
            appid, name, installdir = app.get("appid"), app.get("name"), app.get("installdir")
            if not (appid and installdir):
                log.warning("Steam: %s without appid/installdir", acf)
                continue
            game_dir = steamapps / "common" / installdir
            if game_dir.is_dir():
                found.append(InstallCandidate(game_dir, "steam", str(appid), name))
            else:
                log.info("Steam: %s (%s) - folder %s not found", name, appid, game_dir)
        log.info("Steam: %d app manifests in %s", n, steamapps)
    return found


def steam_library_image(appid: str) -> Path | None:
    """Local Steam library-cache header image (wide thumbnail) for an app."""
    root = steam_root()
    if not root:
        return None
    cache = root / "appcache" / "librarycache"
    # Newer Steam: librarycache/<appid>/header.jpg (sometimes nested in a hash folder)
    d = cache / str(appid)
    if d.is_dir():
        for pattern in ("header.jpg", "*/header.jpg", "library_header.jpg", "*/library_header.jpg"):
            hit = next(d.glob(pattern), None)
            if hit:
                return hit
    # Older Steam: librarycache/<appid>_header.jpg
    old = cache / f"{appid}_header.jpg"
    return old if old.exists() else None


def steam_cdn_header_url(appid: str) -> str:
    return f"https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/header.jpg"


# --------------------------------------------------------------------------- Meta / Oculus

def _meta_library_roots() -> list[Path]:
    roots: list[Path] = []
    override = os.environ.get("BHMI_META_LIBRARY")
    if override:
        roots.append(Path(override))
    if winreg is not None:
        base = r"Software\Oculus VR, LLC\Oculus\Libraries"
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, base) as k:
                i = 0
                while True:
                    try:
                        sub = winreg.EnumKey(k, i)
                    except OSError:
                        break
                    i += 1
                    # OriginalPath is the readable drive path; Path is a \\?\Volume{...} path
                    p = _reg_value(winreg.HKEY_CURRENT_USER, f"{base}\\{sub}", "OriginalPath")
                    if p and Path(p).is_dir():
                        roots.append(Path(p))
        except OSError:
            pass
        default = Path(r"C:\Program Files\Oculus")
        if default.is_dir() and default not in roots:
            roots.append(default)
    return roots


def _meta_base_dirs() -> list[Path]:
    """Install folder(s) of the Meta PC app (where CoreData lives - not the game libraries)."""
    cands = [os.environ.get("BHMI_META_LIBRARY"), os.environ.get("OculusBase")]
    if winreg is not None:
        cands += [_reg_value(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Oculus VR, LLC\Oculus", "Base"),
                  _reg_value(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Oculus VR, LLC\Oculus", "Base")]
        cands.append(r"C:\Program Files\Oculus")
    out: list[Path] = []
    for c in cands:
        if c and Path(c).is_dir() and Path(c) not in out:
            out.append(Path(c))
    return out


def meta_cover_image(canonical: str) -> Path | None:
    """Store artwork the Meta PC app keeps for installed games (16:9 landscape cover, 360 px wide)."""
    for base in _meta_base_dirs():
        d = base / "CoreData" / "Software" / "StoreAssets" / f"{canonical}_assets"
        for name in ("cover_landscape_image.jpg", "cover_landscape_image_large.png"):
            if (d / name).is_file():
                return d / name
    return None


def scan_meta() -> list[InstallCandidate]:
    found = []
    for root in _meta_library_roots():
        software = root / "Software"
        if not software.is_dir():
            continue
        for d in software.iterdir():
            if d.is_dir() and d.name.lower() != "manifests":
                found.append(InstallCandidate(d, "meta", d.name, None))
    return found


# --------------------------------------------------------------------------- all

def scan_all(manual_paths: list[str] | None = None) -> list[InstallCandidate]:
    found = scan_steam() + scan_meta()
    for p in manual_paths or []:
        if Path(p).is_dir():
            found.append(InstallCandidate(Path(p), "manual", None, None))
    return found