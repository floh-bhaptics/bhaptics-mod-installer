"""Flet GUI for the bHaptics Mod Installer."""
from __future__ import annotations

import asyncio
import logging
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import flet as ft

from . import __version__
from .core import games as games_mod
from .core import cpufix, icons, installer, manifests, paths, prereqs, selfupdate
from .core.games import DetectedGame
from .core.installer import ModStatus
from .core.manifests import Index, ModDef

log = logging.getLogger("bhaptics_installer")

ACCENT = "#18B6C9"
MUTED = ft.Colors.ON_SURFACE_VARIANT

STATE_STYLE = {
    # state: (label, color)
    "installed": ("Installed", "#3FB950"),
    "update": ("Update available", "#E3B341"),
    "not_installed": ("Not installed", "#8B949E"),
    "modified": ("Files changed", "#F0883E"),
    "unsupported": ("Needs newer installer", "#F85149"),
}

STORE_LABEL = {"steam": "Steam", "meta": "Meta", "epic": "Epic", "gog": "GOG", "ea": "EA",
               "ubisoft": "Ubisoft", "manual": "Added manually"}


@dataclass
class ModEntry:
    mod: ModDef
    status: ModStatus


@dataclass
class GameEntry:
    game: DetectedGame
    thumb: icons.Thumbnail | None
    mods: list[ModEntry]
    cpu_risk: str | None = None  # "confirmed" / "possible": can crash on this CPU (see cpufix.py)


# --------------------------------------------------------------------------- helpers

def _simplify(text: str) -> str:
    """'Skydance's BEHEMOTH' -> 'skydances behemoth', so 'skydances' and 'behemoth' both match."""
    import re
    import unicodedata
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    t = re.sub(r"['’`]", "", t)
    return re.sub(r"[^a-z0-9]+", " ", t)


def open_path(target: str) -> None:
    if target.lower().endswith((".bat", ".cmd", ".exe")) and Path(target).exists():
        installer.run_file(Path(target))  # launchers/tools need their own folder as working dir
        return
    if sys.platform == "win32":
        os.startfile(target)  # noqa: S606 - also handles steam:// URLs
    elif sys.platform == "darwin":
        subprocess.Popen(["open", target])
    else:
        subprocess.Popen(["xdg-open", target])


# how a mod is played - flatscreen mods are marked so VR players are not surprised
PLAY_MODE_COLORS = {"vr": "#A371F7", "flat": "#58A6FF", "flat+vr": "#DB61A2"}


def pill(text: str, color: str) -> ft.Control:
    return ft.Container(
        content=ft.Text(text, size=11, weight=ft.FontWeight.W_600, color=color),
        bgcolor=ft.Colors.with_opacity(0.14, color),
        border_radius=ft.BorderRadius.all(20),
        padding=ft.Padding.symmetric(horizontal=10, vertical=3),
    )


def thumb_control(t: icons.Thumbnail | None) -> ft.Control:
    w, h = 156, 73  # Steam header aspect ratio (460x215)
    generic = ft.Icon(ft.Icons.SPORTS_ESPORTS_OUTLINED, size=32, color=MUTED)
    if t is None:
        inner: ft.Control = generic
    elif t.kind == "wide":
        fallback = ft.Image(src=t.fallback, width=48, height=48) if t.fallback else generic
        inner = ft.Image(src=t.src, width=w, height=h, fit=ft.BoxFit.COVER, error_content=fallback,
                         gapless_playback=True)
    else:
        inner = ft.Image(src=t.src, width=52, height=52, fit=ft.BoxFit.CONTAIN)
    return ft.Container(
        content=inner, width=w, height=h, alignment=ft.Alignment.CENTER,
        bgcolor=ft.Colors.SURFACE_CONTAINER_HIGHEST,
        border_radius=ft.BorderRadius.all(8), clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
    )


# --------------------------------------------------------------------------- app

