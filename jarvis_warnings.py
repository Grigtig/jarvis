"""Live game warnings, fed by the existing two-second monitor (no extra poller).

RTX 4060 Ti maximum GPU temperature: 90 C, NVIDIA's full specifications:
https://www.nvidia.com/en-us/geforce/graphics-cards/40-series/rtx-4060-4060ti/
82 C leaves an 8 C margin. This is a reminder, not a hardware safety system.
Menus, loading and changed caps cannot be identified perfectly from numbers alone.
"""
from collections import deque
import math
import statistics
import time

DEFAULT_HEAT = 82
COMMON_CAPS = (20, 24, 25, 30, 40, 45, 48, 50, 60, 72, 75, 90, 100, 120, 144, 165, 180, 240, 360)


def number(snap, key):
    value = snap.get(key)
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) else None


def limit(value):
    try:
        value = float(value)
        if math.isfinite(value) and 60 <= value <= 89:
            return round(value)
    except (ValueError, TypeError):
        pass
    raise ValueError("Choose a temperature from 60 to 89 degrees.")


def full(snap, used, total):
    a, b = number(snap, used), number(snap, total)
    return a is not None and b is not None and b > 0 and a / b >= .95


class Warnings:
    """feed(snapshot, foreground) returns one short warning or None; time is injectable."""
    def __init__(self, settings=None, clock=time.monotonic, changed=lambda state: None):
        self.clock, self.changed = clock, changed
        settings = settings or {}
        self.heat_on = bool(settings.get("warning_heat", True))
        self.fps_on = bool(settings.get("warning_fps", True))
        try:
            self.heat_limit = limit(settings.get("warning_heat_limit", DEFAULT_HEAT))
        except ValueError:
            self.heat_limit = DEFAULT_HEAT
        self.game = None
        self.last = None
        self.sent = {"heat": -1e9, "fps": -1e9}
        self.look = None
        self._reset(self.clock())

    def _reset(self, now):
        self.started = now
        self.history = deque()
        self.low = []
        self.hot = self.cool = None
        self.armed = True
        self.evidence = []

    def saw(self, look):
        self.look = (self.clock(), dict(look))

    def state(self):
        return {"heat": self.heat_on, "fps": self.fps_on, "limit": self.heat_limit}

    def _ready(self, kind, now):
        return now - self.sent[kind] >= (300 if kind == "heat" else 180) and now - max(self.sent.values()) >= 45

    def feed(self, snap, foreground=True):
        now = self.clock()
        game = (snap.get("game"), snap.get("game_exe")) if snap.get("game") else None
        if game != self.game or self.last is not None and now - self.last > 6:
            self._reset(now)
        self.game, self.last = game, now
        if not game:
            self._reset(now)
            return None
        heat = self._heat(snap, now)
        fps = self._fps(snap, now, foreground)
        kind, text = ("heat", heat) if heat else ("fps", fps)
        if text and self._ready(kind, now):
            self.sent[kind] = now
            if kind == "heat":
                self.armed = False
            return text
        return None

    def _heat(self, snap, now):
        temp = number(snap, "gpu_temp")
        if not self.heat_on or temp is None or not 0 < temp < 150:
            self.hot = self.cool = None
            return None
        if temp <= self.heat_limit - 5:
            self.cool = now if self.cool is None else self.cool
            if now - self.cool >= 10:
                self.armed = True
        else:
            self.cool = None
        if temp < self.heat_limit:
            self.hot = None
        else:
            self.hot = now if self.hot is None else self.hot
            if self.armed and now - self.hot >= 20:
                return f"Your graphics card has stayed hot at {temp:.0f} degrees; check its airflow."
        return None

    def _fps(self, snap, now, foreground):
        fps = number(snap, "fps")
        blocked = self.look and now - self.look[0] <= 20 and self.look[1].get("game") == snap.get("game") and \
            self.look[1].get("moment") in ("menu", "loading", "not a game")
        if not self.fps_on or not foreground or blocked or fps is None or not 0 < fps <= 1000:
            self.low = []
            self.history.clear()  # rebuild a normal after returning to the game
            return None
        while self.history and now - self.history[0][0] > 60:
            self.history.popleft()
        usual = statistics.median(x[1] for x in self.history) if len(self.history) >= 10 else None
        if now - self.started < 60 or usual is None or fps > usual * .65 or usual - fps < 15:
            self.low = []
            self.history.append((now, fps, number(snap, "gpu"), number(snap, "cpu")))
            return None
        self.low.append((now, fps))
        values = [x[1] for x in self.low]
        average = statistics.mean(values)
        flat = max(values) - min(values) <= max(2, average * .04)
        cap = flat and any(abs(average - c) <= max(1, c * .02) for c in COMMON_CAPS)
        gpu, cpu, ram = (number(snap, k) for k in ("gpu", "cpu", "ram"))
        old_gpu = [x[2] for x in self.history if x[2] is not None]
        old_cpu = [x[3] for x in self.history if x[3] is not None]
        busy_gpu = gpu is not None and (gpu >= 92 or old_gpu and gpu >= max(60, statistics.median(old_gpu) - 5))
        busy_cpu = cpu is not None and (cpu >= 92 or old_cpu and cpu >= max(45, statistics.median(old_cpu) - 5))
        pressure = full(snap, "gpu_mem_used", "gpu_mem_total") or ram is not None and ram >= 95
        jagged = max(values) - min(values) >= max(10, average * .25)
        missing = gpu is None or cpu is None
        evidence = bool(busy_gpu or busy_cpu or pressure or jagged or missing)
        self.evidence.append((now, evidence))
        self.evidence = [x for x in self.evidence if now - x[0] <= 8]
        if now - self.low[0][0] < 8:
            return None
        # A new flat cap is not a slowdown. Low-load menus/loading normally fail this gate too.
        if cap or not (busy_gpu or busy_cpu or pressure or jagged or missing):
            if now - self.low[0][0] >= 16:
                self.history.clear()
                self.low = []
            return None
        if missing and now - self.low[0][0] < 16:
            return None
        # Require sustained load evidence, not just a single busy sample at the end.
        if not missing and not jagged and (len(self.evidence) < 5 or not all(x[1] for x in self.evidence)):
            return None
        self.low = []
        return self._drop_message(snap)

    def _drop_message(self, snap):
        if full(snap, "gpu_mem_used", "gpu_mem_total"):
            return "Your frame rate dropped and graphics memory is nearly full; try lower texture detail."
        cpu, temp, ram = (number(snap, k) for k in ("cpu", "gpu_temp", "ram"))
        if temp is not None and temp >= self.heat_limit:
            return "Your frame rate dropped and your graphics card is hot; check its airflow."
        if cpu is not None and cpu >= 95:
            return "Your frame rate dropped and your processor is near its limit; try lower crowd detail."
        if ram is not None and ram >= 95:
            return "Your frame rate dropped and memory is nearly full; consider closing unused apps."
        return "Your frame rate has dropped sharply."

    def deliver(self, engine, snap):
        import jarvis_vision
        try:
            foreground = bool(snap.get("game_exe")) and jarvis_vision.in_front(snap["game_exe"])
        except Exception:
            foreground = False
        text = self.feed(snap, foreground)
        if not text:
            return
        # Show it now. Speak once he is free, or drop the speech after 10 seconds because it is out of date.
        print("JARVIS: " + text)
        if engine.overlay_enabled:
            engine.show_overlay("answer", text)
            engine.after(8000, lambda: not engine.is_busy() and engine.fade_overlay())
        self._speak(engine, text)

    def _speak(self, engine, text, tries=5):
        import jarvis
        if engine.muted:
            return
        if not engine.is_busy() and not engine.listen_pending and not jarvis.question():
            engine.run(lambda: jarvis.speak(text))
        elif tries:
            engine.after(2000, lambda: self._speak(engine, text, tries - 1))

    def configure(self, kind, value):
        import jarvis
        if kind == "limit":
            self.heat_limit = limit(value)
            jarvis.save_setting("warning_heat_limit", self.heat_limit)
        elif kind in ("heat", "fps"):
            setattr(self, kind + "_on", bool(value))
            jarvis.save_setting("warning_" + kind, bool(value))
        else:
            raise ValueError("Unknown warning setting.")
        self._reset(self.clock())
        self.changed(self.state())
        return self.state()

    def handle(self, text, snap):
        c = text.lower().strip(" .!?")
        if c in ("turn warnings off", "turn warnings on"):
            on = c.endswith("on")
            self.configure("heat", on)
            self.configure("fps", on)
            reply = "Game warnings are " + ("on." if on else "off.")
            return reply, reply
        if c == "how hot is my graphics card":
            temp = number(snap, "gpu_temp")
            reply = f"Your graphics card is at {temp:.0f} degrees." if temp is not None else "I can't read your graphics card temperature right now."
            return reply, reply
        return None
