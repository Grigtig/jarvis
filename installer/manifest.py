"""Writes latest.json, which tells an installed JARVIS about a new version.

python installer/manifest.py dist/JARVIS-Setup-7.1.exe notes.txt dist/latest.json
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import jarvis_update


def make(setup, notes, out):
    setup = Path(setup)
    data = {"version": re.fullmatch(r"JARVIS-Setup-([\d.]+)\.exe", setup.name)[1], "file": setup.name,
            "size": setup.stat().st_size, "sha256": jarvis_update.digest(setup), "notes": notes.strip()}
    jarvis_update.read_manifest(json.dumps(data))  # the same check JARVIS makes
    Path(out).write_text(json.dumps(data, indent=1), encoding="utf-8")
    return data


if __name__ == "__main__":
    print(make(sys.argv[1], Path(sys.argv[2]).read_text(encoding="utf-8"), sys.argv[3]))
