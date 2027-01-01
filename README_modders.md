# Maintaining the mod list – cheat sheet

Copy-paste commands for everything that comes up regularly: adding and updating mods, signing the
mod list, building and releasing the installer. All commands are for the Windows **command prompt
(CMD)** and run from the repository folder. Background and the full manifest format are in
[README_build.md](README_build.md).

**Contents**

1. [One-time setup](#1-one-time-setup)
2. [Update a mod to a new version](#2-update-a-mod-to-a-new-version)
3. [Add a new mod](#3-add-a-new-mod)
4. [Sign and publish the mod list](#4-sign-and-publish-the-mod-list)
5. [Build the installer](#5-build-the-installer)
6. [Release a new installer version](#6-release-a-new-installer-version)
7. [Other useful commands](#7-other-useful-commands)
8. [Troubleshooting](#8-troubleshooting)

---

## 1. One-time setup

```bat
git clone https://github.com/floh-bhaptics/bhaptics-mod-installer.git
cd bhaptics-mod-installer
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

In every new CMD window, run `.venv\Scripts\activate` first. The prompt then starts with `(.venv)`.

**Signing key:** signing needs the private key file
`%USERPROFILE%\.bhaptics-installer\index_signing_key.pem` and its password. Only the maintainer
has these. Never commit the key and never put it into GitHub secrets. Whoever has it can publish a
mod list that every installer trusts.

**GitHub token (recommended):** `update_index.py` asks GitHub about releases. Without a token,
GitHub allows only 60 requests per hour, and a full update needs more than that. To get a token,
create a fine-grained token at <https://github.com/settings/personal-access-tokens>. It needs
read-only access to public repositories and no other permissions. Then set it for the current CMD
window only:

```bat
set GITHUB_TOKEN=github_pat_...
```

Don't use `setx`, because that stores the token permanently. Delete the token on GitHub when
you're done.

---

## 2. Update a mod to a new version

**Which mods have new releases?** Check all repos in one go. This only reads, nothing is changed:

```bat
python scripts\check_updates.py
```

It lists every mod whose repository has a newer release than the one in the index (also yuiver's
repo and bHaptics' download service), releases whose file was replaced under the same tag, and
newer pre-releases as a hint. Options: `--all` (also show what's up to date), `--author yuiver`
(one author only), `--loaders` (MelonLoader, BepInEx, UE4SS too).

No token needed: without one, the script reads GitHub's public release pages and finds new
releases. With a [GitHub token](#1-one-time-setup) set, it uses the API instead and also
reports replaced files and pre-releases.

Typical case: you published a new release of a mod on GitHub.

1. Publish the release on GitHub, with the ZIP attached and a **new tag**. With immutable releases,
   a fix always needs a new tag, never a replaced file.
2. Pin the new version. This writes the version, download URL, SHA-256 and DLL version into the
   index:

   ```bat
   python scripts\update_index.py --only into-black-bhaptics
   ```

   Several mods at once: `--only mod-a mod-b mod-c`. All mods: leave out `--only` (needs the token).
   The script warns if the DLL inside the ZIP reports a different version than the release tag.
3. [Sign and publish](#4-sign-and-publish-the-mod-list).

Mod ids are the `"id"` values in `manifests\index.json`. To find one, search the file for the repo
name.

**yuiver's mods** (all in one repo, `yuiver4/bhaptics-mod-releases`) work the same way. The script
follows the newest release whose tag starts with the mod's prefix, e.g. `rdr2-v`:

```bat
python scripts\update_index.py --only rdr2-bhaptics
```

**Subnautica (yuiver)** is still downloaded from bHaptics' own download service. It always serves
the newest file, so after yuiver updates it the installer reports a checksum mismatch until you run:

```bat
python scripts\update_index.py --only subnautica-bhaptics-yuiver
```

---

## 3. Add a new mod

### a) Find out what's in the release

```bat
python scripts\inspect_source.py url https://github.com/OWNER/REPO/releases/download/TAG/File.zip
```

This shows the file list, SHA-256, version guess and whether it needs the Visual C++ runtime. The
result is also written to `inspect_source.txt`.

### b) Add the game, if it isn't in the list yet

In `manifests\index.json`, add an entry to `"games"`:

```json
{ "id": "into-black", "name": "Into Black", "engine": "unity",
  "stores": { "steam": 3606610 },
  "unity": { "company": "The Binary Mill", "product": "Into Black" } }
```

- **Steam ID:** take it from the store page URL (`store.steampowered.com/app/<ID>/...`) or from
  steamdb.info. Don't guess it! A wrong ID means the game isn't found and shows a wrong picture.
- **`unity`:** for Unity games, use the values from your `[assembly: MelonGame("company", "product")]`.
  They let the installer recognise the game in manually added folders and in the Meta store too.
- **`exe_names`:** for all other games, add the path of the game's `.exe` inside the game folder, e.g.
  `["Atlas/Binaries/Win64/Atlas-Win64-Shipping.exe"]`. Epic, GOG, EA and manually added folders are
  recognised by it.
- **Meta / Oculus games:** add `"meta": "<canonical name>"` to `"stores"`.
- **`cpu_crash`** (Unreal Engine 4.13 - 4.21 only): `"confirmed"` if the game is known to crash on newer Intel
  CPUs (the installer then offers the fix after installing a mod), `"none"` if it was tested and runs fine.
  Leave it out if you don't know: the installer checks the game's files and shows a small hint.

### c) Add the mod to `"mods"`

Copy an existing entry of the same kind and change it. Leave out `"pinned"`; step d) fills it in.

**MelonLoader mod** (the ZIP goes into `Mods`):

```json
{ "id": "into-black-bhaptics", "name": "bHaptics for Into Black", "game": "into-black",
  "author": "floh-bhaptics", "description": "",
  "homepage": "https://github.com/floh-bhaptics/IntoBlack_bhaptics",
  "requires_schema": 1,
  "requires": [ { "loader": "melonloader", "version": ">=0.7.0" } ],
  "source": { "type": "github_release", "repo": "floh-bhaptics/IntoBlack_bhaptics", "asset_pattern": "*.zip" },
  "detect": { "dll": "Mods/IntoBlack_bhaptics.dll" },
  "steps": [ { "action": "extract", "to": "Mods" } ] }
```

**BepInEx 5 plugin** (only the plugin; BepInEx itself comes from the installer):

```json
  "requires": [ { "loader": "bepinex5", "version": ">=5.4" } ],
  "detect": { "dll": "BepInEx/plugins/MyMod.dll" },
  "steps": [ { "action": "extract", "to": "BepInEx/plugins" } ]
```

**Files that go straight into the game folder** (ASI loaders, `dinput8.dll` hooks and similar). Use
`keep_existing` for settings files, so the user's settings survive updates:

```json
  "detect": { "file": "MyModHaptics.asi" },
  "steps": [ { "action": "extract", "to": ".", "exclude": ["MyModHaptics/haptics.ini"] },
             { "action": "extract", "to": ".", "include": ["MyModHaptics/haptics.ini"], "keep_existing": true } ],
  "warning": "Comes with an ASI loader as winmm.dll ..."
```

Useful optional fields:

| Field | Effect |
|---|---|
| `"play_mode": "flat"` | Shows a "Flatscreen" chip. Other values: `"vr"`, `"flat+vr"`. |
| `"note": "..."` | Hint always shown under the mod. |
| `"warning": "..."` | Shown before the first install, e.g. for multiplayer or overwritten DLLs. |
| `"prerequisites": [{ "name": "...", "url": "...", "check": { "path_exists": "Some.dll" } }]` | Blocks the install until the file exists, and shows a "Get it" link. Add `"optional": true` to only warn. |
| `"conflicts": ["other-mod-id"]` | The two mods can't be installed together; the installer offers to remove the other one. |
| `"actions": [{ "label": "Settings", "file": "MyMod/Settings.exe" }]` | Extra button under the mod. |

The full list is in [README_build.md](README_build.md#manifest-format-schema-2).

### d) Pin it, test it, publish it

```bat
python scripts\update_index.py --only into-black-bhaptics
python scripts\scan.py manifests
```

`scan.py` shows what the installer would find on your PC with the local list. To try the real GUI
with your local list before publishing:

```bat
set BHMI_LOCAL_MANIFESTS=manifests
python main.py
set BHMI_LOCAL_MANIFESTS=
```

Then [sign and publish](#4-sign-and-publish-the-mod-list).

---

## 4. Sign and publish the mod list

After **every** change to `manifests\index.json`:

```bat
python scripts\sign_index.py sign
git add manifests\index.json manifests\index.json.sig
git commit -m "Mod list: <what changed>"
git push
```

- `sign` asks for the key password. It also sets a fresh serial number and converts line endings,
  so you don't have to think about either.
- Always commit `index.json` and `index.json.sig` **together**.
- GitHub caches the files for up to 5 minutes. After that, installers pick up the new list on their
  next start or when you click refresh.

Check a signature without changing anything:

```bat
python scripts\sign_index.py verify
```

---

## 5. Build the installer

Releases are built by **GitHub Actions** (see [section 6](#6-release-a-new-installer-version)).
For a local test build on your PC:

```powershell
powershell -ExecutionPolicy Bypass -File build.ps1
```

You can also run `.\build.ps1` from a PowerShell window. The script creates the `.venv` if needed,
installs everything and builds `dist\bHapticsModInstaller.exe`. The build takes a few minutes.

The current mod list is built into the exe as a fallback for when the user is offline, so the
list should be signed before a build.

---

## 6. Release a new installer version

The exe is built on GitHub, from the code in the repository. Your PC signs it with the code signing
certificate and signs the mod list, as before.

**One-time setup for code signing** (maintainer only):

- **SimplySign Desktop** from Certum, logged in to the SimplySign account with the phone app.
- **signtool:** part of the Windows SDK (`winget install --id Microsoft.WindowsSDK.10.0.26100 -e`,
  or only "Signing Tools for Desktop Apps" from the SDK installer). The script finds it by itself.
- **GitHub CLI** 2.49 or newer: `winget install --id GitHub.cli`. It needs write access to this repo:
  either `gh auth login` once, or a fine-grained token for this repository only (Contents:
  read and write) set for the current window with `set GH_TOKEN=github_pat_...`.

Steps:

1. Set the new version in `bhaptics_installer\__init__.py` (`__version__ = "0.7.0"`). Make sure the
   mod list is signed (`python scripts\sign_index.py verify`). Commit and push.
2. Tag the version. This starts the build:

   ```bat
   git tag v0.7.0
   git push origin v0.7.0
   ```

   The tag must match `__version__`, otherwise the build stops right away. Progress is visible under
   **Actions** in the repo. After about 5-10 minutes there is a **draft** release with the unsigned
   exe, the `.sha256` file and prepared release notes.
3. **Code signing:** connect SimplySign Desktop (tray icon, **Connect**, code from the phone app),
   then:

   ```bat
   powershell -ExecutionPolicy Bypass -File scripts\sign_release.ps1 0.7.0
   ```

   The script downloads the exe from the draft, checks the build attestation (proof that GitHub
   built it from this repo), signs it with a timestamp, checks the signature and uploads the signed
   exe and its `.sha256`. It also attaches the unsigned build as `bHapticsModInstaller-unsigned.exe`
   (the attestation belongs to that file) and updates hash, VirusTotal link and verify hint in the
   notes. The release stays a draft.
4. **VirusTotal:** open <https://www.virustotal.com>, tab **File**, and drop the **signed** exe
   there (the script prints where it is). No account needed. The link in the release notes then
   works.
5. Edit the draft: add what's new at the top of the notes. **Publish.**
6. Announce it in the mod list, so installers from 0.6.0 on offer the update:

   ```bat
   python scripts\update_index.py --installer
   ```

   The script reads the version from `__init__.py`, downloads the exe from the published release and
   writes its hash into the mod list.
7. [Sign and publish](#4-sign-and-publish-the-mod-list).

Keep the order: sign the exe before publishing (step 3), publish the release before pushing the
signed list (steps 5 and 7). A published release can't be changed any more, and installers would
try to download an exe that isn't public yet.

**Something went wrong?** If the build fails, fix it, delete the tag and push it again:
`git tag -d v0.7.0`, `git push origin :refs/tags/v0.7.0`, then tag again. A draft that was already
created is updated by the new run (with an unsigned exe again: run `sign_release.ps1` once more).
A **published** release can't be replaced (immutable releases) - use a new version number instead.

**Without the certificate** (e.g. someone else takes over the project): skip step 3. The exe is
then unsigned, like all versions up to 0.6.x.

**Checking a release:** the signature shows up in the exe's properties (tab **Digital
Signatures**, "Open Source Developer Florian Wolfgang Fahrenberger"). Anyone can also verify that
the unsigned build came from this repo's workflow, with the [GitHub CLI](https://cli.github.com):

```bat
gh attestation verify bHapticsModInstaller-unsigned.exe --repo floh-bhaptics/bhaptics-mod-installer
```

---

## 7. Other useful commands

| What | Command |
|---|---|
| Which mods have newer releases than the index (read-only) | `python scripts\check_updates.py` |
| Re-check all pinned downloads (redo hashes and DLL versions) | `python scripts\update_index.py --force` |
| Re-check a single mod | `python scripts\update_index.py --only <mod id> --force` |
| Move loaders (MelonLoader, BepInEx, UE4SS) to their newest release | `python scripts\update_index.py --loaders` |
| Look into a mod on bHaptics' download service | `python scripts\inspect_source.py bhaptics "bHaptics_Subnautica"` |
| See what the installer finds on this PC, without the GUI | `python scripts\scan.py` |
| Turn on immutable releases for all mod repos | `python scripts\enable_immutable_releases.py --dry-run`, then without `--dry-run` |
| SHA-256 of any file | `certutil -hashfile dist\bHapticsModInstaller.exe SHA256` |
| Run the installer from source | `python main.py` |

`enable_immutable_releases.py` needs a token with "Administration: Read and write" on your repos.
The top of the script explains the details.

Installer data on a user's PC (cache, settings, manually added folders, log file):
`%LOCALAPPDATA%\bHapticsModInstaller`

---

## 8. Troubleshooting

**"The downloaded mod list is invalid" / signature error**
The `.sig` doesn't match the `index.json` on GitHub. Usually the list was changed after signing,
or only one of the two files was pushed. Run `python scripts\sign_index.py sign` again and push
both files. Wait 5 minutes for GitHub's cache.

**"The mod list is older than the one on this PC"**
The pushed list has a lower serial number than one the installer has already seen. This happens
when an old `index.json` was signed again. `sign_index.py sign` always sets a new serial now, so
signing again and pushing fixes it.

**A game isn't found**
Check the Steam ID in `"games"`. Then open the log file (document button in the installer) and
send it along. It lists every Steam library, which games were found, and why a game was skipped.

**"Checksum mismatch" when installing**
The file on the server isn't the one that was pinned. For bHaptics' download service (Subnautica)
it means a new upload, so run `update_index.py --only <mod id>`. For GitHub releases it should
never happen with immutable releases. Check the release.

**`update_index.py` stops with "API rate limit exceeded"**
Set a GitHub token, see [setup](#1-one-time-setup).