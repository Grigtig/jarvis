"""Epic Games, Xbox, Spotify, Opera GX, Modrinth and OBS: names, running programs, opening and Modrinth's modpacks."""
import os
import sqlite3
import types

import pytest

import jarvis
import jarvis_apps as ja
import jarvis_games
import jarvis_v3


class Program:
    def __init__(self, name, path="", words=(), cwd="C:\\"):
        self.pid, self.path, self.words, self.folder = 999_999, path, list(words), cwd
        self.info = {"name": name, "exe": path, "memory_info": types.SimpleNamespace(rss=1)}

    def exe(self): return self.path
    def cmdline(self): return self.words
    def cwd(self): return self.folder


GX = r"C:\Users\E\AppData\Local\Programs\Opera GX\120.0\opera.exe"
OBS = r"D:\Steam\steamapps\common\OBS Studio\bin\64bit\obs64.exe"


@pytest.fixture
def pc(monkeypatch):
    """A PC whose running programs the test chooses."""
    monkeypatch.setattr(jarvis, "OS", "Windows")
    monkeypatch.setattr(jarvis_games, "games", lambda: [])
    monkeypatch.setattr(jarvis, "installed_games", lambda: {})
    monkeypatch.setattr(jarvis, "installed_game_dirs", lambda: {})
    jarvis._QUESTION["now"] = None

    def run(*programs):
        monkeypatch.setattr(ja.psutil, "process_iter", lambda attrs=None: list(programs))
    run()
    yield run
    jarvis._QUESTION["now"] = None


@pytest.mark.parametrize("said, name", [
    ("epic", "Epic Games"), ("Epic Games Launcher", "Epic Games"), ("xbox app", "Xbox"), ("game pass", "Xbox"), ("Spotify", "Spotify"),
    ("spotifi", "Spotify"), ("opera", "Opera GX"), ("Opera G X", "Opera GX"), ("modrith", "Modrinth"), ("mod rinth", "Modrinth"),
    ("O.B.S.", "OBS"), ("obs studio", "OBS")])
def test_names_people_say(said, name):
    assert ja.find(said)["name"] == name


@pytest.mark.parametrize("said", ["", "discord", "operation tango", "obsidian", "epic mickey", "xbox controller", "observer", "opus"])
def test_other_names_are_left_alone(said):
    assert ja.find(said) is None


def test_running_apps(pc):
    pc(Program("Spotify.exe"), Program("Spotify.exe"), Program("opera.exe", GX), Program("obs64.exe", OBS), Program("notepad.exe"))
    assert ja.running() == ["Spotify", "Opera GX", "OBS"]
    assert "Spotify, Opera GX, OBS" in jarvis.handle("Jarvis, what apps are open?")[0]
    assert jarvis.handle("is spotify running?")[0] == "Spotify is running."
    assert jarvis.handle("is modrinth open")[0] == "Modrinth isn't running."


def test_the_other_opera_is_not_opera_gx(pc):
    pc(Program("opera.exe", r"C:\Users\E\AppData\Local\Programs\Opera\opera.exe"))
    assert ja.running() == [] and not jarvis.running(jarvis.closable("opera gx"))


def test_a_vague_question_is_not_about_a_game(pc, monkeypatch):
    monkeypatch.setattr(jarvis, "installed_game_dirs", lambda: {"fortnite": "C:\\Fortnite"})
    assert ja.handle(jarvis, "is it on") is None and ja.handle(jarvis, "is the weather up") is None
    assert ja.handle(jarvis, "is fortnite running")[0] == "Fortnite isn't running."


def test_obs_from_steam_is_not_a_game(pc, monkeypatch):
    monkeypatch.setattr(jarvis_v3, "installed_steam_games", lambda jv: [{"name": "OBS Studio", "root": r"D:\Steam", "appid": "1905180"}])
    pc(Program("obs64.exe", OBS))
    assert jarvis_v3.detect_game(jarvis) is None


