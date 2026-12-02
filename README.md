# bHaptics Mod Installer (v0.1 – demo)

A small GUI that finds your VR games (Steam and Meta/Oculus libraries, plus manually added folders),
shows which bHaptics mods are available, and installs or updates them, including the mod loader.
Right now it ships only one mod (Gunman Contracts) as a demo.

## Run from source (Windows)

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\python main.py
```

Build a single exe with `.\build.ps1`. Output: `dist\bHapticsModInstaller.exe`.

## How it works

```
manifests/index.json        games + mods (data only, no code)
bhaptics_installer/
  app.py                    Flet GUI
  core/manifests.py         index loading: remote -> cache -> bundled, schema check
  core/stores.py            Steam (libraryfolders.vdf + appmanifest_*.acf) and Meta (registry libraries)
  core/games.py             matching installs to game definitions (Steam app id, Unity app.info, folder name)
  core/melonloader.py       MelonLoader detection + install (same logic as LavaGang's installer)
  core/installer.py         mod status + generic step engine (extract / copy / mkdir)
  core/pe_info.py           versions from DLLs without loading them (MelonInfo via dnfile, FileVersion via pefile)
  core/receipt.py           bhaptics-installer.json in each game folder (what we installed, versions, file hashes)
  core/icons.py             thumbnails: Steam library cache -> Steam CDN header -> exe icon
scripts/scan.py             command-line check of what the installer detects
```

**Index updates without a new exe:** on startup the app fetches `INDEX_URL` (default:
`manifests/index.json` on the `main` branch of `floh-bhaptics/bhaptics-mod-installer`, change it in
`core/manifests.py`). If that fails it uses the last downloaded copy, then the bundled one.
A mod with `requires_schema` higher than the app's `SCHEMA_VERSION` shows "Needs newer installer".

**Detecting installed mods:** first our receipt, then the `MelonInfo` version read from the DLL
in `detect.melon_dll`, which covers manual installs. A receipt with changed or missing files shows as
"Files changed" and offers a Repair.

**Latest version:** the GitHub API's `releases/latest` tag, cached for 1 h. If the API is rate-limited,
the app falls back to the `releases/latest/download/<asset>` URL. It can still install then, but it
can't tell whether an update is available.

## Manifest format (schema 1)

```jsonc
// game
{ "id": "gunman-contracts", "name": "...", "engine": "unity",
  "stores": { "steam": 2421750, "meta": "<folder name in the Oculus Software dir>" },
  "unity": { "company": "ANB_Seth", "product": "GunmanContracts" },   // from <Game>_Data/app.info
  "folder_names": ["..."], "exe_names": ["..."] }

// mod
{ "id": "...", "name": "...", "game": "<game id>", "author": "...", "description": "...", "homepage": "...",
  "requires_schema": 1,
  "requires": [ { "loader": "melonloader", "version": ">=0.6.0" } ],
  "source": { "type": "github_release", "repo": "owner/repo", "asset": "File.zip" },
  "detect": { "melon_dll": "Mods/File.dll" },
  "steps": [ { "action": "extract", "to": "Mods", "include": ["*.dll"], "strip_root": false },
             { "action": "copy", "to": "UserLibs", "name": "x.dll" },
             { "action": "mkdir", "path": "UserData/Foo" } ] }
```

## Dev / test switches

| Env var | Effect |
|---|---|
| `BHMI_LOCAL_MANIFESTS=manifests` | use local manifests instead of the remote index |
| `BHMI_INDEX_URL=...` | different remote index |
| `BHMI_STEAM_PATH=...` | override the Steam root |
| `BHMI_META_LIBRARY=...` | add an extra Meta library root |

Cache, config and manually added folders are stored in `%LOCALAPPDATA%\bHapticsModInstaller`.

## Not done yet

- BepInEx / UE4SS / Northstar / RedHook loaders (add them next to `core/melonloader.py` and register them in `LOADERS`)
- Epic / GOG detection
- Check that the bHaptics Player is installed and running
- GitHub Action that builds `index.json` from per-mod files and adds asset SHA-256 hashes
- Self-update check for the installer itself
