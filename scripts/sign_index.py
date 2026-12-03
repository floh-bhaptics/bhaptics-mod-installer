"""Sign manifests/index.json with an Ed25519 key that never leaves your PC.

    python scripts/sign_index.py keygen  [--key PATH]   # once: create key pair, prints the public key
    python scripts/sign_index.py sign    [--key PATH]   # after every index change: writes index.json.sig
    python scripts/sign_index.py verify                 # checks the .sig against INDEX_PUBLIC_KEYS

The private key defaults to %USERPROFILE%\\.bhaptics-installer\\index_signing_key.pem and is
encrypted with a passphrase you choose. Keep a backup of it somewhere offline (password manager,
USB stick). Never commit it and never put it into GitHub secrets: whoever has it can publish a mod
list that every installer accepts.
"""
from __future__ import annotations

import argparse
import base64
import getpass
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "manifests" / "index.json"
DEFAULT_KEY = Path.home() / ".bhaptics-installer" / "index_signing_key.pem"


def public_b64(priv: Ed25519PrivateKey) -> str:
    raw = priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(raw).decode()


def load_key(path: Path) -> Ed25519PrivateKey:
    data = path.read_bytes()
    try:
        return serialization.load_pem_private_key(data, password=None)
    except TypeError:  # encrypted
        pw = getpass.getpass(f"Passphrase for {path}: ").encode()
        return serialization.load_pem_private_key(data, password=pw)


def keygen(path: Path) -> None:
    if path.exists():
        sys.exit(f"{path} already exists - not overwriting it.")
    pw = getpass.getpass("Passphrase for the new key (empty = unencrypted): ").encode()
    if pw and getpass.getpass("Repeat passphrase: ").encode() != pw:
        sys.exit("Passphrases don't match.")
    priv = Ed25519PrivateKey.generate()
    enc = serialization.BestAvailableEncryption(pw) if pw else serialization.NoEncryption()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(priv.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, enc))
    print(f"Private key written to {path}  (back it up offline!)")
    print("\nPaste this public key into INDEX_PUBLIC_KEYS in bhaptics_installer/core/manifests.py:\n")
    print(f'    "{public_b64(priv)}",')


def sign(path: Path) -> None:
    priv = load_key(path)
    import json
    import time
    idx = json.loads(INDEX.read_text(encoding="utf-8"))
    # Installers reject a list whose serial is lower than the one they already have (replay
    # protection), so every signed list gets a fresh, strictly increasing serial.
    old = int(idx.get("serial", 0))
    idx["serial"] = max(int(time.time()), old + 1)
    idx["generated"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    # LF line endings: GitHub serves the file like that, and the signature covers the exact bytes.
    data = (json.dumps(idx, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    INDEX.write_bytes(data)
    print(f"Serial {old} -> {idx['serial']}")
    sig = base64.b64encode(priv.sign(data)).decode()
    INDEX.with_suffix(".json.sig").write_bytes((sig + "\n").encode())
    print(f"Signed {INDEX.name} ({len(data)} bytes) with key {public_b64(priv)}")
    verify()


def verify() -> None:
    sys.path.insert(0, str(ROOT))
    from bhaptics_installer.core.manifests import INDEX_PUBLIC_KEYS, SignatureError, verify_signature
    if not INDEX_PUBLIC_KEYS:
        print("Note: INDEX_PUBLIC_KEYS is still empty, so the installer doesn't check signatures yet.")
        return
    sig_file = INDEX.with_suffix(".json.sig")
    try:
        verify_signature(INDEX.read_bytes(), sig_file.read_text() if sig_file.exists() else None)
        print("Signature OK for the keys configured in the installer.")
    except SignatureError as ex:
        sys.exit(f"Verification FAILED: {ex}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["keygen", "sign", "verify"])
    ap.add_argument("--key", type=Path, default=DEFAULT_KEY)
    args = ap.parse_args()
    {"keygen": lambda: keygen(args.key), "sign": lambda: sign(args.key), "verify": verify}[args.command]()
