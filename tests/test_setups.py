"""Setups through the same feed/voice interface as the real windows."""
import copy
import os
import types

import pytest

import jarvis
import jarvis_coach
import jarvis_setups as setups
import jarvis_v3
import jarvis_vision
from jarvis_coach import Coach


class Settings:
    def __init__(self): self.data = {}
    def read_settings(self): return copy.deepcopy(self.data)
    def save_setting(self, key, value): self.data[key] = copy.deepcopy(value)


class Audio:
    def __init__(self): self.level, self.revision, self.device = 67, 0, "speakers"
    def snapshot(self, level=None):
        if self.device is None: raise setups.AudioUnavailable("No audio device")
        if level is not None: self.level = level
        return {"level": self.level, "revision": self.revision, "device": self.device}
    def manual(self, level): self.level = level; self.revision += 1


class Apps:
    def __init__(self): self.open = ["Discord"]; self.launched = []
    def names(self): return ["Discord", "Spotify", "Missing"]
    def opened(self): return self.open[:]
    def start(self, name):
        self.launched.append(name)
        if name == "Missing": return False
        self.open.append(name); return True


@pytest.fixture
def rig(monkeypatch):
    # No threads/models/hardware: the real coach state machine, fake surroundings.
    monkeypatch.setattr(Coach, "_run", lambda *a: None)
    jv, coach, audio, apps, lines = Settings(), Coach(), Audio(), Apps(), []
    manager = setups.Manager(jv, coach, audio, apps, tell=lines.append,
                             identity=lambda s: {"name": s["game"], "exe": s.get("game_exe"), "lifetime": []} if s.get("game") else None,
                             alive=lambda i: False)
    return types.SimpleNamespace(jv=jv, coach=coach, audio=audio, apps=apps, lines=lines, manager=manager)


def game(name="Roblox"): return {"game": name, "game_exe": name.lower() + ".exe"}


def save(r, name="Roblox", **kw):
    value = {"name": name, "volume": 24, "apps": ["Discord", "Spotify"], "coach": "combat"}
    value.update(kw); return r.manager.save(value)


def start(r): r.manager.feed({}); r.manager.feed(game())


def test_start_quit_end_to_end_restores_but_never_closes_apps(rig):
    r = rig
    save(r); start(r)
    assert r.audio.level == 24
    assert r.apps.launched == ["Spotify"]
    assert r.coach.on and r.coach.mode == "combat"
    assert len(r.lines) == 1 and "volume 24 percent" in r.lines[0]
    r.manager.feed({})
    assert r.audio.level == 67 and not r.coach.on and r.coach.mode == "general"
    assert r.apps.open == ["Discord", "Spotify"]
    assert r.jv.data["game_setup_session"] is None


def test_manual_changes_are_not_restored_even_away_and_back(rig):
    r = rig; save(r); start(r)
    r.audio.manual(80); r.audio.manual(24)
    r.coach.set_mode("strategy"); r.coach.set_mode("combat")
    r.manager.feed({})
    assert r.audio.level == 24 and r.coach.mode == "combat" and r.coach.on


def test_explicit_same_coach_choice_counts_as_manual(rig):
    r = rig; save(r); start(r)
    r.coach.set(True)
    r.manager.feed({})
    assert r.coach.on and r.coach.mode == "combat" and r.audio.level == 67


def test_changes_to_one_setting_dont_block_restoring_the_other(rig):
    r = rig; save(r); start(r); r.audio.manual(40); r.manager.feed({})
    assert r.audio.level == 40 and not r.coach.on


def test_two_games_in_a_row(rig):
    r = rig; save(r); save(r, "Minecraft", volume=35, coach="exploration")
    start(r); r.manager.feed(game("Minecraft"))
    assert r.audio.level == 35 and r.coach.mode == "exploration"
    assert r.apps.launched == ["Spotify"]
    r.manager.feed({})
    assert r.audio.level == 67 and not r.coach.on and r.coach.mode == "general"


def test_alt_tab_and_repeated_snapshots_never_reapply(rig):
    r = rig; save(r); start(r); r.audio.manual(40)
    for _ in range(4): r.manager.feed(game())
    assert r.audio.level == 40 and r.apps.launched == ["Spotify"]
    r.manager.alive = lambda i: True
    r.manager.feed({})  # even a missed detection doesn't end a living process
    r.manager.feed(game())
    assert r.audio.level == 40 and len(r.lines) == 1


