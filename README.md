# JARVIS

A Windows desktop and gaming assistant. Read [the full guide](README_JARVIS_4.txt).

- Install: [the newest version](https://github.com/Grigtig/jarvis-downloads/releases/latest)
- Tests: `python -m pytest tests` (on Linux: `xvfb-run -a python -m pytest tests`)
- Build: `python -m PyInstaller Jarvis.spec`, then `installer/setup.iss` with Inno Setup 6
- Every change is built, installed, updated and uninstalled on Windows by [this workflow](.github/workflows/windows.yml)

To release: raise `version.txt`, write `installer/notes.txt`, merge, then publish the built installer with its `latest.json`
(`installer/manifest.py`) in [jarvis-downloads](https://github.com/Grigtig/jarvis-downloads).

## Phone pairing scanner (8.2)

1. On the PC, enable **Settings → Phone** in JARVIS. Connect the phone to the same Wi-Fi.
2. Open `http://<PC-address>:8765/` in Safari or Chrome (use the address shown with the PC's pairing code, without the `#…` part).
3. Tap **Scan pairing code**. Take a clear photo of the full QR displayed on the PC, then confirm/use the photo. The phone decodes it locally and pairs automatically. If it has expired, show a fresh code and retry.

Local HTTP does not support an embedded live camera preview in normal iPhone Safari / Android Chrome. This button uses the native camera/photo chooser instead; the browser/OS controls the exact chooser. Cancellation leaves Scan available. Camera pictures are never uploaded or stored by JARVIS. There is no AI photo analysis feature.

Only pairing links for the exact address and path currently open are accepted. If you opened the page with a hostname but the PC code uses its IP address, reopen the phone page using the IP address in the code. Never expose this port to the internet. The existing alternative still works: scan the PC code using the phone's Camera app and open its link.

The QR decoder is [jsQR 1.4.0](https://github.com/cozmo/jsQR/tree/v1.4.0), bundled in `ui/third_party/jsqr/` with its Apache-2.0 licence; no CDN or external service is used. `Jarvis.spec` includes the whole `ui` directory, including the decoder, its licence and the scanner script. `installer/notices.py` includes the vendored licence in installer notices.

Browser fixture checks: `python -m pip install -r tests/requirements-qr.txt`, `python -m playwright install chromium webkit`, then `python -m pytest tests/test_remote_scanner.py -q`. These exercise real local decoding and the existing pairing flow, but do not replace a real iPhone/Android camera test.
