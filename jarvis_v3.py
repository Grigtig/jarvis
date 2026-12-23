"""JARVIS 3.0 extensions: persistent context, game detection, telemetry and briefings.
Optional integrations fail closed and never execute arbitrary shell commands.
"""
from __future__ import annotations

import csv
import io
import json
import math
import os
import platform
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import wave
from collections import deque
from pathlib import Path

import jarvis_apps
import jarvis_games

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
_PRESENTMON_ERROR = None
_PRESENTMON_RETRY = 0
_FRAMES = None
FPS_PERMISSION = "FPS needs a one-time permission: Settings, Gaming, Allow FPS"

KNOWN_GAME_PROCESSES = {
    "robloxplayerbeta.exe": "Roblox",
    "minecraft.windows.exe": "Minecraft",
    "f1_25.exe": "F1 25",
    "f1_25_dx12.exe": "F1 25",
    "fortniteclient-win64-shipping.exe": "Fortnite",
    "cs2.exe": "Counter-Strike 2",
    "valorant-win64-shipping.exe": "Valorant",
    "rocketleague.exe": "Rocket League",
    "f1_24.exe": "F1 24",
    "f1_23.exe": "F1 23",
    "gta5.exe": "GTA V",
    "r5apex.exe": "Apex Legends",
    "r5apex_dx12.exe": "Apex Legends",
    "overwatch.exe": "Overwatch 2",
    "league of legends.exe": "League of Legends",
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
                if name and appid and not jarvis_games.is_tool(name.group(1)):
                    games.append({"name": name.group(1), "appid": appid.group(1), "root": str(library)})
    except Exception:
        pass
    return games


def detect_game(jv=None):
    """The running game: a known one, or one installed by Steam, Epic Games or the Xbox app."""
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
            if jarvis_apps.app_of(name, exe) or jarvis_games.is_tool(program=name, path=exe):
                continue  # Steam also installs OBS and Wallpaper Engine, and those aren't games
            low = exe.lower()
            matching_root = next((root for root in steam_roots if root in low), None)
            mapped_name, pack = KNOWN_GAME_PROCESSES.get(name.lower()), None
            if name.lower() == "javaw.exe":
                try:
                    if "minecraft" in " ".join(proc.cmdline()).lower():
                        mapped_name, pack = "Minecraft", jarvis_apps.modpack_of(proc)
                except Exception:
                    pass
            store_name = None if matching_root or mapped_name else jarvis_games.game_of(name, exe)
            if matching_root or mapped_name or store_name:
                if matching_root:
                    try:
                        rel = Path(exe).relative_to(Path(matching_root))
                        folder_name = rel.parts[0] if rel.parts else Path(name).stem
                    except Exception:
                        folder_name = Path(exe).parent.parent.name or Path(name).stem
                    display_name = next((g["name"] for g in games if g["name"].casefold() == folder_name.casefold()), folder_name)
                else:
                    display_name = mapped_name or store_name
                priority = 2 if mapped_name else 1
                candidates.append((priority, proc.info.get("memory_info").rss if proc.info.get("memory_info") else 0,
                                   {"name": display_name, "exe": name, "path": exe, "pack": pack}))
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


def allow_fps():
    """Asks Windows to let this account measure frame rates. Windows shows its own permission window."""
    if OS != "nt":
        return "This is only needed on Windows."
    import ctypes
    script = Path(getattr(sys, "_MEIPASS", None) or Path(__file__).resolve().parent) / "tools" / "allow_fps.ps1"
    account = f"{os.environ.get('USERDOMAIN', '')}\\{os.environ.get('USERNAME', '')}"
    code = ctypes.windll.shell32.ShellExecuteW(None, "runas", "powershell.exe",
                                               f'-NoProfile -ExecutionPolicy Bypass -File "{script}" "{account}"', None, 1)
    return ("Follow the blue window, then restart your PC to see FPS." if code > 32 else
            "Nothing was changed, because the permission was not given.")


def _presentmon_exe(jv=None):
    here = Path(getattr(sys, "_MEIPASS", None) or Path(__file__).resolve().parent)
    candidates = [here / "tools" / "PresentMon.exe", here / "PresentMon.exe"]
    if jv and _settings(jv).get("presentmon_path"):
        candidates.insert(0, Path(_settings(jv)["presentmon_path"]))
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).resolve().parent / "PresentMon.exe")
    found = shutil.which("PresentMon.exe") or shutil.which("PresentMon")
    if found:
        candidates.append(Path(found))
    return next((str(path) for path in candidates if path.is_file()), None)


