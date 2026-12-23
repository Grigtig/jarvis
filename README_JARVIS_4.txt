J.A.R.V.I.S 8.1 - GUIDES, WARNINGS, GAME SETUPS AND PILOT MODE
================================================================

INSTALL
-------
1. Close any older JARVIS (Exit in its tray icon).
2. Run JARVIS-Setup-8.1.exe from
   https://github.com/Grigtig/jarvis-downloads/releases/latest
   If Windows says "Windows protected your PC", press More info, then Run anyway.
   It says that about any new program without a paid signing certificate.
3. Open JARVIS from the Start menu or the desktop.
Python is not needed. Settings and memories from older versions are used as they
are, from %APPDATA%\JARVIS. The old folders can be deleted.
Ollama and its models are separate. If they already work, leave them.

UPDATE
------
JARVIS looks for a newer version when he starts, and when you press "Check for
updates" in Settings, Updates. He shows what's new and waits for you to press
"Update and reopen". He never updates while a game runs.
- The download must match the checksum on the downloads page, or it is deleted.
- If the new version won't open its window, JARVIS reinstalls the version you
  had and tells you why.
- Offline mode switches off the check at start.
What happened is written to %LOCALAPPDATA%\JARVIS\updates\update.log.

UNINSTALL: Windows Settings, Apps, JARVIS. Settings and memories stay in
%APPDATA%\JARVIS; delete that folder too if you don't want them.

NEW IN 8.1
- Move the pop-up. Settings, Controls, "Move the pop-up" shows it so you can drag it
  anywhere, also to another screen. It stays where you drop it. "Put it back" returns
  it to the top middle.

NEW IN 8.0
- Game guides. Ask "how do I beat Margit in Elden Ring?" or "where do I find
  Life Crystals in Terraria?". JARVIS reads a game wiki, answers in the page's own
  words and shows a link. Only the game's name and the search words go online.
  Some games have no wiki he may read, and then he says so.
- Live warnings. He speaks up when the graphics card stays at 82 degrees or more
  for 20 seconds, or when FPS drops sharply for 8 seconds. Settings, Gaming.
- Game setups. A volume, apps to open and a coach mode for each game. Settings,
  Game setups, or say "set up this game". Volume and coach go back afterwards.
- Coach modes: "combat mode", "strategy mode", "exploration mode", "general mode".
- Pilot mode. Say "pilot mode on", then "click Library" or "scroll down". It is off
  until you ask, works in Windows and apps, and pauses while a game is in front.
  Move your mouse to stop an action. "Stop" or Escape turns it off; saying "stop"
  needs Windows English speech. He asks before risky buttons, and before any button
  he had to find by looking at a picture of the window.
- JARVIS feels alive. His orb turns towards your mouse, reacts when you click it, glows
  when your graphics card is hot, and rests after five minutes without mouse or
  keyboard. He greets you by the time of day, remembers your last game and its goal,
  and says hello when you come back after 20 minutes. Ask "how are you?" and he
  answers from your PC's real readings. Turn greetings off in Settings, Voice, and the
  living orb in Settings, Look. He never reads what you type.
- Wallpaper Engine and other Steam tools no longer count as games.

NEW IN 7.2
- JARVIS knows Epic Games, the Xbox app, Spotify, Opera GX, Modrinth and OBS.
  Say "open OBS", "close Spotify" or "is Opera GX running". The ones that are
  running are shown under the game in the window.
- Modrinth modpacks are listed in "my games". "Play <modpack>" starts one, and
  he knows which one you are playing. This needs an up-to-date Modrinth app.
- "Open Opera" means Opera GX.

NEW IN 7.1
- Closing asks first. "Close Discord" and "force close Elden Ring" get a yes or
  no question. Answer aloud, type it, or press Yes or No. Anything else, or a
  minute without an answer, leaves the app open. A phone can't answer it.
