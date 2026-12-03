"""Download a mod archive and show what is inside - to write the install steps of a new mod.

    python scripts/inspect_source.py bhaptics "bHaptics_Valheim" "bHaptics SILENT HILL f"
    python scripts/inspect_source.py url https://example.com/Some_Mod.zip

"bhaptics" takes the application names of bHaptics' download service (the "Download the mod"
links in the guides on bhaptics.notion.site end in ...?name=<application name>).
Prints file name, version guess, size, SHA-256 and the archive listing, and writes everything
to inspect_source.txt so you can send it along.
"""
from __future__ import annotations

import io
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import update_index as ui  # noqa: E402


def show(label: str, fname: str, url: str, out: io.StringIO) -> None:
    with tempfile.TemporaryDirectory() as td:
        dest = Path(td) / fname
        sha = ui.download(url, dest)
        print(f"=== {label}\nfile: {fname}\nversion guess: {ui.version_from_filename(fname)}\n"
              f"size: {dest.stat().st_size}\nsha256: {sha}", file=out)
        print(f"needs_vcredist: {ui.needs_vcredist([dest])}", file=out)
        if zipfile.is_zipfile(dest):
            with zipfile.ZipFile(dest) as z:
                for i in z.infolist():
                    if not i.is_dir():
                        print(f"  {i.filename}  ({i.file_size})", file=out)
        print(file=out)


def main() -> None:
    if len(sys.argv) < 3 or sys.argv[1] not in ("bhaptics", "url"):
        sys.exit(__doc__)
    out = io.StringIO()
    for arg in sys.argv[2:]:
        try:
            if sys.argv[1] == "bhaptics":
                tag, fname, loc = ui.bhaptics_latest(arg)
                show(f"{arg}  [{tag}]", fname, loc, out)
            else:
                show(arg, Path(arg.split("?")[0]).name or "download.zip", arg, out)
        except Exception as ex:  # noqa: BLE001 - report and go on with the next one
            print(f"=== {arg}\nERROR: {ex}\n", file=out)
    text = out.getvalue()
    print(text)
    Path("inspect_source.txt").write_text(text, encoding="utf-8")
    print("Written to inspect_source.txt")


if __name__ == "__main__":
    main()
