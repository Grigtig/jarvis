"""JARVIS 4.0 capability layer. Optional integrations fail closed and never run arbitrary shell commands."""
from __future__ import annotations
import importlib.util, json, os, platform, random, re, secrets, shutil, socket, sqlite3, subprocess, threading, time, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

APP = None
JARVIS = None
_SERVER = None
_SERVER_THREAD = None
_REMOTE_TOKEN = None
_REMOTE_PORT = 8765
_MONITOR_THREAD = None
_STOP = threading.Event()
_PLUGIN_COMMANDS = []
_OFFLINE_MODE = False
_ALERT_STATE = {}

IS_WIN = platform.system() == "Windows"
APPDATA = Path(os.environ.get("APPDATA", Path.home() / ".config"))
DATA_DIR = APPDATA / "JARVIS"
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "memory.sqlite3"
PLUGINS_DIR = DATA_DIR / "plugins"
PLUGINS_DIR.mkdir(parents=True, exist_ok=True)


def configure(jarvis_module):
    global JARVIS, _OFFLINE_MODE
    JARVIS = jarvis_module
    try:
        settings = json.loads(JARVIS.SETTINGS.read_text())
        _OFFLINE_MODE = bool(settings.get("offline_mode", False))
    except Exception:
        pass
    _init_db()
    load_plugins()


def _connect():
    con = sqlite3.connect(DB_PATH, timeout=8)
    con.execute("PRAGMA journal_mode=WAL")
    return con


def _init_db():
    with _connect() as con:
        con.execute("CREATE TABLE IF NOT EXISTS memories (id INTEGER PRIMARY KEY, fact TEXT NOT NULL UNIQUE, created REAL NOT NULL)")
        con.execute("CREATE TABLE IF NOT EXISTS feedback (id INTEGER PRIMARY KEY, note TEXT NOT NULL, created REAL NOT NULL)")


def remember(fact):
    fact = re.sub(r"\s+", " ", fact).strip()[:500]
    if not fact:
        return "Tell me what you'd like me to remember."
    with _connect() as con:
        con.execute("INSERT OR IGNORE INTO memories(fact, created) VALUES(?, ?)", (fact, time.time()))
    return "I'll remember that locally on this PC."


def recall():
    with _connect() as con:
        rows = con.execute("SELECT fact FROM memories ORDER BY created DESC LIMIT 30").fetchall()
    return "I don't have any saved memories yet. Say 'remember ...' to save one." if not rows else "Things I remember:\n" + "\n".join("- " + x[0] for x in rows)


def forget():
    with _connect() as con:
        con.execute("DELETE FROM memories")
        con.execute("DELETE FROM feedback")
    return "Your local JARVIS memories have been cleared."


def add_feedback(note):
    with _connect() as con:
        con.execute("INSERT INTO feedback(note, created) VALUES(?, ?)", (note[:500], time.time()))
    return "Thanks. I'll use that feedback to tailor future replies."


def _run(cmd, timeout=4):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        return None


def metrics():
    out = {}
    try:
        import psutil
        out["cpu"] = psutil.cpu_percent(interval=0.25)
        out["ram"] = psutil.virtual_memory().percent
        out["disk"] = psutil.disk_usage(str(Path.home().anchor or "/")).percent
    except Exception:
        out.update(cpu=None, ram=None, disk=None)
    gpu = _run(["nvidia-smi", "--query-gpu=name,utilization.gpu,temperature.gpu,memory.used,memory.total", "--format=csv,noheader,nounits"])
    if gpu and gpu.returncode == 0 and gpu.stdout.strip():
        p = [x.strip() for x in gpu.stdout.strip().splitlines()[0].split(",")]
        if len(p) >= 5:
            out["gpu_name"], out["gpu_util"], out["gpu_temp"], out["gpu_mem_used"], out["gpu_mem_total"] = p[:5]
    detected = current_game()
    try:
        if JARVIS and getattr(JARVIS, "jarvis_v3", None):
            detected = JARVIS.jarvis_v3.current_game() or detected
    except Exception: pass
    out["game"] = detected
    return out


GAME_PROCESSES = {
    "Minecraft": ("javaw.exe", "Minecraft.exe"), "Roblox": ("RobloxPlayerBeta.exe",),
    "F1": ("F1_25.exe", "F1_24.exe", "F1_23.exe"), "Fortnite": ("FortniteClient-Win64-Shipping.exe",),
    "Counter-Strike 2": ("cs2.exe",), "Valorant": ("VALORANT-Win64-Shipping.exe",),
    "GTA V": ("GTA5.exe",), "Apex Legends": ("r5apex.exe",), "Rocket League": ("RocketLeague.exe",),
    "Overwatch 2": ("Overwatch.exe",), "League of Legends": ("League of Legends.exe",),
}

