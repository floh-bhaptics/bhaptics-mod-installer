<#
.SYNOPSIS
    Code-signs the installer exe of a DRAFT release that GitHub Actions built.

.DESCRIPTION
    GitHub Actions builds the exe and creates a draft release (see .github/workflows/release.yml).
    This script runs on the maintainer's PC, where the code signing certificate is available through
    SimplySign Desktop. It:

      1. downloads bHapticsModInstaller.exe from the draft release,
      2. checks with "gh attestation verify" that it is exactly what the workflow built,
      3. signs it with signtool (Certum certificate, RFC 3161 timestamp) and verifies the signature,
      4. uploads the signed exe and its new .sha256, plus the unsigned build as
         bHapticsModInstaller-unsigned.exe (the file the build attestation belongs to),
      5. updates the hash, VirusTotal link and verify hint in the release notes.

    Nothing is published: the release stays a draft. The certificate never leaves SimplySign.

    Needs:
      - SimplySign Desktop, connected (tray icon -> Connect, 6-digit code from the phone app)
      - signtool.exe from the Windows SDK (found automatically under "Windows Kits")
      - GitHub CLI (gh) 2.49 or newer, logged in with write access to the repository
        ("gh auth login", or $env:GH_TOKEN with a fine-grained token for this repo:
        Contents read/write, Metadata read)

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\sign_release.ps1 0.7.0
#>
param(
    [Parameter(Mandatory = $true, Position = 0)]
    [string]$Version,
    [string]$Thumbprint = "158c34e7205b790e6ac3735a5d1d7519431e0c71",
    [string]$Repo = "floh-bhaptics/bhaptics-mod-installer",
    [string]$TimestampUrl = "http://time.certum.pl"
)

$ErrorActionPreference = "Stop"
$Asset = "bHapticsModInstaller.exe"
$Unsigned = "bHapticsModInstaller-unsigned.exe"
$Tag = "v" + $Version.TrimStart("v")

function Fail([string]$msg) { Write-Host "ERROR: $msg" -ForegroundColor Red; exit 1 }
function Step([string]$msg) { Write-Host ""; Write-Host "== $msg" -ForegroundColor Cyan }
function Run-Native([scriptblock]$cmd, [string]$what) {
    & $cmd
    if ($LASTEXITCODE -ne 0) { Fail "$what failed (exit code $LASTEXITCODE)." }
}
function Get-Sha256([string]$path) { (Get-FileHash $path -Algorithm SHA256).Hash.ToLower() }

# ---------------------------------------------------------------- tools
Step "Checking tools"
if (-not (Get-Command gh -ErrorAction SilentlyContinue)) {
    Fail "GitHub CLI (gh) not found. Install it: winget install --id GitHub.cli"
}
$signtool = Get-Command signtool -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source
if (-not $signtool) {
    $signtool = Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\bin\*\x64\signtool.exe" -ErrorAction SilentlyContinue |
        Sort-Object FullName | Select-Object -Last 1 -ExpandProperty FullName
}
if (-not $signtool) { Fail "signtool.exe not found. Install the Windows SDK (Signing Tools for Desktop Apps)." }
Write-Host "signtool: $signtool"

$cert = Get-ChildItem Cert:\CurrentUser\My, Cert:\LocalMachine\My -ErrorAction SilentlyContinue |
    Where-Object { $_.Thumbprint -eq $Thumbprint.ToUpper() } | Select-Object -First 1
if (-not $cert) {
    Fail "Certificate $Thumbprint not found. Is SimplySign Desktop running and connected?"
}
Write-Host "Certificate: $($cert.Subject)"
Write-Host "Valid until: $($cert.NotAfter)"

# ---------------------------------------------------------------- release
Step "Reading draft release $Tag"
$infoJson = gh release view $Tag --repo $Repo --json isDraft,body
if ($LASTEXITCODE -ne 0) { Fail "Release $Tag not found in $Repo. Has the build finished?" }
$info = $infoJson | ConvertFrom-Json
if (-not $info.isDraft) {
    Fail "Release $Tag is already published. Published releases are immutable - sign before publishing, or make a new version."
}

