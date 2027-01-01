"""Mod status detection and the generic install engine.

Status detection order (first hit wins):
  1. our receipt in the game folder      -> exact version + file hashes
  2. version embedded in the mod DLL     -> MelonInfo / BepInPlugin attribute (manual installs)
  3. a known file of the mod exists      -> installed, version unknown
  4. otherwise: not installed
"""
from __future__ import annotations

import logging
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import melonloader, net, paths, pe_info, prereqs, receipt
from .games import DetectedGame
from .loaders import MelonLoaderLoader, get_loader
from .manifests import Index, ModDef
from .util import (clear_readonly, is_newer, make_dirs, norm_version, retry_on_lock, safe_extract,
                   satisfies_loader)

Progress = Callable[[float, str], None]
log = logging.getLogger("bhaptics_installer")
BACKUP_DIR = ".bhaptics-installer-backup"


# =========================================================================== helpers

def _rel(game_dir: Path, p: Path) -> str:
    return p.resolve().relative_to(game_dir.resolve()).as_posix()


def _inside(game_dir: Path, rel: str) -> Path:
    """Resolve a manifest path and make sure it stays inside the game folder."""
    t = (game_dir / rel).resolve()
    if game_dir.resolve() not in t.parents and t != game_dir.resolve():
        raise RuntimeError(f"Manifest path escapes the game folder: {rel}")
    return t


def _remove(p: Path) -> None:
    clear_readonly(p)
    retry_on_lock(lambda: p.unlink(missing_ok=True))


def _detect(mod: ModDef) -> dict:
    d = dict(mod.raw.get("detect", {}))
    if "melon_dll" in d:  # schema-1 name
        d.setdefault("dll", d.pop("melon_dll"))
    for key in ("dll", "file", "not_if"):  # a single path or a list (current name first, then old names)
        if isinstance(d.get(key), str):
            d[key] = [d[key]]
    return d


def _first_existing(gd: Path, rels: list[str] | None) -> str | None:
    return next((r for r in rels or [] if (gd / r).exists()), None)


# =========================================================================== status

@dataclass
class LoaderState:
    id: str
    name: str
    version: str | None
    spec: str | None
    ok: bool
    problem: str | None = None    # installed in the right version, but broken (e.g. doorstop config)


@dataclass
class ModStatus:
    state: str                    # not_installed | installed | update | modified | unsupported
    installed_version: str | None
    latest_version: str | None
    detected_via: str | None      # receipt | dll | file | None
    loader: LoaderState | None
    missing_prereqs: list[dict] = field(default_factory=list)   # block the install
    prereq_warnings: list[dict] = field(default_factory=list)   # missing, but don't block
    missing_files: list[str] = field(default_factory=list)      # "modified": installed files now gone
    changed_files: list[str] = field(default_factory=list)      # "modified": files with another hash

    @property
    def loader_ok(self) -> bool:
        return self.loader is None or self.loader.ok

    def repair_details(self) -> tuple[list[str], list[str]]:
        """(what is wrong, what a repair/reinstall will do) - for the button's tooltip."""
        def names(files: list[str]) -> str:
            shown = ", ".join(Path(f).name for f in files[:3])
            return shown + (f" and {len(files) - 3} more" if len(files) > 3 else "")
        found, actions = [], []
        if self.missing_files:
            n = len(self.missing_files)
            found.append(f"{n} file{'s' if n > 1 else ''} of the mod {'are' if n > 1 else 'is'} missing: "
                         f"{names(self.missing_files)}")
        if self.changed_files:
            n = len(self.changed_files)
            found.append(f"{n} file{'s' if n > 1 else ''} changed since the install (e.g. by a game update "
                         f"or another mod): {names(self.changed_files)}")
        if self.missing_files or self.changed_files:
            actions.append("put the mod's files back as they were installed")
        if self.loader and self.loader.problem:
            found.append(f"{self.loader.name}: {self.loader.problem}")
            actions.append(f"repair {self.loader.name}")
        elif self.loader and not self.loader.ok:
            spec = self.loader.spec or ""
            parts = [x.strip() for x in spec.split(",") if x.strip()]
            words = [f"{x[2:]} or newer" if x.startswith(">=") else f"older than {x[1:]}" if x.startswith("<")
                     and not x.startswith("<=") else x for x in parts]
            need = f" (this mod needs {' and '.join(words)})" if words else ""
            if self.loader.version:
                found.append(f"{self.loader.name} {self.loader.version} is installed{need}")
                actions.append(f"update {self.loader.name}")
            else:
                found.append(f"{self.loader.name} is not installed{need}")
                actions.append(f"install {self.loader.name}")
        return found, actions


