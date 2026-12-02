"""Read version info from DLLs/EXEs without loading or executing them.

* `read_melon_info`  - parses the [assembly: MelonInfo(...)] / [MelonGame(...)]
                       custom attributes from .NET metadata (via dnfile)
* `read_file_version`- Win32 VERSIONINFO resource (via pefile)
* `pe_machine`       - x64 / x86 / arm64 from the PE header
"""
from __future__ import annotations

import hashlib
import logging
from pathlib import Path

import dnfile
import pefile

logging.getLogger("dnfile").setLevel(logging.CRITICAL)  # noisy about odd blobs


# ---------------------------------------------------------------- custom attribute blobs

def _read_compressed_uint(b: bytes, i: int) -> tuple[int, int]:
    first = b[i]
    if first & 0x80 == 0:
        return first, i + 1
    if first & 0xC0 == 0x80:
        return ((first & 0x3F) << 8) | b[i + 1], i + 2
    return ((first & 0x1F) << 24) | (b[i + 1] << 16) | (b[i + 2] << 8) | b[i + 3], i + 4


def _read_ser_string(b: bytes, i: int) -> tuple[str | None, int]:
    if b[i] == 0xFF:  # null string
        return None, i + 1
    n, i = _read_compressed_uint(b, i)
    return b[i:i + n].decode("utf-8", errors="replace"), i + n


def _ser_strings(blob: bytes, max_count: int) -> list[str | None]:
    """Read leading SerString fixed args (System.Type args are SerStrings too)."""
    if len(blob) < 2 or blob[0:2] != b"\x01\x00":
        return []
    out, i = [], 2
    try:
        while len(out) < max_count and i < len(blob):
            s, i = _read_ser_string(blob, i)
            out.append(s)
    except IndexError:
        pass
    return out


def _attribute_type_name(row) -> str | None:
    """Name of the attribute class for a CustomAttribute row (MemberRef or MethodDef ctor)."""
    ctor = row.Type.row
    cls = getattr(ctor, "Class", None)          # MemberRef -> TypeRef/TypeDef
    if cls is not None and cls.row is not None:
        return getattr(cls.row, "TypeName", None)
    return None  # MethodDef ctor = attribute defined in the same assembly; not our case


def read_mod_info(dll: Path) -> dict | None:
    """Version info a mod declares about itself, read from .NET metadata.

    MelonLoader: [assembly: MelonInfo(typeof(X), name, version, author)] + [MelonGame(dev, game)]
    BepInEx:     [BepInPlugin(guid, name, version)] on the plugin class
    Returns {'loader', 'name', 'version', ...} or None.
    """
    try:
        pe = dnfile.dnPE(data=Path(dll).read_bytes(), fast_load=False)  # no file handle kept open
    except Exception:
        return None
    try:
        if not pe.net or not pe.net.mdtables or not pe.net.mdtables.CustomAttribute:
            return None
        info: dict = {}
        for row in pe.net.mdtables.CustomAttribute:
            name = _attribute_type_name(row)
            if name not in ("MelonInfoAttribute", "MelonGameAttribute", "BepInPlugin"):
                continue
            blob = row.Value.value if hasattr(row.Value, "value") else bytes(row.Value)
            if name == "MelonInfoAttribute":
                s = _ser_strings(blob, 4)  # type, name, version, author
                if len(s) >= 3:
                    info.update(loader="melonloader", name=s[1], version=s[2], author=s[3] if len(s) > 3 else None)
            elif name == "MelonGameAttribute":
                s = _ser_strings(blob, 2)  # developer, game
                if len(s) == 2:
                    info.update(game_developer=s[0], game_name=s[1])
            else:
                s = _ser_strings(blob, 3)  # guid, name, version
                if len(s) == 3:
                    info.update(loader="bepinex", guid=s[0], name=s[1], version=s[2])
        return info or None
    finally:
        pe.close()


read_melon_info = read_mod_info  # backwards compatible name


# ---------------------------------------------------------------- Win32 resources / header

def _load_pe(path: Path) -> pefile.PE:
    """Parse from bytes in memory. pefile.PE(path) memory-maps the file and keeps it open until
    close() - on Windows that blocks deleting/overwriting the file (WinError 32)."""
    return pefile.PE(data=Path(path).read_bytes(), fast_load=True)


def read_file_version(path: Path) -> str | None:
    """FileVersion from the fixed VERSIONINFO block, e.g. '0.7.3.0'."""
    try:
        pe = _load_pe(path)
        pe.parse_data_directories([pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_RESOURCE"]])
        ffi = getattr(pe, "VS_FIXEDFILEINFO", None)
        if not ffi:
            return None
        f = ffi[0]
        return f"{f.FileVersionMS >> 16}.{f.FileVersionMS & 0xFFFF}.{f.FileVersionLS >> 16}.{f.FileVersionLS & 0xFFFF}"
    except (pefile.PEFormatError, OSError):
        return None


def read_string_info(path: Path) -> dict[str, str]:
    """StringFileInfo entries (CompanyName, LegalCopyright, ...)."""
    out: dict[str, str] = {}
    try:
        pe = _load_pe(path)
        pe.parse_data_directories([pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_RESOURCE"]])
        for fi in getattr(pe, "FileInfo", None) or []:
            for entry in fi:
                for st in getattr(entry, "StringTable", []) or []:
                    for k, v in st.entries.items():
                        out[k.decode(errors="replace")] = v.decode(errors="replace")
    except (pefile.PEFormatError, OSError):
        pass
    return out


_MACHINES = {0x8664: "x64", 0x14C: "x86", 0xAA64: "arm64"}


def pe_machine(path: Path) -> str | None:
    """Only reads the PE header (first few KB), so it's cheap even for a 30 MB UnityPlayer.dll."""
    try:
        with open(path, "rb") as f:
            head = f.read(4096)
        if head[:2] != b"MZ":
            return None
        off = int.from_bytes(head[0x3C:0x40], "little")
        if head[off:off + 4] != b"PE\0\0":
            return None
        return _MACHINES.get(int.from_bytes(head[off + 4:off + 6], "little"))
    except OSError:
        return None


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()
