"""Replay the existing monitor's numbers; no real GPU is heated by these tests."""
import sys
import types

import pytest

import jarvis
import jarvis_engine
import jarvis_hud
import jarvis_vision
from jarvis_warnings import Warnings, limit


class Replay:
    def __init__(self, settings=None):
        self.now = 0
        self.w = Warnings(settings, clock=lambda: self.now)
        self.snap = dict(game="Test game", game_exe="game.exe", fps=144, gpu=96, cpu=50, ram=50, gpu_temp=65,
                         gpu_mem_used=3000, gpu_mem_total=8000)
        self.messages = []

    def tick(self, seconds=2, foreground=True, **values):
        self.snap.update(values)
        self.now += seconds
        result = self.w.feed(self.snap, foreground)
        if result:
            self.messages.append(result)
        return result

    def run(self, seconds, **values):
        for _ in range(seconds // 2):
            self.tick(**values)
        return self.messages

    def warm(self):
        self.run(80)
        return self


def test_heat_spike_then_sustained_and_hysteresis():
    r = Replay()
    r.run(18, gpu_temp=83)
    assert not r.messages
    r.tick(gpu_temp=70)
    r.run(24, gpu_temp=84)
    assert len(r.messages) == 1 and "84 degrees" in r.messages[0]
    for _ in range(200):
        r.tick(gpu_temp=81)
        r.tick(gpu_temp=83)
    assert len(r.messages) == 1
    r.run(12, gpu_temp=77)
    r.run(24, gpu_temp=83)
    assert len(r.messages) == 2


def test_heat_cooldown_and_switch_and_game_only():
    r = Replay()
    r.run(24, game=None, gpu_temp=90)
    assert not r.messages
    r.run(24, game="Test", gpu_temp=83)
    assert len(r.messages) == 1
    r.run(12, gpu_temp=70)
    r.run(24, gpu_temp=85)
    assert len(r.messages) == 1
    r.w.heat_on = False
    r.run(400, gpu_temp=90)
    assert len(r.messages) == 1


def test_heat_gap_missing_and_changed_limit():
    r = Replay()
    r.run(18, gpu_temp=83)
    r.tick(gpu_temp=None)
    r.run(18, gpu_temp=83)
    assert not r.messages
    r.tick(seconds=10)
    assert not r.messages
    r.w.configure("limit", 86)
    r.run(30, gpu_temp=85)
    assert not r.messages
    r.run(24, gpu_temp=86)
    assert len(r.messages) == 1


@pytest.mark.parametrize("low_fps", [67, 3])
def test_drop_and_cooldown_then_recovery(low_fps):
    r = Replay().warm()
    r.run(6, fps=low_fps)
    assert not r.messages
    r.run(6)
    assert len(r.messages) == 1 and r.messages[0] == "Your frame rate has dropped sharply."
    for _ in range(6):
        r.run(10, fps=144)
        r.run(14, fps=67)
    assert len(r.messages) == 1
    r.run(80, fps=144)
    r.run(14, fps=67)
    assert len(r.messages) == 2


@pytest.mark.parametrize("values,foreground", [
    ({"game": None}, True), ({"fps": None}, True), ({"fps": 0}, True), ({"fps": float("nan")}, True),
    ({"fps": 67}, False), ({"fps": 67, "gpu": 15, "cpu": 10}, True),
    ({"fps": 60, "gpu": 35, "cpu": 20}, True), ({"fps": 30, "gpu": 96}, True),
])
def test_suppression_missing_menu_loading_cap_alt_tab(values, foreground):
    r = Replay().warm()
    for _ in range(18):
        r.tick(foreground=foreground, **values)
    assert not r.messages


def test_first_minute_and_new_game():
    r = Replay()
    r.run(30)
    r.run(26, fps=67)
    assert not r.messages
    r = Replay().warm()
    r.run(30, game="Another game", fps=67)
    assert not r.messages


@pytest.mark.parametrize("moment", ["menu", "loading", "not a game"])
def test_optional_recent_screen_context_suppresses(moment):
    r = Replay().warm()
    r.w.saw(dict(game="Test game", moment=moment))
    r.run(18, fps=67)
    assert not r.messages


def test_fps_glitch_does_not_fire_or_poison_normal():
    r = Replay().warm()
    r.run(6, fps=67)
    r.run(10, fps=144)
    assert not r.messages
    r.run(14, fps=67)
    assert len(r.messages) == 1


def test_single_thread_style_jagged_drop():
    r = Replay().warm()
    for fps in (50, 70, 48, 65, 52, 68):
        r.tick(fps=fps, gpu=30, cpu=28)
    assert len(r.messages) == 1 and "processor" not in r.messages[0]


@pytest.mark.parametrize("missing", [{"gpu": None, "cpu": None, "ram": None}, {"gpu": None}])
def test_missing_load_uses_longer_hold(missing):
    r = Replay().warm()
    r.run(14, fps=67, **missing)
    assert not r.messages
    r.run(6)
    assert len(r.messages) == 1


@pytest.mark.parametrize("extra,words", [
    ({"gpu_mem_used": 7900}, "graphics memory"), ({"cpu": 98}, "processor"),
    ({"gpu_temp": 84}, "graphics card is hot"), ({"ram": 97}, "memory is nearly full"),
])
def test_only_supported_reasons(extra, words):
    r = Replay().warm()
    r.run(14, fps=67, **extra)
    assert len(r.messages) == 1 and words in r.messages[0]
    assert r.messages[0].count(";") <= 1


def test_global_cooldown():
    r = Replay().warm()
    r.run(14, fps=67)
    r.run(24, gpu_temp=84)
    assert len(r.messages) == 1
    r.run(24)
    assert len(r.messages) == 2


def test_no_fps_after_switch_off():
    r = Replay().warm()
    r.w.configure("fps", False)
    r.run(100, fps=67)
    assert not r.messages


@pytest.mark.parametrize("value", [None, "bad", 59, 90, float("nan"), float("inf")])
def test_invalid_limit(value):
    with pytest.raises(ValueError):
        limit(value)
    assert Warnings({"warning_heat_limit": value}).heat_limit == 82


def test_voice_settings_temperature_and_persistence():
    w = Warnings()
    for cmd, on in (("turn warnings off", False), ("turn warnings on", True)):
        assert w.handle(cmd, {}) == (f"Game warnings are {'on' if on else 'off'}.",) * 2
        assert w.heat_on is on and w.fps_on is on
        assert jarvis.load_settings()["warning_fps"] is on
    w.configure("limit", 80)
    assert Warnings(jarvis.load_settings()).heat_limit == 80
    assert "71 degrees" in w.handle("how hot is my graphics card?", {"gpu_temp": 71})[0]
    assert "can't read" in w.handle("how hot is my graphics card", {})[0]
    assert w.handle("unrelated", {}) is None


@pytest.mark.parametrize("warning", ["heat", "fps"])
@pytest.mark.parametrize("muted,busy,coach,speaks", [(False, False, False, True), (True, False, False, False),
                                                        (False, True, False, False), (False, False, True, True)])
def test_real_snapshot_dispatch_to_overlay_and_speech(monkeypatch, muted, busy, coach, speaks, warning):
    r = Replay().warm() if warning == "fps" else Replay()
    events = []
    e = jarvis_engine.Engine.__new__(jarvis_engine.Engine)
    e.warnings, e.metrics_snapshot = r.w, {}
    e.muted, e.overlay_enabled, e.listen_pending = muted, True, False
    e.tracker = types.SimpleNamespace(feed=lambda s: None)
    to_setups = []
    e.setups = types.SimpleNamespace(feed=to_setups.append)
    e.presence = types.SimpleNamespace(deliver=lambda engine, snap: None)
    e.show_metrics = lambda s: None
    e.is_busy = lambda: busy
    e.show_overlay = lambda *args: events.append(("overlay", *args))
    e.fade_overlay = lambda: None
    e.after = lambda *args: None
    e.run = lambda fn: fn()
    monkeypatch.setattr(jarvis, "speak", lambda text: events.append(("speech", text)))
    monkeypatch.setattr(jarvis, "question", lambda: None)
    monkeypatch.setattr(jarvis_vision, "in_front", lambda exe: True)
    monkeypatch.setattr(jarvis_engine.COACH, "on", coach)
    for _ in range(14):
        r.now += 2
        e.dispatch(("metrics", {**r.snap, **({"gpu_temp": 85} if warning == "heat" else {"fps": 67})}))
    assert len(to_setups) == 14  # every snapshot also reaches the game setups
    assert len([x for x in events if x[0] == "overlay"]) == 1
    assert bool([x for x in events if x[0] == "speech"]) is speaks
    assert e.metrics_snapshot["gpu_temp" if warning == "heat" else "fps"] == (85 if warning == "heat" else 67)


@pytest.mark.parametrize("free_after,speaks", [(3, True), (99, False)])
def test_speech_waits_briefly_while_he_is_talking(monkeypatch, free_after, speaks):
    spoken, later, checks = [], [], []
    def busy():
        checks.append(1)
        return len(checks) <= free_after
    e = types.SimpleNamespace(muted=False, listen_pending=False, is_busy=busy, run=lambda fn: fn(),
                              after=lambda ms, fn: later.append((ms, fn)))
    monkeypatch.setattr(jarvis, "speak", spoken.append)
    monkeypatch.setattr(jarvis, "question", lambda: None)
    Warnings()._speak(e, "hot")
    waited = 0
    while later:
        ms, fn = later.pop()
        waited += ms
        fn()
    assert spoken == (["hot"] if speaks else [])
    assert waited <= 10000


def test_page_api_settings():
    w = Warnings()
    hud = types.SimpleNamespace(warnings=w, call=lambda fn, *args: fn(*args))
    api = jarvis_hud.Api(hud, None)
    assert api.warning("heat", False)["heat"] is False
    assert api.warning("fps", False)["fps"] is False
    assert api.warning("limit", 79)["limit"] == 79


@pytest.mark.skipif(sys.platform != "win32", reason="Real Windows foreground/minimised window check")
def test_windows_foreground_minimised_and_alt_tab(monkeypatch):
    # Drive the real foreground helper against Windows-shaped handles, without launching a game.
    import ctypes
    from ctypes import wintypes
    user = types.SimpleNamespace(GetForegroundWindow=lambda: 0)
    monkeypatch.setattr(jarvis_vision, "_windows", lambda: (ctypes, wintypes, user, None, None))
    monkeypatch.setattr(jarvis_vision, "_pids", lambda exe: {123})
    monkeypatch.setattr(jarvis_vision, "_pid", lambda hwnd: 456)
    assert not jarvis_vision.in_front("game.exe")
    user.GetForegroundWindow = lambda: 99
    assert not jarvis_vision.in_front("game.exe")
    monkeypatch.setattr(jarvis_vision, "_pid", lambda hwnd: 123)
    assert jarvis_vision.in_front("game.exe")


def test_one_busy_load_spike_cannot_explain_sustained_flat_low_fps():
    r = Replay().warm()
    r.run(8, fps=67, gpu=20, cpu=15)
    r.tick(gpu=99)
    assert not r.messages


def test_return_from_alt_tab_rebuilds_normal():
    r = Replay().warm()
    r.run(6, fps=67)
    r.tick(foreground=False)
    r.run(14, fps=67)
    assert not r.messages


def test_missing_fps_resets_pending_drop():
    r = Replay().warm()
    r.run(6, fps=67)
    r.tick(fps=None)
    r.run(14, fps=67)
    assert not r.messages


def test_voice_engine_path_uses_warning_commands_not_ai(monkeypatch):
    e = jarvis_engine.Engine.__new__(jarvis_engine.Engine)
    changed, spoken = [], []
    e.warnings = Warnings(changed=changed.append)
    e.metrics_snapshot = {"gpu_temp": 73}
    e.call = lambda fn, *args: fn(*args)
    monkeypatch.setattr(jarvis, "say", lambda *args: spoken.append(args))
    monkeypatch.setattr(jarvis, "question", lambda: None)
    monkeypatch.setattr(jarvis, "handle", lambda text: pytest.fail("warning command reached AI"))
    e.command("turn warnings off")
    e.command("how hot is my graphics card")
    assert changed[-1] == {"heat": False, "fps": False, "limit": 82}
    assert spoken[-1] == ("Your graphics card is at 73 degrees.",) * 2


@pytest.mark.parametrize("pending,question,overlay", [(True, None, True), (False, {"id": 1}, True), (False, None, False)])
def test_pending_voice_confirmation_and_hidden_overlay(monkeypatch, pending, question, overlay):
    r = Replay()
    events = []
    e = types.SimpleNamespace(overlay_enabled=overlay, muted=False, listen_pending=pending,
                              is_busy=lambda: False, show_overlay=lambda *a: events.append("overlay"),
                              after=lambda *a: None, run=lambda fn: events.append("speech"))
    monkeypatch.setattr(jarvis_vision, "in_front", lambda exe: True)
    monkeypatch.setattr(jarvis_engine.COACH, "on", False)
    monkeypatch.setattr(jarvis, "question", lambda: question)
    for _ in range(14):
        r.now += 2
        r.w.deliver(e, {**r.snap, "gpu_temp": 85})
    assert ("overlay" in events) is overlay
    assert ("speech" in events) is (not pending and question is None)
