"""Reminders and timers: what can be said, and that a reminder is never lost."""
import queue
import time
import types

import pytest

import jarvis
import jarvis_engine
import jarvis_extras as x


@pytest.fixture
def timers(monkeypatch):
    started = []
    monkeypatch.setattr(x, "start_timer", lambda seconds, label: started.append((seconds, label)))
    return started


@pytest.mark.parametrize("text, seconds, label", [
    ("remind me in 1 minute to stretch", 60, "Reminder: stretch"),
    ("Remind me to stretch in 1 minute.", 60, "Reminder: stretch"),
    ("Set a reminder for 5 minutes.", 300, "Reminder, sir. Your time is up."),
    ("Set a reminder in 5 minutes to drink water", 300, "Reminder: drink water"),
    ("In 5 minutes, remind me to stretch.", 300, "Reminder: stretch"),
    ("Set an alarm for 10 minutes.", 600, "Reminder, sir. Your time is up."),
    ("Wake me up in 20 minutes.", 1200, "Reminder, sir. Your time is up."),
    ("remind me in ten minutes to check the oven", 600, "Reminder: check the oven"),
    ("Remind me about the oven in 15 minutes", 900, "Reminder: the oven"),
    ("Set a timer for 90 seconds", 90, "Your timer is done."),
])
def test_ways_to_ask_for_a_reminder(timers, text, seconds, label):
    """These went to the AI, which answered but never set anything."""
    shown, spoken = jarvis.handle(text)
    assert timers == [(seconds, label)] and ("remind" in spoken.lower() or "timer" in spoken.lower())


def test_reminder_at_a_clock_time(timers):
    shown, spoken = jarvis.handle("Remind me at 5 pm to stretch")
    assert "5:00 PM" in spoken and timers[0][1] == "Reminder: stretch" and 0 < timers[0][0] <= 86400


@pytest.mark.parametrize("text", ["11 pm", "11:00 pm", "23:00"])
def test_seconds_until_a_clock_time(text):
    now = time.localtime()
    left = 23 * 3600 - (now.tm_hour * 3600 + now.tm_min * 60 + now.tm_sec)
    assert x.seconds_until(text) == (left if left > 0 else left + 86400)


def test_ordinary_talk_is_not_a_reminder():
    assert x.parse_reminder("what did you remind me about") is None
    assert x.seconds_until("13 pm") == 0


def test_a_real_timer_fires_an_alert(monkeypatch):
    fired = []
    monkeypatch.setattr(x, "ALERT", lambda text, speak=True: fired.append((text, speak)))
    x.start_timer(0.05, "Reminder: stretch")
    deadline = time.monotonic() + 3
    while not fired and time.monotonic() < deadline:
        time.sleep(0.02)
    assert fired == [("Reminder: stretch", True)] and not x.TIMERS


@pytest.fixture
def engine(monkeypatch):
    e = jarvis_engine.Engine.__new__(jarvis_engine.Engine)
    e.busy, e.thinking, e.listen_pending, e.waiting_answer = True, False, False, None
    e.waiting_report, e.waiting_alerts, e.overlay_enabled, e.q = None, [], True, queue.Queue()
    e.said, e.overlays = [], []
    e.show_alert = e.show_busy = e.fade_overlay = lambda: None
    e.show_overlay = lambda state, text: e.overlays.append(text)
    e.run = lambda job: job()
    monkeypatch.setattr(jarvis, "say", lambda text: e.said.append(text))
    return e


def test_a_reminder_that_comes_while_busy_is_said_afterwards(engine):
    """Reminders were dropped when JARVIS was talking, listening or thinking at that moment."""
    engine.dispatch(("alert", "Reminder: stretch", True))
    assert engine.said == [] and engine.overlays == ["Reminder: stretch"]
    engine.dispatch(("idle",))
    assert engine.said == ["Reminder: stretch"]


def test_a_reminder_is_said_at_once_when_free(engine):
    engine.busy = False
    engine.dispatch(("alert", "Reminder: stretch", True))
    assert engine.said == ["Reminder: stretch"]


def test_the_last_time_in_a_reminder_is_the_time(timers):
    shown, spoken = jarvis.handle("Remind me to get ready for my 30 minute run at 5 pm")
    assert timers[0][1] == "Reminder: get ready for my 30 minute run" and "5:00 PM" in spoken



def test_words_after_the_time_are_kept_out_of_it(timers):
    shown, spoken = jarvis.handle("Remind me to call Mom in 10 minutes at the office.")
    assert timers == [(600, "Reminder: call mom")] and "10 minutes" in spoken


def test_tomorrow_is_a_day_later():
    assert 86400 < x.seconds_until("11:59 pm tomorrow") <= 2 * 86400


def test_a_task_ending_in_a_preposition_keeps_it(timers):
    shown, spoken = jarvis.handle("Remind me to check in at 5 pm")
    assert timers[0][1] == "Reminder: check in" and "5:00 PM" in spoken


def test_a_duration_inside_the_task_is_not_the_time(timers):
    shown, spoken = jarvis.handle("Remind me to get ready for my 30 minute run at breakfast")
    assert not timers and spoken == "When should I remind you?"


@pytest.mark.parametrize("text, seconds", [("Remind me to stretch in about 10 minutes", 600), ("Remind me to stretch at around 11:59 pm", None)])
def test_about_and_around_a_time(timers, text, seconds):
    jarvis.handle(text)
    assert timers and timers[0][1] == "Reminder: stretch" and (seconds is None or timers[0][0] == seconds)


def test_a_number_that_is_not_a_time_is_not_the_time(timers):
    shown, spoken = jarvis.handle("Remind me to cook for about a dozen guests staying 2 hours")
    assert not timers and spoken == "When should I remind you?"


@pytest.mark.parametrize("text", ["Remind me to stretch at 5 p.m.", "Remind me to stretch at 5 a.m."])
def test_dotted_am_pm(timers, text):
    jarvis.handle(text)
    assert timers and timers[0][1] == "Reminder: stretch"