def current_game():
    try:
        import psutil
        names = {p.info.get("name", "").lower() for p in psutil.process_iter(["name"])}
        for title, exes in GAME_PROCESSES.items():
            if any(x.lower() in names for x in exes):
                return title
    except Exception:
        pass
    return "No recognised game detected"


def performance_report():
    m = metrics()
    lines = ["JARVIS system check:"]
    for k, label in (("cpu", "CPU"), ("ram", "RAM"), ("disk", "System drive")):
        lines.append(f"{label}: {m[k]:.0f}% used" if isinstance(m.get(k), (int, float)) else f"{label}: unavailable (install psutil)")
    if m.get("gpu_name"):
        lines += [f"GPU: {m['gpu_name']}", f"GPU load: {m['gpu_util']}%", f"GPU temperature: {m['gpu_temp']} C", f"GPU memory: {m['gpu_mem_used']} / {m['gpu_mem_total']} MB"]
    else:
        lines.append("NVIDIA GPU telemetry unavailable (install/update NVIDIA drivers with nvidia-smi).")
    lines.append("Game: " + m["game"])
    tips = []
    if isinstance(m.get("ram"), (int, float)) and m["ram"] >= 90: tips.append("RAM pressure is high; close unused apps or check memory-heavy processes.")
    if isinstance(m.get("cpu"), (int, float)) and m["cpu"] >= 90: tips.append("CPU load is high; check Task Manager for a busy background process.")
    if m.get("gpu_temp") and str(m["gpu_temp"]).isdigit() and int(m["gpu_temp"]) >= 85: tips.append("GPU temperature is high; check airflow, fans and frame-rate limits.")
    lines.append("Recommendations: " + (" ".join(tips) if tips else "No obvious system pressure detected."))
    lines.append("FPS: use PresentMon or an in-game counter; this system check does not invent an FPS value.")
    return "\n".join(lines)


def game_coach(question=""):
    game = current_game()
    try:
        if JARVIS and getattr(JARVIS, "jarvis_v3", None):
            game = JARVIS.jarvis_v3.current_game() or game
    except Exception: pass
    if not game or game == "No recognised game detected":
        game = "your current game (not detected)"
    prompt = f"Give concise, practical coaching for {game}. User request: {question or 'Give me useful settings and beginner tips.'} Mention uncertainty and ask for missing details rather than guessing."
    if JARVIS and getattr(JARVIS, "API_KEY", ""):
        return JARVIS.ask_ai(prompt)
    return (f"I detected {game}. Offline coaching is limited. Connect an AI provider for detailed game-specific advice, or tell me the game and I can use built-in troubleshooting commands.",) * 2


def launch_universal(target):
    q = target.lower().strip()
    if not IS_WIN:
        return None
    uris = {"epic": "com.epicgames.launcher://", "epic games": "com.epicgames.launcher://", "xbox": "xbox:", "game pass": "xbox:", "roblox": "roblox-player:", "minecraft launcher": "minecraft:", "xbox app": "xbox:"}
    if q in uris:
        try: os.startfile(uris[q])
        except Exception as e: return f"I couldn't open {q}: {e}"
        return f"Opening {q.title()}."
    candidates = {
        "epic games launcher": [os.path.expandvars(r"%ProgramFiles(x86)%\Epic Games\Launcher\Portal\Binaries\Win64\EpicGamesLauncher.exe"), os.path.expandvars(r"%ProgramFiles%\Epic Games\Launcher\Portal\Binaries\Win64\EpicGamesLauncher.exe")],
        "xbox app": [os.path.expandvars(r"%ProgramFiles%\WindowsApps\Microsoft.GamingApp_*")],
    }
    if q in candidates:
        for p in candidates[q]:
            if "*" not in p and Path(p).exists():
                subprocess.Popen([p]); return f"Opening {q}."
        return f"I couldn't find {q}; try its Windows app URI or install it first."
    return None


def screen_vision():
    """Capture locally and OCR locally if pytesseract + Tesseract are installed. Never uploads screenshots."""
    try:
        from PIL import ImageGrab
        img = ImageGrab.grab()
        path = DATA_DIR / f"screen_{int(time.time())}.png"
        img.save(path)
    except Exception as e:
        return f"I couldn't capture the screen: {e}"
    try:
        import pytesseract
        text = pytesseract.image_to_string(img).strip()
        return ("I captured your screen and read this text locally:\n" + (text[:3500] if text else "No readable text found.")) + f"\nScreenshot saved at: {path}"
    except Exception:
        return f"I captured a screenshot locally at {path}. For text recognition, install Tesseract OCR and the optional pytesseract package. The image was not uploaded."


