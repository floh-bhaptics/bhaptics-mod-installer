from __future__ import annotations

import fnmatch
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
                 strip_root: bool = False, progress: Callable[[float], None] | None = None) -> list[Path]:
    """Extract a zip, refusing entries that would escape `dest` (zip slip). Returns written files."""
    dest = dest.resolve()
    written: list[Path] = []
    with zipfile.ZipFile(zip_path) as z:
        members = [m for m in z.infolist() if not m.is_dir()]
        for i, m in enumerate(members):
            parts = PurePosixPath(m.filename.replace("\\", "/")).parts
            if strip_root and len(parts) > 1:
                parts = parts[1:]
            rel = "/".join(parts)
            if include and not any(fnmatch.fnmatch(rel, pat) for pat in include):
                continue
            target = (dest / rel).resolve()
            if dest not in target.parents and target != dest:
                raise RuntimeError(f"Refusing unsafe path in archive: {m.filename}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(m) as src, open(target, "wb") as out:
                while chunk := src.read(1 << 20):
                    out.write(chunk)
            written.append(target)
            if progress:
                progress((i + 1) / len(members))
    return written
