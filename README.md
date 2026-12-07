# bHaptics Mod Installer

Feel your VR games on your bHaptics gear: this installer finds the games on your PC that have a
bHaptics mod and installs, updates or removes the mod with one click. If a game needs a mod loader
(MelonLoader, BepInEx, UE4SS), the installer sets that up as well.

**[⬇ Download the latest version](https://github.com/floh-bhaptics/bhaptics-mod-installer/releases/latest)**

![Screenshot of the bHaptics Mod Installer](docs/screenshot.png)

## How to use it

1. Download `bHapticsModInstaller.exe` from the link above and start it. No installation needed.
2. Your Steam and Meta (Oculus) games are found automatically. If a game is installed somewhere
   else, click **Add game folder** and select the folder that contains the game's `.exe`.
3. Click **Install** next to a mod. Close the game first.
4. Start the bHaptics Player, connect your gear, then start the game. Most mods play a short
   heartbeat at startup to show that they're working.

The first start of a game with a freshly installed mod loader can take a few minutes.

The list button in the top right shows all supported games. The mod list updates itself
whenever a new mod or a new mod version is released.

## Good to know

- **Windows SmartScreen** may warn you because the installer isn't code-signed. Click
  "More info" → "Run anyway".
- **Updating a mod:** the installer shows "Update available" — one click replaces the old files.
- **Removing a mod:** ⋮ → Uninstall. The mod loader stays in place, so other mods keep working.
- **Safety:** the mod list is signed, and every download is checked against a fixed checksum
  before anything is installed.
- **Multiplayer games:** some games may ban accounts for using mods. The installer warns you
  before installing those.

## Help and feedback

Questions or problems? Ping Florian on the [bHaptics Discord](https://discord.gg/ThgMunk5) or
[open an issue](https://github.com/floh-bhaptics/bhaptics-mod-installer/issues).

Adding or updating mods, signing the mod list, building the installer: see
[README_modders.md](README_modders.md).
