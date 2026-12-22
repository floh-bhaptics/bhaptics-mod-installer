"""Game thumbnails: local Steam library image -> Steam CDN header -> Meta store cover -> exe icon."""
from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass
from pathlib import Path

from . import paths, stores
from .games import DetectedGame


@dataclass
class Thumbnail:
    kind: str                     # "wide" (Steam header 460x215, Meta cover 16:9) or "square" (exe icon)
    src: bytes | str              # image bytes or URL
    fallback: bytes | None = None # exe icon, shown if a URL fails to load (offline)


def exe_icon_png(exe: Path) -> bytes | None:
    cached = paths.cache_dir() / f"icon_{hashlib.sha1(str(exe).lower().encode()).hexdigest()[:16]}.png"
    if cached.exists():
        return cached.read_bytes()
    try:
        from icoextract import IconExtractor
        from PIL import Image

        img = Image.open(IconExtractor(str(exe)).get_icon())
        sizes = img.info.get("sizes")
        if sizes:  # .ico holds several resolutions; use the largest
            img.size = max(sizes)
        buf = io.BytesIO()
        img.convert("RGBA").save(buf, "PNG")
        cached.write_bytes(buf.getvalue())
        return buf.getvalue()
    except Exception:
        return None


def thumbnail(game: DetectedGame) -> Thumbnail | None:
    steam_id = game.store_id if game.store == "steam" else (str(game.game.stores.get("steam") or "") or None)
    icon = exe_icon_png(game.exe) if game.exe else None
    if steam_id:
        local = stores.steam_library_image(steam_id)
        import logging
        log = logging.getLogger("bhaptics_installer")
        if local:
            log.info("Thumbnail %s (%s): %s", game.game.id, steam_id, local)
            return Thumbnail("wide", local.read_bytes(), icon)
        log.info("Thumbnail %s (%s): Steam CDN", game.game.id, steam_id)
        return Thumbnail("wide", stores.steam_cdn_header_url(steam_id), icon)
    meta_id = game.store_id if game.store == "meta" else (str(game.game.stores.get("meta") or "") or None)
    if meta_id:
        cover = stores.meta_cover_image(meta_id)
        if cover:
            import logging
            logging.getLogger("bhaptics_installer").info("Thumbnail %s (%s): %s", game.game.id, meta_id, cover)
            return Thumbnail("wide", cover.read_bytes(), icon)
    if icon:
        return Thumbnail("square", icon)
    return None