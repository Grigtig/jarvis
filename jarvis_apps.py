"""Epic Games, the Xbox app, Spotify, Opera GX, Modrinth and OBS: find them, open them, and see if they are running.

Modrinth's modpacks count as games, so they can be started and recognised by name. Nothing here is sent anywhere.
"""
import difflib
import os
import re
import sqlite3
import urllib.parse
from pathlib import Path

import jarvis_games

try:
    import psutil
except ImportError:
    psutil = None

# said: other names, without spaces. at: usual places. menu: its name in the Start menu. link: the address that opens it.
# inside: part of the path that sets it apart from another app with the same program name.
APPS = [
    {"name": "Epic Games", "said": ["epic", "epicgame", "epicgameslauncher", "epiclauncher", "epicgamesstore"],
     "programs": {"epicgameslauncher.exe"}, "menu": r"epic games launcher", "link": "com.epicgames.launcher:",
     "at": [r"%ProgramFiles(x86)%\Epic Games\Launcher\Portal\Binaries\Win64\EpicGamesLauncher.exe",
            r"%ProgramFiles%\Epic Games\Launcher\Portal\Binaries\Win64\EpicGamesLauncher.exe"]},
    {"name": "Xbox", "said": ["xboxapp", "gamepass", "xboxgamepass"],
     "programs": {"xboxpcapp.exe", "xboxpcappft.exe"}, "link": "xbox:", "at": []},
    {"name": "Spotify", "said": ["spotifyapp"], "programs": {"spotify.exe"}, "menu": r"spotify", "link": "spotify:",
     "at": [r"%APPDATA%\Spotify\Spotify.exe"]},
    {"name": "Opera GX", "said": ["opera", "operagxbrowser", "operabrowser"], "programs": {"opera.exe"},
     "inside": "\\opera gx\\", "menu": r"opera gx.*",
     "at": [r"%LOCALAPPDATA%\Programs\Opera GX\opera.exe", r"%ProgramFiles%\Opera GX\opera.exe"]},
    {"name": "Modrinth", "said": ["modrinthapp", "modrinthlauncher"], "programs": {"modrinth app.exe"},
     "menu": r"modrinth app", "link": "modrinth:",
     "at": [r"%LOCALAPPDATA%\Modrinth App\Modrinth App.exe", r"%ProgramFiles%\Modrinth App\Modrinth App.exe"]},
    {"name": "OBS", "said": ["obsstudio", "openbroadcastersoftware"], "programs": {"obs64.exe", "obs32.exe"},
     "menu": r"obs studio.*", "once": True,  # a second start only shows a warning
     "at": [r"%ProgramFiles%\obs-studio\bin\64bit\obs64.exe"]},
]


def _short(text):
    return re.sub(r"[^a-z0-9]", "", text.lower())


def find(said):
    """The app someone means, also when it was misheard or misspelled a little. None if it isn't one of these."""
    names = {n: app for app in APPS for n in [_short(app["name"]), *app["said"]]}
    q = _short(said)
    if q in names:
        return names[q]
    near = difflib.get_close_matches(q, [n for n in names if len(n) > 5], n=1, cutoff=0.8) if len(q) > 5 else []
    return names[near[0]] if near else None


# -------------------------------------------------------------------- running
def _is(app, program, path):
    return program.lower() in app["programs"] and (not path or app.get("inside", "") in jarvis_games.flat(path))


def app_of(program, path):
    """The app this running program is, or None."""
    return next((app for app in APPS if _is(app, program, path)), None)


def programs(app):
    """The app's running programs."""
    found = []
    for p in psutil.process_iter(["name", "exe"]) if psutil else ():
        if _is(app, p.info.get("name") or "", p.info.get("exe") or ""):
            found.append(p)
    return found


def running():
    """The names of the apps that are running, in the order of APPS."""
    seen = set()
    known = set().union(*(app["programs"] for app in APPS))
    for p in psutil.process_iter(["name"]) if psutil else ():
        name = p.info.get("name") or ""
        if name.lower() not in known:
            continue
        try:
            path = p.exe()
        except (psutil.Error, OSError):
            path = ""
        app = app_of(name, path)
        if app:
            seen.add(app["name"])
    return [app["name"] for app in APPS if app["name"] in seen]


