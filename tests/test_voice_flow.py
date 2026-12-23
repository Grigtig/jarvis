"""Drives the real window with a fake microphone, voice and AI. Needs a display."""
import queue
import threading
import time
import tkinter as tk
import types

import pytest

import jarvis
import jarvis_engine
import jarvis_gui
import jarvis_v3


ROOTS = []  # Tk crashes if a closed window is garbage-collected on another thread, so keep them


@pytest.fixture
def app(monkeypatch):
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    ROOTS.append(root)
    t = types.SimpleNamespace(root=root, listens=[], heard=queue.Queue(), said=[], commands=[], listeners=[],
                              think=threading.Event(), talk=threading.Event(), sounds=[])
    t.think.set(); t.talk.set()

    class Listener:
        def __init__(self, on_wake, on_status, is_muted, **kw):
            self.wake, self.status, self.is_muted, self.kw, self.stopped = on_wake, on_status, is_muted, kw, False
            t.listeners.append(self)
        def start(self): pass
        def stop(self): self.stopped = True

    def listen(max_wait=None):
        t.listens.append(max_wait)
        while not jarvis.CANCEL.is_set():
            try:
                item = t.heard.get(timeout=0.02)
                if isinstance(item, Exception):
                    raise item
                return item, (None if item is None else object())
            except queue.Empty:
                pass
        return "", None

    def handle(text):
        t.commands.append(text)
        t.think.wait(5)
        return "reply to " + text, "reply to " + text

    def speak(text):
        jarvis.STOP_SPEAKING.clear(); jarvis.SPEAKING.set()
        while not t.talk.is_set() and not jarvis.STOP_SPEAKING.is_set():
            time.sleep(0.01)
        t.said.append(text); jarvis.SPEAKING.clear()

    for obj, name, new in ((jarvis_v3, "WakeWordListener", Listener), (jarvis, "listen", listen),
                           (jarvis, "handle", handle), (jarvis, "speak", speak),
                           (jarvis, "warm_mic", lambda: None), (jarvis, "update_pace", lambda *a: None),
                           (jarvis_v3, "play_activation_sound", lambda: t.sounds.append(1)),
                           (jarvis_v3, "start_monitor", lambda *a, **k: None),
                           (jarvis_engine.j4, "start_smart_monitor", lambda *a: None),
                           (jarvis_gui.App, "refresh_all", lambda self: None),
                           (jarvis_gui.App, "setup_tray", lambda self: None),
                           (jarvis_gui.App, "bind_hotkey", lambda self, c: True),
                           (jarvis_gui.App, "bind_look", lambda self, c: True)):
        monkeypatch.setattr(obj, name, new)
    monkeypatch.setattr("sys.stdout", None); monkeypatch.setattr("sys.stderr", None)
    if jarvis.SETTINGS.exists():
        jarvis.SETTINGS.unlink()
    t.app = jarvis_gui.App(root)

    def until(cond, seconds=5):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            root.update()
            if cond():
                return True
            time.sleep(0.01)
        return False
    t.until = until
    t.hotkey = lambda: t.app.q.put(("hotkey",))
    t.wake = lambda: t.listeners[-1].wake()
    assert until(lambda: not t.app.busy and t.said)
    yield t
    jarvis.CANCEL.set(); t.think.set(); t.talk.set()
    until(lambda: not t.app.busy, 2)
    root.destroy()


def settle(t, s=0.4):
    end = time.monotonic() + s
    t.until(lambda: time.monotonic() > end)


def test_wake_and_hotkey_both_work_and_keep_working(app):
    for n, trigger in enumerate((app.wake, app.hotkey, app.wake, app.hotkey), 1):
        trigger()
        assert app.until(lambda: len(app.listens) == n)
        app.heard.put(f"command {n}")
        assert app.until(lambda: len(app.commands) == n and not app.app.busy)
        settle(app, 0.7)
    assert len(app.sounds) == 4
    assert len(app.listeners) == 1 and not app.listeners[0].stopped


@pytest.mark.parametrize("trigger", ["wake", "hotkey"])
def test_trigger_while_thinking_is_kept(app, trigger):
    app.think.clear()
    app.wake()
    app.until(lambda: app.listens)
    app.heard.put("first")
    assert app.until(lambda: app.commands == ["first"])
    getattr(app, trigger)()
    settle(app)
    assert len(app.listens) == 1
    app.think.set()
    assert app.until(lambda: len(app.listens) == 2)
    assert "reply to first" in app.said


def test_hotkey_interrupts_speech(app):
    app.talk.clear()
    app.hotkey(); app.until(lambda: app.listens)
    app.heard.put("long story")
    assert app.until(jarvis.SPEAKING.is_set)
    settle(app, 0.7)
    app.hotkey()
    assert app.until(lambda: len(app.listens) == 2)


def test_holding_the_hotkey_does_not_cancel(app):
    for _ in range(20):
        app.hotkey(); settle(app, 0.05)
    assert app.listens == [15] and app.app.recording.is_set()
    settle(app, 0.7)
    app.hotkey()  # a separate press does cancel
    assert app.until(lambda: not app.app.recording.is_set())


def test_detector_is_muted_while_recording_and_speaking(app):
    lis = app.listeners[0]
    assert not lis.is_muted()
    app.wake(); app.until(lambda: app.listens)
    assert lis.is_muted()
    app.talk.clear(); app.heard.put("hi")
    assert app.until(jarvis.SPEAKING.is_set)
    assert lis.is_muted()
    app.talk.set()
    assert app.until(lambda: not app.app.busy)
    assert not lis.is_muted()


def test_microphone_error_does_not_break_the_next_try(app):
    app.wake(); app.until(lambda: app.listens)
    app.heard.put(OSError("unplugged"))
    assert app.until(lambda: not app.app.busy)
    app.wake()
    assert app.until(lambda: len(app.listens) == 2)


def test_voice_chat_and_wake_word_together(app):
    app.app.voice_chat_var.set(True); app.app.toggle_voice_chat()
    assert app.app.wake_enabled
    app.wake(); app.until(lambda: app.listens)
    app.heard.put("one")
    assert app.until(lambda: len(app.listens) == 2)
    settle(app, 0.7)
    app.hotkey()
    assert app.until(lambda: not app.app.busy)
    settle(app, 0.8)
    assert len(app.listens) == 2


def test_wake_error_is_shown_in_full(app, monkeypatch):
    monkeypatch.setattr("sys.stdout", jarvis_engine.Pipe(app.app.q))  # pytest swaps it after setup
    msg = "Wake word could not start: " + "x" * 80
    app.listeners[0].status("error", msg)
    assert app.until(lambda: msg in app.app.log.get("1.0", "end"))
    assert app.app.wake_box.cget("text") == "Hey Jarvis !"


def test_old_forced_off_setting_is_upgraded_once(app):
    assert jarvis.load_settings()["wake_word_enabled"] is True
    app.app.wake_var.set(False); app.app.toggle_wake_word()
    assert jarvis.load_settings()["wake_word_enabled"] is False
    assert jarvis.load_settings()["wake_word_v41"] is True


def test_voice_settings_are_saved(app, monkeypatch):
    monkeypatch.setattr(jarvis_v3, "list_microphones", lambda: ["Headset"])
    win = app.app.voice_settings()
    buttons = [w for w in win.winfo_children() if w.winfo_class() == "Button"]
    next(b for b in buttons if b.cget("text") == "Save").invoke()
    d = jarvis.load_settings()
    assert d["microphone"] == "" and d["wake_sensitivity"] == 0.55 and d["activation_sound"] is True
    assert len(app.listeners) == 2 and app.listeners[0].stopped