def loader_requirement(mod: ModDef) -> dict | None:
    return next((r for r in mod.raw.get("requires", []) if "loader" in r), None)


def loader_state(game: DetectedGame, mod: ModDef, index: Index) -> LoaderState | None:
    req = loader_requirement(mod)
    if not req:
        return None
    try:
        loader = get_loader(req["loader"], index.loaders)
    except RuntimeError:
        return LoaderState(req["loader"], req["loader"], None, req.get("version"), False)
    lbase = game.path / req.get("path", ".")
    version = loader.installed_version(lbase, game.path)
    problem = loader.problem(lbase) if version is not None else None
    return LoaderState(loader.id, loader.name, version, req.get("version"),
                       version is not None and satisfies_loader(version, req.get("version")) and not problem,
                       problem)


def all_prerequisites(game: DetectedGame, mod: ModDef) -> list[dict]:
    """Manifest prerequisites + runtime checks derived from the game and the pinned release
    (.NET 6 for MelonLoader on IL2CPP games, VC++ redist if the mod's native DLLs import it)."""
    req = loader_requirement(mod) or {}
    pinned = mod.raw.get("source", {}).get("pinned") or {}
    return list(mod.raw.get("prerequisites", [])) + prereqs.runtime_prereqs(
        il2cpp_melonloader=req.get("loader") == "melonloader" and bool(game.il2cpp),
        needs_vcredist=pinned.get("needs_vcredist"), arch=game.arch)


def latest_version(mod: ModDef) -> str | None:
    src = mod.raw.get("source", {})
    if src.get("pinned"):
        return norm_version(src["pinned"].get("version"))
    try:
        assets = net.resolve_source(src)
    except RuntimeError:
        return None
    return norm_version(next(iter(assets.values())).version)


