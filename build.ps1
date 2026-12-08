# Builds a single-file Windows exe into .\dist
# Usage:  .\build.ps1
$ErrorActionPreference = "Stop"

if (-not (Test-Path .venv)) { python -m venv .venv }
.\.venv\Scripts\python.exe -m pip install --upgrade pip | Out-Null
.\.venv\Scripts\python.exe -m pip install -r requirements.txt pyinstaller

$version = (Select-String -Path bhaptics_installer\__init__.py -Pattern '"(.+)"').Matches[0].Groups[1].Value

.\.venv\Scripts\flet.exe pack main.py `
    --name "bHapticsModInstaller" `
    --product-name "bHaptics Mod Installer" `
    --file-description "Installer for bHaptics game mods" `
    --product-version $version `
    --file-version "$version.0" `
    --company-name "floh-bhaptics" `
    --add-data "manifests;manifests" `
    --yes

$exe = "dist\bHapticsModInstaller.exe"
$hash = (Get-FileHash $exe -Algorithm SHA256).Hash.ToLower()
"$hash  bHapticsModInstaller.exe" | Out-File -Encoding ascii "$exe.sha256"
Write-Host "Done: $exe"
Write-Host "SHA-256: $hash  (also written to $exe.sha256 - upload it with the release)"
Write-Host ""
Write-Host "For the release notes (upload the exe at https://www.virustotal.com first, see README_modders.md):"
Write-Host "  **SHA-256:** ``$hash``"
Write-Host "  **VirusTotal scan:** https://www.virustotal.com/gui/file/$hash"
