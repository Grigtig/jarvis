"""What makes JARVIS feel present: he rests while you are away, notices when you come back, greets you with
what he remembers, and tells you honestly how he is.

He only asks Windows WHEN the mouse or keyboard was last used, never what was typed or where you clicked.
Nothing here goes online or uses the AI. Fed by the existing two-second monitor.
"""
import datetime
import re
import sys

REST_AFTER = 5 * 60      # no mouse or keyboard for this long: the orb rests
GREET_AFTER = 20 * 60    # away for this long: he says hello again
LATE_PLAY = 60 * 60      # playing this long, after midnight: one remark that night
HOW_ARE_YOU = re.compile(r"(?:hey |hi |hello )?(?:jarvis,? )?how(?: are|'re) you(?: doing| feeling)?(?: today| tonight)?(?:,? jarvis)?")


def last_input():
    """(now, when the mouse or keyboard was last used) in seconds on a clock that also runs while the PC sleeps."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes as w

    class Info(ctypes.Structure):
        _fields_ = [("size", w.UINT), ("tick", w.DWORD)]
    kernel = ctypes.WinDLL("kernel32")
    kernel.GetTickCount64.restype = ctypes.c_ulonglong
    info = Info(ctypes.sizeof(Info), 0)
    if not ctypes.WinDLL("user32").GetLastInputInfo(ctypes.byref(info)):
        return None
    now = kernel.GetTickCount64()
    ago = (now - info.tick) & 0xFFFFFFFF   # Windows gives only 32 bits, which start again after 49 days
    ago = 0 if ago > 0x80000000 else ago   # used between the two calls
    return now / 1000, (now - ago) / 1000


def locked():
    """Whether the Windows lock screen is showing. He waits until you are really back."""
    import jarvis_vision
    try:
        return sys.platform == "win32" and (jarvis_vision.in_front("LockApp.exe") or jarvis_vision.in_front("LogonUI.exe"))
    except Exception:
        return False


def part_of_day(when):
    return "morning" if 5 <= when.hour < 12 else "afternoon" if 12 <= when.hour < 18 else "evening"


def spoken_time(seconds):
    minutes = max(1, round(seconds / 60))
    if minutes < 55:
        return f"{minutes} minute" + ("s" if minutes != 1 else "")
    halves = round(minutes / 30)
    if halves == 2:
        return "an hour"
    if halves == 3:
        return "an hour and a half"
    if halves < 10 and halves % 2:
        return f"{halves // 2} and a half hours"
    hours = round(minutes / 60)
    if hours < 48:
        return f"{hours} hours"
    return f"{round(hours / 24)} days"


class Presence:
    """feed(snapshot) returns something to say, or None. Clocks and readings can be replaced in tests."""

    def __init__(self, settings=None, read=last_input, today=datetime.datetime.now, is_locked=locked, changed=lambda mood: None):
        settings = settings or {}
        self.greetings = bool(settings.get("greetings", True))
        self.living = bool(settings.get("living_orb", True))
        self.read, self.today, self.is_locked, self.changed = read, today, is_locked, changed
        self.mood = "awake"          # awake, resting or hot: how the orb looks
        self.used = None             # when the mouse or keyboard was last used
        self.left = None             # he came back: when he had gone
        self.game = self.since = None
        self.played = None           # when a game was last running
        self.late_night = None       # the night the late remark was made

    # ------------------------------------------------------------ what he notices
    def feed(self, snap, heat_limit=82):
        reading = self.read()
        game = snap.get("game")
        if not reading:
            self._show("awake", snap, heat_limit)
            return None
        now, used = reading
        if game:
            # A controller doesn't count as mouse or keyboard, so nobody is "away" while a game runs.
            if game != self.game:
                self.since = now
            self.played, self.left = now, None
        self.game = game
        if self.used is not None and used > self.used + .5 and not game:
            gone = max(self.used, self.played or 0)
            if used - gone >= GREET_AFTER and self.left is None:
                self.left = gone
        self.used = used
        quiet = now - max(used, self.played or 0)
        self._show("resting" if quiet >= REST_AFTER and not game else "awake", snap, heat_limit)
        if self.left is not None and not self.is_locked():
            left, self.left = self.left, None
            return self._welcome(now - left) if self.greetings else None
        return self._late(now) if game and self.greetings else None

    def _show(self, mood, snap, heat_limit):
        temp = snap.get("gpu_temp")
        if mood == "awake" and isinstance(temp, (int, float)) and temp >= heat_limit - (4 if self.mood == "hot" else 0):
            mood = "hot"
        mood = mood if self.living else "awake"
        if mood != self.mood:
            self.mood = mood
            self.changed(mood)

    # ------------------------------------------------------------ what he says
    def _welcome(self, seconds):
        now = self.today()
        new_day = (now - datetime.timedelta(seconds=seconds)).date() != now.date() and now.hour >= 5
        if new_day:
            return " ".join(x for x in (f"Good {part_of_day(now)}, and welcome back.", self._remembers()) if x)
        return f"Welcome back. It's been {spoken_time(seconds)}."

    def _late(self, now):
        when = self.today()
        if when.hour >= 5 or now - self.since < LATE_PLAY or self.late_night == when.date():
            return None
        self.late_night = when.date()
        clock = when.strftime("%I:%M %p").lstrip("0")
        return f"It's {clock}, and you've been playing {self.game} for {spoken_time(now - self.since)}. I'll still be here tomorrow."

    def _remembers(self):
        """The last game and its goal, from his own notes on this PC."""
        import jarvis_games
        import jarvis_sessions
        try:
            # Older versions saved apps like Wallpaper Engine as games, so skip those, and anything only opened briefly.
            rows = jarvis_sessions._query("SELECT game, ended - started FROM game_sessions WHERE ended - started >= 300 ORDER BY ended DESC LIMIT 30")
            game, length = next((r for r in rows if not jarvis_games.is_tool(r[0])), (None, 0))
            if not game:
                return ""
            goal = jarvis_sessions.notes(game, "goal", 1)
            text = f"Last time you played {game} for {spoken_time(length)}."
            return text + (f" Your goal there: {goal[0][0].rstrip('.')}." if goal else "")
        except Exception:
            return ""  # a greeting is never worth an error

    def hello(self, version, seen_day=None):
        """The first words after opening. The first time each day he also remembers your last game."""
        ready = f"Systems online. JARVIS {version} is ready."
        if not self.greetings:
            return ready
        now = self.today()
        memory = self._remembers() if seen_day != now.date().isoformat() else ""
        return " ".join(x for x in (f"Good {part_of_day(now)}.", ready, memory) if x)

    def how_are_you(self, snap, heat_limit=82):
        """True readings only: he has no feelings to invent."""
        def number(key):
            v = snap.get(key)
            return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None
        temp, ram, cpu = number("gpu_temp"), number("ram"), number("cpu")
        trouble = []
        if temp is not None and temp >= heat_limit:
            trouble.append(f"your graphics card is at {temp:.0f} degrees")
        if ram is not None and ram >= 90:
            trouble.append(f"your memory is {ram:.0f} percent full")
        if cpu is not None and cpu >= 95:
            trouble.append("your processor is at its limit")
        if trouble:
            return "Feeling the strain a little: " + " and ".join(trouble) + "."
        facts = [f"your graphics card is at {temp:.0f} degrees"] if temp is not None else []
        if ram is not None:
            facts.append(f"your memory is {ram:.0f} percent full")
        return "Very well, thank you" + (": " + " and ".join(facts) if facts else "") + "."

    def handle(self, text, snap, heat_limit=82):
        c = text.lower().replace("\u2019", "'").strip(" .!?")
        if HOW_ARE_YOU.fullmatch(c):
            reply = self.how_are_you(snap, heat_limit)
        elif c in ("turn greetings off", "turn greetings on"):
            self.configure("greetings", c.endswith("on"))
            reply = "Greetings are " + ("on." if self.greetings else "off.")
        else:
            return None
        return reply, reply

    # ------------------------------------------------------------ settings and delivery
    def configure(self, name, on):
        import jarvis
        setattr(self, {"greetings": "greetings", "living_orb": "living"}[name], bool(on))
        jarvis.save_setting(name, bool(on))
        if name == "living_orb" and not on and self.mood != "awake":
            self.mood = "awake"
            self.changed("awake")
        return bool(on)

    def deliver(self, engine, snap):
        text = self.feed(snap, engine.warnings.heat_limit)
        if not text:
            return
        print("JARVIS: " + text)
        if snap.get("game") and engine.overlay_enabled:
            engine.show_overlay("answer", text)
            engine.after(8000, lambda: not engine.is_busy() and engine.fade_overlay())
        engine.warnings._speak(engine, text)  # waits up to 10 seconds for a quiet moment, and respects Mute