def mod_status(game: DetectedGame, mod: ModDef, latest: str | None, index: Index) -> ModStatus:
    ls = loader_state(game, mod, index)
    all_prereqs = all_prerequisites(game, mod)
    missing = prereqs.missing(game.path, all_prereqs)
    warns = prereqs.warnings(game.path, all_prereqs)

    def status(state, installed=None, via=None, missing_files=(), changed_files=()):
        return ModStatus(state, installed, latest, via, ls, missing, warns,
                         list(missing_files), list(changed_files))

    if not mod.supported:
        return status("unsupported")

    entry = receipt.load(game.path)["mods"].get(mod.id)
    if entry:
        files = entry.get("files", {})
        missing_files = [f for f in files if not (game.path / f).exists()]
        if files and len(missing_files) == len(files):
            receipt.remove_mod(game.path, mod.id)          # deleted by hand / game reinstall
        else:
            changed = [f for f, h in files.items()
                       if h and f not in missing_files and pe_info.sha256(game.path / f) != h]
            installed = entry.get("version")
            latest_dll = norm_version((mod.raw.get("source", {}).get("pinned") or {}).get("dll_version"))
            replaced = {r.lower() for r in mod.raw.get("replaces", [])}
            if any(f.lower() in replaced for f in files):
                # installed from a predecessor (e.g. another author's mod for the same game)
                return status("update", installed, "receipt")
            if is_newer(latest, installed) or is_newer(latest_dll, entry.get("dll_version")):
                # the second case: a release whose files were fixed without a new tag
                return status("update", installed, "receipt")
            # only after the update checks: an update replaces changed files as well
            if missing_files or changed:
                return status("modified", installed, "receipt", missing_files, changed)
            return status("installed", installed, "receipt")

    # Files another mod's install created (e.g. a variant of this mod shipping the same DLL)
    # are no evidence that *this* mod is installed.
    others = {f.lower() for mid, e in receipt.load(game.path)["mods"].items() if mid != mod.id
              for f in e.get("files", {})}
    det_all = _detect(mod)
    det = {k: [r for r in v if r.lower() not in others] for k, v in det_all.items() if isinstance(v, list)}
    if any((game.path / r).exists() for r in det_all.get("not_if", [])):
        return status("not_installed")  # a file that only a different variant ships is present
    dll = _first_existing(game.path, det.get("dll"))
    if dll:
        info = pe_info.read_mod_info(game.path / dll) or {}
        installed = norm_version(info.get("version")) or pe_info.read_file_version(game.path / dll)
        # Compare DLL version with the DLL version of the latest release, not with its tag
        latest_dll = norm_version((mod.raw.get("source", {}).get("pinned") or {}).get("dll_version"))
        newer = is_newer(latest_dll, installed) if latest_dll else is_newer(latest, installed)
        if dll != det_all["dll"][0]:
            newer = True  # an old DLL name is installed -> the update replaces it
        return status("update" if newer else "installed", installed, "dll")
    if _first_existing(game.path, det.get("file")):
        return status("installed", None, "file")

    return status("not_installed")


# =========================================================================== install

def _ensure_line(path: Path, line: str, match: str | None, insert_before: str | None) -> bool:
    """Make sure `line` is present in a text file (e.g. UE4SS mods.txt). Returns True if changed."""
    text = path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""
    lines = text.splitlines()
    pattern = re.compile(match or re.escape(line))
    for i, l in enumerate(lines):
        if pattern.search(l):
            if l.strip() == line.strip():
                return False
            lines[i] = line          # e.g. "BehemothHaptics : 0" -> enable it
            break
    else:
        idx = next((i for i, l in enumerate(lines) if insert_before and re.search(insert_before, l)), None)
        if idx is None:
            lines.append(line)
        else:
            # keep a blank line above the anchor comment if there is one
            while idx > 0 and not lines[idx - 1].strip():
                idx -= 1
            lines.insert(idx, line)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return True


def run_detached(script: Path) -> None:
    """Open a script in its own console window (Windows), working dir = script folder."""
    if sys.platform != "win32":
        return
    subprocess.Popen(["cmd.exe", "/c", script.name], cwd=str(script.parent),
                     creationflags=subprocess.CREATE_NEW_CONSOLE)


def planned_scripts(game: DetectedGame, mod: ModDef) -> list[str]:
    """Scripts an install/update of this mod would run right now (for the confirmation dialog)."""
    out = []
    for step in mod.raw.get("steps", []):
        if step.get("action") != "run":
            continue
        if step.get("unless_exists") and (game.path / step["unless_exists"]).exists():
            continue
        if step.get("only_if_exists") and not (game.path / step["only_if_exists"]).exists():
            continue
        out.append(Path(step["file"]).name)
    return out


@dataclass
class InstallResult:
    version: str
    opened: list[str] = field(default_factory=list)  # scripts opened in a console window
    warnings: list[str] = field(default_factory=list)  # shown to the user after the install