$work = Join-Path ([IO.Path]::GetTempPath()) ("bhmi-sign-" + $Tag)
if (Test-Path $work) { Remove-Item $work -Recurse -Force }
New-Item -ItemType Directory -Path $work | Out-Null
$exe = Join-Path $work $Asset

Run-Native { gh release download $Tag --repo $Repo --pattern $Asset --dir $work } "Downloading $Asset"
if (-not (Test-Path $exe)) { Fail "$Asset is missing in the draft release." }

$existing = Get-AuthenticodeSignature $exe
if ($existing.Status -ne "NotSigned") {
    Fail "The exe in the draft is already signed (status: $($existing.Status)). Nothing to do - re-run the workflow for a fresh build if needed."
}
$oldHash = Get-Sha256 $exe
Write-Host "Unsigned build SHA-256: $oldHash"

# ---------------------------------------------------------------- provenance
Step "Checking that the exe was built by the workflow of $Repo"
Run-Native { gh attestation verify $exe --repo $Repo } "Build attestation check"

$unsignedPath = Join-Path $work $Unsigned
Copy-Item $exe $unsignedPath

# ---------------------------------------------------------------- sign
Step "Signing (SimplySign may ask for confirmation)"
Run-Native {
    & $signtool sign /sha1 $Thumbprint /tr $TimestampUrl /td sha256 /fd sha256 `
        /d "bHaptics Mod Installer" /du "https://github.com/$Repo" $exe
} "signtool sign"
Run-Native { & $signtool verify /pa $exe } "signtool verify"

$sig = Get-AuthenticodeSignature $exe
if ($sig.Status -ne "Valid" -or $sig.SignerCertificate.Thumbprint -ne $Thumbprint.ToUpper()) {
    Fail "Signature check failed (status: $($sig.Status))."
}
if (-not $sig.TimeStamperCertificate) { Fail "The signature has no timestamp." }

$newHash = Get-Sha256 $exe
$shaFile = Join-Path $work "$Asset.sha256"
"$newHash  $Asset" | Out-File -Encoding ascii $shaFile
Write-Host "Signed exe SHA-256:     $newHash"

# ---------------------------------------------------------------- notes
$body = [string]$info.body
if ($body -notmatch $oldHash) {
    Write-Host "WARNING: the release notes don't contain the unsigned hash - check the hash lines by hand." -ForegroundColor Yellow
}
$body = $body.Replace($oldHash, $newHash)
$verifyLine = "Signed by Florian Wolfgang Fahrenberger (Certum Open Source code signing certificate). " +
    "The unsigned build from GitHub Actions is attached as ``$Unsigned``; check its origin with the " +
    "[GitHub CLI](https://cli.github.com): ``gh attestation verify $Unsigned --repo $Repo``"
$body = [regex]::Replace($body, "(?m)^Verify it with the \[GitHub CLI\].*$", $verifyLine)
if ($body -notmatch [regex]::Escape($verifyLine)) { $body = $body.TrimEnd() + "`n`n" + $verifyLine + "`n" }
$notesFile = Join-Path $work "notes.md"
[IO.File]::WriteAllText($notesFile, $body, (New-Object System.Text.UTF8Encoding($false)))

# ---------------------------------------------------------------- upload
Step "Uploading to the draft release"
Run-Native { gh release upload $Tag $exe $shaFile $unsignedPath --repo $Repo --clobber } "Upload"
Run-Native { gh release edit $Tag --repo $Repo --notes-file $notesFile } "Updating the release notes"

Step "Done - $Tag is signed and still a draft"
Write-Host "Signed exe: $exe"
Write-Host ""
Write-Host "Next:"
Write-Host "  1. Upload the signed exe to https://www.virustotal.com (tab File)."
Write-Host "     The link in the notes: https://www.virustotal.com/gui/file/$newHash"
Write-Host "  2. Add what's new to the notes and publish the draft."
Write-Host "  3. python scripts\update_index.py --installer   then sign and push the mod list."