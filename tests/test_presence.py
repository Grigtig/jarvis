"""He greets, rests and answers from true readings. Clocks are replayed; the last test asks real Windows."""
import datetime
import sys
import time
import types

import pytest

import jarvis
import jarvis_presence
import jarvis_sessions
from jarvis_presence import Presence, spoken_time


class Replay:
    def __init__(self, start=datetime.datetime(2026, 12, 23, 14, 0), **settings):
        self.now, self.used, self.start, self.lock, self.moods = 1000.0, 1000.0, start, False, []
        self.p = Presence(settings, read=lambda: (self.now, self.used), today=lambda: self.start + datetime.timedelta(seconds=self.now - 1000),
                          is_locked=lambda: self.lock, changed=self.moods.append)
        self.p._remembers = lambda: "MEMORY"

    def run(self, seconds, touch=False, **snap):
        said = []
        for _ in range(int(seconds) // 2):
            self.now += 2
            if touch:
                self.used = self.now
            said.append(self.p.feed(snap))
        return [x for x in said if x]


def test_rests_when_alone_and_welcomes_you_back_once():
    r = Replay()
    assert r.run(290) == [] and r.moods == []
    assert r.run(45 * 60 - 290) == [] and r.moods == ["resting"]
    assert r.run(60, touch=True) == ["Welcome back. It's been 45 minutes."]
    assert r.moods == ["resting", "awake"]


def test_short_break_wakes_the_orb_without_talking():
    r = Replay()
    r.run(600)
    assert r.run(20, touch=True) == [] and r.moods == ["resting", "awake"]


def test_controller_players_are_never_away():
    r = Replay()
    assert r.run(2 * 3600, game="Elden Ring") == [] and r.moods == []
    assert r.run(60) == []            # the game closed a moment ago
    assert r.run(10, touch=True) == []  # so this is no return
    r.run(25 * 60)
    assert r.run(4, touch=True) == ["Welcome back. It's been 25 minutes."]


def test_waits_behind_the_lock_screen():
    r = Replay()
    r.run(30 * 60)
    r.lock = True
    assert r.run(60, touch=True) == []
    r.lock = False
    assert r.run(4, touch=True) == ["Welcome back. It's been 31 minutes."]


def test_pc_sleep_counts_as_away():
    r = Replay()
    r.run(10)
    r.now += 3 * 3600   # asleep: no readings in between
    r.used = r.now
    assert r.p.feed({}) == "Welcome back. It's been 3 hours."


def test_next_morning_he_remembers():
    r = Replay(datetime.datetime(2026, 12, 23, 23, 0))
    r.run(4)
    r.now += 9 * 3600
    r.used = r.now
    assert r.p.feed({}) == "Good morning, and welcome back. MEMORY"


def test_one_late_remark_a_night():
    r = Replay(datetime.datetime(2026, 12, 23, 23, 30))
    said = r.run(4 * 3600, game="Terraria")
    assert said == ["It's 12:30 AM, and you've been playing Terraria for an hour. I'll still be here tomorrow."]


def test_switched_off_means_quiet_and_still(monkeypatch):
    r = Replay(greetings=False, living_orb=False)
    r.run(3600)
    assert r.run(60, touch=True) == [] and r.moods == []
    assert r.p.hello("8.0") == "Systems online. JARVIS 8.0 is ready."


def test_hot_look_does_not_flicker():
    r = Replay()
    for temp in (70, 82, 80, 79, 81, 77, 80):
        r.run(2, touch=True, gpu_temp=temp)
    assert r.moods == ["hot", "awake"]


def test_hello_remembers_only_once_a_day():
    r = Replay()
    assert r.p.hello("8.0", "2026-12-22") == "Good afternoon. Systems online. JARVIS 8.0 is ready. MEMORY"
    assert r.p.hello("8.0", "2026-12-23") == "Good afternoon. Systems online. JARVIS 8.0 is ready."


def test_memory_skips_wallpaper_engine_and_short_visits():
    now = time.time()
    for game, start, end in (("Terraria", 9000, 1800), ("Wallpaper Engine", 1500, 600), ("Hades", 60, 0)):
        jarvis_sessions._query("INSERT INTO game_sessions(game, started, ended, facts) VALUES(?,?,?,?)", game, now - start, now - end, "{}")
    jarvis_sessions.add("Terraria", "goal", "beat the Eye of Cthulhu")
    try:
        assert Presence()._remembers() == "Last time you played Terraria for 2 hours. Your goal there: beat the Eye of Cthulhu."
    finally:
        jarvis_sessions._query("DELETE FROM game_sessions")
        jarvis_sessions._query("DELETE FROM game_notes")


@pytest.mark.parametrize("text", ["How are you?", "hey jarvis, how are you doing today", "how\u2019re you feeling"])
def test_how_are_you_uses_real_readings(text):
    p = Presence()
    assert p.handle(text, {"gpu_temp": 45, "ram": 50})[0] == "Very well, thank you: your graphics card is at 45 degrees and your memory is 50 percent full."
    assert p.handle(text, {"gpu_temp": 85, "ram": 50})[0] == "Feeling the strain a little: your graphics card is at 85 degrees."
    assert p.handle(text, {})[0] == "Very well, thank you."


@pytest.mark.parametrize("text", ["how are you going to beat this boss", "how do I beat Margit", "how hot is my graphics card"])
def test_other_questions_are_left_alone(text):
    assert Presence().handle(text, {}) is None


@pytest.mark.parametrize("seconds,words", [(20, "1 minute"), (1500, "25 minutes"), (3500, "an hour"), (5400, "an hour and a half"),
                                           (9000, "2 and a half hours"), (7200, "2 hours"), (8 * 3600, "8 hours"), (3 * 86400, "3 days")])
def test_spoken_time(seconds, words):
    assert spoken_time(seconds) == words


def test_muted_greeting_is_written_but_not_spoken(monkeypatch, capsys):
    import jarvis_warnings
    spoken = []
    monkeypatch.setattr(jarvis, "speak", spoken.append)
    r = Replay()
    engine = types.SimpleNamespace(muted=True, warnings=jarvis_warnings.Warnings(), overlay_enabled=False)
    r.run(30 * 60)
    r.now += 2
    r.used = r.now
    r.p.deliver(engine, {})
    assert "JARVIS: Welcome back." in capsys.readouterr().out and spoken == []


@pytest.mark.skipif(sys.platform != "win32", reason="asks real Windows")
def test_real_windows_input_clock():
    import ctypes
    now, used = jarvis_presence.last_input()
    assert 0 <= now - used <= now
    time.sleep(.3)
    ctypes.windll.user32.mouse_event(1, 1, 0, 0, 0)  # a real one-pixel mouse move
    time.sleep(.2)
    later, moved = jarvis_presence.last_input()
    assert later > now and moved > used and later - moved < 2
    assert jarvis_presence.locked() in (True, False)