class FrameReader:
    """Turns PresentMon's live CSV lines into frames per second over the last two seconds."""

    def __init__(self):
        self.lock, self.header, self.frames = threading.Lock(), None, deque(maxlen=2000)

    def line(self, text):
        cells = [c.strip() for c in text.strip().split(",")]
        if self.header is None:
            low = [c.lower() for c in cells]
            key = next((k for k in ("msbetweenpresents", "frametime") if k in low), None)
            if key:
                self.header = low.index(key), low.index("swapchainaddress") if "swapchainaddress" in low else None
            return
        ms, chain = self.header
        try:
            value = float(cells[ms])
        except (ValueError, IndexError):
            return
        if 0.1 <= value <= 2000:
            with self.lock:
                self.frames.append((time.monotonic(), cells[chain] if chain is not None else "", value))

    def fps(self):
        with self.lock:
            now = time.monotonic()
            recent = [f for f in self.frames if now - f[0] < 2.5]
        if not recent:
            return None
        chains = [f[1] for f in recent]  # a launcher or overlay in the same program draws its own frames
        main = max(set(chains), key=chains.count)
        times = [f[2] for f in recent if f[1] == main]
        return round(1000 * len(times) / sum(times))


def _stop_presentmon():
    global _PRESENTMON_PROC, _PRESENTMON_GAME, _FRAMES
    if _PRESENTMON_PROC and _PRESENTMON_PROC.poll() is None:
        try:
            _PRESENTMON_PROC.terminate()
            _PRESENTMON_PROC.wait(timeout=2)
        except Exception:
            try:
                _PRESENTMON_PROC.kill()
            except Exception:
                pass
    _PRESENTMON_PROC = _PRESENTMON_GAME = _FRAMES = None


