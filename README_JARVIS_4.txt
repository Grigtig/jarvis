J.A.R.V.I.S 4.0 - COMPATIBILITY UPGRADE
======================================

This package upgrades the previous JARVIS 3.0 project (jarvis.py, jarvis_v3.py,
jarvis_gui.py). It preserves the 3.0 wake word, voice-chat mode, global hotkey,
Windows startup, system-tray controls, routines, weather/news briefing, Steam
features, dashboard telemetry, game detection and in-game overlay. New 4.0
capabilities live in jarvis4_core.py so optional integrations stay isolated.

INSTALL
-------
1. Extract this folder to a permanent location, e.g. C:\JARVIS.
2. Run "Install Jarvis.bat".
3. Run "Start Jarvis.bat" to launch from Python.
4. Run "Build Jarvis EXE.bat" to build a Windows Jarvis.exe.
5. Double-click Jarvis.exe. Keep jarvis_settings.json beside the EXE.

Python 3.11 or 3.12 is recommended. The Windows EXE must be built on Windows.
This development environment cannot compile a native Windows EXE.

NEW COMMANDS
------------
remember <fact>          Save an explicit local memory
what do you remember     Review saved memories
forget memories          Delete saved memories
feedback <note>          Save feedback for future tailoring
system status            CPU/RAM/disk/NVIDIA telemetry and detected game
what game am i playing   Detect a supported running game
optimise performance     Get safe performance recommendations
read screen              Capture screen and locally OCR if configured
agent gaming setup       Launch the approved Discord + Steam setup
agent system check       Run system checks
agent briefing           Get the existing news/deals briefing
maintenance check        Preview old temporary files; deletes nothing
confirm clean temp       Delete only files older than seven days in TEMP
remote access            Start authenticated local-network phone control
stop remote access       Stop the remote server
save highlight           Save the OBS replay buffer (if OBS is configured)
lights on / lights off   Send configured MQTT smart-home commands
plugins                  Show the plugin folder
plugin hello             Sample plugin command (after installing sample)
game coach <question>    Game-aware advice using the configured AI
offline mode on/off      Disable/enable cloud AI calls
open epic games          Launch Epic Games
open xbox app            Launch Xbox app (if installed)
open roblox              Launch Roblox URI

FEATURE STATUS / HONEST LIMITS
------------------------------
- Long-term memory: SQLite on this PC. It saves facts only when you say
  "remember ..."; feedback can be stored with "feedback ...".
- Better brain: saved memory is supplied as context to Groq. It remains local.
- Offline mode: local commands, memory, system checks, launchers and maintenance
  still work. This is NOT a bundled offline large language model.
- Screen vision: screenshots stay local. OCR requires Pillow, pytesseract and
  the separate Tesseract OCR Windows application.
- Performance optimiser: reports CPU/RAM/disk/GPU and safe recommendations.
  It does not overclock, change power plans or kill processes automatically.
- Game detection: preserves JARVIS 3.0 process telemetry and adds a starter
  process list in JARVIS 4.0; unknown games may need a mapping added to
  jarvis4_core.py.
- Animated avatar: lightweight animated holographic orb (2.5D-style Tk UI),
  not a full 3D character model.
- Remote phone control: explicit opt-in, random pairing token, restricted
  command allow-list. It uses HTTP on your LAN, not encrypted HTTPS. Use only
  on a trusted private Wi-Fi network, do not port-forward it, and stop it after
  use. The pairing token is shown in the JARVIS chat window.
- Plugin system: Python plugins run with your Windows account permissions.
  Only install plugins you trust.
- Smart home: optional MQTT integration; configure integrations.json yourself.
- Highlights: voice-triggered OBS replay-buffer save. It does not yet analyse
  gameplay events or autonomously decide which moments are highlights.
- Voice identification: deliberately disabled. Reliable speaker verification
  needs an opt-in local biometric model and enrollment; see
  VOICE_IDENTITY_NOTES.txt. It is not safe to pretend voice transcription is
  speaker authentication.
- Smart notifications: optional Windows toast alerts for high CPU/RAM/GPU temp.
- Automated maintenance: preview first; deletion requires a separate explicit
  confirmation and is limited to files older than seven days in the TEMP folder.

OPTIONAL INTEGRATIONS
---------------------
Run "Install Optional Integrations.bat" for optional Python packages.
For OCR, install Tesseract OCR separately and ensure tesseract.exe is on PATH.
For OBS highlights, enable OBS WebSocket (default port 4455), enable replay
buffer, then copy integrations.example.json to:
  %APPDATA%\JARVIS\integrations.json
Set your own OBS password. Never share that file.
For MQTT smart-home control, configure your broker, credentials, topic and
payloads in the same integrations.json file. Start with a test device.

PLUGINS
-------
Copy the sample from plugin_examples into:
  %APPDATA%\JARVIS\plugins
Restart JARVIS. Plugins are executable Python code; use trusted code only.

SECURITY
--------
The uploaded project's original settings contained API credentials. Those
credentials have intentionally NOT been copied into this package. Revoke the
exposed old keys with their providers and create a new Groq key. Enter the new
key in JARVIS Settings. Do not put API keys in a shared ZIP or source file.

JARVIS data is stored in:
  %APPDATA%\JARVIS\memory.sqlite3
  %APPDATA%\JARVIS\plugins\
  %APPDATA%\JARVIS\integrations.json (optional, contains your own secrets)


BUILD FIX (ICON)
The EXE builder now checks for Jarvis.ico using the package folder path. If the icon is missing, it continues and builds with the default Windows icon instead of failing. Keep Jarvis.ico beside Build Jarvis EXE.bat for the custom icon.

BUILD FIX NOTE: The EXE builder now passes the icon only once. If Jarvis.ico is absent, it builds using the default Windows icon. Extract the entire ZIP to a normal writable folder before running Build Jarvis EXE.bat.
