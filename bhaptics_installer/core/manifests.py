"""Loading the mod/game index.

Order of preference:
  1. Remote index (GitHub), so new or updated manifests arrive without a new installer build
  2. Last successfully downloaded copy in the local cache (offline use)
  3. The copy bundled with the installer

If public keys are configured (INDEX_PUBLIC_KEYS), the remote index and the cached copy are
only used with a valid Ed25519 signature (index.json.sig next to index.json), and a remote index
with a lower "serial" than the cached one is rejected (replay of old hashes).

Every mod declares `requires_schema`. If it is higher than SCHEMA_VERSION, this
installer build doesn't know all the step types it needs, so the mod is shown
as "needs a newer installer" instead of being half-installed.
"""
from __future__ import annotations

import base64
import json
import os
from dataclasses import dataclass, field
from pathlib import Path

import requests

from . import paths

SCHEMA_VERSION = 3

DEFAULT_INDEX_URL = (
    "https://raw.githubusercontent.com/floh-bhaptics/bhaptics-mod-installer/master/manifests/index.json"
)
INDEX_URL = os.environ.get("BHMI_INDEX_URL", DEFAULT_INDEX_URL)

# Ed25519 public keys (base64, 32 bytes) whose signatures on index.json are accepted.
# Create a key pair with `python scripts/sign_index.py keygen` and paste the printed public key here.
# While this list is empty, an unsigned index is accepted (development only!). More than one key
# allows rotating keys: ship a build with old + new key, then switch signing to the new one.
INDEX_PUBLIC_KEYS: list[str] = ["Codxxkh3SN7qqC4WBNgn7q9CTWieK1MnLLarG3OnDAg="]


@dataclass
class GameDef:
    id: str
    name: str
    engine: str = "unity"
    stores: dict = field(default_factory=dict)       # {"steam": 123, "meta": "canonical-name"}
    unity: dict | None = None                         # {"company": ..., "product": ...}
    folder_names: list[str] = field(default_factory=list)
    exe_names: list[str] = field(default_factory=list)
    exe_arch: str | None = None                       # "x64" / "x86": only accept exe_names of this kind
    cpu_crash: str | None = None                      # "confirmed" / "none", see cpufix.py

    @classmethod
    def from_dict(cls, d: dict) -> "GameDef":
        return cls(
            id=d["id"],
            name=d.get("name", d["id"]),
            engine=d.get("engine", "unity"),
            stores=d.get("stores", {}),
            unity=d.get("unity"),
            folder_names=d.get("folder_names", []),
            exe_names=d.get("exe_names", []),
            exe_arch=d.get("exe_arch"),
            cpu_crash=d.get("cpu_crash"),
        )


PLAY_MODES = {"vr": "VR", "flat": "Flatscreen", "flat+vr": "Flatscreen + VR"}


@dataclass
class ModDef:
    id: str
    name: str
    game: str
    raw: dict
    author: str = ""
    description: str = ""
    homepage: str = ""
    requires_schema: int = 1

    @property
    def supported(self) -> bool:
        return self.requires_schema <= SCHEMA_VERSION

    @property
    def play_mode(self) -> str | None:
        """"vr", "flat" or "flat+vr" (optional - most older entries are VR mods and leave it out)."""
        v = self.raw.get("play_mode")
        return v if v in PLAY_MODES else None

    @classmethod
    def from_dict(cls, d: dict) -> "ModDef":
        return cls(
            id=d["id"],
            name=d.get("name", d["id"]),
            game=d["game"],
            raw=d,
            author=d.get("author", ""),
            description=d.get("description", ""),
            homepage=d.get("homepage", ""),
            requires_schema=int(d.get("requires_schema", 1)),
        )


