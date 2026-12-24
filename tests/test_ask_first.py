"""Nothing closes without a yes. The programs here are real ones, started by the test."""
import os
import subprocess
import sys
import time
import types

import psutil
import pytest

import jarvis
import jarvis_engine
import jarvis_games
import jarvis_v3


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(jarvis, "OS", "Windows")
    monkeypatch.setattr(jarvis_games, "games", lambda: [])
    jarvis._QUESTION["now"] = None
    yield
    jarvis._QUESTION["now"] = None


@pytest.fixture
def game(tmp_path, monkeypatch):
    """A running game: this Python, seen as a program in the game's folder."""
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    entry = {"name": "Test Game", "store": "Epic Games", "folders": ["c:\\games\\test"], "programs": set(), "start": ""}
    monkeypatch.setattr(jarvis_games, "games", lambda: [entry])
    real = psutil.Process(p.pid)
    real.info = {"name": "test.exe", "exe": r"C:\Games\Test\test.exe"}
    monkeypatch.setattr(jarvis.psutil, "process_iter", lambda attrs: [real] if p.poll() is None else [])
    yield p
    p.kill(); p.wait()


def test_yes_closes(game):
    asked = jarvis.handle("force close test game")[0]
    assert asked.startswith("Force close Test Game?") and "saved" in asked and game.poll() is None
    assert jarvis.handle("Yes, please.")[0] == "Test Game is closed."
    assert game.wait(5) is not None and jarvis.question() is None