def maintenance_report():
    temp = Path(os.environ.get("TEMP", "/tmp"))
    size = count = 0
    try:
        for p in temp.rglob("*"):
            try:
                if p.is_file() and time.time() - p.stat().st_mtime > 7 * 86400:
                    size += p.stat().st_size; count += 1
            except (OSError, PermissionError): pass
    except Exception: pass
    gib = size / (1024**3)
    return f"Maintenance check: {count} temporary files older than seven days, about {gib:.2f} GB. Nothing has been deleted. Say 'confirm clean temp' to remove only those old temporary files."


def clean_temp_confirmed():
    temp = Path(os.environ.get("TEMP", "/tmp")); removed = size = 0
    cutoff = time.time() - 7 * 86400
    try:
        for p in temp.rglob("*"):
            try:
                if p.is_file() and p.stat().st_mtime < cutoff:
                    size += p.stat().st_size; p.unlink(); removed += 1
            except (OSError, PermissionError): pass
    except Exception: pass
    return f"Removed {removed} old temporary files and freed approximately {size/(1024**3):.2f} GB. Files in use were skipped."


def smart_alert_check():
    """One-shot threshold alerts; caller schedules this periodically."""
    m = metrics(); alerts = []
    checks = [("cpu", 95, "CPU usage is above 95 percent."), ("ram", 92, "RAM usage is above 92 percent.")]
    for key, threshold, message in checks:
        value = m.get(key)
        active = isinstance(value, (int, float)) and value >= threshold
        if active and not _ALERT_STATE.get(key, False): alerts.append(message)
        _ALERT_STATE[key] = active
    temp = m.get("gpu_temp")
    active = str(temp).isdigit() and int(temp) >= 88
    if active and not _ALERT_STATE.get("gpu_temp", False): alerts.append("GPU temperature is at least 88 degrees Celsius.")
    _ALERT_STATE["gpu_temp"] = active
    for message in alerts:
        delivered = False
        try:
            from winotify import Notification
            Notification(app_id="JARVIS", title="JARVIS system alert", msg=message, duration="short").show(); delivered = True
        except Exception: pass
        if not delivered: print("(JARVIS alert: " + message + ")")
    return alerts


def start_smart_monitor(interval=30):
    global _MONITOR_THREAD
    if _MONITOR_THREAD and _MONITOR_THREAD.is_alive(): return
    _STOP.clear()
    def worker():
        while not _STOP.wait(interval):
            try: smart_alert_check()
            except Exception: pass
    _MONITOR_THREAD = threading.Thread(target=worker, daemon=True); _MONITOR_THREAD.start()


def stop_smart_monitor():
    _STOP.set()


def _remote_page(token):
    return f'''<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1"><title>JARVIS Remote</title><style>body{{background:#08111e;color:#d7f4ff;font:17px Arial;max-width:520px;margin:35px auto;padding:15px}}button,input{{font-size:17px;padding:12px;margin:5px;border-radius:8px}}button{{background:#00c8ef;border:0}}input{{width:95%}}</style><h2>J.A.R.V.I.S Remote</h2><p>Local network control. Only use on a trusted Wi-Fi network.</p><input id="token" type="password" placeholder="Pairing token"><input id="cmd" placeholder="Command (e.g. system status)"><button onclick="send()">Send</button><pre id="out"></pre><script>async function send(){{let r=await fetch('/command',{{method:'POST',headers:{{'Content-Type':'application/json','Authorization':'Bearer '+document.getElementById('token').value}},body:JSON.stringify({{command:document.getElementById('cmd').value}})}});document.getElementById('out').textContent=await r.text()}}</script>'''


