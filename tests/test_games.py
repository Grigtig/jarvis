"""Epic Games and Xbox app games, read from files like the ones the two launchers write."""
import json
import struct
import types

import pytest

import jarvis
import jarvis4_core as j4
import jarvis_games as jg
import jarvis_v3

CONFIG = """<?xml version="1.0" encoding="utf-8"?>
<Game configVersion="1"><Identity Name="Studio.DeepRock" Publisher="CN=Microsoft Corporation, O=Microsoft Corporation, L=Redmond, S=Washington, C=US" Version="1.0.0.0"/>
<ExecutableList><Executable Name="Binaries/Win64/FSD-WinGDK-Shipping.exe" Id="AppFSD"/></ExecutableList>
<ShellVisuals DefaultDisplayName="{shown}"/></Game>"""
PACKAGE = """<?xml version="1.0" encoding="utf-8"?>
<Package xmlns="http://schemas.microsoft.com/appx/manifest/foundation/windows10">
<Identity Name="Studio.DeepRock" Publisher="CN=Microsoft Corporation, O=Microsoft Corporation, L=Redmond, S=Washington, C=US" Version="1.0.0.0"/>
<Applications><Application Id="AppFSD" Executable="GameLaunchHelper.exe"/></Applications></Package>"""


def epic(folder, place, **changes):
    place.mkdir(parents=True, exist_ok=True)
    data = {"DisplayName": "Fall Guys", "AppName": "0a2d", "CatalogNamespace": "50118b", "CatalogItemId": "7d690c",
            "MainGameAppName": "0a2d", "InstallLocation": str(place), "LaunchExecutable": "FallGuys_client_game.exe",
            "AppCategories": ["public", "games", "applications"], **changes}
    (folder / f"{data['AppName']}.item").write_text(json.dumps(data), encoding="utf-8")


def xbox(folder, package=True, shown="Deep Rock Galactic"):
    folder.mkdir(parents=True)
    (folder / "MicrosoftGame.config").write_text(CONFIG.format(shown=shown), encoding="utf-8")
    if package:
        (folder / "appxmanifest.xml").write_text(PACKAGE, encoding="utf-8-sig")


@pytest.fixture
def library(tmp_path, monkeypatch):
    items = tmp_path / "items"
    items.mkdir()
    epic(items, tmp_path / "Epic" / "FallGuys")
    xbox(tmp_path / "XboxGames" / "Deep Rock Galactic" / "Content")
    (tmp_path / "XboxGames" / "GameSave").mkdir()
    found = jg.epic_games(items) + jg.xbox_games([tmp_path / "XboxGames"])
    monkeypatch.setattr(jg, "games", lambda: found)
    return types.SimpleNamespace(root=tmp_path, items=items, games=found)


def test_windows_package_code():
    ms = "CN=Microsoft Corporation, O=Microsoft Corporation, L=Redmond, S=Washington, C=US"
    assert jg.family_name("Microsoft.WindowsCalculator", ms) == "Microsoft.WindowsCalculator_8wekyb3d8bbwe"


def test_epic_and_xbox_games_are_found(library):
    guys, rock = library.games
    assert guys["name"] == "Fall Guys" and guys["programs"] == {"fallguys_client_game.exe"}
    assert guys["start"] == "com.epicgames.launcher://apps/50118b%3A7d690c%3A0a2d?action=launch&silent=true"
    assert rock["name"] == "Deep Rock Galactic" and rock["programs"] == {"fsd-wingdk-shipping.exe"}
    assert rock["start"] == "shell:AppsFolder\\Studio.DeepRock_8wekyb3d8bbwe!AppFSD"


def test_epic_add_ons_editors_and_damaged_files_are_left_out(library):
    epic(library.items, library.root / "a", AppName="dlc", DisplayName="A skin")
    epic(library.items, library.root / "b", AppName="UE_5", MainGameAppName="", DisplayName="Unreal Engine", AppCategories=["engines"])
    epic(library.items, library.root / "c", AppName="gone", MainGameAppName="", InstallLocation=str(library.root / "missing"))
    (library.items / "broken.item").write_text("{", encoding="utf-8")
    (library.items / "list.item").write_text("[]", encoding="utf-8")
    assert [g["name"] for g in jg.epic_games(library.items)] == ["Fall Guys"]
    assert jg.epic_games(library.root / "no such folder") == []


def test_xbox_folder_can_be_anywhere(tmp_path, monkeypatch):
    (tmp_path / "My Games").mkdir()
    (tmp_path / ".GamingRoot").write_bytes(b"RGBX" + struct.pack("<I", 1) + "\\My Games\0".encode("utf-16-le"))
    monkeypatch.setattr(jg, "psutil", types.SimpleNamespace(disk_partitions=lambda: [types.SimpleNamespace(mountpoint=str(tmp_path))]))
    assert jg.xbox_folders() == [tmp_path / "My Games"]
    (tmp_path / ".GamingRoot").write_bytes(b"RGBX\1")  # cut short
    assert jg.xbox_folders() == []


