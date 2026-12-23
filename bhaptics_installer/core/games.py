"""Match installed games (from stores.py) against game definitions in the index."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import pe_info, stores
from .manifests import GameDef, Index


@dataclass
class UnityInfo:
    company: str
    product: str
    exe: Path
    il2cpp: bool


def unity_info(game_dir: Path) -> UnityInfo | None:
    """Read <Exe>_Data/app.info (line 1: company, line 2: product) - same values MelonGame uses."""
    try:
        data_dirs = [d for d in game_dir.iterdir() if d.is_dir() and d.name.endswith("_Data")]
    except OSError:
        return None
    for data_dir in data_dirs:
        exe = game_dir / (data_dir.name[: -len("_Data")] + ".exe")
        if not exe.exists():
            continue
        company = product = ""
        try:
            lines = (data_dir / "app.info").read_text(encoding="utf-8", errors="replace").splitlines()
            company, product = (lines + ["", ""])[:2]
        except OSError:
            pass
        return UnityInfo(company.strip(), product.strip(), exe, (game_dir / "GameAssembly.dll").exists())
    return None


@dataclass
class DetectedGame:
    game: GameDef
    path: Path
    store: str
    store_id: str | None
    exe: Path | None
    il2cpp: bool | None
    arch: str  # x64 / x86 / arm64

    @property
    def key(self) -> str:
        return f"{self.game.id}|{str(self.path).lower()}"


def _match_strength(g: GameDef, c: stores.InstallCandidate, ui: UnityInfo | None) -> int:
    """2 = the folder is clearly this game (store id, Unity company/product, folder name),
    1 = only an exe name fits (several games can share one, e.g. the episodes of a series), 0 = no match."""
    if c.store == "steam" and str(g.stores.get("steam", "")) == c.store_id:
        return 2
    if c.store == "meta" and g.stores.get("meta") and str(g.stores["meta"]).lower() == (c.store_id or "").lower():
        return 2
    if ui and g.unity:
        if ui.company == g.unity.get("company") and ui.product == g.unity.get("product"):
            return 2
    if c.store != "steam" and c.path.name in g.folder_names:  # Steam is matched by app id only
        return 2
    if g.exe_names and any((c.path / e).exists() for e in g.exe_names):
        return 1
    return 0


def detect_games(index: Index, manual_paths: list[str] | None = None) -> list[DetectedGame]:
    results: dict[str, DetectedGame] = {}
    steam_ids = {str(g.stores["steam"]) for g in index.games.values() if "steam" in g.stores}

    for c in stores.scan_all(manual_paths):
        # Cheap pre-filter: for Steam, only look closer at app ids we know.
        if c.store == "steam" and c.store_id not in steam_ids:
            continue
        ui = unity_info(c.path)
        strength = {g.id: _match_strength(g, c, ui) for g in index.games.values()}
        best = max(strength.values(), default=0)
        for g in index.games.values():
            # a folder that clearly belongs to one game isn't also offered to games that only share its exe name
            if strength[g.id] == 0 or strength[g.id] < best:
                continue
            exe = ui.exe if ui else next((c.path / e for e in g.exe_names if (c.path / e).exists()), None)
            arch = (pe_info.pe_machine(c.path / "UnityPlayer.dll") if ui else None) \
                or (pe_info.pe_machine(exe) if exe else None) or "x64"
            dg = DetectedGame(g, c.path, c.store, c.store_id, exe, ui.il2cpp if ui else None, arch)
            results.setdefault(dg.key, dg)
    import logging
    logging.getLogger("bhaptics_installer").info(
        "Detected %d game(s): %s", len(results), ", ".join(f"{d.game.id} [{d.store}]" for d in results.values()))
    return sorted(results.values(), key=lambda d: (d.game.name.lower(), d.store))