def test_force_close_also_ends_one_that_starts_again(tmp_path, monkeypatch):
    """Some launchers start themselves again. A single kill would call that closed."""
    made = []

    def programs(target):
        if len(made) < 2 and (not made or made[-1].poll() is not None):
            made.append(subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"]))
        return [psutil.Process(p.pid) for p in made if p.poll() is None]
    monkeypatch.setattr(jarvis, "running", programs)
    assert jarvis.close_now({"label": "Test Game"}, True) == "Test Game is closed."
    assert len(made) == 2 and all(p.poll() is not None for p in made)


@pytest.mark.parametrize("reply", ["No", "no thanks", "Don\u2019t", "cancel", "never mind", "leave it open"])
def test_no_leaves_it_open(game, reply):
    jarvis.handle("force close test game")
    assert jarvis.handle(reply)[0] == "Okay, I'll leave Test Game open." and game.poll() is None and jarvis.question() is None


@pytest.mark.parametrize("reply", ["yes but save first", "yesterday", "what game am i playing", "no wait yes", "okay what time is it"])
def test_anything_else_is_not_a_yes(game, reply, monkeypatch):
    monkeypatch.setattr(jarvis, "ask_ai", lambda *a, **k: ("chat", "chat"))
    jarvis.handle("force close test game")
    jarvis.handle(reply)
    jarvis.handle("yes")  # too late: that question is gone
    assert game.poll() is None


def test_an_old_question_expires(game, monkeypatch):
    monkeypatch.setattr(jarvis, "ask_ai", lambda *a, **k: ("chat", "chat"))
    jarvis.handle("force close test game")
    jarvis._QUESTION["now"]["until"] = time.monotonic() - 1
    assert jarvis.handle("yes")[0] == "chat" and game.poll() is None


def test_no_question_when_there_is_nothing_to_close(game):
    assert "don't know" in jarvis.handle("close some random program")[0]
    game.kill(); game.wait()
    assert jarvis.handle("close test game")[0] == "Test Game isn't running." and jarvis.question() is None


def test_a_routine_asks_once_for_everything(game, monkeypatch):
    opened = []
    monkeypatch.setattr(jarvis, "launch", lambda q: opened.append(q) or f"Opening {q}.")
    monkeypatch.setattr(jarvis_v3, "_settings", lambda jv: {"routines": {"bed time": ["open spotify", "force close test game", "close discord"]}})
    asked = jarvis.handle("run bed time")[0]
    assert asked.startswith("Bed time closes Test Game. Go ahead?") and not opened and game.poll() is None
    done = jarvis.handle("yes")[0]
    assert "Test Game is closed." in done and "Discord isn't running." in done and opened == ["spotify"]


def test_jarvis_himself_is_never_in_the_list(monkeypatch):
    me = types.SimpleNamespace(pid=os.getpid(), info={"name": "chrome.exe", "exe": ""})
    monkeypatch.setattr(jarvis.psutil, "process_iter", lambda attrs: [me])
    assert jarvis.running(jarvis.closable("chrome")) == []


# ---------------------------------------------------------------- the buttons and the voice
@pytest.fixture
def engine(monkeypatch):
    e = jarvis_engine.Engine.__new__(jarvis_engine.Engine)
    e.busy, e.listen_pending, e.waiting_answer, e.voice_chat_enabled = False, False, None, False
    e.recording = types.SimpleNamespace(is_set=lambda: False)
    e.asked, e.mics, e.later = [], [], []
    e.ask = lambda text: e.asked.append(text)
    e.mic = lambda max_wait=15: e.mics.append(max_wait)
    e.after = lambda ms, fn: e.later.append(fn)
    e.show_busy = e.fade_overlay = lambda: None
    e.waiting_report, e.waiting_alerts = None, []
    return e


def test_a_button_answers_only_its_own_question(engine):
    jarvis.ask_first("Close A?", lambda: "closed", "A")
    old = jarvis.question()["id"]
    jarvis.ask_first("Close B?", lambda: "closed", "B")
    assert engine.answer(old, True) is False and engine.asked == []
    assert engine.answer(jarvis.question()["id"], True) and engine.asked == ["Yes"]


def test_a_button_pressed_while_he_talks_waits_until_he_is_free(engine):
    jarvis.ask_first("Close A?", lambda: "closed", "A")
    engine.busy = engine.listen_pending = True
    assert engine.answer(jarvis.question()["id"], False) and engine.asked == [] and jarvis.STOP_SPEAKING.is_set()
    engine.dispatch(("idle",))
    assert engine.asked == ["No"] and engine.mics == []


def test_he_listens_for_the_answer_after_asking_aloud(engine):
    jarvis.ask_first("Close A?", lambda: "closed", "A")
    engine.dispatch(("answer_next", jarvis.question()["id"]))
    engine.later.pop()()
    assert engine.mics == [8]
    engine.dispatch(("answer_next", jarvis.question()["id"]))
    jarvis.answer_question("no")  # answered with the button meanwhile
    engine.later.pop()()
    assert engine.mics == [8]


@pytest.mark.skipif(sys.platform != "win32", reason="needs Windows")
def test_a_real_window_closes_politely():
    """The normal close: Notepad gets the same request as its X button."""
    subprocess.Popen(["notepad.exe"])
    target = jarvis.closable("notepad")
    for _ in range(40):
        if jarvis.running(target):
            break
        time.sleep(0.5)
    time.sleep(3)
    assert jarvis.handle("close notepad")[0].startswith("Close Notepad?") and jarvis.running(target)
    assert jarvis.handle("yes")[0] == "Notepad is closed." and not jarvis.running(target)


@pytest.mark.skipif(sys.platform != "win32", reason="needs Windows")
def test_helper_windows_are_left_alone(tmp_path):
    """Modrinth hung when its helper windows were asked to close as well."""
    log = tmp_path / "closed.txt"
    code = ("import sys, tkinter as tk\nlog = open(sys.argv[1], 'a', buffering=1)\nroot = tk.Tk()\nhelper = tk.Toplevel(root)\n"
            "helper.attributes('-toolwindow', True)\nhelper.protocol('WM_DELETE_WINDOW', lambda: log.write('helper '))\n"
            "root.protocol('WM_DELETE_WINDOW', lambda: (log.write('main '), root.after(1000, root.destroy)))\n"
            "root.after(500, lambda: log.write('ready '))\nroot.mainloop()")
    p = subprocess.Popen([sys.executable, "-c", code, str(log)])
    try:
        for _ in range(60):
            if log.exists() and "ready" in log.read_text():
                break
            time.sleep(0.5)
        jarvis._press_x([psutil.Process(p.pid)])
        p.wait(15)
        assert log.read_text().split() == ["ready", "main"]
    finally:
        p.kill()
