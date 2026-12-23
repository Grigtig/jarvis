"""JARVIS 3.0 extensions: persistent context, game detection, telemetry and briefings.
Optional integrations fail closed and never execute arbitrary shell commands.
"""
from __future__ import annotations

import csv
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

try:
    import psutil
except Exception:  # optional until installed by the Windows installer
    psutil = None

OS = os.name
_METRICS = {"cpu": None, "ram": None, "gpu_name": None, "gpu": None,
            "gpu_temp": None, "gpu_mem_used": None, "gpu_mem_total": None,
            "fps": None, "game": None, "game_exe": None, "updated": 0}
_METRICS_LOCK = threading.Lock()
_MONITOR_STOP = threading.Event()
_MONITOR_THREAD = None
_PRESENTMON_PROC = None
_PRESENTMON_GAME = None
_PRESENTMON_FILE = None
_PRESENTMON_ERROR = None

KNOWN_GAME_PROCESSES = {
    "robloxplayerbeta.exe": "Roblox",
    "minecraft.windows.exe": "Minecraft",
    "f1_25.exe": "F1 25",
    "f1_25_dx12.exe": "F1 25",
    "fortniteclient-win64-shipping.exe": "Fortnite",
    "cs2.exe": "Counter-Strike 2",
    "valorant-win64-shipping.exe": "Valorant",
    "rocketleague.exe": "Rocket League",
}

GAME_HINTS = {
    "Minecraft": "Minecraft: Java/Bedrock. Ask which edition and loader before mod or shader advice. Check render distance, simulation distance, Java memory, shader settings and mod compatibility.",
    "Roblox": "Roblox. Diagnose client performance, graphics quality, network latency and experience-specific mechanics. Avoid assuming all experiences share the same rules.",
    "F1 25": "F1 25. Help with wheel calibration, steering linearity, force feedback, assists, car setup, tyre strategy and track-specific driving. Ask for wheel model and platform when relevant.",
    "Fortnite": "Fortnite. Help with performance mode, frame pacing, input latency, graphics settings, building/editing practice and current season context.",
    "Counter-Strike 2": "Counter-Strike 2. Help with FPS consistency, sensitivity, crosshair, utility, positioning and practice routines.",
    "Valorant": "Valorant. Help with sensitivity, agent utility, crosshair, aim training and performance settings.",
    "Rocket League": "Rocket League. Help with camera settings, controller deadzones, mechanics training, rotations and replay analysis.",
}


def _hidden_flags():
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def _settings(jv):
    try:
        return jv.load_settings()
    except Exception:
        return {}


def installed_steam_games(jv):
    games = []
    try:
        for library in jv.steam_libraries():
            steamapps = library / "steamapps"
            for acf in steamapps.glob("appmanifest_*.acf"):
                raw = acf.read_text(errors="ignore")
                name = re.search(r'"name"\s+"([^"]+)"', raw)
                appid = re.search(r'"appid"\s+"(\d+)"', raw)
                if name and appid:
                    games.append({"name": name.group(1), "appid": appid.group(1), "root": str(library)})
    except Exception:
        pass
    return games


def detect_game(jv=None):
    """Return the best-effort foreground game process, preferring Steam installs."""
    if psutil is None:
        return None
    candidates = []
    steam_roots = []
    games = installed_steam_games(jv) if jv else []
    try:
        steam_roots = [str(Path(g["root"]) / "steamapps" / "common").lower() for g in games]
    except Exception:
        pass
    ignored = {"steam.exe", "steamwebhelper.exe", "explorer.exe", "discord.exe", "chrome.exe",
               "msedge.exe", "opera.exe", "spotify.exe", "searchhost.exe", "taskmgr.exe",
               "python.exe", "jarvis.exe", "dwm.exe", "nvcontainer.exe"}
    for proc in psutil.process_iter(["name", "exe", "memory_info"]):
        try:
            name = (proc.info.get("name") or "").strip()
            exe = proc.info.get("exe") or ""
            if not name or name.lower() in ignored or name.lower().endswith(("crashhandler.exe", "launcher.exe")):
                continue
            low = exe.lower()
            matching_root = next((root for root in steam_roots if root in low), None)
            mapped_name = KNOWN_GAME_PROCESSES.get(name.lower())
            if name.lower() == "javaw.exe":
                try:
                    if "minecraft" in " ".join(proc.cmdline()).lower():
                        mapped_name = "Minecraft"
                except Exception:
                    pass
            if matching_root or mapped_name:
                if matching_root:
                    try:
                        rel = Path(exe).relative_to(Path(matching_root))
                        folder_name = rel.parts[0] if rel.parts else Path(name).stem
                    except Exception:
                        folder_name = Path(exe).parent.parent.name or Path(name).stem
                    display_name = next((g["name"] for g in games if g["name"].casefold() == folder_name.casefold()), folder_name)
                else:
                    display_name = mapped_name
                priority = 2 if mapped_name else 1
                candidates.append((priority, proc.info.get("memory_info").rss if proc.info.get("memory_info") else 0,
                                   {"name": display_name, "exe": name, "path": exe}))
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, OSError):
            continue
    if not candidates:
        return None
    candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return candidates[0][2]


