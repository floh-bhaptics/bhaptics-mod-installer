# bHaptics Mod Installer

Feel your VR games on your bHaptics gear: this installer finds the games on your PC that have a
bHaptics mod and installs, updates or removes the mod with one click. If a game needs a mod loader
(MelonLoader, BepInEx, UE4SS), the installer sets that up as well.

**[⬇ Download the latest version](https://github.com/floh-bhaptics/bhaptics-mod-installer/releases/latest/download/bHapticsModInstaller.exe)**

![Screenshot of the bHaptics Mod Installer](docs/screenshot.png)

## How to use it

1. Download `bHapticsModInstaller.exe` from the link above and start it. No installation needed.
2. Your games from Steam, Meta (Oculus), Epic, GOG, EA and Ubisoft Connect are found
   automatically. If a game is installed somewhere else, click **Add game folder** and select the folder that contains the game's `.exe`.
3. Click **Install** next to a mod. Close the game first.
4. Start the bHaptics Player, connect your gear, then start the game. Most mods play a short
   heartbeat at startup to show that they're working.

The first start of a game with a freshly installed mod loader can take a few minutes.

The list button in the top right shows all supported games. The mod list updates itself
whenever a new mod or a new mod version is released.

## Good to know

- **Windows shows a warning** ("Windows protected your PC") the first time you start it. See
  [Is this safe?](#is-this-safe) below.
- **Updating a mod:** the installer shows "Update available" — one click replaces the old files.
- **Removing a mod:** ⋮ → Uninstall. The mod loader stays in place, so other mods keep working.
- **Safety:** the mod list is signed, and every download is checked against a fixed checksum
  before anything is installed.
- **Game crashes on a newer Intel CPU:** some older games do that, even without mods. The installer
  offers a fix for them. The chip button in the top right undoes it.
- **Multiplayer games:** some games may ban accounts for using mods. The installer warns you
  before installing those.

## Is this safe?

When you start the installer for the first time, Windows may show a blue or red box saying
**"Windows protected your PC"**. Windows does that for every program that hasn't been downloaded
by many people yet. It doesn't mean that anything harmful was found. To start the installer,
click **More info** → **Run anyway**.

From version 0.7.0 on, the installer is digitally signed. The box then names the publisher
**Open Source Developer Florian Wolfgang Fahrenberger** instead of "Unknown publisher". The box can
still appear for a while, until Windows has seen enough downloads of the signed program.

Before you click, you can check the file yourself:

- **Signature:** right-click the exe → **Properties** → tab **Digital Signatures**. It must show
  "Open Source Developer Florian Wolfgang Fahrenberger", and **Details** must say "This digital
  signature is OK."
- **Virus scan:** every [release](https://github.com/floh-bhaptics/bhaptics-mod-installer/releases)
  has a link to its [VirusTotal](https://www.virustotal.com) scan, where the file was checked by
  about 70 antivirus programs. (One or two "generic" hits on PyInstaller-built programs are a
  known false alarm.)
- **Checksum:** the SHA-256 of the exe is listed with every release. In PowerShell,
  `Get-FileHash .\bHapticsModInstaller.exe` shows the hash of your download - it must match.
- **Open source:** the complete source code is in this repository, and the exe is built from it.
- **What it does:** it only changes files in the game folders you install mods into, its own
  settings and cache in `%LOCALAPPDATA%\bHapticsModInstaller`, and its own exe when it updates
  itself. If you agree to the Intel CPU fix, it also sets the Windows user variable
  `OPENSSL_ia32cap`. Mods are downloaded from their authors' release pages (mostly GitHub), and every
  download is checked against a checksum in the signed mod list.

## Help and feedback

Questions or problems? Ping Florian on the [bHaptics Discord](https://discord.com/invite/bhaptics-724544309214445599) or
[open an issue](https://github.com/floh-bhaptics/bhaptics-mod-installer/issues).

Adding or updating mods, signing the mod list, building the installer: see
[README_modders.md](README_modders.md).

## License

The bHaptics Mod Installer is free and open-source software, licensed under the
[GNU General Public License v3.0](LICENSE). The mods it installs belong to their authors and
come with their own licenses.

---

© 2026 Florian Wolfgang Fahrenberger ([floh-bhaptics](https://github.com/floh-bhaptics))