def test_running_programs_are_matched(library):
    place = str(library.root / "Epic" / "FallGuys")
    assert jg.game_of("FallGuys_client_game.exe", place + "/FallGuys_client_game.exe") == "Fall Guys"
    assert jg.game_of("FallGuys_client_game.exe", "") == "Fall Guys"  # anti-cheat hides the path
    assert jg.game_of("other.exe", place + "Backup/other.exe") is None  # only the same start of the name
    assert jg.game_of("UnityCrashHandler64.exe", place + "/UnityCrashHandler64.exe") is None
    assert jg.game_of("chrome.exe", r"C:\Program Files\Google\Chrome\chrome.exe") is None
    assert jg.game_of("FSD-WinGDK-Shipping.exe", r"C:\Program Files\WindowsApps\Studio.DeepRock_1.0_x64__8wekyb3d8bbwe\FSD.exe") == "Deep Rock Galactic"


def test_a_game_only_windows_knows(tmp_path, monkeypatch):
    monkeypatch.setattr(jg, "games", lambda: [])
    folder = tmp_path / "WindowsApps" / "Studio.DeepRock_1.0_x64__x"
    xbox(folder, shown="ms-resource:Title")
    assert jg.game_of("FSD.exe", str(folder / "bin" / "FSD.exe")) == "Deep Rock"
    (tmp_path / "WindowsApps" / "Some.App_1").mkdir()
    assert jg.game_of("app.exe", str(tmp_path / "WindowsApps" / "Some.App_1" / "app.exe")) is None


def test_detection_and_questions_use_it(library, monkeypatch):
    path = str(library.root / "Epic" / "FallGuys" / "FallGuys_client_game.exe")
    proc = types.SimpleNamespace(info={"name": "FallGuys_client_game.exe", "exe": path, "memory_info": types.SimpleNamespace(rss=5)})
    monkeypatch.setattr(jarvis_v3.psutil, "process_iter", lambda attrs: [proc])
    assert jarvis_v3.detect_game(jarvis)["name"] == "Fall Guys"
    assert jarvis.handle("what game am i playing")[0] == "Currently detected: Fall Guys"
    assert "Fall Guys (Epic Games)" in jarvis.handle("my games")[0]


def test_games_start_through_their_store(library, monkeypatch):
    opened = []
    monkeypatch.setattr(jarvis, "open_target", opened.append)
    monkeypatch.setattr(jarvis, "installed_games", lambda: {"elden ring": "1245620"})
    assert jarvis.handle("play fall guys")[0] == "Launching Fall Guys through Epic Games."
    assert jarvis.handle("play deep rock")[0] == "Launching Deep Rock Galactic through Xbox."
    assert jarvis.handle("play elden ring")[0] == "Launching Elden Ring through Steam."
    assert [o.split(":")[0] for o in opened] == ["com.epicgames.launcher", "shell", "steam"]


@pytest.fixture
def steam(tmp_path, monkeypatch):
    """A Steam folder with Wallpaper Engine and a game, and a way to say which programs run."""
    apps = tmp_path / "Steam" / "steamapps"
    apps.mkdir(parents=True)
    for number, name, folder in (("431960", "Wallpaper Engine", "wallpaper_engine"), ("1245620", "ELDEN RING", "ELDEN RING")):
        (apps / f"appmanifest_{number}.acf").write_text(f'"appid" "{number}"\n"name" "{name}"\n"installdir" "{folder}"\n"LastPlayed" "1700000000"')
    monkeypatch.setattr(jarvis, "steam_libraries", lambda: [tmp_path / "Steam"])
    monkeypatch.setattr(jg, "games", lambda: [])

    def run(*programs):
        found = [types.SimpleNamespace(info={"name": p.split("/")[-1], "exe": str(apps / "common" / p) if "/" in p else "",
                                             "memory_info": types.SimpleNamespace(rss=size)}) for p, size in programs]
        monkeypatch.setattr(jarvis_v3.psutil, "process_iter", lambda attrs: found)
        return jarvis_v3.detect_game(jarvis)
    return run


@pytest.mark.parametrize("program", ["wallpaper64.exe", "webwallpaper32.exe", "wallpaperservice32_c.exe", "ui32.exe",
                                     "projects/myprojects/city/city.exe"])
def test_wallpaper_engine_is_not_a_game(steam, program):
    assert steam((f"wallpaper_engine/{program}", 900)) is None
    found = steam((f"wallpaper_engine/{program}", 900), ("ELDEN RING/Game/eldenring.exe", 5))
    assert found["name"] == "ELDEN RING"  # even when the wallpaper uses more memory


def test_wallpaper_engine_without_a_path(steam):
    assert steam(("webwallpaper32.exe", 900)) is None  # Windows can hide where a program is


def test_wallpaper_engine_is_not_listed_or_picked_but_still_opens(steam, monkeypatch):
    import jarvis_extras
    opened = []
    monkeypatch.setattr(jarvis, "open_target", opened.append)
    assert "Wallpaper" not in jarvis.list_games() and "Elden Ring" in jarvis.list_games()
    assert [g["name"] for g in jarvis_extras.library_stats()] == ["ELDEN RING"]
    assert "Wallpaper" not in jarvis_v3.ai_context(jarvis, "what should I play")
    jarvis.launch("wallpaper engine")
    assert opened == ["steam://rungameid/431960"]


def test_a_game_with_wallpaper_in_its_name_still_counts(steam):
    assert steam(("Wallpaper Story/wallpaperstory.exe", 5))["exe"] == "wallpaperstory.exe"