def test_starting_jarvis_mid_game_does_not_apply(rig):
    r = rig; save(r); r.manager.feed(game()); r.manager.feed(game())
    assert r.audio.level == 67 and r.apps.launched == [] and not r.coach.on
    r.manager.feed({}); r.manager.feed(game())
    assert r.audio.level == 24


def test_restart_mid_owned_session_does_not_reopen_or_set_volume(rig):
    r = rig; save(r); start(r)
    writes = []
    original = r.audio.snapshot
    r.audio.snapshot = lambda level=None: (writes.append(level) if level is not None else None) or original(level)
    r.coach.set(False)  # same reset as Engine startup
    second = setups.Manager(r.jv, r.coach, r.audio, r.apps, tell=r.lines.append,
                            identity=r.manager.identity, alive=lambda i: False)
    second.feed(game()); second.feed(game())
    assert not writes and r.apps.launched == ["Spotify"] and not r.coach.on
    second.feed({})
    assert writes == [67] and r.audio.level == 67


def test_restart_manual_volume_change_is_preserved(rig):
    r = rig; save(r); start(r); r.audio.manual(75)
    second = setups.Manager(r.jv, r.coach, r.audio, r.apps, identity=r.manager.identity, alive=lambda i: False)
    second.feed(game()); second.feed({})
    assert r.audio.level == 75


def test_new_session_same_game_has_new_lifetime(rig):
    r = rig; save(r)
    r.manager.identity = lambda s: {"name": "Roblox", "exe": "roblox.exe", "lifetime": s["life"]} if s.get("game") else None
    r.manager.feed({}); r.manager.feed({"game": "Roblox", "life": [1, 123]})
    r.audio.manual(90)
    r.manager.feed({"game": "Roblox", "life": [2, 123]})
    assert r.audio.level == 24
    r.manager.feed({})
    assert r.audio.level == 90


def test_missing_app_and_missing_sound_do_not_block_coach(rig):
    r = rig; save(r, apps=["Discord", "Missing"]); r.audio.device = None; start(r)
    assert r.coach.on and r.coach.mode == "combat"
    assert r.apps.launched == ["Missing"]
    assert "no sound device" in r.lines[-1] and "couldn't open Missing" in r.lines[-1]
    r.manager.feed({}); assert not r.coach.on


def test_output_device_change_is_not_overwritten(rig):
    r = rig; save(r); start(r); r.audio.device = "headphones"; r.manager.feed({})
    assert r.audio.level == 24


def test_all_parts_are_optional(rig):
    r = rig; save(r, volume=None, apps=[], coach=None); start(r)
    assert r.audio.level == 67 and r.apps.launched == [] and not r.coach.on


def test_coach_off_setup_restores_previous_mode_and_on(rig):
    r = rig; r.coach.set_mode("strategy"); r.coach.set(True)
    save(r, coach="off"); start(r)
    assert not r.coach.on
    r.manager.feed({})
    assert r.coach.on and r.coach.mode == "strategy"


@pytest.mark.parametrize("broken", [None, [], "old", {"roblox": None}, {"x": {"name": "Roblox", "apps": "old"}},
                                      {"x": {"name": "Roblox", "volume": "loud"}}, {"x": {"name": "Roblox", "coach": ["old"]}}])
def test_old_broken_preferences_never_prevent_startup(rig, broken):
    r = rig; r.jv.data["game_setups"] = broken
    assert r.manager.catalog()["setups"] == {}
    r.manager.feed({}); r.manager.feed(game()); r.manager.feed({})


@pytest.mark.parametrize("broken", [{"identity": []}, {"identity": {"name": "x", "lifetime": [None]}},
                                    {"identity": {"name": "x"}, "before_coach": [True, []]},
                                    {"identity": {"name": "x"}, "before_volume": {"level": "loud"}}])
def test_broken_session_is_discarded(rig, broken):
    rig.jv.data["game_setup_session"] = broken
    m = setups.Manager(rig.jv, rig.coach, rig.audio, rig.apps)
    assert m.session is None
    m.feed({})


