"""Games installed by Epic Games and the Xbox app: their names, folders and how to start them.

Both keep small files on the PC that list what is installed. Nothing is sent anywhere and no login is needed.
"""
import functools
import hashlib
import json
import os
import re
import struct
import time
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path

try:
    import psutil
except ImportError:
    psutil = None

CACHE_SECONDS = 60
_CACHE = {"at": None, "games": []}

# Programs in a game's folder that are not the game.
HELPERS = re.compile(r"crash|easyanticheat|battleye|beservice|gamelaunchhelper|start_protected_game|webhelper|overlay|"
                     r"^(prereq|unins|redist|vc_?redist|dxsetup|bootstrap)|launcher\.exe$", re.I)
# Names that many games share, so they say nothing without a folder.
SHARED = {"game.exe", "start.exe", "play.exe", "client.exe", "main.exe", "app.exe", "win64.exe", "shipping.exe"}


# Steam sells these too, but nobody plays them. Wallpaper Engine even runs all day behind everything else.
TOOLS = {"wallpaper engine", "lossless scaling", "soundpad", "steamvr", "aseprite", "blender", "3dmark", "obs studio"}
TOOL_PROGRAMS = re.compile(r"^(web|edge)?wallpaper(service)?(32|64)(_c)?\.exe$", re.I)


def is_tool(name="", program="", path=""):
    """Is this a program that Steam lists next to the games? Judged by its Steam name, its file or its folder."""
    folder = re.search(r"[\\/]steamapps[\\/]common[\\/]([^\\/]+)", str(path or ""), re.I)
    names = [name] + ([folder.group(1)] if folder else [])
    return any(n.replace("_", " ").strip().lower() in TOOLS for n in names) or bool(TOOL_PROGRAMS.search(program))


def flat(path):
    return str(path or "").replace("/", "\\").rstrip("\\").lower()


def _own_programs(names):
    """The program names that belong to this game only."""
    names = {re.split(r"[\\/]", n)[-1].lower() for n in names if n}
    return {n for n in names if n.endswith(".exe") and n not in SHARED and not HELPERS.search(n)}


# -------------------------------------------------------------------- Epic Games
def epic_games(folder=None):
    folder = Path(folder or Path(os.environ.get("PROGRAMDATA") or r"C:\ProgramData") / "Epic/EpicGamesLauncher/Data/Manifests")
    games = []
    for file in sorted(folder.glob("*.item")):
        try:
            d = json.loads(file.read_text(encoding="utf-8-sig"))
            name, app, place = d["DisplayName"].strip(), d["AppName"], d["InstallLocation"]
            kinds = [str(k).lower() for k in d.get("AppCategories") or []]
            add_on = d.get("MainGameAppName") and d["MainGameAppName"] != app
            if not name or add_on or (kinds and "games" not in kinds) or not Path(place).is_dir():
                continue  # an add-on, the Unreal editor, or a game that is gone
            ids = [d.get("CatalogNamespace"), d.get("CatalogItemId"), app]
            ident = urllib.parse.quote(":".join(ids) if all(ids) else app, safe="")
            games.append({"name": name, "store": "Epic Games", "folders": [flat(place)],
                          "programs": _own_programs([d.get("LaunchExecutable")]),
                          "start": f"com.epicgames.launcher://apps/{ident}?action=launch&silent=true"})
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue  # one damaged file must not hide the other games
    return games


# -------------------------------------------------------------------- Xbox app
def _xml(path):
    """The file's tags without their namespaces, or None."""
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError, ValueError, LookupError):
        return None
    for tag in root.iter():
        if isinstance(tag.tag, str):
            tag.tag = tag.tag.rsplit("}", 1)[-1]
    return root


def family_name(name, publisher):
    """Windows' short name for a package: its name plus a code made from its publisher."""
    bits = "".join(f"{b:08b}" for b in hashlib.sha256(publisher.encode("utf-16-le")).digest()[:8]) + "0"
    return name + "_" + "".join("0123456789abcdefghjkmnpqrstvwxyz"[int(bits[i:i + 5], 2)] for i in range(0, 65, 5))


def _words(package):
    """'Studio.DeepRockGalactic' -> 'Deep Rock Galactic', for games that don't give their name."""
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", package.rsplit(".", 1)[-1]).strip()


