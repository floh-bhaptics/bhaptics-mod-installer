from __future__ import annotations

import fnmatch
import os
import stat
import time
import zipfile
from pathlib import Path, PurePosixPath
from typing import Callable

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import InvalidVersion, Version


def norm_version(v: str | None) -> str | None:
    """'0.7.3.0' -> '0.7.3', 'v1.2' -> '1.2'."""
    if not v:
        return None
    v = v.strip().lstrip("vV").split("+", 1)[0]
    parts = v.split(".")
    while len(parts) > 3 and parts[-1] == "0":
        parts.pop()
    return ".".join(parts)


def parse_version(v: str | None) -> Version | None:
    try:
        return Version(norm_version(v) or "")
    except InvalidVersion:
        return None


def is_newer(latest: str | None, installed: str | None) -> bool:
    a, b = parse_version(latest), parse_version(installed)
    if a is None or b is None:
        return False
    return a > b


def satisfies(version: str | None, spec: str | None) -> bool:
    if not spec:
        return version is not None
    v = parse_version(version)
    if v is None:
        return False
    try:
        return v in SpecifierSet(spec)
    except InvalidSpecifier:
        return True


def safe_extract(zip_path: Path, dest: Path, include: list[str] | None = None,
                 exclude: list[str] | None = None, strip_root: bool = False, flatten: bool = False,
                 skip_existing: list[str] | None = None, keep_existing: bool = False,
                 kept: list[Path] | None = None, created_dirs: set[Path] | None = None,
                 before_write: Callable[[Path], None] | None = None,
                 progress: Callable[[float], None] | None = None) -> list[Path]:
    """Extract a zip, refusing entries that would escape `dest` (zip slip). Returns written files.

    include/exclude: glob patterns on the path inside the archive (after strip_root)
    flatten:         drop folders, put every file directly into dest
    skip_existing:   relative target paths that are never overwritten (user config files)
    keep_existing:   never overwrite any existing file (for config files the user may have edited);
                     skipped files are appended to `kept`
    before_write:    called with each target path before it is written (used for backups)
    """
    dest = dest.resolve()
    keep = {k.replace("\\", "/").lower() for k in (skip_existing or [])}
    written: list[Path] = []
    with zipfile.ZipFile(zip_path) as z:
        members = [m for m in z.infolist() if not m.is_dir() and not m.filename.endswith(("/", "\\"))]
        for i, m in enumerate(members):
            parts = PurePosixPath(m.filename.replace("\\", "/")).parts
            if strip_root and len(parts) > 1:
                parts = parts[1:]
            rel = "/".join(parts)
            if include and not any(fnmatch.fnmatch(rel, pat) for pat in include):
                continue
            if exclude and any(fnmatch.fnmatch(rel, pat) for pat in exclude):
                continue
            if flatten:
                rel = parts[-1]
            target = (dest / rel).resolve()
            if dest not in target.parents and target != dest:
                raise RuntimeError(f"Refusing unsafe path in archive: {m.filename}")
            if target.exists() and (keep_existing or rel.lower() in keep):
                if kept is not None:
                    kept.append(target)
                continue
            make_dirs(target.parent, created_dirs)
            if before_write:
                before_write(target)
            with z.open(m) as src:
                write_file(target, src)
            written.append(target)
            if progress:
                progress((i + 1) / len(members))
    return written


def satisfies_loader(version: str | None, spec: str | None) -> bool:
    """Like satisfies(), but a loader of unknown version (installed by hand) is accepted
    rather than overwritten."""
    if version == "unknown":
        return True
    return satisfies(version, spec)


def make_dirs(d: Path, created: set[Path] | None = None) -> None:
    """mkdir -p that remembers which folders it actually created (so uninstall only removes those)."""
    missing = []
    p = d
    while not p.exists():
        missing.append(p)
        p = p.parent
    d.mkdir(parents=True, exist_ok=True)
    if created is not None:
        created.update(missing)


def retry_on_lock(fn, attempts: int = 6, delay: float = 0.5):
    """Run fn(); on PermissionError wait and retry. Antivirus scanners often hold freshly
    written DLLs/ZIPs open for a moment, which makes Windows deny access briefly."""
    for i in range(attempts):
        try:
            return fn()
        except PermissionError:
            if i == attempts - 1:
                raise
            time.sleep(delay * (i + 1))


def clear_readonly(path: Path) -> None:
    try:
        if path.exists() and not os.access(path, os.W_OK):
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
    except OSError:
        pass


def write_file(target: Path, src) -> None:
    """Write a stream to target, coping with read-only files and short-lived locks."""
    clear_readonly(target)
    data = src.read()
    def _write():
        with open(target, "wb") as out:
            out.write(data)
    retry_on_lock(_write)