def test_voice_save_describe_remove_and_open_settings(rig, monkeypatch):
    r = rig; monkeypatch.setattr(jarvis_v3, "latest", lambda: game())
    r.coach.set_mode("strategy"); r.coach.set(True)
    assert "Saved" in r.manager.handle("save this setup", "")[0]
    saved = r.jv.data["game_setups"]["roblox"]
    assert saved["volume"] == 67 and saved["apps"] == ["Discord"] and saved["coach"] == "strategy"
    assert "Strategy Live Coach" in r.manager.handle("what's my setup for roblox", "")[0]
    opened = []; r.manager.request_edit = lambda: opened.append(True) or True
    assert "Game setups" in r.manager.handle("set up this game", "")[0] and opened
    assert "Removed" in r.manager.handle("remove the setup for roblox", "")[0]
    assert "no setup" in r.manager.describe("Roblox")
    assert r.manager.handle("gaming mode", "") is None


def test_save_no_game_or_no_audio(rig, monkeypatch):
    r = rig; monkeypatch.setattr(jarvis_v3, "latest", lambda: {})
    assert "Start a game" in r.manager.handle("save this setup", "")[0]
    monkeypatch.setattr(jarvis_v3, "latest", lambda: game()); r.audio.device = None
    assert "volume stays unchanged" in r.manager.handle("save this setup", "")[0]
    assert r.jv.data["game_setups"]["roblox"]["volume"] is None


def test_catalog_combines_all_existing_discovery_and_running_roblox(rig, monkeypatch):
    r = rig
    monkeypatch.setattr(jarvis_v3, "installed_steam_games", lambda jv: [{"name": "Steam game"}])
    monkeypatch.setattr(setups.jarvis_games, "games", lambda: [{"name": n} for n in ["Epic game", "Xbox game", "Modrinth pack"]])
    monkeypatch.setattr(jarvis_v3, "latest", lambda: game())
    assert set(r.manager.catalog()["games"]) == {"Steam game", "Epic game", "Xbox game", "Modrinth pack", "Roblox"}


def test_try_twice_and_undo_preserves_originals(rig, monkeypatch):
    r = rig; save(r); monkeypatch.setattr(jarvis_v3, "latest", lambda: {})
    assert "preview" in r.manager.try_now("Roblox")
    r.manager.try_now("Roblox"); r.manager.feed({}); r.manager.undo_try()
    assert r.audio.level == 67 and not r.coach.on and r.apps.launched == ["Spotify"]


def test_try_while_game_running_restores_on_quit(rig, monkeypatch):
    r = rig; save(r); monkeypatch.setattr(jarvis_v3, "latest", lambda: game())
    assert "game quits" in r.manager.try_now("Roblox")
    r.manager.feed({}); assert r.audio.level == 67


def test_try_does_not_touch_another_game(rig, monkeypatch):
    r = rig; save(r); monkeypatch.setattr(jarvis_v3, "latest", lambda: game("Minecraft"))
    assert "Quit the other game" in r.manager.try_now("Roblox")
    assert r.audio.level == 67


@pytest.mark.parametrize("mode,pace", [("general", 1), ("strategy", 1.5), ("combat", .75), ("exploration", 2)])
def test_modes_really_change_focus_and_cadence(mode, pace):
    c = Coach(); c.set_mode(mode); c.moment = "action"
    assert c.gap() == 12 * pace
    assert mode.title() in c._context()
    c.took = 20
    assert c.gap() >= 60  # modes never bypass the GPU rest budget


@pytest.mark.parametrize("phrase,mode", [("combat mode", "combat"), ("switch to strategy mode", "strategy"),
                                         ("exploration mode", "exploration"), ("general mode", "general")])
def test_voice_modes_do_not_turn_live_coach_on(phrase, mode, monkeypatch):
    c = Coach(); monkeypatch.setattr(jarvis_coach, "COACH", c)
    monkeypatch.setattr(jarvis_vision, "jv", Settings())
    assert mode.title() in jarvis_coach.handle(phrase, phrase)[0]
    assert c.mode == mode and not c.on
    assert jarvis_coach.handle("gaming mode", "gaming mode") is None


