"""Requirements the installer can check but not install itself.

    "prerequisites": [
      { "name": "CircuitLord's Titanfall 2 VR mod", "url": "...",
        "check": { "path_exists": "TF2VR" } },
      { "name": "Python 3.9-3.11", "url": "https://www.python.org/downloads/",
        "check": { "python": ">=3.9,<3.12" } },
      { "name": "RedHook", "url": "..." }            # no check: shown as a hint only
    ]

"optional": true makes a missing prerequisite a warning instead of blocking the install.

Runtime checks (also added automatically, see runtime_prereqs()):
    { "check": { "dotnet": "6", "arch": "x64" } }     # .NET (Core) runtime major version
    { "check": { "vcredist": "x64" } }                # Visual C++ 2015-2022 Redistributable
"""
from __future__ import annotations

import functools
import os
import re
import subprocess
import sys
from pathlib import Path

if sys.platform == "win32":
    import winreg
else:
    winreg = None

DOTNET_URLS = {"x64": "https://aka.ms/dotnet/6.0/dotnet-runtime-win-x64.exe",
               "x86": "https://aka.ms/dotnet/6.0/dotnet-runtime-win-x86.exe"}
VCREDIST_URLS = {"x64": "https://aka.ms/vs/17/release/vc_redist.x64.exe",
                 "x86": "https://aka.ms/vs/17/release/vc_redist.x86.exe"}

from .util import satisfies


@functools.lru_cache(maxsize=1)
def python_on_path() -> str | None:
    try:
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        out = subprocess.run(["python", "--version"], capture_output=True, text=True, timeout=10,
                             creationflags=flags)
        m = re.search(r"(\d+\.\d+\.\d+)", out.stdout + out.stderr)
        return m.group(1) if m else None
    except (OSError, subprocess.SubprocessError):
        return None


@functools.lru_cache(maxsize=8)
def dotnet_runtime_installed(major: str, arch: str = "x64") -> bool | None:
    """Is a .NET runtime (Microsoft.NETCore.App) with this major version installed system-wide?
    None = can't tell (not Windows)."""
    if winreg is None and not os.environ.get("BHMI_FAKE_WINDOWS"):
        return None
    versions: list[str] = []
    if winreg is not None:  # registry written by the official installers
        key = rf"SOFTWARE\dotnet\Setup\InstalledVersions\{arch}\sharedfx\Microsoft.NETCore.App"
        for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key, 0, winreg.KEY_READ | view) as k:
                    i = 0
                    while True:
                        try:
                            versions.append(winreg.EnumValue(k, i)[0])
                        except OSError:
                            break
                        i += 1
            except OSError:
                pass
    pf = os.environ.get("ProgramFiles(x86)" if arch == "x86" else "ProgramW6432",
                        os.environ.get("ProgramFiles", r"C:\Program Files"))
    shared = Path(pf) / "dotnet" / "shared" / "Microsoft.NETCore.App"
    if shared.is_dir():
        versions += [d.name for d in shared.iterdir() if d.is_dir()]
    return any(v.split(".")[0] == str(major) for v in versions)


@functools.lru_cache(maxsize=4)
def vcredist_installed(arch: str = "x64") -> bool | None:
    """Visual C++ 2015-2022 Redistributable (msvcp140.dll, vcruntime140(_1).dll)."""
    if winreg is None and not os.environ.get("BHMI_FAKE_WINDOWS"):
        return None
    if winreg is not None:
        key = rf"SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\{arch}"
        for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key, 0, winreg.KEY_READ | view) as k:
                    if winreg.QueryValueEx(k, "Installed")[0] == 1:
                        return True
            except OSError:
                pass
    # fallback: the DLLs themselves (System32 holds 64-bit, SysWOW64 32-bit DLLs)
    sysdir = Path(os.environ.get("SystemRoot", r"C:\Windows")) / ("SysWOW64" if arch == "x86" else "System32")
    names = ["msvcp140.dll", "vcruntime140.dll"] + (["vcruntime140_1.dll"] if arch == "x64" else [])
    return all((sysdir / n).exists() for n in names)


def runtime_prereqs(il2cpp_melonloader: bool, needs_vcredist: str | None, arch: str) -> list[dict]:
    """Prerequisites that follow from the game/loader/mod files rather than from the manifest."""
    out = []
    if il2cpp_melonloader:
        out.append({"name": f".NET 6 Runtime ({arch})", "url": DOTNET_URLS.get(arch, DOTNET_URLS["x64"]),
                    "optional": True, "check": {"dotnet": "6", "arch": arch},
                    "why": "MelonLoader needs it for this game. If it's missing, MelonLoader tries to install "
                           "it on the first game start (with an admin prompt)."})
    if needs_vcredist:
        out.append({"name": f"Visual C++ Redistributable 2015-2022 ({needs_vcredist})",
                    "url": VCREDIST_URLS.get(needs_vcredist, VCREDIST_URLS["x64"]),
                    "optional": True, "check": {"vcredist": needs_vcredist},
                    "why": "Without it the mod's native DLLs can't load and you won't feel anything."})
    return out


def check(game_dir: Path, prereq: dict) -> bool | None:
    """True = present, False = missing, None = can't be checked (hint only)."""
    c = prereq.get("check")
    if not c:
        return None
    if "path_exists" in c:
        return (game_dir / c["path_exists"]).exists()
    if "any_exists" in c:
        return any((game_dir / p).exists() for p in c["any_exists"])
    if "python" in c:
        return satisfies(python_on_path(), c["python"])
    if "dotnet" in c:
        return dotnet_runtime_installed(str(c["dotnet"]), c.get("arch", "x64"))
    if "vcredist" in c:
        return vcredist_installed(c["vcredist"])
    return None


def missing(game_dir: Path, prereqs: list[dict]) -> list[dict]:
    """Missing prerequisites that block the install."""
    return [p for p in prereqs if not p.get("optional") and check(game_dir, p) is False]


def warnings(game_dir: Path, prereqs: list[dict]) -> list[dict]:
    """Missing prerequisites that don't block the install (shown as a warning with a download link)."""
    return [p for p in prereqs if p.get("optional") and check(game_dir, p) is False]


def clear_cache() -> None:
    """After the user installed something (Refresh button), check again."""
    for f in (python_on_path, dotnet_runtime_installed, vcredist_installed):
        f.cache_clear()


def hints(prereqs: list[dict]) -> list[dict]:
    """Prerequisites without a check - always shown as information."""
    return [p for p in prereqs if not p.get("check")]