def start_remote():
    global _SERVER, _SERVER_THREAD, _REMOTE_TOKEN
    if _SERVER: return _remote_details()
    _REMOTE_TOKEN = secrets.token_urlsafe(24)
    core = __import__(__name__)
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args): pass
        def _send(self, code, data, typ="application/json"):
            b = data.encode(); self.send_response(code); self.send_header("Content-Type", typ); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
        def do_GET(self):
            if self.path == "/": self._send(200, _remote_page(_REMOTE_TOKEN), "text/html")
            elif self.path == "/status": self._send(200, json.dumps({"game": current_game(), "metrics": metrics()}))
            else: self._send(404, "{}")
        def do_POST(self):
            if self.path != "/command": return self._send(404, "{}")
            if self.headers.get("Authorization", "") != "Bearer " + _REMOTE_TOKEN: return self._send(401, '{"error":"unauthorised"}')
            try: cmd = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0")))) .get("command", "")
            except Exception: return self._send(400, '{"error":"bad request"}')
            cmd = str(cmd)[:180].strip()
            if not re.match(r"^(system status|performance|what game am i playing|my games|news|briefing|open (discord|steam|chrome|spotify|roblox|epic games|xbox app))$", cmd, re.I):
                return self._send(403, '{"error":"command not allowed from remote control"}')
            try:
                result = JARVIS.handle(cmd) if JARVIS else ("JARVIS unavailable", "JARVIS unavailable")
                self._send(200, json.dumps({"reply": result[0] if result else ""}))
            except Exception as e: self._send(500, json.dumps({"error": str(e)}))
    try:
        _SERVER = ThreadingHTTPServer(("0.0.0.0", _REMOTE_PORT), Handler)
        _SERVER.daemon_threads = True
        _SERVER_THREAD = threading.Thread(target=_SERVER.serve_forever, daemon=True); _SERVER_THREAD.start()
        return _remote_details()
    except Exception as e:
        _SERVER = None; _REMOTE_TOKEN = None
        return f"Remote control could not start: {e}"


def _remote_details():
    try:
        ip = socket.gethostbyname(socket.gethostname())
    except Exception: ip = "YOUR-PC-IP"
    return f"Remote control is running. On your phone, open http://{ip}:{_REMOTE_PORT}. Pairing token: {_REMOTE_TOKEN}. Use only on trusted Wi-Fi; stop remote access when finished."


def stop_remote():
    global _SERVER, _REMOTE_TOKEN
    if _SERVER:
        _SERVER.shutdown(); _SERVER.server_close(); _SERVER = None
    _REMOTE_TOKEN = None
    return "Remote access stopped."


def obs_highlight():
    """Save the OBS replay buffer; requires OBS WebSocket enabled and obsws-python installed."""
    try:
        import obsws_python as obs
        cfg = json.loads((DATA_DIR / "integrations.json").read_text())
        c = cfg.get("obs", {})
        client = obs.ReqClient(host=c.get("host", "127.0.0.1"), port=int(c.get("port", 4455)), password=c.get("password", ""), timeout=3)
        client.save_replay_buffer()
        return "OBS replay saved. Make sure the replay buffer is enabled in OBS."
    except ImportError:
        return "Automatic highlights need the optional obsws-python package. Install it, enable OBS WebSocket, and configure integrations.json."
    except Exception as e:
        return f"I couldn't save an OBS replay: {e}"


def smart_home(command):
    try:
        import paho.mqtt.publish as publish
        cfg = json.loads((DATA_DIR / "integrations.json").read_text())
        c = cfg.get("mqtt", {})
        if not c.get("host") or not c.get("topic"): return "Smart home is not configured. Add your MQTT broker and topic to integrations.json."
        payload = c.get("payload_on", "ON") if command == "on" else c.get("payload_off", "OFF")
        publish.single(c["topic"], payload, hostname=c["host"], port=int(c.get("port", 1883)), auth={"username": c.get("username", ""), "password": c.get("password", "")} if c.get("username") else None, timeout=3)
        return f"Sent the configured smart-home {command} command."
    except ImportError: return "Smart-home control needs the optional paho-mqtt package."
    except FileNotFoundError: return "Smart-home is not configured. Create integrations.json using the supplied example."
    except Exception as e: return f"Smart-home command failed: {e}"


def load_plugins():
    _PLUGIN_COMMANDS.clear()
    for path in PLUGINS_DIR.glob("*.py"):
        try:
            spec = importlib.util.spec_from_file_location("jarvis_plugin_" + path.stem, path)
            mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
            register = getattr(mod, "register", None)
            if callable(register): register({"register_command": lambda prefix, fn: _PLUGIN_COMMANDS.append((str(prefix).lower(), fn)), "data_dir": DATA_DIR})
        except Exception as e:
            print(f"(plugin {path.name} skipped: {e})")


def _plugin_command(c):
    for prefix, fn in list(_PLUGIN_COMMANDS):
        if c.startswith(prefix):
            try: return fn(c)
            except Exception as e: return f"Plugin error: {e}"
    return None