def test_what_should_i_do_uses_selected_mode(monkeypatch):
    c = Coach(); c.set_mode("exploration"); monkeypatch.setattr(jarvis_coach, "COACH", c)
    seen = []
    monkeypatch.setattr(jarvis_vision, "look", lambda question, **kw: seen.append(kw["context"]) or {"advice": "Follow the visible marker.", "seen": "marker"})
    monkeypatch.setattr(jarvis_vision.jarvis_v3, "latest", lambda: {})
    monkeypatch.setattr(jarvis_coach.jarvis_sessions, "saw", lambda found: None)
    monkeypatch.setattr(jarvis_vision, "jv", types.SimpleNamespace(HISTORY=[]))
    assert jarvis_vision.handle("what should i do", "what should I do")[1] == "Follow the visible marker."
    assert "Exploration" in seen[0] and "landmarks" in seen[0]


def test_mode_change_drops_in_flight_old_advice(monkeypatch):
    c = Coach(say=lambda t: pytest.fail("stale advice spoken"))
    def look(**kw):
        c.set_mode("strategy")
        return {"advice": "Danger", "worth_saying": True, "moment": "action"}
    monkeypatch.setattr(jarvis_vision, "look", look)
    c._look(None, b"small", {}, None)
    assert c.mode == "strategy" and c.said == []


@pytest.mark.skipif(os.name != "nt", reason="Windows Core Audio hardware test; Windows only")
def test_windows_real_exact_volume_readback_and_restore():
    audio = setups.WindowsVolume()
    try:
        try: before = audio.snapshot()
        except setups.AudioUnavailable as e: pytest.skip(f"No Windows audio output device: {e}")
        try:
            for percent in (23, 61):
                assert abs(audio.snapshot(percent)["level"] - percent) < .05
                assert abs(audio.snapshot()["level"] - percent) < .05
        finally:
            audio.snapshot(before["level"])
            assert abs(audio.snapshot()["level"] - before["level"]) < .05
    finally:
        audio.close()


def test_try_after_manual_change_uses_new_baseline(rig, monkeypatch):
    r = rig; save(r); start(r)
    r.audio.manual(45); r.coach.set_mode("strategy")
    monkeypatch.setattr(jarvis_v3, "latest", lambda: game())
    r.manager.try_now("Roblox"); r.manager.feed({})
    assert r.audio.level == 45 and r.coach.mode == "strategy" and r.coach.on


def test_voice_save_remembers_mode_even_when_coach_is_off(rig, monkeypatch):
    r = rig; r.coach.set_mode("exploration")
    monkeypatch.setattr(jarvis_v3, "latest", lambda: game())
    r.manager.handle("save this setup", "")
    assert r.jv.data["game_setups"]["roblox"]["mode"] == "exploration"
    r.coach.set_mode("strategy"); start(r)
    assert not r.coach.on and r.coach.mode == "exploration"
    r.manager.feed({}); assert r.coach.mode == "strategy"


def test_preferences_use_existing_persistent_settings(rig, monkeypatch, tmp_path):
    monkeypatch.setattr(jarvis, "SETTINGS", tmp_path / "jarvis_settings.json")
    monkeypatch.setattr(jarvis, "LEGACY_SETTINGS", tmp_path / "absent.json")
    jarvis.save_setting("memory", ["keep me"])
    m = setups.Manager(jarvis, rig.coach, rig.audio, rig.apps)
    m.save({"name": "Roblox", "volume": 36, "apps": ["Spotify"], "coach": "strategy"})
    again = setups.Manager(jarvis, rig.coach, rig.audio, rig.apps)
    assert again._saved()["roblox"]["volume"] == 36
    assert jarvis.read_settings()["memory"] == ["keep me"]


@pytest.mark.parametrize("mode,expected", [("general", True), ("combat", True), ("strategy", False), ("exploration", False)])
def test_modes_change_how_often_the_coach_speaks(mode, expected, monkeypatch):
    said = []
    c = Coach(say=lambda text: said.append(text) or True, clock=lambda: 45)
    c.set_mode(mode); c.spoke = 0
    contexts = []
    monkeypatch.setattr(jarvis_vision, "look", lambda **kw: contexts.append(kw["context"]) or
                        {"moment": "quiet", "advice": "Follow the marker.", "worth_saying": True})
    monkeypatch.setattr(jarvis_coach.jarvis_sessions, "saw", lambda found: None)
    c._look(None, b"small", {}, None)
    assert bool(said) is expected and mode.title() in contexts[0]