# -------------------------------------------------------------------- opening
def _menu_shortcut(app):
    """Its Start menu shortcut, which also finds an app installed in an unusual folder."""
    if not app.get("menu"):
        return None
    for root in (os.environ.get("APPDATA"), os.environ.get("PROGRAMDATA")):
        folder = Path(root or "") / "Microsoft/Windows/Start Menu/Programs"
        if root and folder.is_dir():
            for file in sorted(folder.rglob("*.lnk")):
                if re.fullmatch(app["menu"], file.stem, re.I):
                    return str(file)
    return None


def _link_works(link):
    """Does an installed app open this kind of address? Without one, Windows would show a store window instead."""
    try:
        import winreg
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, link.split(":")[0]))
        return True
    except (ImportError, OSError):
        return False


def locate(app):
    """What to open: the program, its Start menu shortcut or its address. None when it isn't installed."""
    for place in app["at"]:
        place = os.path.expandvars(place)
        if os.path.isfile(place):
            return place
    link = app.get("link")
    return _menu_shortcut(app) or (link if link and _link_works(link) else None)


def start(app):
    """Open it. None when it isn't installed."""
    name = app["name"]
    if app.get("once") and programs(app):
        return f"{name} is already open."
    target = locate(app)
    if not target:
        return None
    try:
        if target.lower().endswith(".exe"):
            os.startfile(target, cwd=os.path.dirname(target))  # OBS only starts from its own folder
        else:
            os.startfile(target)
    except OSError as e:
        return f"I couldn't open {name}: {e}"
    return f"Opening {name}."


# -------------------------------------------------------------------- Modrinth's modpacks
def modpacks(folder=None):
    """The modpacks in the Modrinth app, read from its own list without changing it."""
    folder = Path(folder or Path(os.environ.get("APPDATA") or Path.home()) / "ModrinthApp")
    file = folder / "app.db"
    if not file.is_file():
        return []
    rows, home = [], folder
    for how in ("mode=ro", "mode=ro&immutable=1"):  # the second works when Modrinth left no helper files behind
        try:
            db = sqlite3.connect(f"{file.resolve().as_uri()}?{how}", uri=True, timeout=1)
            try:
                rows = db.execute("SELECT id, path, name FROM instances").fetchall()
                try:
                    moved = db.execute("SELECT custom_dir FROM settings").fetchone()
                    home = Path(moved[0]) if moved and moved[0] else folder
                except sqlite3.Error:
                    pass
            finally:
                db.close()
            break
        except sqlite3.Error:
            continue
    return [{"name": name, "store": "Modrinth", "folders": [], "programs": set(), "pack": jarvis_games.flat(home / "profiles" / path),
             "start": "modrinth://launch/instance/" + urllib.parse.quote(ident, safe="")} for ident, path, name in rows if name and path]


def plays(pack, proc):
    """Is this running Java program the modpack? Minecraft gets the modpack's folder when it starts."""
    try:
        words = [jarvis_games.flat(w) for w in proc.cmdline()]
        return any(w == pack["pack"] or w.startswith(pack["pack"] + "\\") for w in words) \
            or jarvis_games.flat(proc.cwd()) == pack["pack"]
    except (psutil.Error, OSError):
        return False


def modpack_of(proc):
    """The name of the Modrinth modpack this running Java program is, or None."""
    return next((g["name"] for g in jarvis_games.games() if g.get("pack") and plays(g, proc)), None)


# -------------------------------------------------------------------- what he says
def handle(jv, c):
    """"What apps are open" and "is Spotify running". None for anything else."""
    c = c.rstrip("?!. ")
    if re.fullmatch(r"(?:what|which)(?: of my)? (?:apps?|programs?)(?: are| is|'s)? (?:open|running|on)(?: right now| now)?", c):
        game, names = jv.jarvis_v3.current_game() if jv.jarvis_v3 else None, running()
        found = ([game] if game else []) + names
        if not found:
            r = "None of the apps I know are running."
        else:
            r = "Running now: " + ", ".join(found) + "."
        return r, r
    m = re.fullmatch(r"(?:is|are) (?:the |my )?(.+?) (?:open|running|on|up)(?: right now| now)?", c)
    target = jv.closable(m.group(1)) if m else None
    if not target or not target.get("app") and difflib.SequenceMatcher(None, m.group(1), target["label"].lower()).ratio() < 0.7:
        return None  # "is it on" must not become a question about Fortnite
    r = f"{target['label']} {'is' if jv.running(target) else 'isn' + chr(39) + 't'} running."
    return r, r
