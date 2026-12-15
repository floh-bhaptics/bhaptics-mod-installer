"""Pin every mod in manifests/index.json to its latest GitHub release (version, URL, SHA-256).

    python scripts/update_index.py                    # re-pin mods whose release changed
    python scripts/update_index.py --only rdr-bhaptics
    python scripts/update_index.py --loaders          # also move loaders to their latest release
    python scripts/update_index.py --force            # re-download and re-hash everything

Afterwards: review the diff (git diff manifests/index.json), then sign:
    python scripts/sign_index.py sign

Set GITHUB_TOKEN (any classic/fine-grained token with public read access) to avoid the
60 requests/hour limit for anonymous API calls.

Which release asset belongs to a mod is described in its "source":
    "asset": "Exact.zip" | "asset_pattern": "*.zip" | "assets": ["a.dll", "b.dll"]
    loaders only: "arch_assets": {"x64": "MelonLoader.x64.zip", "x86": "MelonLoader.x86.zip"}
    "tag": "v0.6.0" pins a source to that release instead of following the latest one
    "tag_prefix": "rdr2-v" follows the newest release whose tag starts with that (several mods in one repo)
    "extra_assets": {"bonelib": {"repo": "yowchap/BoneLib", "asset": "BoneLib.zip"}} adds a file from
        another repo's latest release (optional "tag"), e.g. a library the mod needs; a step uses it
        with "asset": "bonelib". The mod's own asset stays the first one (the default for steps).
If a tag is no version number (e.g. "release"), the version comes from the main DLL (MelonInfo /
BepInPlugin) or the asset's file name.
Other source types:
    "type": "url"               fixed URL (e.g. a Notion attachment): hashed once (--force re-hashes)
    "type": "bhaptics_release"  "name": app name on bHaptics' download service (the "Download the
                                mod" links in the guides on bhaptics.notion.site); re-pinned when
                                bHaptics serves a new file. The version is taken from the file name.
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import sys
import tempfile
import time
import zipfile
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from bhaptics_installer.core import pe_info  # noqa: E402
from bhaptics_installer.core.util import norm_version  # noqa: E402

INDEX = ROOT / "manifests" / "index.json"
S = requests.Session()
S.headers["Accept"] = "application/vnd.github+json"
if os.environ.get("GITHUB_TOKEN"):
    S.headers["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"


def latest_release(repo: str) -> dict:
    r = S.get(f"https://api.github.com/repos/{repo}/releases/latest", timeout=20)
    r.raise_for_status()
    return r.json()


def release_by_tag(repo: str, tag: str) -> dict:
    r = S.get(f"https://api.github.com/repos/{repo}/releases/tags/{tag}", timeout=20)
    r.raise_for_status()
    return r.json()


_RELEASE_LISTS: dict[str, list[dict]] = {}


def latest_release_with_prefix(repo: str, prefix: str) -> dict:
    """Newest published release whose tag starts with prefix - for repos that hold the releases of
    several mods (e.g. "rdr2-v1.0.3", "valheim-v1.1.0" in one repo)."""
    if repo not in _RELEASE_LISTS:
        rels, page = [], 1
        while True:
            r = S.get(f"https://api.github.com/repos/{repo}/releases",
                      params={"per_page": 100, "page": page}, timeout=20)
            r.raise_for_status()
            batch = r.json()
            rels += batch
            if len(batch) < 100:
                break
            page += 1
        _RELEASE_LISTS[repo] = rels
    cands = [r for r in _RELEASE_LISTS[repo] if r.get("tag_name", "").startswith(prefix)
             and not r.get("draft") and not r.get("prerelease")]
    if not cands:
        raise RuntimeError(f"{repo}: no release with a tag starting with {prefix!r}")
    return max(cands, key=lambda r: r.get("published_at") or "")


def pick_assets(src: dict, release: dict) -> dict[str, dict]:
    assets = release.get("assets", [])
    by_name = {a["name"]: a for a in assets}

    def one(pred, what) -> dict:
        hits = [a for a in assets if pred(a["name"])]
        if len(hits) != 1:
            raise RuntimeError(f"{what}: expected exactly one matching asset, found "
                               f"{[a['name'] for a in hits] or 'none'} in {release.get('tag_name')}")
        return hits[0]

    if "arch_assets" in src:
        return {arch: one(lambda n, x=name: n == x, name) for arch, name in src["arch_assets"].items()}
    if "assets" in src:
        missing = [n for n in src["assets"] if n not in by_name]
        if missing:
            raise RuntimeError(f"assets {missing} not in release {release.get('tag_name')}")
        return {n: by_name[n] for n in src["assets"]}
    if "asset_pattern" in src:
        pat = src["asset_pattern"].lower()
        return {"main": one(lambda n: fnmatch.fnmatch(n.lower(), pat), src["asset_pattern"])}
    return {"main": one(lambda n: n == src["asset"], src["asset"])}


PLAIN = requests.Session()  # for everything that is not GitHub - never send the GitHub token there
PLAIN.headers["User-Agent"] = "bHapticsModInstaller-update_index"


def _session_for(url: str) -> requests.Session:
    from urllib.parse import urlsplit
    host = urlsplit(url).hostname or ""
    return S if host in ("github.com", "api.github.com") else PLAIN


def download(url: str, dest: Path) -> str:
    h = hashlib.sha256()
    with _session_for(url).get(url, stream=True, timeout=60,
                               headers={"Accept": "application/octet-stream"}) as r:
        r.raise_for_status()
        with open(dest, "wb") as f:
            for chunk in r.iter_content(1 << 16):
                f.write(chunk)
                h.update(chunk)
    return h.hexdigest()


def dll_version_of(files: list[Path], dll_names: list[str]) -> str | None:
    """Version from MelonInfo/BepInPlugin of the mod's main DLL inside the downloaded assets."""
    wanted = {Path(n).name.lower() for n in dll_names}
    with tempfile.TemporaryDirectory() as td:
        for f in files:
            candidates: list[Path] = []
            if f.suffix.lower() == ".dll":
                candidates = [f]
            elif zipfile.is_zipfile(f):
                with zipfile.ZipFile(f) as z:
                    for n in z.namelist():
                        base = n.replace("\\", "/").rsplit("/", 1)[-1]
                        if base.lower() in wanted:
                            p = Path(td) / base
                            p.write_bytes(z.read(n))
                            candidates.append(p)
            for c in candidates:
                if c.name.lower() in wanted:
                    info = pe_info.read_mod_info(c)
                    if info and info.get("version"):
                        return norm_version(info["version"])
    return None