def test_windows_volume_notification_distinguishes_own_changes(monkeypatch):
    import ctypes
    monkeypatch.setattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE, raising=False)
    audio = setups.WindowsVolume()
    monkeypatch.setattr(audio, "_call", lambda *a: 0)
    audio._listen()
    own = ctypes.create_string_buffer(audio.context, 16)
    external = ctypes.create_string_buffer(b"x" * 16, 16)
    audio.functions[3](None, ctypes.cast(own, ctypes.c_void_p))
    assert audio.revision == 0
    audio.functions[3](None, ctypes.cast(external, ctypes.c_void_p))
    assert audio.revision == 1


def test_known_apps_use_existing_names_and_parse_arguments_without_shell(monkeypatch):
    calls = []
    jv = types.SimpleNamespace(APPS={"discord": r'C:\Users\Ethan\AppData\Local\Discord\Update.exe --processStart Discord.exe', "chrome": "chrome"})
    apps = setups.KnownApps(jv)
    monkeypatch.setattr(setups, "os", types.SimpleNamespace(name="nt", path=os.path, expandvars=lambda s: s))
    monkeypatch.setattr(apps, "_launch", lambda target, args: calls.append((target, args)) or True)
    assert apps.start("discord") and apps.start("chrome") and not apps.start("unknown")
    assert calls == [(r'C:\Users\Ethan\AppData\Local\Discord\Update.exe', '--processStart Discord.exe'), ('chrome', None)]


def test_modrinth_pack_not_generic_minecraft_is_saved_and_applied(rig, monkeypatch):
    r = rig
    snap = {"game": "Minecraft", "modpack": "My Modrinth pack", "game_exe": "javaw.exe"}
    monkeypatch.setattr(jarvis_v3, "latest", lambda: snap)
    monkeypatch.setattr(setups.jarvis_v3, "psutil", None)
    r.manager.identity = setups._identity
    r.manager.handle("save this setup", "")
    assert "my modrinth pack" in r.manager._saved()
    assert r.manager.catalog()["current"] == "My Modrinth pack"
    r.audio.level = 80
    r.manager.feed({}); r.manager.feed(snap)
    assert r.audio.level == 67
    r.manager.feed({}); assert r.audio.level == 80


def test_identity_uses_process_lifetime_and_correct_modrinth_pack(monkeypatch):
    procs = [types.SimpleNamespace(pid=1, info={"name": "javaw.exe", "create_time": 100}),
             types.SimpleNamespace(pid=2, info={"name": "javaw.exe", "create_time": 200})]
    monkeypatch.setattr(jarvis_v3, "psutil", types.SimpleNamespace(process_iter=lambda attrs: procs, Error=OSError))
    monkeypatch.setattr(setups.jarvis_apps, "modpack_of", lambda p: "Pack One" if p.pid == 1 else "Pack Two")
    identity = setups._identity({"game": "Minecraft", "modpack": "Pack Two", "game_exe": "javaw.exe"})
    assert identity["name"] == "Pack Two" and identity["lifetime"] == [200, 2]


def test_restart_does_not_erase_early_manual_coach_choice(rig):
    r = rig; save(r); start(r)
    second = setups.Manager(r.jv, r.coach, r.audio, r.apps, identity=r.manager.identity, alive=lambda i: False)
    r.coach.set_mode("exploration")  # before the first metrics update
    second.feed(game()); second.feed({})
    assert r.coach.mode == "exploration" and r.coach.on


def test_very_large_numbers_in_broken_files_are_ignored(rig):
    r = rig
    r.jv.data["game_setups"] = {"x": {"name": "Roblox", "volume": 10**500}}
    assert r.manager._saved() == {}
    r.jv.data["game_setup_session"] = {"identity": {"name": "Roblox"}, "before_volume": {"level": 10**500, "device": "x"}}
    assert setups.Manager(r.jv, r.coach, r.audio, r.apps).session is None


def test_core_audio_declares_void_com_cleanup_calls(monkeypatch):
    import ctypes
    class Call:
        def __call__(self, *args): return 0
    ole = types.SimpleNamespace(CoInitializeEx=Call(), CoUninitialize=Call(), CoTaskMemFree=Call())
    monkeypatch.setattr(ctypes, "OleDLL", lambda name: ole, raising=False)
    assert setups.WindowsVolume()._com() is ole
    assert ole.CoUninitialize.restype is None and ole.CoUninitialize.argtypes == []
    assert ole.CoTaskMemFree.restype is None and ole.CoTaskMemFree.argtypes == [ctypes.c_void_p]