def gpu_metrics():
    if os.name != "nt" and os.name != "posix":
        return {}
    try:
        cmd = ["nvidia-smi", "--query-gpu=name,utilization.gpu,temperature.gpu,memory.used,memory.total",
               "--format=csv,noheader,nounits"]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=4, creationflags=_hidden_flags())
        row = p.stdout.strip().splitlines()[0]
        name, util, temp, used, total = [x.strip() for x in row.split(",")]
        return {"gpu_name": name, "gpu": int(util), "gpu_temp": int(temp),
                "gpu_mem_used": int(used), "gpu_mem_total": int(total)}
    except Exception:
        return {}


def _presentmon_exe(jv=None):
    candidates = []
    if jv:
        try:
            custom = jv.load_settings().get("presentmon_path")
            if custom:
                candidates.append(Path(custom))
        except Exception:
            pass
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).resolve().parent / "PresentMon.exe")
    candidates.append(Path(__file__).resolve().parent / "PresentMon.exe")
    found = shutil.which("PresentMon.exe") or shutil.which("PresentMon")
    if found:
        candidates.append(Path(found))
    for path in candidates:
        if path.is_file():
            return str(path)
    return None


def _stop_presentmon():
    global _PRESENTMON_PROC, _PRESENTMON_GAME, _PRESENTMON_FILE
    if _PRESENTMON_PROC and _PRESENTMON_PROC.poll() is None:
        try:
            _PRESENTMON_PROC.terminate()
            _PRESENTMON_PROC.wait(timeout=2)
        except Exception:
            try:
                _PRESENTMON_PROC.kill()
            except Exception:
                pass
    _PRESENTMON_PROC = None
    _PRESENTMON_GAME = None
    _PRESENTMON_FILE = None


def _start_presentmon(game_exe, jv=None):
    global _PRESENTMON_PROC, _PRESENTMON_GAME, _PRESENTMON_FILE, _PRESENTMON_ERROR
    if os.name != "nt" or not game_exe:
        return
    if _PRESENTMON_PROC and _PRESENTMON_PROC.poll() is None and _PRESENTMON_GAME == game_exe:
        return
    _stop_presentmon()
    exe = _presentmon_exe(jv)
    if not exe:
        _PRESENTMON_ERROR = "PresentMon.exe not found"
        return
    try:
        data_dir = Path(os.environ.get("APPDATA", str(Path.home()))) / "JARVIS" / "telemetry"
        data_dir.mkdir(parents=True, exist_ok=True)
        output = data_dir / "presentmon-live.csv"
        try:
            output.unlink(missing_ok=True)
        except Exception:
            pass
        _PRESENTMON_PROC = subprocess.Popen(
            [exe, "--process_name", game_exe, "--output_file", str(output),
             "--no_console_stats", "--v2_metrics", "--terminate_on_proc_exit"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=_hidden_flags())
        _PRESENTMON_GAME, _PRESENTMON_FILE = game_exe, output
        _PRESENTMON_ERROR = None
    except Exception as e:
        _PRESENTMON_ERROR = str(e)
        _PRESENTMON_PROC = None


def _read_presentmon_fps():
    if not _PRESENTMON_FILE or not _PRESENTMON_FILE.exists():
        return None
    try:
        with _PRESENTMON_FILE.open("rb") as f:
            header = f.readline().decode("utf-8-sig", "replace").strip()
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 1_500_000))
            tail = f.read().decode("utf-8-sig", "replace")
        lines = tail.splitlines()
        if len(lines) > 1 and not lines[0].startswith(header.split(",")[0]):
            lines = lines[1:]
        text = header + "\n" + "\n".join(lines[-300:])
        rows = list(csv.DictReader(text.splitlines()))
        if not rows:
            return None
        keys = list(rows[-1].keys())
        key = next((k for k in keys if k and k.strip().lower() in
                    ("msbetweenpresents", "msbetweendisplaychange", "msbetweenpresent")), None)
        if not key:
            return None
        vals = []
        for row in rows[-120:]:
            try:
                value = float(row.get(key, ""))
                if 0.1 <= value <= 1000:
                    vals.append(value)
            except Exception:
                pass
        if not vals:
            return None
        return round(1000.0 / (sum(vals) / len(vals)))
    except Exception:
        return None


