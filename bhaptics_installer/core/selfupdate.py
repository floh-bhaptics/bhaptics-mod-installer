"""Self-update of the packaged installer exe.

The newest release is announced in the signed mod list ("installer": {version, url, sha256, size}),
so an update can only come from whoever holds the signing key, and the download is hash-checked.

Windows does not let a running exe be overwritten or deleted, but it may be renamed. So:
    1. download   <dir>/bHapticsModInstaller.exe.new   (hash-checked)
    2. rename     running exe -> <name>.old            (allowed while it runs)
    3. rename     .new -> original name                (on failure: rename .old back)
    4. start the new exe, close this one; the new one deletes the .old on its next start.
"""
from __future__ import annotations

import hashlib
import logging
import os
import subprocess
import sys
from pathlib import Path
from typing import Callable

from .. import __version__
from . import net
from .util import is_newer, retry_on_lock

log = logging.getLogger("bhaptics_installer")


def current_exe() -> Path | None:
    """The packaged exe (PyInstaller / flet pack), or None when running from source."""
    if getattr(sys, "frozen", False) and sys.platform == "win32":
        return Path(sys.executable).resolve()
    return None


def available(index) -> dict | None:
    """The announced installer release if it is newer than this one - only from a signed list."""
    info = getattr(index, "installer", None)
    if not info or not index.signed:
        return None
    if not all(info.get(k) for k in ("version", "url", "sha256")):
        return None
    return info if is_newer(str(info["version"]), __version__) else None


def can_replace_self() -> bool:
    exe = current_exe()
    if not exe:
        return False
    try:  # can we create (and rename) files next to the exe?
        probe = exe.with_name(f".bhmi-write-test-{os.getpid()}")
        probe.write_bytes(b"")
        probe.unlink()
        return True
    except OSError:
        return False


def cleanup_old() -> None:
    """Called at start: remove what an earlier self-update left behind."""
    exe = current_exe()
    if not exe:
        return
    for leftover in (exe.with_name(exe.name + ".old"), exe.with_name(exe.name + ".new")):
        if leftover.exists():
            try:
                retry_on_lock(leftover.unlink, attempts=10)
                log.info("Removed %s from the last update", leftover.name)
            except OSError as ex:  # the old process may still be shutting down - next start then
                log.info("Could not remove %s yet: %s", leftover.name, ex)


def apply(info: dict, progress: Callable[[float], None] | None = None) -> Path:
    """Download and swap in the new exe. Returns its path. Raises on any problem - the running exe
    is then left in place (renamed back if needed)."""
    exe = current_exe()
    if not exe:
        raise RuntimeError("Only the packaged installer can update itself.")
    new = exe.with_name(exe.name + ".new")
    old = exe.with_name(exe.name + ".old")
    net.download(info["url"], new, progress)
    digest = hashlib.sha256(new.read_bytes()).hexdigest()
    if digest != str(info["sha256"]).lower():
        new.unlink(missing_ok=True)
        raise RuntimeError("The downloaded installer does not match the checksum in the signed mod list.")
    if old.exists():
        retry_on_lock(old.unlink)
    retry_on_lock(lambda: exe.rename(old))
    try:
        retry_on_lock(lambda: new.rename(exe))
    except Exception:
        retry_on_lock(lambda: old.rename(exe))  # put the running version back
        raise
    log.info("Installer updated %s -> %s", __version__, info["version"])
    return exe


def restart(exe: Path) -> None:
    """Start the (new) exe as an independent process."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("_PYI", "_MEI"))}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"  # a fresh onefile instance, not a child of this one
    flags = 0
    if sys.platform == "win32":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([str(exe)], cwd=str(exe.parent), env=env, creationflags=flags, close_fds=True)