def test_open(pc, tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(os, "startfile", lambda *a, **k: opened.append((a[0], k.get("cwd"))), raising=False)
    place = tmp_path / "obs64.exe"
    place.write_text("")
    monkeypatch.setitem(ja.find("obs"), "at", [str(place)])
    assert jarvis.handle("open OBS")[0] == "Opening OBS." and opened == [(str(place), str(tmp_path))]
    pc(Program("obs64.exe", OBS))
    assert jarvis.handle("open obs")[0] == "OBS is already open." and len(opened) == 1


def test_start_menu_finds_an_unusual_folder(tmp_path, monkeypatch):
    menu = tmp_path / "Microsoft/Windows/Start Menu/Programs/OBS Studio"
    menu.mkdir(parents=True)
    for name in ("Uninstall OBS Studio.lnk", "OBS Studio (64bit).lnk"):
        (menu / name).write_text("")
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setenv("PROGRAMDATA", "")
    assert ja._menu_shortcut(ja.find("obs")).endswith("OBS Studio (64bit).lnk")
    assert ja._menu_shortcut(ja.find("spotify")) is None


def test_not_installed_says_so(pc, monkeypatch):
    monkeypatch.setattr(ja, "locate", lambda app: None)
    assert "can't find Modrinth" in jarvis.launch("modrinth")


def test_close_asks_first(pc):
    pc(Program("opera.exe", GX))
    assert jarvis.handle("close opera")[0].startswith("Close Opera GX?") and jarvis.question()
    assert "leave Opera GX open" in jarvis.handle("no")[0]


@pytest.fixture
def packs(tmp_path):
    """Modrinth's own list, with the columns its app has."""
    db = sqlite3.connect(tmp_path / "app.db")
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript("CREATE TABLE instances (id TEXT, path TEXT, name TEXT); CREATE TABLE settings (custom_dir TEXT);"
                     "INSERT INTO settings VALUES (NULL); INSERT INTO instances VALUES ('local:1a', 'Fabulously Optimized (2)', 'Fabulously Optimized');")
    db.commit()
    yield tmp_path
    db.close()


def test_modpacks_are_games(packs, pc, monkeypatch):
    pack, = ja.modpacks(packs)
    assert pack["name"] == "Fabulously Optimized" and pack["start"] == "modrinth://launch/instance/local%3A1a"
    monkeypatch.setattr(jarvis_games, "games", lambda: [pack])
    opened = []
    monkeypatch.setattr(jarvis, "open_target", opened.append)
    assert "through Modrinth" in jarvis.launch("fabulously optimized") and opened == [pack["start"]]
    game = Program("javaw.exe", r"C:\java\javaw.exe", ["javaw.exe", "net.minecraft.client.main.Main", "--gameDir", pack["pack"].upper()])
    pc(game)
    found = jarvis_v3.detect_game(jarvis)
    assert found["name"] == "Minecraft" and found["pack"] == "Fabulously Optimized"
    assert jarvis.handle("close fabulously optimized")[0].startswith("Close Fabulously Optimized?")
    pc(Program("javaw.exe", "", ["javaw.exe", "minecraft", "--gameDir", pack["pack"] + " copy"]))
    assert jarvis_v3.detect_game(jarvis)["pack"] is None


def test_modpacks_after_modrinth_closed(packs):
    copy = packs / "closed"
    copy.mkdir()
    db = sqlite3.connect(packs / "app.db")
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    db.close()
    (copy / "app.db").write_bytes((packs / "app.db").read_bytes())
    assert [p["name"] for p in ja.modpacks(copy)] == ["Fabulously Optimized"]


def test_no_or_damaged_modrinth_list(tmp_path):
    assert ja.modpacks(tmp_path) == []
    (tmp_path / "app.db").write_text("not a database")
    assert ja.modpacks(tmp_path) == []