- A routine that closes apps asks once, before it starts.
- Epic Games and Xbox app games are recognised while you play, listed in "my
  games", and started with "play <game>". JARVIS reads the lists that the two
  launchers keep on this PC. No login is needed.

NEW IN 7.0
- The FPS permission is a button: Settings, Gaming, Allow FPS.
- Opening JARVIS twice shows the one that is already running.

BUILD IT YOURSELF
-----------------
GitHub builds and tests every change on a Windows machine
(.github/workflows/windows.yml). To do it on your own PC: run "Install
Jarvis.bat", then "Build Jarvis EXE.bat". That makes dist\JARVIS\Jarvis.exe,
and the installer too if Inno Setup 6 is installed. The version number is in
version.txt.

WHAT CHANGED IN 6.0
-------------------
- Screen vision. Press F8, or say "Hey Jarvis, what should I do?" or "look at
  my screen". He looks at your game window and answers aloud. The panel on the
  left shows the exact picture he saw; click it to enlarge.
- Live Coach. Off until you switch it on. He watches by himself and speaks only
  when it seems worth it. He looks more in fights, less in menus, never more
  than about a quarter of the time, and backs off if your frame rate drops.
- Session report when you quit a game you played for 5 minutes or more: time,
  FPS, temperatures, what slowed it down and what to try. It is remembered.
- Memory for each game: "my goal is ...", "note ..." while playing, "I'm stuck
  at ...", then "where was I?" next time. "I finished my goal" ticks it off.
  "Forget this game" clears it.
- New phone remote with a QR code, live stats and buttons. Phones stay paired
  until you remove them.
- FPS works: the free tool PresentMon is included (tools folder).
- Fixed: two settings saved at the same moment could erase your settings and
  memories. A damaged settings file now recovers from a copy.
- Fixed: plugins were started again every time a setting was read.

SET UP SCREEN VISION
1. Open Settings, Gaming and press Download (qwen3-vl:4b-instruct, 3.3 GB).
2. Start a game and press F8.
Two models share your graphics memory with the game. If switching between
talking and looking is slow, pick qwen3-vl:4b-instruct under AI model as well,
so one model does both.
A game in exclusive full screen may come out black. JARVIS says so; use
borderless or windowed instead.
He can misread small text, health and ammo, or who is friend and enemy. Treat
his advice as a second opinion. Some online games do not allow coaching help
during ranked matches, so check your game's rules.

SET UP FPS
If the FPS panel asks for permission, press Allow FPS in Settings, Gaming and
restart your PC. It adds your account to the Windows group "Performance Log Users". How to
undo it is written in tools\allow_fps.ps1.

SET UP THE PHONE
1. Settings, Phone: switch it on. If Windows asks about the firewall, allow
   private networks.
2. Press "Add a phone" and scan the code with the phone's camera.
The phone must be on the same network. If your PC gets a new address, scan
again.

WHERE THINGS GO: pictures of your screen stay on this PC and are not saved to
disk. What he saw is kept as text in memory.sqlite3. If you turn on the Groq
backup, that text can be sent along with a later question.

THIRD PARTY: PresentMon 2.6.1 by Intel (MIT, tools folder) and QR Code Generator
by Kazuhiko Arase (MIT, ui\third_party).

WHAT CHANGED IN 5.0
-------------------
- A completely new window built around a live neural orb. It drifts when idle,
  ripples with your voice, turns into two rings while a command runs, folds
  while the AI thinks, moves with JARVIS's voice and glitches on an error.
- CPU, GPU, memory, temperature and FPS on the left, conversation on the right.
- The old sidebar buttons are in the menus at the top. Everything else is
  under Settings: AI model, Voice, Controls and Look (six colours).
- The in-game overlay has the same look and colour.
- The orb pauses while a game is running and JARVIS is not in front, so it
  does not take graphics power from the game.
- The window uses Microsoft Edge WebView2, which is part of Windows 11 and most
  Windows 10 PCs. If it is missing, JARVIS opens the old window and says why.
- To use the old window: "Start Jarvis (old window).bat".

