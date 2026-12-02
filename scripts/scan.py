"""Command-line check of what the installer sees, without the GUI.

    python scripts/scan.py                 # uses the remote/cached/bundled index
    python scripts/scan.py manifests       # uses local manifests (for testing new ones)
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bhaptics_installer.core import games, installer, manifests, paths  # noqa: E402

index = manifests.load_index(sys.argv[1] if len(sys.argv) > 1 else None)
print(f"Index: {index.origin}, {len(index.games)} game(s), {len(index.mods)} mod(s)\n")

found = games.detect_games(index, paths.load_config().get("manual_games", []))
if not found:
    print("No supported games found.")
for g in found:
    print(f"{g.game.name}  [{g.store} {g.store_id or ''}]  {g.arch}  il2cpp={g.il2cpp}")
    print(f"  {g.path}")
    for m in index.mods_for(g.game.id):
        s = installer.mod_status(g, m, installer.latest_version(m), index)
        ld = f"{s.loader.name}={s.loader.version} ok={s.loader.ok}" if s.loader else "no loader"
        miss = f"  MISSING: {[p['name'] for p in s.missing_prereqs]}" if s.missing_prereqs else ""
        print(f"  - {m.name}: {s.state}  installed={s.installed_version} (via {s.detected_via})  "
              f"latest={s.latest_version}  {ld}{miss}")
    print()