def install_mod(game: DetectedGame, mod: ModDef, index: Index, progress: Progress) -> InstallResult:
    if not mod.supported:
        raise RuntimeError("This mod needs a newer version of the installer.")
    gd = game.path

    missing = prereqs.missing(gd, all_prerequisites(game, mod))
    if missing:
        raise RuntimeError("Missing requirement: " + ", ".join(p["name"] for p in missing))

    # 1. loader requirement
    warnings: list[str] = []
    req = loader_requirement(mod)
    base = 0.0
    if req:
        loader = get_loader(req["loader"], index.loaders)
        lbase = _inside(gd, req.get("path", "."))
        current = loader.installed_version(lbase, gd)
        problem = loader.problem(lbase) if current is not None else None
        if current is None or not satisfies_loader(current, req.get("version")) or problem:
            if problem:
                log.info("%s: %s %s is broken (%s) -> reinstalling", mod.id, loader.name, current, problem)
            else:
                log.info("%s: %s %s found, mod needs %s -> installing %s", mod.id, loader.name,
                         current or "not", req.get("version") or "any version", loader.name)
            if not isinstance(loader, MelonLoaderLoader):
                melonloader.release_winhttp(lbase)  # BepInEx would overwrite MelonLoader's winhttp.dll
            loader.fix_before_reinstall(lbase)
            loader.install(lbase, game.arch, lambda f, msg: progress(f * 0.5, msg), gd)
            current = loader.installed_version(lbase, gd)
            if current is None or not satisfies_loader(current, req.get("version")):
                raise RuntimeError(f"Installed {loader.name} {current}, but this mod needs {req.get('version')}.")
            problem = loader.problem(lbase)
            if problem:
                raise RuntimeError(f"{loader.name} is still broken after reinstalling: {problem}")
        # MelonLoader as winhttp.dll (also fixes earlier installs); warns if BepInEx is there too
        warnings += melonloader.check_proxy(lbase)
        base = 0.5
    scale = 1.0 - base

    # 2. download
    assets = net.resolve_source(mod.raw.get("source", {}))
    files: dict[str, Path] = {}
    names: dict[str, str] = {}
    for i, (key, asset) in enumerate(assets.items()):
        name = asset.name or Path(asset.url.split("?")[0]).name
        name = "".join(c if c.isalnum() or c in "._-" else "_" for c in name)[-80:] or "download.zip"
        names[key] = name
        dest = paths.cache_dir() / f"{mod.id}-{asset.version or 'latest'}-{name}"
        frac = (i, len(assets))
        progress(base, f"Downloading {mod.name}…")
        net.download(asset.url, dest, lambda f, frac=frac: progress(
            base + scale * 0.6 * (frac[0] + f) / frac[1], f"Downloading {mod.name}…"), sha256=asset.sha256)
        if asset.sha256 and pe_info.sha256(dest) != asset.sha256:
            dest.unlink(missing_ok=True)
            raise RuntimeError("The download does not match the checksum in the mod list. Either it was "
                               "corrupted (try again) or the author has just published a new version "
                               "and the mod list has not been updated yet (try again later).")
        files[key] = dest
    default_key = next(iter(files))
    version = norm_version(next(iter(assets.values())).version)

    # 3. steps (first remove files of older versions that had different names)
    for rel in mod.raw.get("replaces", []):
        _remove(_inside(gd, rel))
    progress(base + scale * 0.6, f"Installing {mod.name}…")
    written: list[Path] = []
    prev_entry = receipt.load(gd)["mods"].get(mod.id, {})
    owned = {r.lower() for r in prev_entry.get("files", {})}
    backups: set[str] = set(prev_entry.get("backups", []))
    backup_root = gd / BACKUP_DIR / mod.id

    def backup(target: Path) -> None:
        """Before overwriting a file that isn't ours (game file, another mod's, a loader the user
        installed), keep a copy so uninstalling puts the original back."""
        rel = _rel(gd, target)
        if rel.lower() in owned or rel in backups or not target.is_file():
            return
        dest = backup_root / rel
        make_dirs(dest.parent)
        retry_on_lock(lambda: shutil.copy2(target, dest))
        backups.add(rel)
        log.info("%s: backed up %s before overwriting it", mod.id, rel)

    owned_before = set(receipt.load(gd)["mods"].get(mod.id, {}).get("files", {}))
    kept: list[Path] = []        # user-editable files: part of the mod, but not hash-checked
    created: set[Path] = set()   # folders this install created (removed again on uninstall if empty)
    lines: list[dict] = []
    to_open: list[Path] = []
    for step in mod.raw.get("steps", []):
        action = step.get("action")
        key = step.get("asset", default_key)
        src = files.get(key)
        if src is None:
            raise RuntimeError(f"Manifest step refers to unknown asset '{step.get('asset')}'")
        if action == "extract":
            skipped: list[Path] = []
            out = safe_extract(src, _inside(gd, step.get("to", ".")),
                               include=step.get("include"), exclude=step.get("exclude"),
                               strip_root=step.get("strip_root", False), flatten=step.get("flatten", False),
                               keep_existing=step.get("keep_existing", False), kept=skipped,
                               created_dirs=created, before_write=backup)
            if step.get("keep_existing"):   # config files: part of the mod, but user edits are fine
                # a skipped file only belongs to this mod if an earlier install of it created the file -
                # otherwise it is the user's (e.g. their UE4SS mods.txt) and must survive an uninstall
                kept += out + [f for f in skipped if _rel(gd, f) in owned_before]
            else:
                written += out
        elif action == "copy":
            target = _inside(gd, step.get("to", ".")) / step.get("name", names[key])
            make_dirs(target.parent, created)
            backup(target)
            clear_readonly(target)
            retry_on_lock(lambda s=src, t=target: shutil.copy2(s, t))
            written.append(target)
        elif action == "mkdir":
            make_dirs(_inside(gd, step["path"]), created)
        elif action == "ensure_line":
            _ensure_line(_inside(gd, step["file"]), step["line"], step.get("match"), step.get("insert_before"))
            lines.append({"file": step["file"], "match": step.get("match") or re.escape(step["line"])})
        elif action == "run":
            if step.get("unless_exists") and (gd / step["unless_exists"]).exists():
                continue
            if step.get("only_if_exists") and not (gd / step["only_if_exists"]).exists():
                continue
            to_open.append(_inside(gd, step["file"]))
        else:
            raise RuntimeError(f"Unknown install step '{action}' - please update the installer.")

    # 4. remove files from the previous version that the new one no longer ships
    new_files = {_rel(gd, p) for p in written + kept}
    old_files = receipt.load(gd)["mods"].get(mod.id, {}).get("files", {})
    for rel in set(old_files) - new_files:
        _remove(gd / rel)
        if rel in backups:  # the new version no longer overwrites this file: put the original back
            _restore_backups_some(gd, mod.id, [rel])
            backups.discard(rel)

    # 5. receipt: release tag is what updates are compared against; the DLL's own
    #    version is stored too, which helps spot releases where the two disagree.
    det = _detect(mod)
    dll_version = None
    dll = _first_existing(gd, det.get("dll"))
    if dll:
        dll_version = norm_version((pe_info.read_mod_info(gd / dll) or {}).get("version"))
    version = version or dll_version
    hashes = {_rel(gd, p): pe_info.sha256(p) for p in written}
    hashes.update({_rel(gd, p): None for p in kept})
    prev_dirs = receipt.load(gd)["mods"].get(mod.id, {}).get("dirs", [])
    dirs = sorted(set(prev_dirs) | {_rel(gd, d) for d in created})
    receipt.record_mod(gd, mod.id, version, hashes,
                       dll_version=dll_version, lines=lines, dirs=dirs, backups=sorted(backups))

    # 6. setup scripts (e.g. creating a Python venv) run in their own window
    for script in to_open:
        run_detached(script)
    progress(1.0, f"{mod.name} installed")
    return InstallResult(version or "unknown", [s.name for s in to_open], warnings)


