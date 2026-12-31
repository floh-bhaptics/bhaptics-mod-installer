"""Workaround for games that crash on newer Intel CPUs because of an old OpenSSL version.

OpenSSL 1.0.2 up to 1.0.2k has a bug in its SHA code for CPUs with SHA extensions. Unreal Engine 4.13 to
4.21 shipped it, so games built with those versions can crash. AMD CPUs aren't affected: this OpenSSL
version only looks for the SHA extensions on Intel CPUs.
https://www.intel.com/content/www/us/en/developer/articles/troubleshooting/openssl-sha-crash-bug-requires-application-update.html

The fix is an environment variable that makes OpenSSL ignore the SHA extensions. It is set for the current
user only (HKCU\\Environment, the same as `setx` without /M), which needs no administrator rights.

Per game, the index can say what is known:
    "cpu_crash": "confirmed"    # known to crash -> the installer offers the fix when a mod is installed
    "cpu_crash": "none"         # tested, runs fine -> never mentioned
    (left out)                  # the game files are checked for the old OpenSSL -> only a small hint
"""
from __future__ import annotations

import json
import logging
import mmap
import os
import re
import sys
from pathlib import Path

from . import paths
from .games import DetectedGame

if sys.platform == "win32":
    import winreg
else:
    winreg = None

log = logging.getLogger("bhaptics_installer")

VAR = "OPENSSL_ia32cap"
# leaf 7 EBX bit 29 = SHA. The colon matters: without it, newer OpenSSL versions switch off AVX2 etc. too.
VALUE = ":~0x20000000"

USER_KEY = r"Environment"
SYSTEM_KEY = r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"
CPU_KEY = r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"

# Intel family 6 models WITHOUT SHA extensions (names: Linux, arch/x86/include/asm/intel-family.h).
# Everything newer has them, so CPUs that don't exist yet don't need a change here.
_NO_SHA_MODELS = {
    *range(0x00, 0x18), 0x1D,                                     # up to Core 2
    0x1A, 0x1E, 0x1F, 0x2E, 0x25, 0x2C, 0x2F,                     # Nehalem, Westmere
    0x2A, 0x2D, 0x3A, 0x3E,                                       # Sandy Bridge, Ivy Bridge
    0x3C, 0x3F, 0x45, 0x46, 0x3D, 0x47, 0x4F, 0x56,               # Haswell, Broadwell
    0x4E, 0x5E, 0x55, 0x8E, 0x9E, 0xA5, 0xA6,                     # Skylake to Comet Lake (6th - 10th gen)
    0x1C, 0x26, 0x27, 0x35, 0x36, 0x37, 0x4A, 0x4C, 0x4D, 0x5A, 0x75,  # Atom before Goldmont
    0x57, 0x85,                                                   # Xeon Phi
}

_OLD_OPENSSL = re.compile(rb"OpenSSL 1\.0\.2(?:-beta\d|[a-k])?(?:-fips)?  ?\d")


# --------------------------------------------------------------------------- CPU

def _reg_read(root, key: str, value: str) -> str | None:
    try:
        with winreg.OpenKey(root, key) as k:
            return str(winreg.QueryValueEx(k, value)[0])
    except OSError:
        return None


def has_sha_extensions(vendor: str | None, identifier: str | None) -> bool:
    """`identifier` as in the registry: 'Intel64 Family 6 Model 183 Stepping 1'."""
    m = re.search(r"Family (\d+) Model (\d+)", identifier or "")
    if vendor != "GenuineIntel" or not m:
        return False
    family, model = int(m[1]), int(m[2])
    if family == 6:
        return model not in _NO_SHA_MODELS
    return family > 15  # 15 = Pentium 4; 18 and up = newer than all family 6 CPUs