UPDATE FROM 4.x: extract to a new folder and run "Install Jarvis.bat" once,
because the new window needs one more package. Your settings carry over.

The orb is adapted from Open Ultron by Nitish, Apache License 2.0. The licence
is in ui\third_party. The fonts are under the SIL Open Font License, in ui\fonts.

WHAT CHANGED IN 4.2.1
---------------------
- JARVIS no longer shows or speaks the model's private reasoning.
- The lighter model is now qwen3:4b-instruct. Plain qwen3:4b reasons before
  every answer and can't be told not to, so it is slower.

WHAT CHANGED IN 4.2
-------------------
- JARVIS's answers now come from Ollama, on this PC. Groq is an optional
  backup and stays off until you tick it.
- New "AI model" button: pick, download or change models, start Ollama, see
  whether a model can read images, and set the Groq backup.
- Offline mode keeps the local AI and blocks the Groq backup and game guides.
- Clear messages when Ollama is missing, stopped, still downloading, out of
  memory or too slow.
- The installer stops and names the problem if a package fails. It needs
  64-bit Python 3.11, 3.12 or 3.13.

SET UP THE AI
-------------
1. Extract the whole ZIP to a new folder and run "Install Jarvis.bat".
2. Install Ollama from https://ollama.com/download/windows
3. Run "Start Jarvis.bat" and open Settings, AI model.
4. Leave qwen3:8b selected, press Download (5.2 GB), then Save.
5. Ask something. The first answer is slower while the model loads. Ollama
   unloads it after about 5 minutes without questions.
If a game stutters while JARVIS answers, try qwen3:4b-instruct (2.5 GB).

LIMITS: speech-to-text and the natural voice still use online services.
Models whose names end in "cloud" run on Ollama's servers and are refused.

WHAT CHANGED IN 4.1
-------------------
- "Hey Jarvis" can now start. Its model files were never installed; they are
  now in the models folder and are packed into the EXE. Detection is local.
- It keeps listening after each command, and recovers if the microphone is
  unplugged or busy.
- It ignores audio while JARVIS talks or records, so he cannot wake himself.
- The hotkey and "Hey Jarvis" both work at once. Either one used while JARVIS
  is busy is remembered. The hotkey also cuts a spoken reply short.
- Holding the hotkey down no longer starts and then cancels listening.
- Voice chat no longer switches the wake word off.
- Listening stops by itself if you say nothing (8 seconds after "Hey Jarvis",
  15 after the hotkey). Voice chat waits until you cancel.
- The sidebar is slimmer, so every switch stays visible in a small window.
- New Voice button: microphone, trigger level and activation sound.
- "Hey Jarvis" is switched on once when you first run 4.1. Untick it to turn
  it off; it then stays off.

FIRST RUN OF 4.1
----------------
1. Extract the whole ZIP to a new folder and run "Install Jarvis.bat".
2. Run "Check Voice.bat". Every line should say [OK].
3. Run "Start Jarvis.bat". the dot beside "Hey Jarvis" should be
   lit. A red dot means it failed; the full reason is in the conversation.
4. Say "Hey Jarvis", wait for the two tones, then speak.
5. If he misses you, lower the trigger level under Settings, Voice. If he wakes by
   mistake, raise it.
6. When that works, run "Build Jarvis EXE.bat", then "Check Voice.bat" again.

LIMITS: turning your command into text still uses Google's online service, so
it needs the internet. If a game runs as administrator, Windows may hide key
presses from JARVIS unless JARVIS also runs as administrator.
The "Hey Jarvis" model is licensed for non-commercial use only.

TESTS (optional): python -m pip install pytest, then python -m pytest tests

ABOUT 4.0
---------

This package upgrades the previous JARVIS 3.0 project (jarvis.py, jarvis_v3.py,
jarvis_gui.py). It preserves the 3.0 wake word, voice-chat mode, global hotkey,
Windows startup, system-tray controls, routines, weather/news briefing, Steam
features, dashboard telemetry, game detection and in-game overlay. New 4.0
capabilities live in jarvis4_core.py so optional integrations stay isolated.