def uninstall_mod(game: DetectedGame, mod: ModDef) -> None:
    gd = game.path
    entry = receipt.load(gd)["mods"].get(mod.id)
    if entry:
        for rel in entry.get("files", {}):
            _remove(gd / rel)
        for ln in entry.get("lines", []):
            f = gd / ln["file"]
            if f.exists():
                kept = [l for l in f.read_text(encoding="utf-8", errors="replace").splitlines()
                        if not re.search(ln["match"], l)]
                f.write_text("\n".join(kept) + "\n", encoding="utf-8")
        _restore_backups(gd, mod.id, entry.get("backups", []))
        receipt.remove_mod(gd, mod.id)
    else:
        det = _detect(mod)  # manually installed: we only know the main file(s) for sure
        for rel in det.get("dll", []) + det.get("file", []):
            _remove(gd / rel)
    for rel in mod.raw.get("uninstall_remove", []):  # folders the mod creates at runtime (venv, logs)
        p = _inside(gd, rel)
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=True)
    # remove folders the mod's install created, if they are empty now
    for rel in sorted((entry or {}).get("dirs", []), key=lambda r: len(Path(r).parts), reverse=True):
        d = gd / rel
        try:
            if d != gd and d.is_dir() and not any(d.iterdir()):
                d.rmdir()
        except OSError:
            pass


