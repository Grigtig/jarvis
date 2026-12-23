"""The pop-up: dragging it from Settings, and where it shows afterwards. Uses a real window."""
import ctypes
import sys
import time
import tkinter as tk

import pytest

import jarvis_overlay
from jarvis_overlay import Overlay, clean_place


@pytest.fixture
def root():
    r = tk.Tk(); r.withdraw()
    yield r
    r.destroy()


def settle(root, seconds=0.15):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        root.update(); time.sleep(0.01)


def at(o): return o.win.winfo_x(), o.win.winfo_y()


def drag(root, o, to, on=None):
    w = on or o.answer
    x, y = at(o)
    w.event_generate("<ButtonPress-1>", rootx=x + 30, rooty=y + 20)
    w.event_generate("<B1-Motion>", rootx=to[0] + 30, rooty=to[1] + 20, state=0x100)
    settle(root, 0.05)
    w.event_generate("<ButtonRelease-1>", rootx=to[0] + 30, rooty=to[1] + 20, state=0x100)
    settle(root)


def test_starts_at_the_top_middle(root):
    o = Overlay(root)
    o.show("msg", "Hello"); settle(root)
    assert at(o) == ((root.winfo_screenwidth() - o.win.winfo_width()) // 2, 24)


def test_drag_saves_and_is_used_after_a_restart(root):
    saved = []
    o = Overlay(root, on_place=saved.append)
    o.move(); settle(root)
    drag(root, o, (60, 200))
    assert at(o) == (60, 200) and len(saved) == 1 and "Saved" in o.answer.cget("text")
    drag(root, o, (90, 260))  # a second drag, before it hides
    assert at(o) == (90, 260) and len(saved) == 2
    again = Overlay(root, place=saved[-1])
    again.show("msg", o.answer.cget("text")); settle(root)
    assert max(abs(a - b) for a, b in zip(at(again), (90, 260))) <= 1


def test_only_moves_when_settings_asked(root):
    saved = []
    o = Overlay(root, on_place=saved.append)
    o.show("answer", "An answer"); settle(root)
    before = at(o)
    drag(root, o, (10, 300))
    assert at(o) == before and not saved


def test_bottom_corner_keeps_long_answers_on_screen(root):
    o = Overlay(root)
    o.move(); settle(root)
    drag(root, o, (root.winfo_screenwidth() + 500, root.winfo_screenheight() + 500))
    for text in ("Short", "A much longer answer. " * 18):
        o.show("answer", text); settle(root)
        assert o.win.winfo_x() + o.win.winfo_width() == root.winfo_screenwidth()
        assert o.win.winfo_y() + o.win.winfo_height() == root.winfo_screenheight()


def test_an_answer_ends_moving_and_an_old_fade_does_not(root):
    o = Overlay(root)
    o.show("answer", "One"); o.move(); timer = o.timer
    o.fade()
    assert o.moving and o.timer == timer
    o.show("answer", "Two")
    assert not o.moving and o.answer.cget("text") == "Two"


def test_an_answer_during_a_drag_does_not_pull_it_away(root):
    saved = []
    o = Overlay(root, on_place=saved.append)
    o.move(); settle(root)
    x, y = at(o)
    o.win.event_generate("<ButtonPress-1>", rootx=x + 5, rooty=y + 5)
    o.win.event_generate("<B1-Motion>", rootx=45, rooty=145, state=0x100); settle(root)
    o.show("answer", "Your graphics card is hot."); o.fade(); settle(root)
    assert at(o) == (40, 140)
    o.win.event_generate("<ButtonRelease-1>", rootx=45, rooty=145, state=0x100); settle(root)
    assert at(o) == (40, 140) and saved and o.answer.cget("text") == "Your graphics card is hot." and o.timer


def test_reset_and_hide(root):
    saved = []
    o = Overlay(root, place=[0, 1, 0, 0], on_place=saved.append)
    o.reset(); settle(root)
    assert saved == [None] and o.win.winfo_y() == 24 and o.timer
    o.move(); o.hide()
    assert not o.visible and not o.moving and not o.timer


def test_says_when_it_could_not_save(root):
    def fail(place): raise OSError("disk full")
    o = Overlay(root, on_place=fail)
    o.move(); settle(root); drag(root, o, (50, 150))
    assert "couldn't save" in o.answer.cget("text")


def test_second_screen_and_unplugged_screen(root, monkeypatch):
    # A second screen left of the main one, as Windows reports it.
    main, side = (0, 0, 800, 600), (-1000, -100, 1000, 700)
    monkeypatch.setattr(jarvis_overlay, "screen_at", lambda w, x, y: side if x < 0 else main)
    saved, asked = [], []
    o = Overlay(root, on_place=saved.append)
    o.move(); settle(root); drag(root, o, (-900, 50))
    assert saved[0][2:] == [-1000, -100] and 0 < saved[0][0] < 1
    monkeypatch.setattr(o.win, "geometry", asked.append)
    o.put()
    assert asked[-1].startswith("+-9")
    monkeypatch.setattr(jarvis_overlay, "screen_at", lambda w, x, y: main)
    o.put()
    x, y = (int(v) for v in asked[-1][1:].split("+"))
    assert 0 <= x < 800 and 0 <= y < 600


@pytest.mark.parametrize("bad", [None, "top", [1, 2], [0, 0, 0, "x"], [float("nan"), 0, 0, 0], [True, 0, 0, 0], {"x": 1}])
def test_damaged_place_is_ignored(bad): assert clean_place(bad) is None


def test_place_is_kept_on_the_screen(): assert clean_place([-3, 9.5, 0, 0]) == [0.0, 1.0, 0, 0]


@pytest.mark.skipif(sys.platform != "win32", reason="needs Windows")
def test_real_windows_mouse_drag(root):
    """The pop-up never takes the keyboard away from a game. This checks that Windows still lets the mouse drag it."""
    user32, saved = ctypes.WinDLL("user32"), []
    o = Overlay(root, on_place=saved.append)
    o.move(); settle(root, 0.5)
    x, y = at(o)
    screen = jarvis_overlay.screen_at(o.win, x, y)
    assert screen[2:] == (root.winfo_screenwidth(), root.winfo_screenheight())
    user32.SetCursorPos(x + 40, y + 20); settle(root, 0.2)
    user32.mouse_event(2, 0, 0, 0, 0); settle(root, 0.2)
    try:
        for step in range(1, 6):
            user32.SetCursorPos(x + 40 - 30 * step, y + 20 + 40 * step); settle(root, 0.1)
    finally:
        user32.mouse_event(4, 0, 0, 0, 0)
    settle(root, 0.3)
    assert saved and at(o) == (x - 150, y + 200)
