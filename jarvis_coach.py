"""Live Coach: looks at the game by himself and speaks only when it is worth it.

He watches cheaply (is the picture changing?) and asks the AI only when a look is due. A look is due
sooner in a fight than in a menu, and never so often that looking takes more than a quarter of the time.
"""
import difflib
import threading
import time

import jarvis_ai
import jarvis_sessions
import jarvis_v3
import jarvis_vision

EVERY = {"action": 12, "quiet": 30, "menu": 60, "loading": 20, "not a game": 60}  # seconds between looks
TICK = 5                 # seconds between cheap checks
REST = 3                 # after a look that took n seconds, wait at least 3n
SPEAK_GAP = {"action": 15}  # seconds between two pieces of advice; 40 outside a fight
STILL, BUSY = 3, 28      # picture change from 0 to 255: nothing happened / a lot is happening
GIVE_UP = ("no_model", "no_vision", "cloud", "not_chat")


def _small(image):
    return image.convert("L").resize((32, 18)).tobytes()


def change(a, b):
    """How different two small pictures are, 0 to 255."""
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


class Coach:
    """`say(advice)` returns False when JARVIS was busy. `tell(text)` writes a line in the conversation."""

    def __init__(self, say=lambda text: True, tell=print, busy=lambda: False, changed=lambda: None, clock=time.monotonic):
        self.say, self.tell, self.busy, self.changed, self.clock = say, tell, busy, changed, clock
        self.on, self.state = False, "off"
        self.stop = threading.Event()
        self.reset()

    def reset(self):
        self.moment, self.took, self.slow = "quiet", 0, 1
        self.looked, self.spoke = -1e9, -1e9
        self.seen = self.before = None
        self.said, self.calm_fps, self.warned = [], [], ""

    def set(self, on):
        on = bool(on)
        if on == self.on:
            return
        self.on = on
        self.stop.set()
        if on:
            self.reset()
            self.stop = threading.Event()
            threading.Thread(target=self._run, args=(self.stop,), name="JarvisCoach", daemon=True).start()
        self._state("waiting for a game" if on else "off")

    def _state(self, text):
        if text != self.state:
            self.state = text
            self.changed()

    def _run(self, stop):
        while not stop.is_set():
            try:
                pause = self.step(stop)
            except Exception as e:
                self._problem(f"Live Coach had a problem: {e}")
                pause = 60
            stop.wait(pause)

    def _problem(self, text):
        if text != self.warned:
            self.warned = text
            self.tell(f"({text})")

    def gap(self):
        """Seconds to leave between looks right now."""
        return max(EVERY[self.moment], REST * self.took) * self.slow

    def step(self, stop=None):
        """One check. Returns how long to wait until the next one."""
        snap = jarvis_v3.latest()
        if not snap.get("game"):
            self._state("waiting for a game")
            return TICK
        if not jarvis_vision.in_front(snap["game_exe"]):
            self._state("paused, your game isn't in front")
            return TICK
        self._state(f"watching {snap['game']}")
        if self.busy():
            return 2
        fps = snap.get("fps")
        since = self.clock() - self.looked
        if since < max(EVERY["action"], REST * self.took) * self.slow - TICK:
            if fps:
                self.calm_fps = (self.calm_fps + [fps])[-6:]
            return TICK  # nothing could be due yet, so don't even take a picture
        try:
            image = jarvis_vision.capture(snap["game_exe"])
        except jarvis_vision.CantSee as e:
            self._problem(str(e))
            return 20
        small = _small(image)
        moving = self.before is not None and change(small, self.before) >= BUSY
        still = self.seen is not None and change(small, self.seen) < STILL
        self.before = small
        early = moving and since >= max(EVERY["action"], REST * self.took) * self.slow
        if still or not (early or since >= self.gap()):
            return TICK
        return self._look(image, small, snap, stop)

    def _look(self, image, small, snap, stop):
        usual = sum(self.calm_fps) / len(self.calm_fps) if len(self.calm_fps) >= 3 else None
        started = self.clock()
        try:
            found = jarvis_vision.look(live=True, image=image, context=self._context())
        except jarvis_ai.AIError as e:
            self.looked = self.clock()
            if e.kind in GIVE_UP:
                self.tell(f"(Live Coach is off. {e})")
                self.set(False)
            else:
                self._problem(str(e))
            return 60
        self.warned = ""
        self.looked, self.took, self.seen, self.moment = self.clock(), self.clock() - started, small, found["moment"]
        during = jarvis_v3.latest().get("fps")
        if usual and during:  # looking must not cost you frames: back off, and recover slowly
            self.slow = min(4, self.slow * 2) if during < 0.8 * usual else max(1, self.slow / 1.5)
        jarvis_sessions.saw(found)
        if stop is not None and stop.is_set():
            return 0  # switched off while looking
        advice = found["advice"]
        if found["worth_saying"] and advice and self._new(advice) and not self.busy() and \
                self.clock() - self.spoke >= SPEAK_GAP.get(self.moment, 40) and self.say(advice):
            self.spoke = self.clock()
            self.said = (self.said + [advice])[-6:]
        return TICK

    def _context(self):
        text = jarvis_sessions.context()
        if self.said:
            text += " You already said: " + " / ".join(self.said[-3:]) + ". Don't repeat it."
        return text

    def _new(self, advice):
        return all(difflib.SequenceMatcher(None, advice.lower(), old.lower()).ratio() < 0.6 for old in self.said)


COACH = Coach()  # the window fills in say, tell, busy and changed


def handle(c, original):
    m = _command(c)
    if not m:
        return None
    if m == "status":
        text = f"Live Coach is {COACH.state}."
    else:
        COACH.set(m == "on")
        text = ("Live Coach is on. I'll watch your game and speak up when it's worth it." if COACH.on else "Live Coach is off.")
    return text, text


def _command(c):
    c = c.strip(" .!?")
    if c in ("live coach", "live coach on", "turn on live coach", "turn live coach on", "start live coach", "start coaching",
             "enable live coach", "watch my game and coach me"):
        return "on"
    if c in ("live coach off", "turn off live coach", "turn live coach off", "stop live coach", "stop coaching",
             "disable live coach", "stop watching"):
        return "off"
    return "status" if c in ("live coach status", "is live coach on") else None