def metrics_snapshot(jv=None):
    out = {}
    if psutil:
        try:
            out["cpu"] = psutil.cpu_percent(interval=None)
            out["ram"] = psutil.virtual_memory().percent
        except Exception:
            pass
    out.update(gpu_metrics())
    game = detect_game(jv)
    out["game"] = game["name"] if game else None
    out["game_exe"] = game["exe"] if game else None
    if game:
        _start_presentmon(game["exe"], jv)
        out["fps"] = _read_presentmon_fps()
        out["fps_note"] = "PresentMon active" if out["fps"] is not None else "Waiting for frame data"
    else:
        _stop_presentmon()
        out["fps"] = None
        out["fps_note"] = "Launch a game to measure FPS"
    if _PRESENTMON_ERROR:
        out["fps_note"] = _PRESENTMON_ERROR
    with _METRICS_LOCK:
        _METRICS.update(out)
        _METRICS["updated"] = time.time()
        return dict(_METRICS)


def start_monitor(jv=None, callback=None, interval=2.0):
    global _MONITOR_THREAD
    if _MONITOR_THREAD and _MONITOR_THREAD.is_alive():
        return
    _MONITOR_STOP.clear()

    def loop():
        while not _MONITOR_STOP.is_set():
            snap = metrics_snapshot(jv)
            if callback:
                try:
                    callback(snap)
                except Exception:
                    pass
            _MONITOR_STOP.wait(interval)
    _MONITOR_THREAD = threading.Thread(target=loop, name="JarvisMetrics", daemon=True)
    _MONITOR_THREAD.start()


def stop_monitor():
    _MONITOR_STOP.set()


def current_game():
    with _METRICS_LOCK:
        return _METRICS.get("game")


def dashboard_text():
    with _METRICS_LOCK:
        m = dict(_METRICS)
    parts = []
    if m.get("game"):
        parts.append(f"Game: {m['game']} ({m.get('game_exe') or 'running'})")
    else:
        parts.append("Game: No Steam game detected")
    parts.append(f"CPU: {m['cpu']:.0f}%" if m.get("cpu") is not None else "CPU: unavailable")
    parts.append(f"RAM: {m['ram']:.0f}%" if m.get("ram") is not None else "RAM: unavailable")
    if m.get("gpu_name"):
        parts.append(f"GPU: {m['gpu_name']} | {m['gpu']}% | {m['gpu_temp']} C | VRAM {m['gpu_mem_used']}/{m['gpu_mem_total']} MB")
    else:
        parts.append("GPU: NVIDIA telemetry unavailable (check nvidia-smi)")
    if m.get("fps") is not None:
        parts.append(f"FPS: {m['fps']} (PresentMon)")
    else:
        parts.append("FPS: " + str(m.get("fps_note") or "Waiting for PresentMon"))
    return "\n".join(parts)


def game_context(jv=None):
    game = current_game()
    if not game:
        return "No Steam game is currently detected."
    context = f"The user is currently running {game}."
    for title, hint in GAME_HINTS.items():
        if title.lower() in game.lower():
            context += " " + hint
            break
    if jv:
        try:
            matches = [g for g in installed_steam_games(jv) if g["name"].lower() == game.lower()]
            if matches:
                context += f" Steam AppID: {matches[0]['appid']}."
        except Exception:
            pass
    return context


def ai_context(jv, text):
    t = text.lower()
    pieces = [game_context(jv)]
    if any(x in t for x in ("game", "gaming", "fps", "lag", "stutter", "crash", "settings", "coach", "tips", "build", "strategy")):
        pieces.append("When giving gaming help, identify the edition/platform and ask for missing details instead of guessing. Separate verified facts from suggestions. Do not claim to read live game state beyond the detected process and telemetry.")
    if any(x in t for x in ("play", "library", "installed", "backlog", "recommend", "game")):
        try:
            games = installed_steam_games(jv)
            if games:
                pieces.append("Installed Steam games: " + ", ".join(g["name"] for g in games[:45]))
        except Exception:
            pass
    return "\n".join(pieces)[:3500]


