"""The new window's Python side, driven the way the page drives it, plus checks that page and Python agree."""
import json
import queue
import re
import sys
import threading
import time
import types
from pathlib import Path

import pytest

import jarvis
import jarvis4_core
import jarvis_ai
import jarvis_engine
import jarvis_hud
import jarvis_v3

UI = Path(jarvis_hud.page()).parent
JS, HTML = (UI / "hud.js").read_text(encoding="utf-8"), (UI / "index.html").read_text(encoding="utf-8")


def wait(cond, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture
def hud(monkeypatch):
    t = types.SimpleNamespace(events=[], commands=[], listeners=[], heard=queue.Queue(), window=[], overlay=[],
                              think=threading.Event(), talk=threading.Event())
    t.think.set(); t.talk.set()

    class Overlay:
        def __init__(self, accent, place=None, on_place=None): t.place, t.on_place = place, on_place
        def __getattr__(self, name): return lambda *a: t.overlay.append((name, *a))

    class Listener:
        def __init__(self, on_wake, on_status, is_muted, **kw):
            self.wake, self.status, self.stopped = on_wake, on_status, False
            t.listeners.append(self)
        def start(self): self.status("ready", "listening for Hey Jarvis")
        def stop(self): self.stopped = True

    def listen(max_wait=None):
        while not jarvis.CANCEL.is_set():
            try:
                return t.heard.get(timeout=0.02), object()
            except queue.Empty:
                pass
        return "", None

    def handle(text):
        t.commands.append(text)
        t.think.wait(5)
        return f"reply to {text}", "spoken"

    def speak(text):
        jarvis.SPEAKING.set(); t.talk.wait(5); jarvis.SPEAKING.clear()

    for obj, name, new in ((jarvis_hud, "OverlayThread", Overlay), (jarvis_v3, "WakeWordListener", Listener),
                           (jarvis, "listen", listen), (jarvis, "handle", handle), (jarvis, "speak", speak),
                           (jarvis_engine, "ORIG_SPEAK", speak),
                           (jarvis, "warm_mic", lambda: None), (jarvis, "update_pace", lambda *a: None),
                           (jarvis, "get_wishlist_deals", lambda n: ("Wishlist:\n- one", "")),
                           (jarvis_v3, "weather", lambda place: "sunny in " + place),
                           (jarvis_v3, "play_activation_sound", lambda: None),
                           (jarvis_v3, "start_monitor", lambda *a, **k: None),
                           (jarvis_engine.j4, "start_smart_monitor", lambda *a: None),
                           (jarvis_ai, "problem", lambda model: ""),
                           (jarvis_hud.Hud, "refresh_all", lambda self: None),
                           (jarvis_hud.Hud, "setup_tray", lambda self: setattr(self, "tray_icon", types.SimpleNamespace(stop=lambda: None))),
                           (jarvis_hud.Hud, "bind_hotkey", lambda self, c: True), (jarvis_hud.Hud, "bind_look", lambda self, c: True)):
        monkeypatch.setattr(obj, name, new)
    monkeypatch.setattr("sys.stdout", None); monkeypatch.setattr("sys.stderr", None)
    monkeypatch.setattr("sys.argv", ["jarvis_gui.py"])
    if jarvis.SETTINGS.exists():
        jarvis.SETTINGS.unlink()
    monkeypatch.setattr(jarvis, "MICROPHONE", ""); monkeypatch.setattr(jarvis, "API_KEY", "")
    t.hud = jarvis_hud.Hud()
    t.hud.window = types.SimpleNamespace(**{n: (lambda n=n: t.window.append(n)) for n in ("show", "hide", "restore", "destroy")})
    t.api = jarvis_hud.Api(t.hud, threading.Event())

    def read():
        while not t.hud.feed.closed:
            t.events += t.api.events()
    threading.Thread(target=t.hud.loop, daemon=True).start()
    threading.Thread(target=read, daemon=True).start()
    t.got = lambda kind: [e for e in t.events if e["kind"] == kind]
    t.names = lambda: [e["name"] for e in t.got("activity")]
    assert wait(lambda: t.names() and t.names()[-1] == "idle")
    t.events.clear()
    yield t
    t.think.set(); t.talk.set(); jarvis.CANCEL.set()
    if t.hud.running:
        t.api._hud.call(t.hud.exit_app)
    jarvis4_core.set_offline_mode(False)


def test_typed_question_shows_each_stage(hud, monkeypatch):
    monkeypatch.setattr("sys.stdout", jarvis_engine.Pipe(hud.hud.q))  # pytest swaps it after setup
    assert hud.api.send("  what's <b>new</b> ") is True
    assert wait(lambda: hud.names()[-1:] == ["idle"])
    settled = lambda: any(e["who"] == "jarvis" for e in hud.got("line"))
    assert wait(settled)
    lines = [(e["who"], e["text"]) for e in hud.got("line")]
    assert ("you", "what's <b>new</b>") in lines and ("jarvis", "reply to what's <b>new</b>") in lines


def test_busy_jarvis_does_not_lose_what_you_typed(hud):
    hud.think.clear()
    assert hud.api.send("first") and wait(lambda: hud.commands == ["first"])
    assert hud.api.send("second") is False
    hud.think.set()
    assert wait(lambda: hud.names()[-1:] == ["idle"])
    assert hud.api.send("second") is True


def test_activity_follows_a_spoken_command(hud):
    hud.talk.clear()
    hud.listeners[0].wake()
    assert wait(lambda: hud.names() == ["listening"] or hud.names()[-1:] == ["listening"])
    hud.heard.put("hello")
    assert wait(lambda: hud.names()[-1:] == ["speaking"])
    hud.talk.set()
    assert wait(lambda: hud.names()[-1:] == ["idle"])
    assert ("show", "answer", "reply to hello") in hud.overlay and ("fade",) in hud.overlay


def test_ai_thinking_is_told_apart_from_running_a_command(hud):
    hud.think.clear()
    hud.api.send("hi")
    assert wait(lambda: hud.names()[-1:] == ["working"])
    hud.hud.q.put("(thinking...)")
    assert wait(lambda: hud.names()[-1:] == ["thinking"])


def test_ai_failure_reaches_the_orb(hud):
    jarvis.AI_FAILED.set()
    assert wait(lambda: hud.got("failed")) and not jarvis.AI_FAILED.is_set()


def test_every_switch_reports_and_saves_its_position(hud):
    for name, key in (("wake", "wake_word_enabled"), ("voice_chat", "voice_chat_enabled"), ("overlay", "overlay"),
                      ("offline", "offline_mode"), ("game_lookup", "game_lookup")):
        for on in (False, True, False):
            assert hud.api.switch(name, on) is on
            assert jarvis.load_settings()[key] is on
    assert hud.api.switch("mute", True) and hud.api.state()["switches"]["mute"]
    assert hud.api.switch("mute", False) is False
    if sys.platform != "win32":
        assert hud.api.switch("startup", True) is False  # refused here, so the switch must fall back


def test_look_button_coach_and_session_report(hud, monkeypatch):
    assert hud.api.look() is True
    assert wait(lambda: hud.commands == ["What should I do?"] and hud.names()[-1:] == ["idle"])
    assert ("show", "thinking", "Looking at your screen") in hud.overlay
    jarvis_hud.jarvis_vision.ON_LOOK({"image": "abc", "seen": "a tree", "moment": "quiet", "game": "X", "seconds": 1, "live": False})
    assert wait(lambda: hud.got("look") and hud.got("look")[0]["image"] == "abc")
    monkeypatch.setattr(jarvis_hud.jarvis_v3, "latest", lambda: {"game": None})
    assert hud.api.switch("coach", True) is True and wait(lambda: any(e["on"] for e in hud.got("coach")))
    hud.talk.clear()
    assert jarvis_hud.COACH.say("Heal now.") is True
    assert wait(lambda: hud.names()[-1:] == ["speaking"]) and jarvis_hud.COACH.say("Too late.") is False
    hud.hud.q.put(("session", {"game": "X", "started": 0, "ended": 600, **jarvis_hud.jarvis_sessions.summarise([(60,) * 6] * 20)}))
    assert wait(lambda: hud.hud.waiting_report)  # he finishes talking first
    hud.talk.set()
    assert wait(lambda: hud.hud.waiting_report is None and hud.names()[-1:] == ["idle"])
    assert hud.api.switch("coach", False) is False


def test_phone_remote_switch(hud, monkeypatch):
    monkeypatch.setattr(sys.modules["jarvis_remote"], "PORT", 18766)
    assert hud.api.pair() == ""
    assert hud.api.switch("remote", True) is True and hud.api.state()["remote"]["on"]
    code, problem = jarvis_hud.REMOTE.command("system status")
    assert code == 200 and wait(lambda: hud.commands == ["system status"])
    assert hud.api.switch("remote", False) is False and jarvis.load_settings()["remote_on"] is False


def test_settings_are_saved(hud):
    assert hud.api.save_voice("Headset", 0.4, False) == ""
    hud.api.save_profile(" ethan ", " Sydney ")
    hud.api.accent("red"); hud.api.accent("nonsense")
    assert hud.api.save_ai("qwen3:8b", True, "") != ""  # backup without a key
    assert hud.api.save_ai("thing:cloud", False, "") != ""
    assert hud.api.save_ai("qwen3:4b-instruct", True, "gsk_secret") == ""
    d = jarvis.load_settings()
    assert (d["microphone"], d["wake_sensitivity"], d["activation_sound"]) == ("Headset", 0.4, False)
    assert (d["steam_profile"], d["weather_location"], d["accent"]) == ("ethan", "Sydney", "red")
    assert (d["ollama_model"], d["groq_backup"], d["groq_api_key"]) == ("qwen3:4b-instruct", True, "gsk_secret")
    assert "gsk_secret" not in json.dumps([hud.api.state(), hud.events])  # the key never goes back to the page


def test_closing_hides_and_exit_ends(hud):
    assert hud.hud.on_closing() is False
    assert wait(lambda: hud.window == ["hide"])
    hud.hud.q.put(("call", hud.hud.show_window))
    assert wait(lambda: hud.window == ["hide", "show"])  # a maximised window stays maximised
    hud.hud.minimized = True
    hud.hud.q.put(("call", hud.hud.show_window))
    assert wait(lambda: hud.window[-1] == "restore")
    hud.hud.q.put(("call", hud.hud.exit_app))
    assert wait(lambda: hud.window[-1] == "destroy") and hud.hud.on_closing() is True


def test_one_bad_event_does_not_stop_jarvis(hud):
    hud.hud.q.put(("call", lambda: 1 / 0))
    assert wait(lambda: any("ZeroDivisionError" in e["text"] for e in hud.got("line")))
    assert hud.api.send("still there") is True


# ---------------------------------------------------------------- page and Python agree
def test_page_only_uses_things_that_exist():
    ids = set(re.findall(r'id="([^"]+)"', HTML))
    assert set(re.findall(r'\$\("([\w-]+)"\)', JS)) <= ids
    assert set(re.findall(r'\bapi\.(\w+)\(', JS)) <= set(dir(jarvis_hud.Api))
    sent = set(re.findall(r'feed\.put\("(\w+)"', (UI.parent / "jarvis_hud.py").read_text(encoding="utf-8")))
    assert sent <= set(re.findall(r"^  (\w+)[:(]", JS[JS.index("const HANDLERS"):], re.M))
    for name in re.findall(r'(?:href|src)="([^"]+)"', HTML) + re.findall(r"url\(([^)]+)\)", (UI / "hud.css").read_text()):
        assert (UI / name).is_file(), name


def test_every_old_control_is_in_the_new_window():
    old = (UI.parent / "jarvis_gui.py").read_text(encoding="utf-8")
    commands = re.findall(r'\("[^"]+", "([^"]+)"\)', old[old.index("def build_sidebar"):old.index("]:", old.index("def build_sidebar"))])
    assert len(commands) == 14
    assert set(commands) <= {c for items in jarvis_hud.COMMANDS.values() for _, c in items}
    assert set(re.findall(r'data-switch="(\w+)"', HTML)) == {"wake", "mute", "voice_chat", "overlay", "startup", "offline",
                                                              "coach", "session_spoken", "remote", "pilot", "game_lookup", "greetings", "living_orb"}
    assert set(re.findall(r'data-tab="([^"]+)"', HTML)) >= {"AI model", "Voice", "Controls"}


# ---------------------------------------------------------------- loudness and fallback
def test_microphone_tap_leaves_the_audio_alone():
    audio = (b"\x00\x40" * 512)
    stream = types.SimpleNamespace(read=lambda size: audio)
    jarvis._tap_mic(stream)
    assert stream.read(512) == audio and jarvis.LEVEL["mic"] > 0.5
    stream = types.SimpleNamespace(read=lambda size: b"odd")
    jarvis._tap_mic(stream)
    assert stream.read(1) == b"odd" and jarvis.LEVEL["mic"] is None


def test_voice_envelope(monkeypatch):
    monkeypatch.setenv("SDL_AUDIODRIVER", "dummy")
    import pygame
    pygame.mixer.init()
    try:
        levels = jarvis._envelope(str(Path(__file__).with_name("hey_jarvis.wav")))
    finally:
        pygame.mixer.quit()
    assert len(levels) > 10 and 0.1 < max(levels) <= 1 and min(levels) >= 0


def test_missing_page_or_package_is_explained(monkeypatch):
    monkeypatch.setitem(sys.modules, "webview", None)
    with pytest.raises(jarvis_hud.Unavailable, match="Install JARVIS again"):
        jarvis_hud.run()
    monkeypatch.setattr(jarvis_hud, "page", lambda: "/nowhere")
    with pytest.raises(jarvis_hud.Unavailable, match="ui folder"):
        jarvis_hud.run()


def test_game_setups_real_bridge_and_metrics_dispatch(hud, monkeypatch):
    from test_setups import Audio, Apps
    from jarvis_coach import COACH
    monkeypatch.setattr(COACH, "_run", lambda *a: None)
    audio, apps = Audio(), Apps()
    manager = hud.hud.setups
    manager.audio, manager.apps = audio, apps
    manager.identity = lambda s: {"name": s["game"], "exe": "roblox.exe", "lifetime": []} if s.get("game") else None
    manager.alive = lambda i: False
    assert "Saved" in hud.api.save_game_setup({"name": "Roblox", "volume": 33, "apps": ["Spotify"], "coach": "combat"})
    assert hud.api.game_setups()["setups"]["roblox"]["volume"] == 33
    hud.hud.q.put(("metrics", {}))
    hud.hud.q.put(("metrics", {"game": "Roblox", "game_exe": "roblox.exe"}))
    assert wait(lambda: COACH.on and audio.level == 33)
    assert apps.launched == ["Spotify"]
    hud.hud.q.put(("metrics", {}))
    assert wait(lambda: not COACH.on and audio.level == 67)
    assert hud.api.coach_mode("strategy") == "strategy"
    assert hud.api.state()["coach_mode"] == "strategy"
    assert "Removed" in hud.api.remove_game_setup("Roblox")


def test_moving_the_popup_from_settings(hud):
    api = hud.api
    api.move_popup(); api.reset_popup()
    assert ("move",) in hud.overlay and ("reset",) in hud.overlay
    hud.on_place([0.5, 1.0, 0, 0])
    assert jarvis.read_settings()["popup_place"] == [0.5, 1.0, 0, 0]
    assert 'id="popup-move"' in HTML and 'id="popup-reset"' in HTML