def agent(task):
    t = task.lower().strip()
    # Deliberately narrow allow-list: agent plans never execute arbitrary model-generated shell.
    if any(x in t for x in ("gaming setup", "gaming mode", "start gaming")):
        results = []
        for app in ("discord", "steam"):
            try: results.append(JARVIS.launch(app))
            except Exception as e: results.append(f"{app}: {e}")
        return "Agent completed the approved gaming setup:\n" + "\n".join(results)
    if any(x in t for x in ("check my pc", "system check", "performance")):
        return performance_report()
    if "briefing" in t or "news" in t:
        return JARVIS.briefing()[0]
    if "maintenance" in t or "clean" in t:
        return maintenance_report() + " No changes made."
    return "I can safely handle: 'agent gaming setup', 'agent system check', 'agent briefing', or 'agent maintenance check'. I won't run arbitrary shell commands."


def handle_command(c):
    """Return (display, spoken) when a JARVIS 4 command is recognised, else None."""
    c = c.strip()
    p = _plugin_command(c)
    if p is not None: return (str(p), str(p))
    if c.startswith("remember "): r = remember(c[9:]); return r, r
    if c in ("what do you remember", "show memories", "my memories"): r = recall(); return r, r
    if c in ("forget memories", "delete memories", "clear long term memory"): r = forget(); return r, r
    if c.startswith("feedback "): r = add_feedback(c[9:]); return r, r
    if c in ("offline mode on", "enable offline mode"): r = set_offline_mode(True); return r, r
    if c in ("offline mode off", "disable offline mode"): r = set_offline_mode(False); return r, r
    if c in ("offline mode status", "am i offline"): r = "Offline mode is " + ("on." if _OFFLINE_MODE else "off."); return r, r
    if c in ("system status", "performance", "check my pc", "system check", "pc health"): r = performance_report(); return r, r
    if c in ("what game am i playing", "detect game", "current game"): r = "Currently detected: " + current_game(); return r, r
    if c in ("optimise performance", "optimize performance", "performance tips", "gaming performance"): r = performance_report(); return r, r
    if c in ("read screen", "what is on my screen", "screen vision"): r = screen_vision(); return r, r
    if c in ("screenshot", "take screenshot", "capture screen"): r = screen_vision(); return r, r
    if c.startswith("agent "): r = agent(c[6:]); return r, r
    if c in ("maintenance check", "pc maintenance"): r = maintenance_report(); return r, r
    if c == "confirm clean temp": r = clean_temp_confirmed(); return r, r
    if c in ("save highlight", "save replay", "clip that", "save clip"): r = obs_highlight(); return r, r
    if c in ("remote access", "start remote access", "remote control"): r = start_remote(); return r, r
    if c in ("stop remote access", "disable remote access"): r = stop_remote(); return r, r
    if c in ("plugin list", "plugins"): r = "Plugin folder: " + str(PLUGINS_DIR) + "\n" + ("\n".join(p.name for p in PLUGINS_DIR.glob("*.py")) or "No plugins installed.") + "\nOnly install plugins you trust."; return r, r
    if c in ("voice identity status", "voice identification"): r = "Voice identification is not enabled in this build. It requires an optional local speaker-verification model and explicit voice enrollment; no voice biometrics are collected by default."; return r, r
    if c in ("lights on", "turn lights on", "lights off", "turn lights off"):
        r = smart_home("on" if "on" in c else "off"); return r, r
    if c.startswith("game coach") or c.startswith("coach me"):
        r = game_coach(c.split(" ", 2)[-1] if len(c.split()) > 2 else ""); return r
    launched = launch_universal(c)
    if launched: return launched, launched
    return None


def is_offline_mode():
    return _OFFLINE_MODE

def set_offline_mode(enabled):
    global _OFFLINE_MODE
    _OFFLINE_MODE = bool(enabled)
    if JARVIS:
        try:
            d = json.loads(JARVIS.SETTINGS.read_text()) if JARVIS.SETTINGS.exists() else {}
            d["offline_mode"] = _OFFLINE_MODE
            JARVIS.SETTINGS.write_text(json.dumps(d, indent=2))
        except Exception: pass
    return "Offline mode " + ("enabled. Local commands remain available." if enabled else "disabled. Cloud AI can be used when configured.")

def local_fallback(text):
    """Offline assistant fallback for common requests; no cloud call required."""
    c = text.lower().strip()
    if any(k in c for k in ("system status", "performance", "check my pc")): return performance_report()
    if "game" in c and any(k in c for k in ("playing", "detect", "current")): return "Currently detected: " + current_game()
    if "remember" in c: return "Say 'remember' followed by the fact you want saved."
    if "help" in c: return "Offline mode supports PC status, game detection, screenshots, local memory, maintenance checks and approved app launching. Cloud AI needs an internet connection and API key."
    return "I'm in offline mode. Local PC commands still work; cloud AI answers need an internet connection and a configured API key."