def cpu_affected() -> bool:
    if winreg is None:
        return False
    if os.environ.get("BHMI_FAKE_INTEL_CPU"):  # to test the feature on any other PC
        return True
    root = winreg.HKEY_LOCAL_MACHINE
    return has_sha_extensions(_reg_read(root, CPU_KEY, "VendorIdentifier"), _reg_read(root, CPU_KEY, "Identifier"))


# --------------------------------------------------------------------------- the variable

def current_value() -> str | None:
    """User or system variable, no matter who set it."""
    if winreg is None:
        return None
    return (_reg_read(winreg.HKEY_CURRENT_USER, USER_KEY, VAR)
            or _reg_read(winreg.HKEY_LOCAL_MACHINE, SYSTEM_KEY, VAR) or None)


def set_by_installer(config: dict) -> bool:
    """Only a value that this installer set itself can be undone here."""
    return bool(winreg and config.get("cpu_fix_set")
                and _reg_read(winreg.HKEY_CURRENT_USER, USER_KEY, VAR) == VALUE)


def _broadcast() -> None:
    """Tell Explorer, so programs started from now on get the change without signing out."""
    try:
        import ctypes
        result = ctypes.c_size_t()
        ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, ctypes.c_wchar_p("Environment"), 0x0002, 5000,
                                                 ctypes.byref(result))
    except Exception:  # noqa: BLE001 - the variable is set, it's just picked up later
        log.exception("Could not announce the changed environment variable")


def apply(config: dict) -> None:
    existing = current_value()
    if existing:  # set by the user or another tool in the meantime - never overwrite it
        log.info("CPU fix: %s is already set to %s, left alone", VAR, existing)
        return
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, USER_KEY, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, VAR, 0, winreg.REG_SZ, VALUE)
    config["cpu_fix_set"] = True
    paths.save_config(config)
    os.environ[VAR] = VALUE  # for games and launchers that this installer starts
    _broadcast()
    log.info("CPU fix: set user variable %s=%s", VAR, VALUE)


def undo(config: dict) -> None:
    if set_by_installer(config):
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, USER_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, VAR)
        os.environ.pop(VAR, None)
        _broadcast()
        log.info("CPU fix: removed user variable %s", VAR)
    config.pop("cpu_fix_set", None)
    paths.save_config(config)


# --------------------------------------------------------------------------- games

def _contains_old_openssl(f: Path) -> bool:
    with open(f, "rb") as fh, mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as mm:
        return _OLD_OPENSSL.search(mm) is not None


def _scan_files(game: DetectedGame) -> list[Path]:
    files = [game.exe] if game.exe else []
    for pattern in ("*/Binaries/Win64/*.exe", "*/Binaries/Win64/libeay32*.dll"):
        files += game.path.glob(pattern)
    return list(dict.fromkeys(files))


def _ships_old_openssl(game: DetectedGame) -> bool:
    """The exe can be a few hundred MB, so the result is remembered until the file changes."""
    cache_file = paths.cache_dir() / "openssl_scan.json"
    try:
        cache = json.loads(cache_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cache = {}
    found = changed = False
    for f in _scan_files(game):
        try:
            st = f.stat()
            stamp = [st.st_size, int(st.st_mtime)]
            hit = cache.get(str(f))
            if not hit or hit[:2] != stamp:
                hit = [*stamp, _contains_old_openssl(f)]
                cache[str(f)] = hit
                changed = True
            found = found or hit[2]
        except (OSError, ValueError) as ex:  # ValueError: empty file
            log.info("CPU fix: could not check %s: %s", f, ex)
    if changed:
        try:
            cache_file.write_text(json.dumps(cache), encoding="utf-8")
        except OSError:
            pass
    return found


def game_risk(game: DetectedGame) -> str | None:
    """"confirmed", "possible" or None. Only call this if the CPU is affected and the fix isn't set."""
    known = game.game.cpu_crash
    if known:
        return "confirmed" if known == "confirmed" else None
    if game.game.engine == "unreal" and _ships_old_openssl(game):
        return "possible"
    return None
