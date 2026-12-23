# JARVIS

A Windows desktop and gaming assistant. Read [the full guide](README_JARVIS_4.txt).

- Install: [the newest version](https://github.com/Grigtig/jarvis-downloads/releases/latest)
- Tests: `python -m pytest tests` (on Linux: `xvfb-run -a python -m pytest tests`)
- Build: `python -m PyInstaller Jarvis.spec`, then `installer/setup.iss` with Inno Setup 6
- Every change is built, installed, updated and uninstalled on Windows by [this workflow](.github/workflows/windows.yml)

To release: raise `version.txt`, write `installer/notes.txt`, merge, then publish the built installer with its `latest.json`
(`installer/manifest.py`) in [jarvis-downloads](https://github.com/Grigtig/jarvis-downloads).