class InstallerApp:
    def __init__(self, page: ft.Page):
        self.page = page
        self.index: Index | None = None
        self.entries: list[GameEntry] = []
        self.busy = False
        self.loading = False
        self.config = paths.load_config()

        self.subtitle = ft.Text("", size=12, color=MUTED)
        self.list_view = ft.ListView(expand=True, spacing=14, padding=ft.Padding.only(bottom=12))
        self.progress = ft.ProgressBar(value=0, color=ACCENT, bar_height=6, border_radius=3)
        self.progress_text = ft.Text("", size=12, color=MUTED)
        self.update_banner = ft.Container(visible=False)
        self.update_dismissed = False
        self.progress_box = ft.Container(
            content=ft.Column([self.progress_text, self.progress], spacing=6),
            padding=ft.Padding.symmetric(horizontal=4, vertical=8), visible=False,
        )

    # ---------------------------------------------------------------- layout
    def build(self) -> None:
        p = self.page
        p.title = "bHaptics Mod Installer"
        p.theme_mode = ft.ThemeMode.DARK
        p.theme = ft.Theme(color_scheme_seed=ACCENT)
        p.dark_theme = ft.Theme(color_scheme_seed=ACCENT)
        p.padding = ft.Padding.only(left=24, right=24, top=20, bottom=12)
        p.window.width, p.window.height = 960, 720
        p.window.min_width, p.window.min_height = 720, 480

        logo = ft.Container(
            content=ft.Icon(ft.Icons.VIBRATION, color=ft.Colors.BLACK, size=26),
            bgcolor=ACCENT, width=44, height=44, border_radius=ft.BorderRadius.all(12),
            alignment=ft.Alignment.CENTER,
        )
        self.cpu_btn = ft.IconButton(ft.Icons.MEMORY, tooltip="Intel CPU fix is active", visible=False,
                                     on_click=self.on_cpu_fix_info)
        header = ft.Row(
            [
                logo,
                ft.Column([ft.Text("bHaptics Mod Installer", size=22, weight=ft.FontWeight.BOLD),
                           self.subtitle], spacing=0, expand=True),
                ft.OutlinedButton(content="Add game folder", icon=ft.Icons.CREATE_NEW_FOLDER_OUTLINED,
                                  on_click=self.on_add_folder),
                self.cpu_btn,
                ft.IconButton(ft.Icons.LIST_ALT, tooltip="All supported games", on_click=self.on_show_supported),
                ft.IconButton(ft.Icons.DESCRIPTION_OUTLINED, tooltip="Open the log file (for bug reports)",
                              on_click=lambda _: open_path(str(paths.log_file()))),
                ft.IconButton(ft.Icons.REFRESH, tooltip="Rescan games and check for updates",
                              on_click=self.on_refresh),
            ],
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        self.search = ft.TextField(
            hint_text="Search installed games and mods…", prefix_icon=ft.Icons.SEARCH, dense=True,
            border_radius=10, content_padding=ft.Padding.symmetric(horizontal=12, vertical=10),
            on_change=self.on_search, on_submit=self.on_search, expand=True,
        )
        self.clear_btn = ft.IconButton(ft.Icons.CLOSE, tooltip="Clear search", visible=False,
                                       on_click=self.on_clear_search)
        self.count_text = ft.Text("", size=12, color=MUTED)
        search_row = ft.Row([self.search, self.clear_btn, self.count_text],
                            vertical_alignment=ft.CrossAxisAlignment.CENTER, spacing=8)
        p.add(ft.Column([header, ft.Divider(height=20), self.update_banner, search_row, self.list_view,
                         self.progress_box],
                        expand=True, spacing=12))

    # ---------------------------------------------------------------- data
    def _load(self) -> tuple[Index, list[GameEntry]]:
        """Runs in a worker thread: index, store scan, version checks, thumbnails."""
        index = manifests.load_index(os.environ.get("BHMI_LOCAL_MANIFESTS"))
        detected = games_mod.detect_games(index, self.config.get("manual_games", []))
        log.info("Index: %s (signed=%s, serial=%s); games found: %s", index.origin, index.signed, index.serial,
                 "; ".join(f"{g.game.id} [{g.store}] {g.path}" for g in detected) or "none")
        cpu_at_risk = cpufix.cpu_affected() and not cpufix.current_value()
        latest_cache: dict[str, str | None] = {}
        entries = []
        for g in detected:
            mods = []
            for m in index.mods_for(g.game.id):
                if m.id not in latest_cache:
                    latest_cache[m.id] = installer.latest_version(m)
                mods.append(ModEntry(m, installer.mod_status(g, m, latest_cache[m.id], index)))
            entries.append(GameEntry(g, icons.thumbnail(g), mods, cpufix.game_risk(g) if cpu_at_risk else None))
        return index, entries

    async def refresh(self) -> None:
        self.loading = True
        self.list_view.controls = [ft.Row([ft.ProgressRing(width=22, height=22, stroke_width=3),
                                           ft.Text("Looking for games…", color=MUTED)], spacing=12)]
        self.page.update()
        try:
            self.index, self.entries = await asyncio.to_thread(self._load)
        finally:
            self.loading = False
        origin = {"remote": "Mod list is up to date", "cache": "Offline - using the last downloaded mod list",
                  "bundled": "Using the built-in mod list", "local": "Using local manifests (dev mode)"}
        n_mods = len(self.index.mods)
        trust = "" if self.index.origin == "local" else ("  ·  signed" if self.index.signed else "  ·  unsigned")
        self.subtitle.value = f"v{__version__}  ·  {origin[self.index.origin]}  ·  {n_mods} mod(s) available{trust}"
        if self.index.problem:
            self.toast(f"{self.index.problem} The downloaded mod list was ignored.", error=True)
        self.render()

    # ---------------------------------------------------------------- self-update
    def show_update_banner(self) -> None:
        info = selfupdate.available(self.index) if self.index else None
        if not info or self.update_dismissed:
            self.update_banner.visible = False
            return
        version = str(info["version"])
        notes = info.get("notes") or "https://github.com/floh-bhaptics/bhaptics-mod-installer/releases"
        if selfupdate.can_replace_self():
            main_btn = ft.FilledButton(content="Update now", icon=ft.Icons.SYSTEM_UPDATE_ALT,
                                       disabled=self.busy, on_click=lambda _: self.page.run_task(self.do_self_update, info))
        else:  # running from source, or the exe's folder is not writable
            main_btn = ft.FilledButton(content="Download", icon=ft.Icons.OPEN_IN_NEW,
                                       on_click=lambda _: open_path(notes))

        def dismiss(_):
            self.update_dismissed = True
            self.update_banner.visible = False
            self.update_banner.update()

        self.update_banner.content = ft.Row([
            ft.Icon(ft.Icons.NEW_RELEASES_OUTLINED, color=ACCENT),
            ft.Text(f"Version {version} of the installer is available (you have {__version__}).", expand=True),
            ft.TextButton(content="Release notes", on_click=lambda _: open_path(notes)),
            main_btn,
            ft.IconButton(ft.Icons.CLOSE, tooltip="Not now", on_click=dismiss),
        ], vertical_alignment=ft.CrossAxisAlignment.CENTER, spacing=8)
        self.update_banner.bgcolor = ft.Colors.with_opacity(0.10, ACCENT)
        self.update_banner.border_radius = ft.BorderRadius.all(10)
        self.update_banner.padding = ft.Padding.symmetric(horizontal=12, vertical=6)
        self.update_banner.visible = True

    async def do_self_update(self, info: dict) -> None:
        if self.busy:
            return
        self._set_busy(True)
        try:
            await self._set_progress(0, f"Downloading installer {info['version']}…")
            exe = await asyncio.to_thread(
                selfupdate.apply, info, lambda f: self._progress_cb(f, f"Downloading installer {info['version']}…"))
            await self._set_progress(1, "Restarting…")
            selfupdate.restart(exe)
        except Exception as ex:  # noqa: BLE001 - the old exe is still in place, just report it
            log.exception("Self-update failed")
            self._set_busy(False)
            self.toast(f"The update failed: {ex} You can download it from the release page instead.", error=True)
            return
        await asyncio.sleep(0.5)
        try:
            await self.page.window.close()
        except Exception:  # noqa: BLE001
            pass
        os._exit(0)

    # ---------------------------------------------------------------- rendering
    @staticmethod
    def _matches(query: str, *texts: str) -> bool:
        """Every word of the query must appear somewhere (case-insensitive, ignores punctuation)."""
        hay = " ".join(_simplify(t) for t in texts if t)
        return all(word in hay for word in _simplify(query).split())

    def _entry_matches(self, e: GameEntry, query: str) -> bool:
        if not query.strip():
            return True
        g = e.game
        texts = [g.game.name, g.game.id, STORE_LABEL.get(g.store, g.store)]
        for m in e.mods:
            texts += [m.mod.name, m.mod.author, STATE_STYLE.get(m.status.state, ("",))[0]]
            if m.mod.play_mode:
                texts.append(manifests.PLAY_MODES[m.mod.play_mode])
            if m.status.loader:
                texts.append(m.status.loader.name)
        return self._matches(query, *texts)

    def render(self) -> None:
        self.show_update_banner()  # keeps "Update now" disabled while something else runs
        self.cpu_btn.visible = cpufix.set_by_installer(self.config)
        query = self.search.value or ""
        shown = [e for e in self.entries if self._entry_matches(e, query)]
        self.clear_btn.visible = bool(query)
        if query and self.entries:
            self.count_text.value = f"{len(shown)} of {len(self.entries)} games"
        else:
            self.count_text.value = f"{len(self.entries)} games found" if self.entries else ""
        if not self.entries:
            self.list_view.controls = [self.empty_state()]
        elif not shown:
            self.list_view.controls = [self.no_match_state(query)]
        else:
            self.list_view.controls = [self.game_card(e) for e in shown]
        self.page.update()

    def no_match_state(self, query: str) -> ft.Control:
        supported = [g for g in (self.index.games.values() if self.index else [])
                     if self._matches(query, g.name, g.id)]
        if supported:  # a mod exists, but the game wasn't found on this PC
            names = ", ".join(g.name for g in supported[:5])
            text = (f"There is a mod for {names}, but the game wasn't found on this PC. "
                    "If it's installed somewhere else, add its folder.")
            action: ft.Control = ft.FilledButton(content="Add game folder", icon=ft.Icons.CREATE_NEW_FOLDER_OUTLINED,
                                                 on_click=self.on_add_folder)
        else:
            text = f"No mod in the list matches \"{query}\"."
            action = ft.TextButton(content="Show all supported games", icon=ft.Icons.LIST_ALT,
                                   on_click=self.on_show_supported)
        return ft.Container(
            content=ft.Column([ft.Icon(ft.Icons.SEARCH_OFF, size=40, color=MUTED),
                               ft.Text(text, color=MUTED, text_align=ft.TextAlign.CENTER), action],
                              horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=10),
            padding=30, alignment=ft.Alignment.CENTER,
        )

    def on_search(self, _=None) -> None:
        if not self.loading:  # while scanning, the query is applied as soon as the list is ready
            self.render()

    def on_clear_search(self, _=None) -> None:
        self.search.value = ""
        if not self.loading:
            self.render()
        else:
            self.search.update()

    def empty_state(self) -> ft.Control:
        names = ", ".join(g.name for g in self.index.games.values()) if self.index else ""
        return ft.Container(
            content=ft.Column(
                [
                    ft.Icon(ft.Icons.SEARCH_OFF, size=48, color=MUTED),
                    ft.Text("No supported games found", size=18, weight=ft.FontWeight.W_600),
                    ft.Text(f"Supported right now: {names}", color=MUTED, text_align=ft.TextAlign.CENTER),
                    ft.Text("Installed somewhere unusual? Add the game folder manually.", color=MUTED),
                    ft.FilledButton(content="Add game folder", icon=ft.Icons.CREATE_NEW_FOLDER_OUTLINED,
                                    on_click=self.on_add_folder),
                ],
                horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=10,
            ),
            padding=40, alignment=ft.Alignment.CENTER,
        )

    def game_card(self, e: GameEntry) -> ft.Control:
        g = e.game
        chips = [pill(STORE_LABEL.get(g.store, g.store), ACCENT)]
        if g.il2cpp is not None:
            chips.append(pill("IL2CPP" if g.il2cpp else "Mono", "#8B949E"))
        loaders = {m.status.loader.id: m.status.loader for m in e.mods if m.status.loader}
        for ls in loaders.values():
            ver = ls.version if ls.version not in (None, "unknown") else ""
            chips.append(pill(f"{ls.name} {ver}".strip() if ls.version else f"No {ls.name}",
                              "#A371F7" if ls.version else "#8B949E"))

        launch_target = installer.launch_target(g, [(m.mod, m.status) for m in e.mods])
        header = ft.Row(
            [
                thumb_control(e.thumb),
                ft.Column(
                    [
                        ft.Text(g.game.name, size=17, weight=ft.FontWeight.W_600),
                        ft.Row(chips, spacing=6, wrap=True),
                        ft.Text(str(g.path), size=11, color=MUTED, selectable=True,
                                max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                    ],
                    spacing=6, expand=True,
                ),
                ft.IconButton(ft.Icons.FOLDER_OPEN_OUTLINED, tooltip="Open game folder",
                              on_click=lambda _, p=str(g.path): open_path(p)),
                ft.IconButton(ft.Icons.PLAY_ARROW_ROUNDED, tooltip="Launch game",
                              disabled=launch_target is None,
                              on_click=lambda _, t=launch_target: open_path(t)),
            ] + ([ft.IconButton(ft.Icons.LINK_OFF, tooltip="Remove this folder from the list "
                                "(nothing is deleted on disk)", disabled=self.busy,
                                on_click=lambda _, p=str(g.path): self.page.run_task(self.on_remove_folder, p))]
                 if g.store == "manual" else []),
            spacing=16, vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        mod_rows = [self.mod_row(e, m) for m in e.mods]
        if e.cpu_risk and any(m.status.state not in ("not_installed", "unsupported") for m in e.mods):
            mod_rows.append(self.cpu_line(e))
        return ft.Container(
            content=ft.Column([header, ft.Divider(height=1, color=ft.Colors.OUTLINE_VARIANT), *mod_rows],
                              spacing=12),
            bgcolor=ft.Colors.SURFACE_CONTAINER, border_radius=ft.BorderRadius.all(14),
            border=ft.Border.all(1, ft.Colors.OUTLINE_VARIANT), padding=16,
        )

    def mod_row(self, ge: GameEntry, me: ModEntry) -> ft.Control:
        m, s = me.mod, me.status
        label, color = STATE_STYLE.get(s.state, (s.state, "#8B949E"))

        versions = []
        if s.installed_version:
            via = " (manual install)" if s.detected_via == "dll" else ""
            versions.append(f"v{s.installed_version} installed{via}")
        if s.latest_version and s.state in ("not_installed", "update"):
            versions.append(f"v{s.latest_version} available")
        if s.loader and not s.loader.ok and s.state in ("not_installed", "update", "modified"):
            versions.append(f"{s.loader.name} will be installed too" if not s.loader.version
                            else f"{s.loader.name} will be repaired too" if s.loader.problem
                            else f"{s.loader.name} will be updated too")

        action = {"not_installed": ("Install", ft.Icons.DOWNLOAD),
                  "update": ("Update", ft.Icons.UPGRADE),
                  "modified": ("Repair", ft.Icons.BUILD_OUTLINED)}.get(s.state)
        tip = None
        if s.state == "installed" and not s.loader_ok:
            # the mod itself is fine - only its mod loader is missing or too old
            if s.loader.problem:
                action = (f"Repair {s.loader.name}", ft.Icons.BUILD_OUTLINED)
            else:
                verb = "Update" if s.loader.version else "Install"
                action = (f"{verb} {s.loader.name}", ft.Icons.UPGRADE)
        if s.state == "modified" or (s.state == "installed" and not s.loader_ok):
            found, todo = s.repair_details()
            if found:
                tip = ("Found:\n" + "\n".join(f"• {f}" for f in found)
                       + "\n\nThis will " + ", then ".join(todo) + ".")
        blocked = bool(s.missing_prereqs) and s.state != "installed"
        buttons: list[ft.Control] = []
        if action:
            buttons.append(ft.FilledButton(content=action[0], icon=action[1], disabled=self.busy or blocked,
                                           tooltip=tip,
                                           on_click=lambda _, a=ge, b=me: self.run_install(a, b)))
        menu_items = []
        if s.state not in ("not_installed", "unsupported"):
            menu_items += [
                ft.PopupMenuItem(content="Reinstall", icon=ft.Icons.REFRESH,
                                 on_click=lambda _, a=ge, b=me: self.run_install(a, b)),
                ft.PopupMenuItem(content="Uninstall", icon=ft.Icons.DELETE_OUTLINE,
                                 on_click=lambda _, a=ge, b=me: self.confirm_uninstall(a, b)),
            ]
        if m.homepage:
            menu_items.append(ft.PopupMenuItem(content="Open mod page", icon=ft.Icons.OPEN_IN_NEW,
                                               on_click=lambda _, u=m.homepage: open_path(u)))
        if s.state not in ("not_installed", "unsupported"):
            for act in m.raw.get("actions", []):
                target = ge.game.path / act["file"]
                buttons.insert(0, ft.OutlinedButton(content=act.get("label", "Start"), icon=ft.Icons.PLAY_ARROW,
                                                    disabled=not target.exists(),
                                                    on_click=lambda _, t=str(target): open_path(t)))
        if menu_items:
            buttons.append(ft.PopupMenuButton(items=menu_items, icon=ft.Icons.MORE_VERT, disabled=self.busy))

        info_lines: list[ft.Control] = []
        for p in s.missing_prereqs:
            info_lines.append(self.link_line(ft.Icons.ERROR_OUTLINE, "#F85149", f"Missing: {p['name']}", p.get("url")))
        for p in s.prereq_warnings:
            info_lines.append(self.link_line(ft.Icons.WARNING_AMBER_ROUNDED, "#E3B341",
                                             f"Not found: {p['name']}. {p.get('why', '')}".strip(), p.get("url")))
        for p in prereqs.hints(m.raw.get("prerequisites", [])):
            info_lines.append(self.link_line(ft.Icons.INFO_OUTLINE, MUTED, f"Also needs: {p['name']}", p.get("url")))
        if m.raw.get("warning") and s.state == "not_installed":
            info_lines.append(self.link_line(ft.Icons.WARNING_AMBER_ROUNDED, "#E3B341", m.raw["warning"], None))
        if ge.game.store not in ("steam", "meta", "manual", *m.raw.get("tested_stores", [])):
            made_for = "Steam" if "steam" in ge.game.game.stores else "Meta"
            info_lines.append(self.link_line(
                ft.Icons.INFO_OUTLINE, MUTED, f"This mod was made for the {made_for} version of the game. It may not "
                f"work with the {STORE_LABEL.get(ge.game.store, ge.game.store)} version.", None))
        if m.raw.get("note"):
            info_lines.append(self.link_line(ft.Icons.LIGHTBULB_OUTLINE, MUTED, m.raw["note"], None))

        return ft.Row(
            [
                ft.Icon(ft.Icons.VIBRATION, color=ACCENT, size=20),
                ft.Column(
                    [
                        ft.Row([ft.Text(m.name, weight=ft.FontWeight.W_600), pill(label, color),
                                *([pill(manifests.PLAY_MODES[m.play_mode], PLAY_MODE_COLORS[m.play_mode])]
                                  if m.play_mode else [])], spacing=10, wrap=True),
                        ft.Text(f"by {m.author}" + (f"  ·  {m.description}" if m.description else ""),
                                size=12, color=MUTED, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS),
                        ft.Text("  ·  ".join(versions), size=12, color=MUTED, visible=bool(versions)),
                        *info_lines,
                    ],
                    spacing=3, expand=True,
                ),
                *buttons,
            ],
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

    def link_line(self, icon, color: str, text: str, url: str | None) -> ft.Control:
        row: list[ft.Control] = [ft.Icon(icon, size=14, color=color),
                                 ft.Text(text, size=12, color=color, expand=True)]
        if url:
            row.append(ft.TextButton(content="Get it", icon=ft.Icons.OPEN_IN_NEW,
                                     on_click=lambda _, u=url: open_path(u)))
        return ft.Row(row, spacing=6, vertical_alignment=ft.CrossAxisAlignment.START)

    # ---------------------------------------------------------------- Intel CPU fix (cpufix.py)
    def cpu_line(self, e: GameEntry) -> ft.Control:
        def ask(_):
            self.ask_cpu_fix(e)
        if e.cpu_risk == "confirmed":
            return ft.Row([ft.Icon(ft.Icons.WARNING_AMBER_ROUNDED, size=16, color="#E3B341"),
                           ft.Text("This game is known to crash on your Intel CPU.", size=12, color="#E3B341",
                                   expand=True),
                           ft.OutlinedButton(content="Fix it", icon=ft.Icons.BUILD_OUTLINED, disabled=self.busy,
                                             on_click=ask)],
                          spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        return ft.Row([ft.TextButton(content="Game crashes on start?", icon=ft.Icons.HELP_OUTLINE,
                                     disabled=self.busy, on_click=ask)])

    def ask_cpu_fix(self, e: GameEntry) -> None:
        name = e.game.game.name
        if e.cpu_risk == "confirmed":
            why = f"{name} is known to crash on newer Intel CPUs like yours, with or without mods."
        else:
            why = (f"{name} contains an old software library that can crash on newer Intel CPUs like yours. "
                   "If the game runs fine, you don't need this.")

        async def fix(_):
            self.page.pop_dialog()
            try:
                await asyncio.to_thread(cpufix.apply, self.config)
            except OSError as ex:
                log.exception("Setting the CPU fix failed")
                self.toast(f"The fix could not be applied: {ex}", error=True)
                return
            await self.refresh()
            self.show_restart_hint("Fix applied")

        self.page.show_dialog(ft.AlertDialog(
            title=ft.Text("Apply the Intel CPU fix?"),
            content=ft.Container(ft.Column([
                ft.Text(why),
                ft.Text("The installer can fix this for all games with this problem. It sets the Windows user "
                        f"variable {cpufix.VAR}, and you can undo it at any time."),
                ft.Text("Some other programs may calculate checksums a bit slower.", color=MUTED, size=12),
            ], tight=True, spacing=8), width=480),
            actions=[ft.TextButton(content="Not now", on_click=lambda _: self.page.pop_dialog()),
                     ft.FilledButton(content="Apply fix", on_click=fix)],
        ))

    def show_restart_hint(self, title: str) -> None:
        self.page.show_dialog(ft.AlertDialog(
            modal=True, title=ft.Text(title),
            content=ft.Container(ft.Text("Now exit Steam and the Meta app completely (closing the window is not enough) "
                                         "and start them again. Until then, games still start without the change."),
                                 width=480),
            actions=[ft.FilledButton(content="OK", on_click=lambda _: self.page.pop_dialog())],
        ))

    def on_cpu_fix_info(self, _=None) -> None:
        async def undo(_):
            self.page.pop_dialog()
            try:
                await asyncio.to_thread(cpufix.undo, self.config)
            except OSError as ex:
                log.exception("Undoing the CPU fix failed")
                self.toast(f"The fix could not be removed: {ex}", error=True)
                return
            await self.refresh()
            self.show_restart_hint("Fix removed")

        self.page.show_dialog(ft.AlertDialog(
            title=ft.Text("Intel CPU fix is active"),
            content=ft.Container(ft.Text(
                "It keeps some older games from crashing on newer Intel CPUs. It stays active when you uninstall "
                "a mod, because other games may need it."), width=480),
            actions=[ft.TextButton(content="Undo CPU fix", on_click=undo),
                     ft.FilledButton(content="Keep it", on_click=lambda _: self.page.pop_dialog())],
        ))

    # ---------------------------------------------------------------- progress
    async def _set_progress(self, value: float, text: str) -> None:
        self.progress.value = value
        self.progress_text.value = text
        self.progress_box.update()

    def _progress_cb(self, value: float, text: str) -> None:  # called from worker threads
        self.page.run_task(self._set_progress, value, text)

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        self.progress_box.visible = busy
        if busy:
            self.progress.value, self.progress_text.value = 0, "Starting…"
        self.render()

    def show_warnings(self, title: str, warnings: list[str]) -> None:
        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Row([ft.Icon(ft.Icons.WARNING_AMBER_ROUNDED, color="#D29922"), ft.Text(title)], spacing=8),
            content=ft.Column([ft.Text(w) for w in warnings], tight=True, width=480),
            actions=[ft.TextButton(content="OK", on_click=lambda _: self.page.pop_dialog())],
        )
        self.page.show_dialog(dlg)

    def toast(self, text: str, error: bool = False) -> None:
        self.page.show_dialog(ft.SnackBar(
            ft.Text(text, color=ft.Colors.WHITE if error else None),
            bgcolor="#8E1519" if error else None, duration=ft.Duration(seconds=7),
        ))

    # ---------------------------------------------------------------- actions
    async def run_install(self, ge: GameEntry, me: ModEntry) -> None:
        if self.busy:
            return
        parts: list[ft.Control] = []
        conflicts = installer.conflicting_installed(me.mod, [(x.mod, x.status) for x in ge.mods])
        if conflicts:
            names = ", ".join(c.name for c in conflicts)
            parts.append(ft.Text(f"{names} can't be used together with {me.mod.name}. "
                                 f"It will be uninstalled first.", weight=ft.FontWeight.W_600))
        warning = me.mod.raw.get("warning")
        if warning and me.status.state == "not_installed":
            parts.append(ft.Text(warning))
        scripts = installer.planned_scripts(ge.game, me.mod)
        if scripts:  # every install/update that runs a script asks first, not only the first one
            parts.append(ft.Text("The installer will run these scripts from the mod in a console window:",
                                 weight=ft.FontWeight.W_600))
            parts += [ft.Text(f"•  {s}", font_family="Consolas") for s in scripts]
            parts.append(ft.Text("Only continue if you trust this mod.", color=MUTED, size=12))
        if not parts:
            await self._do_install(ge, me)
            return

        async def go(_):
            self.page.pop_dialog()
            await self._do_install(ge, me, uninstall_first=conflicts)
        verb = "Update" if me.status.state == "update" else "Install"
        self.page.show_dialog(ft.AlertDialog(
            title=ft.Text(f"{verb} {me.mod.name}?"),
            content=ft.Container(ft.Column(parts, tight=True, spacing=8), width=480),
            actions=[ft.TextButton(content="Cancel", on_click=lambda _: self.page.pop_dialog()),
                     ft.FilledButton(content=f"{verb} anyway", on_click=go)],
        ))

    async def _do_install(self, ge: GameEntry, me: ModEntry, uninstall_first: list | None = None) -> None:
        self._set_busy(True)
        installed = False
        try:
            for other in uninstall_first or []:
                log.info("Uninstalling %s (conflicts with %s)", other.id, me.mod.id)
                await asyncio.to_thread(installer.uninstall_mod, ge.game, other)
            res = await asyncio.to_thread(installer.install_mod, ge.game, me.mod, self.index, self._progress_cb)
            log.info("Installed %s %s into %s", me.mod.id, res.version, ge.game.path)
            installed = True
            msg = f"{me.mod.name} v{res.version} installed."
            if res.opened:
                msg += f" A setup window opened ({', '.join(res.opened)}) - follow the steps there."
            elif ge.game.il2cpp and me.status.loader and not me.status.loader.version:
                msg += f" The first start with {me.status.loader.name} can take a few minutes."
            self.toast(msg)
            if res.warnings:
                self.show_warnings(f"{me.mod.name} installed - please note", res.warnings)
        except PermissionError as ex:
            log.exception("Install of %s into %s failed", me.mod.id, ge.game.path)
            self.toast(self.permission_message(ex, ge), error=True)
        except Exception as ex:  # show anything else to the user instead of failing silently
            log.exception("Install of %s into %s failed", me.mod.id, ge.game.path)
            self.toast(f"Installation failed: {ex} (details in installer.log)", error=True)
        finally:
            self._set_busy(False)
            await self.refresh()
        if installed and ge.cpu_risk == "confirmed":
            self.ask_cpu_fix(ge)

    def permission_message(self, ex: PermissionError, ge: GameEntry) -> str:
        f = getattr(ex, "filename", None) or "?"
        where = str(f).lower()
        if where.startswith(str(paths.cache_dir()).lower()):
            return (f"Windows denied access to a downloaded file ({Path(f).name}). This is usually an "
                    "antivirus still scanning it - please try again in a moment.")
        hint = "Make sure the game is fully closed (check Task Manager for leftover game processes)."
        if "program files" in where and "steam" not in where:
            hint = "This folder needs administrator rights: start the installer with \"Run as administrator\"."
        return f"Windows denied access to {f}. {hint} Details in installer.log."

    def confirm_uninstall(self, ge: GameEntry, me: ModEntry) -> None:
        async def do_it(_):
            self.page.pop_dialog()
            try:
                await asyncio.to_thread(installer.uninstall_mod, ge.game, me.mod)
                loader = f" {me.status.loader.name} was left in place." if me.status.loader else ""
                self.toast(f"{me.mod.name} removed.{loader}")
            except PermissionError as ex:
                log.exception("Uninstall of %s from %s failed", me.mod.id, ge.game.path)
                self.toast(self.permission_message(ex, ge), error=True)
            await self.refresh()

        self.page.show_dialog(ft.AlertDialog(
            title=ft.Text(f"Uninstall {me.mod.name}?"),
            content=ft.Text(f"This removes the mod files from\n{ge.game.path}"),
            actions=[ft.TextButton(content="Cancel", on_click=lambda _: self.page.pop_dialog()),
                     ft.FilledButton(content="Uninstall", on_click=do_it)],
        ))

    def on_show_supported(self, _=None) -> None:
        if not self.index:
            return
        found = {e.game.game.id for e in self.entries}
        games = sorted(self.index.games.values(), key=lambda g: g.name.lower())
        column = ft.Column(scroll=ft.ScrollMode.AUTO, spacing=6)
        title = ft.Text("")

        def fill(query: str = "") -> None:
            rows = []
            for g in games:
                mods = self.index.mods_for(g.id)
                modes = sorted({manifests.PLAY_MODES[m.play_mode] for m in mods if m.play_mode})
                if query and not self._matches(query, g.name, g.id, *[m.name for m in mods],
                                               *[m.author for m in mods], *modes):
                    continue
                n = len(mods)
                flat_only = bool(mods) and all(m.play_mode == "flat" for m in mods)
                rows.append(ft.Row([
                    ft.Icon(ft.Icons.CHECK_CIRCLE if g.id in found else ft.Icons.RADIO_BUTTON_UNCHECKED,
                            size=16, color="#3FB950" if g.id in found else MUTED),
                    ft.Text(g.name, expand=True),
                    *([pill("Flatscreen", PLAY_MODE_COLORS["flat"])] if flat_only else []),
                    ft.Text(f"{n} mod" + ("s" if n != 1 else ""), size=12, color=MUTED),
                ], spacing=8))
            column.controls = rows or [ft.Text("No supported game matches.", color=MUTED)]
            title.value = (f"Supported games ({len(rows)} of {len(games)})" if query
                           else f"Supported games ({len(games)})")

        def on_change(ev) -> None:
            fill(ev.control.value or "")
            column.update()
            title.update()

        fill()
        search = ft.TextField(hint_text="Search…", prefix_icon=ft.Icons.SEARCH, dense=True, autofocus=True,
                              border_radius=10, on_change=on_change)
        self.page.show_dialog(ft.AlertDialog(
            title=title,
            content=ft.Container(ft.Column([search, ft.Container(column, expand=True)], spacing=10,
                                           horizontal_alignment=ft.CrossAxisAlignment.STRETCH),
                                 width=460, height=460),
            actions=[ft.TextButton(content="Close", on_click=lambda _: self.page.pop_dialog())],
        ))

    async def on_refresh(self, _=None) -> None:
        prereqs.clear_cache()  # e.g. the user just installed .NET or the VC++ redistributable
        if not self.busy:
            await self.refresh()

    async def on_add_folder(self, _=None) -> None:
        path = await ft.FilePicker().get_directory_path(dialog_title="Select the game folder (where the .exe is)")
        if not path:
            return
        manual = self.config.setdefault("manual_games", [])
        if path not in manual:
            manual.append(path)
            paths.save_config(self.config)
        await self.refresh()
        if not any(str(e.game.path) == path for e in self.entries):
            self.toast("No supported game was recognised in that folder.", error=True)


    async def on_remove_folder(self, path: str) -> None:
        manual = self.config.setdefault("manual_games", [])
        norm = lambda x: str(Path(x)).rstrip("\\/").lower()  # noqa: E731
        self.config["manual_games"] = [p for p in manual if norm(p) != norm(path)]
        paths.save_config(self.config)
        log.info("Removed manual game folder %s", path)
        await self.refresh()


async def main(page: ft.Page) -> None:
    paths.setup_logging()
    log.info("bHaptics Mod Installer %s started", __version__)
    await asyncio.to_thread(selfupdate.cleanup_old)
    app = InstallerApp(page)
    app.build()
    await app.refresh()