VC_RUNTIME = ("msvcp140", "vcruntime140", "concrt140", "vcomp140")


def needs_vcredist(files: list[Path]) -> str | None:
    """'x64'/'x86' if a native DLL in the release imports the Visual C++ 2015-2022 runtime,
    so the installer can check for the redistributable. .NET assemblies are skipped."""
    import pefile

    def check(data: bytes) -> str | None:
        try:
            pe = pefile.PE(data=data, fast_load=True)
            pe.parse_data_directories([pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"]])
        except pefile.PEFormatError:
            return None
        imports = [e.dll.decode(errors="replace").lower() for e in getattr(pe, "DIRECTORY_ENTRY_IMPORT", [])]
        if any(i.startswith(VC_RUNTIME) for i in imports):
            return {0x8664: "x64", 0x14C: "x86"}.get(pe.FILE_HEADER.Machine, "x64")
        return None

    found = None
    for f in files:
        blobs: list[bytes] = []
        if f.suffix.lower() in (".dll", ".red"):
            blobs = [f.read_bytes()]
        elif zipfile.is_zipfile(f):
            with zipfile.ZipFile(f) as z:
                blobs = [z.read(n) for n in z.namelist() if n.lower().endswith((".dll", ".red", ".exe"))]
        for b in blobs:
            arch = check(b)
            if arch == "x64":
                return "x64"
            found = found or arch
    return found


def bhaptics_latest(app_name: str) -> tuple[str, str, str]:
    """(tag, file name, temporary download URL) of the file bHaptics currently serves for an app.
    The redirect target looks like .../release/<release uuid>/<revision>/<File_1.2.3.zip>?<signature>."""
    from urllib.parse import unquote, urlsplit
    sys.path.insert(0, str(ROOT))
    from bhaptics_installer.core.net import bhaptics_release_url
    r = PLAIN.get(bhaptics_release_url(app_name), allow_redirects=False, timeout=30)
    if r.status_code not in (301, 302, 303, 307, 308) or "Location" not in r.headers:
        raise RuntimeError(f"bHaptics download service: unexpected answer {r.status_code} for {app_name!r}")
    loc = r.headers["Location"]
    parts = unquote(urlsplit(loc).path).rstrip("/").split("/")
    fname = parts[-1]
    tag = "/".join(parts[-3:])  # release uuid / revision / file name
    return tag, fname, loc


def version_from_filename(fname: str) -> str | None:
    import re
    m = re.search(r"(\d+(?:\.\d+)+)", Path(fname).stem.replace("_v", "_"))
    return m.group(1) if m else None


def pin_extras(entry_name: str, src: dict, old: dict, force: bool) -> tuple[dict, bool]:
    """Pinned assets for src["extra_assets"] (files from other repos). Returns (assets, changed)."""
    out, changed = {}, False
    for key, e in (src.get("extra_assets") or {}).items():
        rel = release_by_tag(e["repo"], e["tag"]) if e.get("tag") else latest_release(e["repo"])
        a = pick_assets(e, rel)["main"]
        o = (old.get("assets") or {}).get(key, {})
        digest = (a.get("digest") or "").removeprefix("sha256:")
        if not force and o.get("url") == a["browser_download_url"] and o.get("size") == a.get("size") \
                and (not digest or digest == o.get("sha256")):
            out[key] = o
            continue
        with tempfile.TemporaryDirectory() as td:
            sha = download(a["browser_download_url"], Path(td) / a["name"])
            size = (Path(td) / a["name"]).stat().st_size
        if digest and digest != sha:
            raise RuntimeError(f"{entry_name}: GitHub digest and downloaded file differ for {a['name']}!")
        out[key] = {"name": a["name"], "url": a["browser_download_url"], "sha256": sha, "size": size,
                    "repo": e["repo"], "tag": rel.get("tag_name")}
        print(f"  {entry_name}: {key} -> {e['repo']} {rel.get('tag_name')}")
        changed = True
    if set(out) != set(k for k in (old.get("assets") or {}) if k in (src.get("extra_assets") or {})):
        changed = True
    return out, changed


def pin(entry_name: str, src: dict, dll_names: list[str], force: bool) -> bool:
    """Update src["pinned"] in place. Returns True if something changed."""
    if src.get("type") == "bhaptics_release":
        from bhaptics_installer.core.net import bhaptics_release_url
        old = src.get("pinned") or {}
        tag, fname, loc = bhaptics_latest(src["name"])
        if old.get("tag") == tag and not force:
            return False
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / fname
            sha = download(loc, dest)
            files = [dest]
            version = src.get("version") or version_from_filename(fname) or tag.split("/")[1]
            pinned = {"version": version, "tag": tag, "published": None,
                      "assets": {"main": {"name": fname, "url": bhaptics_release_url(src["name"]),
                                          "sha256": sha, "size": dest.stat().st_size}}}
            vc = needs_vcredist(files)
            if vc:
                pinned["needs_vcredist"] = vc
            if dll_names:
                pinned["dll_version"] = dll_version_of(files, dll_names)
        src["pinned"] = pinned
        print(f"  {entry_name}: {old.get('tag', '-')} -> {tag} (version {version})")
        return True
    if src.get("type") == "url":  # fixed URL (e.g. a pinned loader build): just hash it
        if src.get("pinned") and not force:
            return False
        with tempfile.TemporaryDirectory() as td:
            sha = download(src["url"], Path(td) / "a")
        main = {"url": src["url"], "sha256": sha}
        if src.get("file"):
            main["name"] = src["file"]
        src["pinned"] = {"version": src.get("version"), "assets": {"main": main}}
        print(f"  {entry_name}: pinned {src['url']}")
        return True

    # "tag": pin to that exact release (e.g. an older MelonLoader a mod needs), else the latest one
    # "tag_prefix": the repo holds releases of several mods; follow the newest one with that prefix
    if src.get("tag"):
        rel = release_by_tag(src["repo"], src["tag"])
    elif src.get("tag_prefix"):
        rel = latest_release_with_prefix(src["repo"], src["tag_prefix"])
    else:
        rel = latest_release(src["repo"])
    tag = rel.get("tag_name", "")
    version = norm_version(tag[len(src.get("tag_prefix", "")):] if src.get("tag_prefix") and
                           tag.startswith(src["tag_prefix"]) else tag)
    old = src.get("pinned") or {}
    picked = pick_assets(src, rel)
    extras, extras_changed = pin_extras(entry_name, src, old, force)
    if old.get("tag") == tag and not force:
        # Same tag - but an asset may have been replaced (only possible without immutable releases).
        same = True
        for key, a in picked.items():
            o = old.get("assets", {}).get(key, {})
            digest = (a.get("digest") or "").removeprefix("sha256:")
            if o.get("name") != a["name"] or o.get("size") not in (None, a.get("size")) \
                    or (digest and digest != o.get("sha256")):
                same = False
        if same:
            if not extras_changed:
                return False
            main_keys = [k for k in old.get("assets", {}) if k not in extras]
            old["assets"] = {**{k: old["assets"][k] for k in main_keys}, **extras}
            return True
        print(f"  ! {entry_name}: assets of {tag} changed since they were pinned")
    pinned = {"version": version, "tag": tag, "published": rel.get("published_at"), "assets": {}}
    with tempfile.TemporaryDirectory() as td:
        files = []
        for key, a in picked.items():
            dest = Path(td) / a["name"]
            sha = download(a["browser_download_url"], dest)
            digest = (a.get("digest") or "").removeprefix("sha256:")
            if digest and digest != sha:
                raise RuntimeError(f"{entry_name}: GitHub digest and downloaded file differ for {a['name']}!")
            pinned["assets"][key] = {"name": a["name"], "url": a["browser_download_url"],
                                     "sha256": sha, "size": dest.stat().st_size}
            files.append(dest)
        vc = needs_vcredist(files)
        if vc and not entry_name.startswith("loader "):
            pinned["needs_vcredist"] = vc
        if dll_names:
            dv = dll_version_of(files, dll_names)
            pinned["dll_version"] = dv
            if dv and version and version[0].isdigit() and dv != version:
                print(f"  ! {entry_name}: release {tag} contains DLL version {dv}")
            if dll_names and dv is None:
                print(f"  ! {entry_name}: main DLL {dll_names} not found in the release assets")
        if not (version and version[0].isdigit()):  # tag like "release": no version in it
            version = pinned.get("dll_version") or version_from_filename(next(iter(picked.values()))["name"])
            pinned["version"] = version
            print(f"  {entry_name}: tag {tag} is no version number - using {version}")
    pinned["assets"].update(extras)
    src["pinned"] = pinned
    print(f"  {entry_name}: {old.get('tag', '-')} -> {tag}")
    return True


INSTALLER_REPO = "floh-bhaptics/bhaptics-mod-installer"
INSTALLER_ASSET = "bHapticsModInstaller.exe"


def announce_installer(idx: dict, version: str, exe: Path | None) -> bool:
    """Write idx["installer"] for the self-update.

    Without --exe, the exe is taken from the published GitHub release (built by GitHub Actions).
    With --exe, a local build is hashed and must be identical to the one in the release."""
    import re
    if not version:
        version = re.search(r'"(.+)"', (ROOT / "bhaptics_installer" / "__init__.py").read_text()).group(1)
    version = version.lstrip("vV")
    tag = f"v{version}"
    url = f"https://github.com/{INSTALLER_REPO}/releases/download/{tag}/{INSTALLER_ASSET}"
    with tempfile.TemporaryDirectory() as td:
        try:
            remote = download(url, Path(td) / INSTALLER_ASSET)
            size = (Path(td) / INSTALLER_ASSET).stat().st_size
        except requests.HTTPError as ex:
            if exe is None:
                sys.exit(f"{url} is not downloadable ({ex.response.status_code}). Publish the release "
                         f"{tag} first (drafts are not public), then run this again.")
            print(f"  ! installer: {url} is not downloadable yet ({ex.response.status_code}). Publish the "
                  f"release before you push the signed index, or installers will fail to update.")
            remote, size = None, None
    if exe is not None:
        if not exe.exists():
            sys.exit(f"{exe} not found")
        sha, size = hashlib.sha256(exe.read_bytes()).hexdigest(), exe.stat().st_size
        # the uploaded file must be exactly this exe, or every self-update would fail the hash check
        if remote is not None and remote != sha:
            sys.exit(f"The {INSTALLER_ASSET} in release {tag} is not {exe} (hash differs).")
        if remote is not None:
            print(f"  installer: release {tag} has the same exe as {exe}")
    else:
        sha = remote
        print(f"  installer: took the exe from release {tag}")
    info = {"version": version, "url": url, "sha256": sha, "size": size,
            "notes": f"https://github.com/{INSTALLER_REPO}/releases/tag/{tag}"}
    if idx.get("installer") == info:
        print(f"  installer: already announced as {version}")
        return False
    old = (idx.get("installer") or {}).get("version", "-")
    idx["installer"] = info
    print(f"  installer: {old} -> {version} ({sha[:12]}…)")
    return True


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*", help="mod ids to update")
    ap.add_argument("--loaders", action="store_true", help="also update loaders")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--installer", nargs="?", const="", metavar="VERSION",
                    help="announce a new installer release (default version: bhaptics_installer/__init__.py) "
                         "- installers from 0.6.0 on offer to update themselves. Mods are only re-pinned "
                         "together with --only.")
    ap.add_argument("--exe", default=None,
                    help="for --installer: a locally built exe to compare with the release "
                         "(default: just take the exe from the published release)")
    args = ap.parse_args()

    idx = json.loads(INDEX.read_text(encoding="utf-8"))
    changed = False
    errors = 0
    if args.installer is not None:
        changed |= announce_installer(idx, args.installer, Path(args.exe) if args.exe else None)
    for m in idx["mods"]:
        if args.installer is not None and not args.only:
            break
        if args.only and m["id"] not in args.only:
            continue
        det = m.get("detect", {}).get("dll", [])
        try:
            changed |= pin(m["id"], m["source"], [det] if isinstance(det, str) else det, args.force)
        except (requests.RequestException, RuntimeError) as ex:
            errors += 1
            print(f"  ERROR {m['id']}: {ex}")
    if args.loaders:
        for lid, ld in idx.get("loaders", {}).items():
            if "source" in ld:
                try:
                    changed |= pin(f"loader {lid}", ld["source"], [], args.force)
                except (requests.RequestException, RuntimeError) as ex:
                    errors += 1
                    print(f"  ERROR loader {lid}: {ex}")
    if changed:
        idx["serial"] = int(time.time())
        idx["generated"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        INDEX.write_text(json.dumps(idx, indent=2, ensure_ascii=False) + "\n", encoding="utf-8",
                         newline="\n")  # LF on Windows too - the signature covers the exact bytes
        print(f"\nWrote {INDEX} (serial {idx['serial']}). Review it, then run: python scripts/sign_index.py sign")
    else:
        print("\nNothing changed.")
    if errors:
        sys.exit(f"{errors} error(s)")


if __name__ == "__main__":
    main()