def weather(location):
    """Current conditions + daily forecast via the free Open-Meteo API."""
    location = (location or "").strip()
    if not location:
        return "Set your weather location in Settings first."
    try:
        q = urllib.parse.urlencode({"name": location, "count": 1, "language": "en", "format": "json"})
        req = urllib.request.Request("https://geocoding-api.open-meteo.com/v1/search?" + q,
                                     headers={"User-Agent": "JARVIS-Desktop/3.0"})
        with urllib.request.urlopen(req, timeout=8) as r:
            geo = json.loads(r.read())
        result = (geo.get("results") or [None])[0]
        if not result:
            return f"I couldn't find the location {location}. Check the spelling in Settings."
        params = urllib.parse.urlencode({"latitude": result["latitude"], "longitude": result["longitude"],
            "current": "temperature_2m,relative_humidity_2m,apparent_temperature,precipitation,weather_code,wind_speed_10m",
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code",
            "timezone": "auto", "forecast_days": 1})
        req = urllib.request.Request("https://api.open-meteo.com/v1/forecast?" + params,
                                     headers={"User-Agent": "JARVIS-Desktop/3.0"})
        with urllib.request.urlopen(req, timeout=8) as r:
            data = json.loads(r.read())
        cur, day = data.get("current", {}), data.get("daily", {})
        place = ", ".join(x for x in (result.get("name"), result.get("admin1"), result.get("country")) if x)
        code = int(cur.get("weather_code", -1))
        desc = _weather_desc(code)
        return (f"Weather for {place}: {desc}, {cur.get('temperature_2m', '?')} C, feels like {cur.get('apparent_temperature', '?')} C, "
                f"humidity {cur.get('relative_humidity_2m', '?')}%, wind {cur.get('wind_speed_10m', '?')} km/h. "
                f"Today's high {((day.get('temperature_2m_max') or ['?'])[0])} C, low {((day.get('temperature_2m_min') or ['?'])[0])} C, "
                f"rain chance {((day.get('precipitation_probability_max') or ['?'])[0])} percent.")
    except Exception as e:
        return f"I couldn't retrieve the weather right now: {e}"


def _weather_desc(code):
    return {0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "overcast", 45: "foggy", 48: "freezing fog",
            51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 61: "light rain", 63: "rain", 65: "heavy rain",
            71: "light snow", 73: "snow", 75: "heavy snow", 80: "rain showers", 81: "showers", 82: "heavy showers",
            95: "thunderstorms", 96: "thunderstorms with hail", 99: "severe thunderstorms"}.get(code, "conditions unavailable")


def handle_command(jv, command, original):
    c = command.lower().strip()

    # Reuse the existing v2 everyday controls rather than replacing them.
    try:
        import jarvis_extras
        jarvis_extras.jv = jv
        result = jarvis_extras.handle_controls(c, original)
        if result is not None:
            return result
        result = jarvis_extras.handle_system(c, original)
        if result is not None:
            return result
    except Exception:
        pass

    if re.search(r"\b(weather|forecast|is it raining|temperature outside)\b", c):
        result = weather(_settings(jv).get("weather_location", ""))
        return result, result

    # User-defined routines are restricted to known Jarvis commands; no shell execution.
    routines = _settings(jv).get("routines", {
        "gaming mode": ["open steam", "open discord"],
        "streaming mode": ["open discord", "open spotify"],
        "done for the night": ["close discord", "close spotify"]})
    create = re.match(r"(?:create|make|save) (?:a |new )?routine (.+?)\s*(?::|=)\s*(.+)$", c)
    if create:
        name = create.group(1).strip()
        steps = [x.strip() for x in re.split(r"[,;]|\bthen\b", create.group(2)) if x.strip()]
        allowed = re.compile(r"^(?:open|launch|start|play|close|force close)\s+[a-z0-9 ._+-]+$|^(?:volume up|volume down|mute|unmute|screenshot|system check)$", re.I)
        if not steps or len(steps) > 10 or any(not allowed.fullmatch(x) for x in steps):
            return ("Routine steps must be safe Jarvis commands such as open Discord, open Steam, volume up, or screenshot.",
                    "I couldn't save that routine. Use supported Jarvis commands only.")
        routines[name] = steps
        jv.save_setting("routines", routines)
        return (f"Saved routine {name} with {len(steps)} steps.", f"Saved routine {name}.")
    if re.fullmatch(r"(?:list|show) (?:my )?routines|my routines", c):
        body = "\n".join(f"{name}: {', '.join(steps)}" for name, steps in routines.items())
        return "Saved routines:\n" + body, "Your routines are: " + ", ".join(routines) + "."
    delete = re.match(r"(?:delete|remove) routine (.+)$", c)
    if delete:
        name = delete.group(1).strip()
        if name not in routines:
            return "I couldn't find that routine.", "I couldn't find that routine."
        routines.pop(name)
        jv.save_setting("routines", routines)
        return "Routine deleted.", "Routine deleted."
    run = re.match(r"(?:run|start|activate) (?:the )?(?:routine )?(.+)$", c)
    if run and run.group(1).strip() in routines:
        name = run.group(1).strip()
        results = []
        for step in routines[name]:
            result = jv.handle(step)
            results.append(result[0] if result else f"Skipped: {step}")
        display = f"Routine {name}:\n" + "\n".join(results)
        return display, f"Routine {name} complete."

    if re.search(r"\bwhat game am i playing\b", c):
        game = current_game()
        if game:
            return f"Detected game: {game}.", f"You're playing {game}."
        return "No Steam game detected yet.", "I can't detect a Steam game right now."
    if re.search(r"\b(coach me|game coach|gaming tips|tips for this game|help me with this game)\b", c):
        game = current_game()
        supplied = re.search(r"(?:coach me|help me) (?:in|on|with) (.+)$", c)
        if supplied:
            game = supplied.group(1).strip()
        if not game:
            return ("I can't detect a running Steam game. Launch a game, or say 'coach me in Minecraft'.",
                    "I can't detect a running Steam game. Tell me which game you want help with.")
        prompt = f"I'm playing {game}. Give me practical, game-specific coaching. Start with the 3 most useful tips. Ask one question if platform, mode, or build matters."
        return jv.ask_ai(prompt)
    if re.search(r"\b(system dashboard|live system|live stats|gaming stats|performance stats)\b", c):
        text = dashboard_text()
        return text, text.replace("\n", ". ")
    return None


