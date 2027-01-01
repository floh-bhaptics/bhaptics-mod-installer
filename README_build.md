# bHaptics Mod Installer – build & maintenance notes (v0.3)

A small GUI that finds your VR games (Steam and Meta/Oculus libraries, plus manually added folders),
shows which bHaptics mods are available, and installs or updates them, including the mod loader they need.
The index currently has 57 mods: 50 for MelonLoader, 2 for BepInEx 5, 1 for BepInEx 6 (IL2CPP),
1 for UE4SS, and 3 without a loader (Titanfall 2 VR, Red Dead Redemption, No Man's Sky).

## Run from source (Windows)

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\python main.py
```

Build a single exe with `.\build.ps1` (local test builds; releases are built by GitHub Actions, see below). Output: `dist\bHapticsModInstaller.exe`.

## How it works

```
manifests/index.json        loaders + games + mods (data only, no code)
bhaptics_installer/
  app.py                    Flet GUI
  core/manifests.py         index loading: remote -> cache -> bundled, schema check
  core/stores.py            Steam (libraryfolders.vdf + appmanifest_*.acf), Meta (registry libraries), Epic
                            (.item files in ProgramData), GOG, EA and Ubisoft Connect (registry)
  core/games.py             matching installs to game definitions (Steam app id, Unity app.info, folder/exe/game name)
  core/loaders.py           data-driven loaders from the index (BepInEx, UE4SS, ...); detects a
                            doorstop_config.ini that keeps BepInEx from starting (wrong Doorstop
                            version or a target assembly that doesn't exist) and repairs it
  core/melonloader.py       MelonLoader detection + install (same logic as LavaGang's installer).
                            The proxy ends up as winhttp.dll (newer Windows versions don't load
                            version.dll from some game folders): 0.7.4+ ships it that way, older
                            versions are renamed. If winhttp.dll belongs to BepInEx, MelonLoader is
                            installed or kept as version.dll and the user gets a warning; before
                            BepInEx is installed into a MelonLoader game, the proxy goes back to version.dll.
  core/installer.py         mod status + generic step engine
  core/prereqs.py           requirements we can check but not install (TF2VR, Python, RedHook)
  core/pe_info.py           versions from DLLs without loading them (MelonInfo/BepInPlugin via dnfile, FileVersion via pefile)
  core/receipt.py           bhaptics-installer.json in each game folder (versions, file hashes, created folders)
  core/icons.py             thumbnails: Steam library cache -> Steam CDN header -> exe icon
assets/icon.ico             icon of the exe and its window; 16 - 24 px use a slightly bigger vest
assets/icon.png             logo in the app (both are drawn from assets/icon.svg)
scripts/scan.py             command-line check of what the installer detects
scripts/update_index.py     pins every mod/loader to its latest release (version, URL, SHA-256, DLL version)
scripts/sign_index.py       Ed25519 key generation, signing and verification of index.json
```

## Publishing a mod release (workflow)

1. On GitHub, create the release as a **draft**, attach the zip, then publish
   (with immutable releases on, assets can't be changed after publishing).
2. `python scripts/update_index.py --only <mod id>` (or without `--only` for everything).
   It prints a warning if the DLL inside the zip has a different version than the release tag.
3. Review `git diff manifests/index.json`.
4. `python scripts/sign_index.py sign` → writes `manifests/index.json.sig`.
5. Commit and push `index.json` **and** `index.json.sig`. Installers pick it up on their next start.

Loaders are only moved to new versions on purpose: `python scripts/update_index.py --loaders`.

## Publishing an installer release (workflow)

1. Bump `__version__` in `bhaptics_installer/__init__.py`, commit, push.
2. `git tag v<version>` + `git push origin v<version>` → `.github/workflows/release.yml` runs on a
   Windows runner: checks tag == `__version__` and that the bundled index is signed, runs `build.ps1`,
   creates a build provenance attestation for the exe and a **draft** release with the exe + `.sha256`
   and prepared notes. (Re-running the workflow for the same tag updates the draft's files.)
3. VirusTotal upload, edit the notes, publish the release.
4. `python scripts/update_index.py --installer` – reads the version from `__init__.py`, downloads the exe
   from the published release and writes the `installer` block: `{"version", "url", "sha256", "size",
   "notes"}`. (`--exe <path>` additionally compares a local build. Mods are not touched unless you add `--only`.)
5. `python scripts/sign_index.py sign`, commit and push `index.json` + `.sig`.

Code signing of the exe (planned, Certum cloud certificate) would be a step in the workflow between
build and attestation, in a protected `signing` environment that needs the maintainer's approval.

Installers from 0.6.0 on read that block from the **signed** list and show a banner with "Update now".
The update downloads the exe next to the running one (`.new`), checks the SHA-256, renames the running
exe to `.old` (Windows allows renaming a running exe, not overwriting it), puts the new one in its place,
starts it and closes. The new exe deletes the `.old` on its next start. If anything fails, the running exe
stays where it was. When the exe's folder is not writable (e.g. Program Files) or the app runs from source,
the banner offers "Download" (release page) instead. Older installers ignore the block.

## Signing setup (once)

1. `python scripts/sign_index.py keygen` – creates an encrypted private key in
   `%USERPROFILE%\.bhaptics-installer\` and prints the public key.
2. Paste the public key into `INDEX_PUBLIC_KEYS` in `bhaptics_installer/core/manifests.py`,
   sign the index, and build + release the installer.
3. Back up the private key offline. Never commit it or put it into GitHub secrets.

From then on, installers only accept a remote or cached index with a valid signature and a
`serial` not older than the one they already have. If the check fails, they fall back to the last
good cached copy or the list built into the exe, and show a warning.

**Index updates without a new exe:** on startup the app fetches `INDEX_URL` (default:
`manifests/index.json` on the `master` branch of `floh-bhaptics/bhaptics-mod-installer`, change it in
`core/manifests.py`). If that fails it uses the last downloaded copy, then the bundled one.
A mod with `requires_schema` higher than the app's `SCHEMA_VERSION` (now 2) shows "Needs newer installer".
Loaders are part of the index too, so a new BepInEx flavour doesn't need a new exe either.

**Detecting installed mods:** first our receipt, then the version inside the DLL in `detect.dll`
(`MelonInfo` or `BepInPlugin`), then just the presence of `detect.file`. A receipt with changed or missing
files shows as "Files changed" and offers a Repair. Files installed with `keep_existing` (config files)
are tracked but never flagged as changed.

**Pinned downloads:** every source in the index carries a `pinned` block written by
`update_index.py`: exact version, URL and SHA-256 per asset, plus the version of the mod's DLL.
The installer only downloads pinned URLs and refuses files whose hash doesn't match; it never asks
GitHub what "latest" is (no API rate limit for users). Manually installed mods are compared by DLL
version against `pinned.dll_version`. Sources without a `pinned` block (while developing) fall back
to the GitHub API.

## Manifest format (schema 2)

```jsonc
// loader (in "loaders"; MelonLoader is built in)
"ue4ss": { "name": "UE4SS",
           "source": { "type": "url", "url": "...", "version": "3.0.1" },   // or github_release
           "detect": "UE4SS.dll", "version_from": "changelog",             // or "file_version"
           "keep": ["Mods/mods.txt", "UE4SS-settings.ini"] }               // never overwritten

// game
{ "id": "behemoth", "name": "...", "engine": "unity",
  "stores": { "steam": 1707990, "meta": "<folder name in the Oculus Software dir>" },
  "unity": { "company": "...", "product": "..." },     // = MelonGame / <Game>_Data/app.info, matches any store
  "folder_names": ["..."], "exe_names": ["BHM/Binaries/Win64/BHM-Win64-Shipping.exe"],
  "exe_arch": "x64" }   // optional, only if an older game has an exe with the same name

// mod
{ "id": "...", "name": "...", "game": "<game id>", "author": "...", "description": "...", "homepage": "...",
  "requires_schema": 2,
  "requires": [ { "loader": "ue4ss", "version": "==3.0.1", "path": "BHM/Binaries/Win64" } ],
  "prerequisites": [ { "name": "...", "url": "...", "check": { "path_exists": "TF2VR" } } ],  // or {"python": ">=3.9,<3.12"}, or no check = hint
  // "optional": true on a prerequisite = warning with download link instead of blocking.
  // Added automatically: .NET 6 runtime check (MelonLoader on IL2CPP games), VC++ redist check (needs_vcredist).
  "warning": "shown in a confirmation dialog before the first install",
  "note": "always shown under the mod",
  "tested_stores": ["epic", "gog", "ea", "ubisoft"],   // optional: hides the "made for the Steam version" hint there
  "play_mode": "flat",   // optional: "vr" | "flat" | "flat+vr" - shown as a chip ("Flatscreen" etc.), searchable
  "source": { "type": "github_release", "repo": "owner/repo",
              // "tag_prefix": "rdr2-v"  for a repo with the releases of several mods (yuiver4/bhaptics-mod-releases):
              //                         update_index.py follows the newest release with that tag prefix
              "asset": "File.zip" | "asset_pattern": "*.zip" | "assets": ["a.dll", "b.dll"],
              "pinned": { "version": "2.0.0", "tag": "v2.0.0", "dll_version": "2.0.0",
                          "needs_vcredist": "x64",   // set by update_index.py if a native DLL imports msvcp140/vcruntime140
                          "assets": { "main": { "name": "...", "url": "...", "sha256": "...", "size": 123 } } } },
  // steps: {"action": "extract", ..., "keep_existing": true} for config files the user may edit. A skipped
  //   file only belongs to the mod if an earlier install of that mod created it - so a user's own UE4SS
  //   mods.txt survives an uninstall. Pair it with an "ensure_line" step for the mod's mods.txt entry.
  // other sources (pinned the same way by update_index.py):
  //   { "type": "url", "url": "...", "version": "1.0.1", "file": "Name.zip" }      e.g. a Notion attachment:
  //       https://bhaptics.notion.site/signed/<urlencoded "attachment:<file id>:<name>">?table=block&id=<block id>&spaceId=<space id>&download=true
  //   { "type": "bhaptics_release", "name": "bHaptics_Valheim" }   bHaptics' download service ("Download the mod"
  //       links in the Notion guides). Always serves the latest file -> re-run update_index.py when yuiver updates;
  //       until then the installer reports a checksum mismatch. Inspect new ones: python scripts/inspect_source.py bhaptics "<name>"
  "detect": { "dll": ["Mods/New.dll", "Mods/OldName.dll"] } | { "file": "some/file.lua" },
  "replaces": ["Mods/OldName.dll"],            // deleted before installing (renamed DLLs)
  "steps": [
    { "action": "extract", "asset": "...", "to": "Mods", "include": ["*.dll"], "exclude": [...],
      "strip_root": false, "flatten": false, "keep_existing": false },
    { "action": "copy", "asset": "a.dll", "to": "BepInEx/plugins", "name": "x.dll" },
    { "action": "mkdir", "path": "UserData/Foo" },
    { "action": "ensure_line", "file": "Mods/mods.txt", "line": "MyMod : 1",
      "match": "^\\s*MyMod\\s*:", "insert_before": "^;\\s*Built-in keybinds" },   // removed on uninstall
    { "action": "run", "file": "Setup.bat", "unless_exists": "venv" }               // opens a console window
  ],
  "launch": { "file": "Launch.bat" },          // the game's Launch button runs this instead
  // schema 3:
  "conflicts": ["other-mod-id"],              // variants that can't be installed together; the other one is uninstalled first
  "actions": [{ "label": "Start relay", "file": "Tool/relay.exe" }],   // extra buttons once installed
  "detect": { ..., "not_if": "file only another variant ships" },
  // loaders: "source": { ..., "tag": "v0.6.0" } pins a loader variant (e.g. "melonloader-0.6") to that release
  "uninstall_remove": ["folder created at runtime"] }
```

## Dev / test switches

| Env var | Effect |
|---|---|
| `BHMI_LOCAL_MANIFESTS=manifests` | use local manifests instead of the remote index |
| `BHMI_INDEX_URL=...` | different remote index |
| `BHMI_STEAM_PATH=...` | override the Steam root |
| `BHMI_META_LIBRARY=...` | add an extra Meta library root |
| `BHMI_FAKE_INTEL_CPU=1` | act as if the PC had an affected Intel CPU (tests the CPU fix on any PC) |

Cache, config and manually added folders are stored in `%LOCALAPPDATA%\bHapticsModInstaller`.

## Not done yet

- Epic / GOG / EA app detection (Titanfall 2 from the EA app has to be added manually)
- Check that the bHaptics Player is installed and running
- GitHub Action that builds `index.json` and adds asset SHA-256 hashes and the DLL version of each release
- Self-update check for the installer itself