def _start_presentmon(game_exe, jv=None):
    global _PRESENTMON_PROC, _PRESENTMON_GAME, _PRESENTMON_ERROR, _PRESENTMON_RETRY, _FRAMES
    if os.name != "nt" or not game_exe:
        return
    if _PRESENTMON_PROC and _PRESENTMON_PROC.poll() is None and _PRESENTMON_GAME == game_exe:
        return
    if _PRESENTMON_GAME == game_exe and time.monotonic() < _PRESENTMON_RETRY:
        return  # it just failed for this game; don't start it again every two seconds
    _stop_presentmon()
    _PRESENTMON_GAME, _PRESENTMON_RETRY = game_exe, time.monotonic() + 60
    exe = _presentmon_exe(jv)
    if not exe:
        _PRESENTMON_ERROR = "The tools folder is missing, so FPS can't be measured"
        return
    try:
        # A stopped PresentMon leaves its Windows trace running, so the next one has to take it over.
        proc = subprocess.Popen(
            [exe, "--process_name", game_exe, "--output_stdout", "--no_console_stats", "--session_name", "JARVIS",
             "--stop_existing_session", "--terminate_on_proc_exit"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace", creationflags=_hidden_flags())
    except Exception as e:
        _PRESENTMON_ERROR = f"FPS can't be measured: {e}"
        return
    _PRESENTMON_PROC, _FRAMES, _PRESENTMON_ERROR = proc, FrameReader(), None
    threading.Thread(target=_read_frames, args=(proc, _FRAMES), daemon=True).start()
    threading.Thread(target=_read_problem, args=(proc,), daemon=True).start()


def _read_frames(proc, frames):
    for line in proc.stdout:
        frames.line(line)


def _read_problem(proc):
    global _PRESENTMON_ERROR
    text = proc.stderr.read().strip()
    if proc is _PRESENTMON_PROC and proc.wait() != 0:
        denied = "denied" in text.lower() or "performance log" in text.lower()
        _PRESENTMON_ERROR = FPS_PERMISSION if denied else "FPS can't be measured: " + (text.splitlines() or ["PresentMon stopped"])[0][:120]


def fps_problem():
    """Why FPS can't be measured, or ""."""
    return _PRESENTMON_ERROR or ""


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
    out["modpack"] = game.get("pack") if game else None
    try:
        out["apps"] = jarvis_apps.running()
    except Exception:
        out["apps"] = []
    if game:
        _start_presentmon(game["exe"], jv)
        frames = _FRAMES
        out["fps"] = frames.fps() if frames else None
        out["fps_note"] = "" if out["fps"] is not None else "Measuring..."
    else:
        _stop_presentmon()
        out["fps"] = None
        out["fps_note"] = "Launch a game to measure FPS"
    if game and _PRESENTMON_ERROR:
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
    _stop_presentmon()


def current_game():
    with _METRICS_LOCK:
        return _METRICS.get("game")


def latest():
    """The newest readings of the PC monitor."""
    with _METRICS_LOCK:
        return dict(_METRICS)


def dashboard_text():
    with _METRICS_LOCK:
        m = dict(_METRICS)
    parts = []
    if m.get("game"):
        parts.append(f"Game: {m['game']} ({m.get('game_exe') or 'running'})")
    else:
        parts.append("Game: No game detected")
    if m.get("modpack"):
        parts.append(f"Modpack: {m['modpack']}")
    if m.get("apps"):
        parts.append("Also running: " + ", ".join(m["apps"]))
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
    game, now = current_game(), latest()
    apps = f" Apps running: {', '.join(now['apps'])}." if now.get("apps") else ""
    if not game:
        return "No game is currently detected." + apps
    context = f"The user is currently running {game}." + (f" Modpack: {now['modpack']}, from Modrinth." if now.get("modpack") else "") + apps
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
            others = jarvis_games.games()
            if others:
                pieces.append("Other installed games: " + ", ".join(f"{g['name']} ({g['store']})" for g in others[:45]))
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
        steps, open_now = [], []
        for step in routines[name]:
            close = jv.CLOSE.match(step.lower().strip())
            target = jv.closable(close.group(2)) if close else None
            force = bool(close) and close.group(1) in jv.FORCE
            steps.append((step, target, force))
            if target and target["label"] not in open_now and jv.running(target):
                open_now.append(target["label"])

        def go():
            results = []
            for step, target, force in steps:
                if target and target["label"] not in open_now:  # not in the question, so not in the yes
                    results.append(f"{target['label']} isn't running.")
                    continue
                result = (jv.close_now(target, force),) if target else jv.handle(step)
                results.append(result[0] if result else f"Skipped: {step}")
            return f"Routine {name}:\n" + "\n".join(results)
        if open_now:  # one question for the whole routine
            apps = " and ".join(filter(None, [", ".join(open_now[:-1]), open_now[-1]]))
            lost = " Anything you haven't saved will be lost." if any(t and f for _, t, f in steps) else ""
            r = jv.ask_first(f"{name.capitalize()} closes {apps}. Go ahead?{lost}", go, apps)
            return r, r
        return go(), f"Routine {name} complete."

    if re.search(r"\bwhat game am i playing\b", c):
        game = current_game()
        if game:
            pack = latest().get("modpack")
            game += f" with the {pack} modpack" if pack else ""
            return f"Detected game: {game}.", f"You're playing {game}."
        return "No game detected yet.", "I can't detect a game right now."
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


def model_dir():
    """Folder with the bundled wake-word models (works from source and inside the EXE)."""
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, "models")


def load_wake_model():
    """Loads the bundled "Hey Jarvis" model. openwakeword itself installs without any models."""
    folder = model_dir()
    paths = [os.path.join(folder, n) for n in
             ("hey_jarvis_v0.1.onnx", "melspectrogram.onnx", "embedding_model.onnx")]
    missing = [os.path.basename(x) for x in paths if not os.path.isfile(x)]
    if missing:
        raise RuntimeError(f"model files missing from {folder}: {', '.join(missing)}")
    from openwakeword.model import Model
    return Model(wakeword_models=[paths[0]], melspec_model_path=paths[1],
                 embedding_model_path=paths[2], inference_framework="onnx")


def list_microphones():
    """Names of the input devices on the default audio system (the one speech recognition uses too)."""
    import sounddevice as sd
    api = sd.query_hostapis(sd.default.hostapi)
    names = []
    for index in api["devices"]:
        dev = sd.query_devices(index)
        if dev["max_input_channels"] > 0 and dev["name"] not in names:
            names.append(dev["name"])
    return names


def find_microphone(name):
    """sounddevice index for a saved microphone name, or None for the Windows default."""
    if not name:
        return None
    import sounddevice as sd
    for index in sd.query_hostapis(sd.default.hostapi)["devices"]:
        dev = sd.query_devices(index)
        if dev["name"] == name and dev["max_input_channels"] > 0:
            return index
    return None


class WakeWordListener:
    """Local "Hey Jarvis" detector (openWakeWord). Runs until stop(), also after a detection.

    is_muted() is checked on every 80 ms of audio. While it is true (JARVIS is talking, or a
    command is being recorded) audio is thrown away, so JARVIS cannot wake himself.
    """
    BLOCK = 1280          # 80 ms at 16 kHz
    MUTE_TAIL = 0.5       # keep ignoring audio this long after JARVIS stops talking
    COOLDOWN = 1.5        # one "Hey Jarvis" must not trigger twice
    SILENT_STREAM = 3.0   # no audio at all for this long means the microphone went away

    def __init__(self, on_wake, on_status=None, threshold=0.55, microphone="", is_muted=None):
        self.on_wake = on_wake
        self.on_status = on_status or (lambda _state, _message: None)
        self.threshold = threshold
        self.microphone = microphone
        self.is_muted = is_muted or (lambda: False)
        self.retry_delay = 3.0
        self._stop = threading.Event()
        self._thread = None
        self.available = False

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(self._stop,), name="JarvisWakeWord", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _status(self, stop, state, message):
        if not stop.is_set():  # a stopped listener must not overwrite its replacement's status
            self.on_status(state, message)

    def _run(self, stop):
        self._status(stop, "starting", "Wake word starting...")
        try:
            model = load_wake_model()
            import sounddevice  # noqa: F401
        except Exception as e:
            self._status(stop, "error", f"Wake word could not start: {e}")
            return
        while not stop.is_set():
            try:
                self._listen(stop, model)
            except Exception as e:
                self.available = False
                self._status(stop, "error", f"Wake word microphone problem: {e}. Trying again.")
                stop.wait(self.retry_delay)
        self.available = False

    def _listen(self, stop, model):
        import numpy as np
        import sounddevice as sd
        device = find_microphone(self.microphone)
        blocks = queue.Queue(maxsize=50)

        def callback(indata, _frames, _time, _status):
            try:
                blocks.put_nowait(indata.copy())
            except queue.Full:
                pass

        with sd.InputStream(samplerate=16000, channels=1, dtype="int16", blocksize=self.BLOCK,
                            device=device, callback=callback):
            note = ""
            if self.microphone and device is None:
                note = f" ('{self.microphone}' was not found, using the Windows default microphone)"
            self.available = True
            self._status(stop, "ready", "Wake word ready: say Hey Jarvis" + note)
            model.reset()
            quiet_until = 0.0
            was_muted = False
            while not stop.is_set():
                try:
                    audio = blocks.get(timeout=self.SILENT_STREAM)
                except queue.Empty:
                    raise RuntimeError("no sound is arriving from the microphone")
                now = time.monotonic()
                if self.is_muted():
                    was_muted = True
                    quiet_until = now + self.MUTE_TAIL
                    continue
                if now < quiet_until:
                    continue
                if was_muted:
                    model.reset()
                    was_muted = False
                scores = model.predict(np.squeeze(audio))
                if max((float(v) for v in scores.values()), default=0.0) >= self.threshold:
                    model.reset()
                    quiet_until = now + self.COOLDOWN
                    if not stop.is_set():
                        self.on_wake()


def play_activation_sound():
    """Two short rising tones, played to the end so the recording does not contain them."""
    import array
    rate, samples = 44100, array.array("h")
    for freq in (880, 1320):
        n = int(rate * 0.07)
        for i in range(n):
            fade = min(1.0, i / 400, (n - i) / 400)
            samples.append(int(9000 * fade * math.sin(2 * math.pi * freq * i / rate)))
    if platform.system() == "Windows":
        import winsound
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
            w.writeframes(samples.tobytes())
        winsound.PlaySound(buf.getvalue(), winsound.SND_MEMORY)
    else:
        import numpy as np
        import sounddevice as sd
        sd.play(np.array(samples, dtype="int16"), rate, blocking=True)


def voice_check(settings=None):
    """Checks each part of voice input and returns a plain-text report. Records nothing."""
    settings = settings or {}
    lines = ["JARVIS voice check"]

    def check(name, fn):
        try:
            lines.append(f"[OK]   {name}: {fn()}")
        except Exception as e:
            lines.append(f"[FAIL] {name}: {type(e).__name__}: {e}")

    def model():
        import numpy as np
        m = load_wake_model()
        m.predict(np.zeros(1280, dtype=np.int16))
        return "Hey Jarvis model loaded and running"

    def mics():
        names = list_microphones()
        if not names:
            raise RuntimeError("Windows reports no microphone")
        return ", ".join(names)

    def stream():
        import sounddevice as sd
        got = threading.Event()
        with sd.InputStream(samplerate=16000, channels=1, dtype="int16", blocksize=1280,
                            device=find_microphone(settings.get("microphone", "")),
                            callback=lambda *_a: got.set()):
            if not got.wait(3):
                raise RuntimeError("opened, but no sound arrived")
        return "microphone opens at 16 kHz and delivers sound"

    def recogniser():
        import pyaudio  # noqa: F401
        import speech_recognition  # noqa: F401
        return "SpeechRecognition and PyAudio installed"

    def hotkey():
        import keyboard  # noqa: F401
        return f"keyboard add-on installed, hotkey is {settings.get('hotkey', 'not set')}"

    check("Wake word model", model)
    check("Microphones", mics)
    check("Microphone stream", stream)
    check("Speech recognition", recogniser)
    check("Global hotkey", hotkey)
    return "\n".join(lines)