RUN WITH PYTHON
---------------
For changing the code. Run "Install Jarvis.bat", then "Start Jarvis.bat".
Python 3.12 is recommended (3.11 and 3.13 are accepted).

NEW COMMANDS
------------
remember <fact>          Save an explicit local memory
what do you remember     Review saved memories
forget memories          Delete saved memories
feedback <note>          Save feedback for future tailoring
system status            CPU/RAM/disk/NVIDIA telemetry and detected game
what game am i playing   Detect a supported running game
optimise performance     Get safe performance recommendations
what should i do         Look at the game and advise (also F8)
look at my screen        Look and describe; add a question if you like
live coach on/off        Watch the game and speak up when useful
how do i beat <boss>     Check a game guide (also find, craft, look up)
turn warnings on/off     Heat and FPS warnings
set up this game         Save this game's volume, apps and coach mode
pilot mode on/off        Let JARVIS move the mouse in apps
where was i              Your goal, notes and last look for a game
session report           The last session again
my goal is <goal>        Remember a goal for this game
read screen text         Read text with Tesseract OCR, if installed
agent gaming setup       Launch the approved Discord + Steam setup
agent system check       Run system checks
agent briefing           Get the existing news/deals briefing
maintenance check        Preview old temporary files; deletes nothing
confirm clean temp       Delete only files older than seven days in TEMP
remote access            Switch the phone remote on
stop remote access       Switch the phone remote off
save highlight           Save the OBS replay buffer (if OBS is configured)
lights on / lights off   Send configured MQTT smart-home commands
plugins                  Show the plugin folder
plugin hello             Sample plugin command (after installing sample)
game coach <question>    Game-aware advice using the configured AI
offline mode on/off      Block/allow the Groq backup and game guides
close <app or game>      Asks first, then closes it
force close <app>        Asks first, then ends it without saving
play <game or modpack>   Start a Steam, Epic Games, Xbox or Modrinth game
what apps are open       The game and the apps he knows that are running
is <app> running         Yes or no
open spotify             Also: opera gx, modrinth, obs
my games                 List them
open epic games          Launch Epic Games
open xbox app            Launch Xbox app (if installed)
open roblox              Launch Roblox URI

FEATURE STATUS / HONEST LIMITS
------------------------------
- Long-term memory: SQLite on this PC. It saves facts only when you say
  "remember ..."; feedback can be stored with "feedback ...".
- Better brain: saved memory is given to the AI as context. It stays on this PC
  unless the Groq backup is on and gets used; then it goes to Groq too.
- Offline mode: local commands, memory, system checks, launchers and maintenance
  and the Ollama AI still work. Ollama and its model are separate downloads.
- Screen vision: a local AI model looks at single pictures, not at video.
- Performance optimiser: reports CPU/RAM/disk/GPU and safe recommendations.
  It does not overclock, change power plans or kill processes automatically.
- Game detection: preserves JARVIS 3.0 process telemetry and adds a starter
  process list in JARVIS 4.0; unknown games may need a mapping added to
  jarvis4_core.py.
- Animated orb: drawn live by the graphics card (WebGL2), with a simpler one
  on PCs that cannot do that.
- Phone remote: off until you switch it on. Only paired phones get in, and each
  request is signed. A phone can use a fixed list of commands; anything else it
  sends is only a question for the AI. It uses HTTP, not HTTPS, so someone on
  your Wi-Fi could read the messages. Use it at home and never port-forward it.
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
key under Settings, AI model. Do not put API keys in a shared ZIP or source file.

JARVIS data is stored in:
  %APPDATA%\JARVIS\memory.sqlite3
  %APPDATA%\JARVIS\plugins\
  %APPDATA%\JARVIS\integrations.json (optional, contains your own secrets)


BUILD FIX (ICON)