def xbox_game(folder, title=""):
    """The game in one package folder, or None when it isn't a game."""
    folder = Path(folder)
    game = _xml(folder / "MicrosoftGame.config")
    if game is None:
        return None
    package = _xml(folder / "appxmanifest.xml")
    identity = {}
    for source in (package, game):
        tag = source.find("Identity") if source is not None else None
        if tag is not None:
            identity = {**tag.attrib, **identity}
    look = game.find("ShellVisuals")
    shown = (look.get("DefaultDisplayName") if look is not None else "") or ""
    ident, publisher = identity.get("Name", ""), identity.get("Publisher", "")
    name = title or ("" if shown.startswith("ms-resource") else shown.strip()) or _words(ident) or folder.name
    programs = [tag.get("Name") for tag in game.iter("Executable")]
    app = package.find("Applications/Application") if package is not None else None
    app = app.get("Id") if app is not None else next((t.get("Id") for t in game.iter("Executable") if t.get("Id")), "Game")
    start = f"shell:AppsFolder\\{family_name(ident, publisher)}!{app}" if ident and publisher else ""
    return {"name": name, "store": "Xbox", "folders": [flat(folder)],
            "package": f"\\windowsapps\\{ident.lower()}_" if ident else "",  # Windows may give this path for the same game
            "programs": _own_programs(programs), "start": start}


def xbox_folders():
    """Where the Xbox app installs games: each drive names its folder in a small .GamingRoot file."""
    drives = [p.mountpoint for p in psutil.disk_partitions()] if psutil else ["C:\\"]
    found = []
    for drive in drives:
        names = ["XboxGames"]
        try:
            raw = (Path(drive) / ".GamingRoot").read_bytes()
            if raw[:4] == b"RGBX":
                count = struct.unpack("<I", raw[4:8])[0]
                names += [n for n in raw[8:].decode("utf-16-le", "ignore").split("\0")[:min(count, 20)] if n]
        except (OSError, struct.error):
            pass
        for name in names:
            folder = Path(drive) / name.lstrip("\\/")
            try:
                if folder.is_dir() and flat(folder) not in map(flat, found):
                    found.append(folder)
            except OSError:
                pass
    return found


def xbox_games(folders=None):
    games = []
    for top in xbox_folders() if folders is None else folders:
        try:
            for folder in sorted(Path(top).iterdir()):
                inside = folder / "Content"
                game = xbox_game(inside if inside.is_dir() else folder, title=folder.name)
                if game:
                    games.append(game)
        except OSError:
            continue
    return games


@functools.lru_cache(maxsize=256)
def _store_package(folder):
    """A game that Windows runs from its own WindowsApps folder, or None."""
    if re.match(r"microsoft\.(gaming|xbox)", re.split(r"[\\/]", folder)[-1], re.I):
        return None  # the Xbox app itself
    return xbox_game(folder)


# -------------------------------------------------------------------- both
def games():
    """Every Epic and Xbox game and Modrinth modpack on this PC. Read again once a minute."""
    from jarvis_apps import modpacks
    now = time.monotonic()
    if _CACHE["at"] is None or now - _CACHE["at"] > CACHE_SECONDS:
        found = []
        for source in (epic_games, xbox_games, modpacks):
            try:
                found += source()
            except Exception as e:
                print(f"(couldn't read the games from {source.__name__}: {e})") if _CACHE["at"] is None else None
        _CACHE.update(at=now, games=found)
    return _CACHE["games"]


def belongs(game, program, path):
    """Is this running program part of the game? Anti-cheat can hide the path, and then only the name counts."""
    low = flat(path)
    if not low:
        return program.lower() in game["programs"]
    return any(low.startswith(f + "\\") for f in game["folders"]) or bool(game.get("package")) and game["package"] in low


def game_of(program, path):
    """The name of the Epic or Xbox game this running program is, or None."""
    if HELPERS.search(program):
        return None
    hit = next((g for g in games() if belongs(g, program, path)), None)
    if hit is None:
        package = re.match(r"(.*[\\/]WindowsApps[\\/][^\\/]+)[\\/]", str(path or ""), re.I)
        hit = _store_package(package.group(1)) if package else None
    return hit["name"] if hit else None