def make_memory_context(jv):
    try:
        facts = jv.load_settings().get("memory", [])
        if isinstance(facts, list):
            return "\n".join("- " + str(x)[:300] for x in facts[-30:])[:2500]
    except Exception:
        pass
    return ""


def startup_enabled(jv):
    try:
        return bool(jv.load_settings().get("startup_enabled", False))
    except Exception:
        return False


def set_startup(enabled, executable=None):
    """Create/remove a per-user HKCU Run entry; no admin rights required."""
    if os.name != "nt":
        return False, "Windows startup registration is only available on Windows."
    import winreg
    exe = executable or (os.path.abspath(os.sys.executable) if getattr(os.sys, "frozen", False)
                         else os.path.abspath(os.sys.argv[0]))
    command = f'"{exe}" --autostart' if getattr(os.sys, "frozen", False) else f'"{os.sys.executable}" "{exe}" --autostart'
    key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, "JARVIS", 0, winreg.REG_SZ, command)
        else:
            try:
                winreg.DeleteValue(key, "JARVIS")
            except FileNotFoundError:
                pass
    return True, "Windows startup updated."


class WakeWordListener:
    """Optional local openWakeWord detector. Requires openwakeword + sounddevice."""
    def __init__(self, on_wake, on_status=None, threshold=0.55):
        self.on_wake = on_wake
        self.on_status = on_status or (lambda _s: None)
        self.threshold = threshold
        self._stop = threading.Event()
        self._thread = None
        self._stream = None
        self.available = False

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="JarvisWakeWord", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        try:
            if self._stream:
                self._stream.stop(); self._stream.close()
        except Exception:
            pass
        self._stream = None

    def _run(self):
        try:
            import numpy as np
            import sounddevice as sd
            from openwakeword.model import Model
            model = Model(wakeword_models=["hey_jarvis"], inference_framework="onnx")
            self.available = True
            self.on_status("Wake word active: say Hey Jarvis")
            block = 1280  # 80 ms at 16 kHz
            while not self._stop.is_set():
                try:
                    with sd.InputStream(samplerate=16000, channels=1, dtype="int16", blocksize=block) as stream:
                        self._stream = stream
                        while not self._stop.is_set():
                            audio, overflow = stream.read(block)
                            if overflow:
                                continue
                            pred = model.predict(np.squeeze(audio))
                            score = max((float(v) for v in pred.values()), default=0.0)
                            if score >= self.threshold:
                                model.reset()
                                self.on_status("Wake word detected")
                                self.on_wake()
                                # The GUI stops this listener while speech recognition uses the mic.
                                while not self._stop.wait(0.2):
                                    break
                                return
                except Exception as e:
                    self.on_status(f"Wake word unavailable: {e}")
                    return
        except Exception as e:
            self.on_status(f"Wake word unavailable. Install optional voice components: {e}")
