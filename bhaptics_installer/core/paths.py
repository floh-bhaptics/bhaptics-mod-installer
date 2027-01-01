"""Locations for cache, config and the bundled fallback manifests."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

APP_NAME = "bHapticsModInstaller"


def app_data_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    d = base / APP_NAME
    d.mkdir(parents=True, exist_ok=True)
    return d


def cache_dir() -> Path:
    d = app_data_dir() / "cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _bundled(name: str) -> Path:
    """Folder shipped inside the exe (PyInstaller) or next to the source tree."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / name
    return Path(__file__).resolve().parents[2] / name


def bundled_manifests_dir() -> Path:
    return _bundled("manifests")


def assets_dir() -> Path:
    return _bundled("assets")


# --- tiny persistent config (manually added game folders etc.) -------------

_CONFIG_FILE = "config.json"


def load_config() -> dict:
    p = app_data_dir() / _CONFIG_FILE
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_config(cfg: dict) -> None:
    p = app_data_dir() / _CONFIG_FILE
    p.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def log_file() -> Path:
    return app_data_dir() / "installer.log"


def setup_logging() -> None:
    """Log to %LOCALAPPDATA%\\bHapticsModInstaller\\installer.log (rotated, max ~2 MB)."""
    import logging
    from logging.handlers import RotatingFileHandler
    h = RotatingFileHandler(log_file(), maxBytes=1_000_000, backupCount=1, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(h)
