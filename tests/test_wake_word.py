"""Runs the real "Hey Jarvis" model on recorded speech. Only the microphone is replaced."""
import sys
import threading
import time
import types
import wave
from pathlib import Path

import numpy as np
import pytest

import jarvis_v3

HERE = Path(__file__).parent


def speech(name):
    with wave.open(str(HERE / f"{name}.wav")) as w:
        audio = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    gap = np.zeros(16000, np.int16)
    audio = np.concatenate([gap, audio, gap])
    return [audio[i:i + 1280].reshape(-1, 1) for i in range(0, len(audio) - 1280, 1280)]


class FakeMic:
    """Stands in for sounddevice. Plays queued speech, silence otherwise."""
    def __init__(self, monkeypatch):
        self.play, self.opened, self.fail_opens, self.devices, self.dead = [], 0, 0, [], False
        mic = self
        names = ["Headset", "Speakers", "Webcam"]

        class InputStream:
            def __init__(self, callback, device=None, **kw):
                self.cb, self.end = callback, threading.Event()
                mic.devices.append(device)

            def __enter__(self):
                mic.opened += 1
                if mic.opened <= mic.fail_opens:
                    raise OSError("device busy")
                threading.Thread(target=self.feed, daemon=True).start()
                return self

            def feed(self):
                while not self.end.is_set():
                    if not mic.dead:
                        block = mic.play.pop(0) if mic.play else np.zeros((1280, 1), np.int16)
                        self.cb(block, 1280, None, None)
                    time.sleep(0.01)

            def __exit__(self, *a):
                self.end.set()

        monkeypatch.setitem(sys.modules, "sounddevice", types.SimpleNamespace(
            InputStream=InputStream, default=types.SimpleNamespace(hostapi=0),
            query_hostapis=lambda _i: {"devices": [0, 1, 2]},
            query_devices=lambda i: {"name": names[i], "max_input_channels": 0 if i == 1 else 1}))


def wait(cond, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture(scope="session", autouse=True)
def warm():
    jarvis_v3.load_wake_model()  # the first import is slow; keep it out of the timed waits


@pytest.fixture
def rig(monkeypatch):
    mic = FakeMic(monkeypatch)
    r = types.SimpleNamespace(mic=mic, wakes=[], status=[], muted=threading.Event(), listener=None)

    def start(**kw):
        r.listener = jarvis_v3.WakeWordListener(
            lambda: r.wakes.append(1), lambda s, m: r.status.append((s, m)), is_muted=r.muted.is_set, **kw)
        r.listener.retry_delay = 0.05
        r.listener.COOLDOWN = 0.3
        r.listener.start()
        return r.listener
    r.start = start
    yield r
    if r.listener:
        r.listener.stop()


def ready(r):
    return wait(lambda: any(s == "ready" for s, _ in r.status))


def test_wakes_on_hey_jarvis_every_time(rig):
    rig.start()
    assert ready(rig)
    for n in (1, 2, 3):  # 4.0 stopped listening after the first one
        rig.mic.play.extend(speech("hey_jarvis"))
        assert wait(lambda: len(rig.wakes) == n)
        assert wait(lambda: not rig.mic.play)
        time.sleep(0.4)
        assert len(rig.wakes) == n


def test_ignores_other_speech(rig):
    rig.start()
    assert ready(rig)
    rig.mic.play.extend(speech("other_speech"))
    assert wait(lambda: not rig.mic.play)
    time.sleep(0.3)
    assert rig.wakes == []


def test_does_not_hear_itself_then_works_again(rig):
    rig.start()
    assert ready(rig)
    rig.muted.set()
    rig.mic.play.extend(speech("hey_jarvis"))
    assert wait(lambda: not rig.mic.play)
    rig.muted.clear()
    time.sleep(0.7)
    assert rig.wakes == []
    rig.mic.play.extend(speech("hey_jarvis"))
    assert wait(lambda: len(rig.wakes) == 1)


def test_recovers_when_the_microphone_fails(rig):
    rig.mic.fail_opens = 2
    rig.start()
    assert ready(rig)
    assert any(s == "error" and "device busy" in m for s, m in rig.status)
    rig.mic.play.extend(speech("hey_jarvis"))
    assert wait(lambda: rig.wakes)


def test_notices_a_silent_dead_microphone(rig):
    lis = rig.start()
    lis.SILENT_STREAM = 0.2
    assert ready(rig)
    rig.mic.dead = True
    assert wait(lambda: any("no sound" in m for _, m in rig.status))
    rig.mic.dead = False
    rig.mic.play.extend(speech("hey_jarvis"))
    assert wait(lambda: rig.wakes)


def test_missing_model_is_reported(rig, monkeypatch, tmp_path):
    monkeypatch.setattr(jarvis_v3, "model_dir", lambda: str(tmp_path))
    rig.start()
    assert wait(lambda: any(s == "error" for s, _ in rig.status))
    assert "hey_jarvis_v0.1.onnx" in rig.status[-1][1]


def test_microphone_choice(rig):
    assert jarvis_v3.list_microphones() == ["Headset", "Webcam"]
    rig.start(microphone="Webcam")
    assert ready(rig)
    assert rig.mic.devices == [2]


def test_unknown_microphone_falls_back_and_says_so(rig):
    rig.start(microphone="Old USB mic")
    assert ready(rig)
    assert rig.mic.devices == [None]
    assert "Old USB mic" in rig.status[-1][1]
