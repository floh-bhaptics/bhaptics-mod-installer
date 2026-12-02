"""Find installed games in Steam and Meta (Oculus) libraries.

Detection approach borrowed from LavaGang/MelonLoader.Installer
(GameLaunchers/SteamLauncher.cs and MetaLauncher.cs).
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

import vdf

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
    except (OSError, SyntaxError, ValueError, AttributeError):
        pass
    return libs


def scan_steam() -> list[InstallCandidate]:
    root = steam_root()
    if not root:
        return []
    found = []
    for lib in _steam_libraries(root):
        steamapps = lib / "steamapps"
        for acf in steamapps.glob("appmanifest_*.acf"):
            try:
                app = vdf.loads(acf.read_text(encoding="utf-8", errors="replace")).get("AppState", {})
            except (OSError, SyntaxError, ValueError):
                continue
            appid, name, installdir = app.get("appid"), app.get("name"), app.get("installdir")
            if not (appid and installdir):
                continue
            game_dir = steamapps / "common" / installdir
            if game_dir.is_dir():
                found.append(InstallCandidate(game_dir, "steam", str(appid), name))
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