def _restore_backups(gd: Path, mod_id: str, rels: list[str]) -> None:
    root = gd / BACKUP_DIR / mod_id
    for rel in rels:
        src = root / rel
        if src.is_file():
            dest = gd / rel
            make_dirs(dest.parent)
            clear_readonly(dest)
            retry_on_lock(lambda s=src, d=dest: shutil.move(str(s), str(d)))
            log.info("%s: restored original %s", mod_id, rel)
    shutil.rmtree(root, ignore_errors=True)
    try:
        (gd / BACKUP_DIR).rmdir()  # only if no other mod has backups
    except OSError:
        pass


def _restore_backups_some(gd: Path, mod_id: str, rels: list[str]) -> None:
    for rel in rels:
        src = gd / BACKUP_DIR / mod_id / rel
        if src.is_file():
            make_dirs((gd / rel).parent)
            retry_on_lock(lambda s=src, d=gd / rel: shutil.move(str(s), str(d)))


def conflicting_installed(mod: ModDef, others: list[tuple[ModDef, ModStatus]]) -> list[ModDef]:
    """Installed mods for the same game that can't be used together with `mod`
    (declared on either side with "conflicts": [mod ids])."""
    mine = set(mod.raw.get("conflicts", []))
    return [m for m, s in others
            if m.id != mod.id and s.state not in ("not_installed", "unsupported")
            and (m.id in mine or mod.id in m.raw.get("conflicts", []))]


def run_file(path: Path) -> None:
    """Start a .bat/.cmd/.exe from the game folder with its own folder as working directory."""
    if path.suffix.lower() in (".bat", ".cmd"):
        run_detached(path)
    elif sys.platform == "win32":
        subprocess.Popen([str(path)], cwd=str(path.parent))


def launch_target(game: DetectedGame, mods: list[tuple[ModDef, ModStatus]]) -> str | None:
    """A mod may need the game started through its own launcher script (e.g. NMS.py)."""
    for m, s in mods:
        lf = m.raw.get("launch", {}).get("file")
        if lf and s.state not in ("not_installed", "unsupported") and (game.path / lf).exists():
            return str(game.path / lf)
    if game.store == "steam":
        return f"steam://rungameid/{game.store_id}"
    if game.store == "epic" and game.store_id:  # started directly, many games miss their Epic login
        return f"com.epicgames.launcher://apps/{game.store_id}?action=launch&silent=true"
    if game.store == "ubisoft" and game.store_id:
        return f"uplay://launch/{game.store_id}"
    return str(game.exe) if game.exe else None