@dataclass
class Index:
    games: dict[str, GameDef]
    mods: list[ModDef]
    origin: str  # "remote" | "cache" | "bundled" | "local"
    loaders: dict[str, dict] = field(default_factory=dict)  # loader id -> definition
    signed: bool = False        # verified against INDEX_PUBLIC_KEYS (bundled counts as trusted)
    problem: str | None = None  # e.g. a rejected remote index, shown in the UI
    serial: int = 0
    installer: dict | None = None  # newest installer release: {"version", "url", "sha256", "size", "notes"}

    def mods_for(self, game_id: str) -> list[ModDef]:
        return [m for m in self.mods if m.game == game_id]


def _parse(data: dict, origin: str, signed: bool = False, problem: str | None = None) -> Index:
    games = {g["id"]: GameDef.from_dict(g) for g in data.get("games", [])}
    mods = [ModDef.from_dict(m) for m in data.get("mods", []) if m.get("game") in games]
    return Index(games=games, mods=mods, origin=origin, loaders=data.get("loaders", {}),
                 signed=signed, problem=problem, serial=_serial(data),
                 installer=data.get("installer") if isinstance(data.get("installer"), dict) else None)


class SignatureError(Exception):
    pass


def verify_signature(data: bytes, sig_b64: str | None) -> bool:
    """True if `data` carries a valid Ed25519 signature from one of INDEX_PUBLIC_KEYS.
    Raises SignatureError if keys are configured and the signature is missing or wrong.
    Returns False (= unsigned, accepted) only while no public key is configured."""
    if not INDEX_PUBLIC_KEYS:
        return False
    if not sig_b64:
        raise SignatureError("The mod list has no signature.")
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    try:
        sig = base64.b64decode(sig_b64.strip())
    except ValueError as ex:
        raise SignatureError("The mod list signature is malformed.") from ex
    for key in INDEX_PUBLIC_KEYS:
        try:
            Ed25519PublicKey.from_public_bytes(base64.b64decode(key)).verify(sig, data)
            return True
        except InvalidSignature:
            continue
    raise SignatureError("The mod list signature is invalid.")


def _serial(data: dict) -> int:
    try:
        return int(data.get("serial", 0))
    except (TypeError, ValueError):
        return 0


def load_index(local_override: str | None = None, timeout: float = 6.0) -> Index:
    """Load the index. `local_override` (path) is for developing manifests (no signature check)."""
    if local_override:
        p = Path(local_override)
        if p.is_dir():
            p = p / "index.json"
        return _parse(json.loads(p.read_text(encoding="utf-8")), "local")

    cache_file = paths.cache_dir() / "index.json"
    cache_sig = paths.cache_dir() / "index.json.sig"
    problem: str | None = None

    # The cached copy is only trusted if its signature still verifies.
    cached: tuple[bytes, dict, bool] | None = None
    try:
        raw = cache_file.read_bytes()
        sig = cache_sig.read_text() if cache_sig.exists() else None
        signed = verify_signature(raw, sig)
        cached = (raw, json.loads(raw), signed)
    except (OSError, ValueError, SignatureError):
        cached = None

    # 1. remote: index.json + index.json.sig, verified before anything is used or cached
    try:
        r = requests.get(INDEX_URL, timeout=timeout)
        r.raise_for_status()
        raw = r.content
        sig = None
        rs = requests.get(INDEX_URL + ".sig", timeout=timeout)
        if rs.status_code == 200:
            sig = rs.text
        signed = verify_signature(raw, sig)
        data = json.loads(raw)
        if cached and _serial(data) < _serial(cached[1]):
            # an older (but validly signed) list - could be a replay of outdated hashes
            raise SignatureError("The downloaded mod list is older than the one already on this PC.")
        cache_file.write_bytes(raw)
        if sig:
            cache_sig.write_text(sig)
        else:
            cache_sig.unlink(missing_ok=True)
        return _parse(data, "remote", signed)
    except SignatureError as ex:
        problem = str(ex)
    except (requests.RequestException, ValueError):
        pass

    # 2. cache
    if cached:
        return _parse(cached[1], "cache", cached[2], problem)

    # 3. bundled (part of the installer exe itself)
    bundled = paths.bundled_manifests_dir() / "index.json"
    return _parse(json.loads(bundled.read_text(encoding="utf-8")), "bundled", True, problem)
