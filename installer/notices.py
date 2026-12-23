"""Writes dist/JARVIS/THIRD_PARTY.txt: every package in the installer with its licence text."""
import re
import sys
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD_ONLY = {"pip", "setuptools", "wheel", "pytest", "pyinstaller", "pyinstaller-hooks-contrib", "altgraph", "pefile",
              "pywin32-ctypes", "iniconfig", "pluggy", "playwright", "greenlet", "pyee"}


def main(out):
    parts = ["JARVIS includes the work of others, listed here with their licences.\n"
             "The \"Hey Jarvis\" wake-word model is for non-commercial use only, so JARVIS may not be sold with it.\n"]
    for path in [ROOT / "models" / "NOTICE.txt", *sorted((ROOT / "ui").rglob("*NOTICE*")), *sorted((ROOT / "ui").rglob("*LICENSE*")),
                 *sorted((ROOT / "ui").rglob("OFL*")), *sorted((ROOT / "tools").glob("*LICENSE*"))]:
        parts.append(f"{'=' * 70}\n{path.relative_to(ROOT).as_posix()}\n\n{path.read_text(encoding='utf-8', errors='replace')}")
    python = Path(sys.base_prefix) / "LICENSE.txt"
    if python.is_file():
        parts.append(f"{'=' * 70}\nPython {sys.version.split()[0]}\n\n{python.read_text(encoding='utf-8', errors='replace')}")
    for dist in sorted(metadata.distributions(), key=lambda d: d.metadata["Name"].lower()):
        m = dist.metadata
        if m["Name"].lower() in BUILD_ONLY:
            continue
        licence = m.get("License-Expression") or ", ".join(c.split(" :: ")[-1] for c in m.get_all("Classifier", []) if c.startswith("License"))
        texts = [f for f in dist.files or [] if re.search(r"(licen[cs]e|copying|notice)[^/\\]*$", str(f), re.I) and not str(f).endswith((".py", ".pyc"))]
        body = "\n\n".join(dist.locate_file(f).read_text(encoding="utf-8", errors="replace") for f in texts if dist.locate_file(f).is_file())
        parts.append(f"{'=' * 70}\n{m['Name']} {m['Version']}\nLicence: {licence or 'see below'}\n"
                     f"Source: https://pypi.org/project/{m['Name']}/{m['Version']}/\n\n{body}")
    Path(out).write_text("\n\n".join(parts), encoding="utf-8")
    print(f"{out}: {len(parts)} entries")


if __name__ == "__main__":
    main(sys.argv[1])
