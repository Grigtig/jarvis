"""What JARVIS knows about each game: how a session ran, your goal, your notes and what he last saw.

Everything is kept in %APPDATA%\\JARVIS\\memory.sqlite3 on this PC.
"""
import json
import re
import threading
import time

import jarvis4_core as j4
import jarvis_v3

SHORTEST = 5 * 60        # seconds; a shorter run gets no spoken report
GONE = 3                 # readings without the game before the session has ended
KEEP_SEEN = 12           # looks remembered per game
_LOCK = threading.Lock()
_ready = set()


def _db():
    con = j4._connect()
    if str(j4.DB_PATH) not in _ready:
        with con:
            con.execute("CREATE TABLE IF NOT EXISTS game_notes (id INTEGER PRIMARY KEY, game TEXT NOT NULL, kind TEXT NOT NULL, "
                        "text TEXT NOT NULL, created REAL NOT NULL)")
            con.execute("CREATE TABLE IF NOT EXISTS game_sessions (id INTEGER PRIMARY KEY, game TEXT NOT NULL, started REAL NOT NULL, "
                        "ended REAL NOT NULL, facts TEXT NOT NULL)")
        _ready.add(str(j4.DB_PATH))
    return con


def _query(sql, *args):
    con = _db()
    try:
        with con:
            return con.execute(sql, args).fetchall()
    finally:
        con.close()


# ---------------------------------------------------------------- memory for each game
def add(game, kind, text):
    """kind is goal, note or seen. A game has one goal at a time."""
    text = re.sub(r"\s+", " ", text).strip()[:400]
    if kind == "goal":
        _query("DELETE FROM game_notes WHERE game=? AND kind='goal'", game)
    _query("INSERT INTO game_notes(game, kind, text, created) VALUES(?,?,?,?)", game, kind, text, time.time())
    if kind == "seen":
        _query("DELETE FROM game_notes WHERE game=? AND kind='seen' AND id NOT IN (SELECT id FROM game_notes "
               "WHERE game=? AND kind='seen' ORDER BY id DESC LIMIT ?)", game, game, KEEP_SEEN)


def notes(game, kind, limit=5):
    """Newest first, as (text, when)."""
    return _query("SELECT text, created FROM game_notes WHERE game=? AND kind=? ORDER BY id DESC LIMIT ?", game, kind, limit)


def saw(look):
    """Remembers what a look found, but only for a real game."""
    if look.get("game") and look["moment"] not in ("not a game", "loading") and look["seen"]:
        add(look["game"], "seen", look["seen"])


def last_session(game=None):
    rows = _query("SELECT game, started, ended, facts FROM game_sessions " + ("WHERE game=? " if game else "") +
                  "ORDER BY ended DESC LIMIT 1", *([game] if game else []))
    return None if not rows else {"game": rows[0][0], "started": rows[0][1], "ended": rows[0][2], **json.loads(rows[0][3])}


def known_games():
    return [r[0] for r in _query("SELECT game FROM game_notes UNION SELECT game FROM game_sessions")]


def this_game(named=""):
    """The game a command is about: the one named, else the one running, else the last one played."""
    named = named.strip(" ?.!").lower()
    if named:
        running = jarvis_v3.current_game()
        for game in ([running] if running else []) + known_games():
            if game.lower() == named or len(named) > 3 and named in game.lower():
                return game
        return named.title()
    running = jarvis_v3.current_game()
    if running:
        return running
    last = last_session()
    return last["game"] if last else None


def context(game=None):
    """The goal and latest notes, for the AI."""
    game = game or jarvis_v3.current_game()
    if not game:
        return ""
    goal, note = notes(game, "goal", 1), notes(game, "note", 3)
    parts = [f"The user's goal in {game}: {goal[0][0]}."] if goal else []
    if note:
        parts.append(f"The user's notes about {game}: " + "; ".join(t for t, _ in note) + ".")
    return " ".join(parts)


def ago(when):
    days = (time.time() - when) / 86400
    if days < 1 / 24:
        return f"{max(1, round(days * 1440))} minutes ago" if days * 1440 >= 1.5 else "just now"
    if days < 1:
        hours = round(days * 24)
        return "an hour ago" if hours == 1 else f"{hours} hours ago"
    return "yesterday" if days < 2 else f"{int(days)} days ago"


def length(seconds):
    minutes = max(1, round(seconds / 60))
    hours, rest = divmod(minutes, 60)
    text = [f"{hours} hour{'s' * (hours != 1)}"] if hours else []
    if rest:
        text.append(f"{rest} minute{'s' * (rest != 1)}")
    return " and ".join(text)


def _sentence(text):
    text = text.strip()
    return text if text[-1:] in ".!?" else text + "."


def where_was_i(game):
    if not game:
        return "I haven't seen you play anything yet. Start a game while I'm running and I'll keep track."
    goal, note, seen, last = notes(game, "goal", 1), notes(game, "note", 2), notes(game, "seen", 1), last_session(game)
    parts = []
    if last:
        parts.append(f"You last played {game} {ago(last['ended'])}, for {length(last['ended'] - last['started'])}.")
    if goal:
        parts.append(f"Your goal: {_sentence(goal[0][0])}")
    if note:
        parts.append("You told me: " + " ".join(_sentence(t) for t, _ in reversed(note)))
    if seen:
        parts.append(f"The last thing I saw, {ago(seen[0][1])}: {_sentence(seen[0][0])}")
    if not goal and not note and not seen:
        parts.append(f"I have no goal or notes for {game} yet. Say \"my goal is\" and then what you're aiming for.")
    return " ".join(parts)


# ---------------------------------------------------------------- how a session ran
def _busiest(game_exe):
    """The program using the most memory besides the game, as (name, GB)."""
    import psutil
    use = {}
    for p in psutil.process_iter(["name", "memory_info"]):
        name, memory = p.info["name"] or "", p.info["memory_info"]
        if memory and name.lower() not in ((game_exe or "").lower(), "memcompression", "system", "registry"):
            use[name] = use.get(name, 0) + memory.rss
    name, size = max(use.items(), key=lambda x: x[1], default=("", 0))
    return re.sub(r"\.exe$", "", name, flags=re.I), size / 2 ** 30


class Tracker:
    """Fed every reading of the PC monitor. Calls on_end(facts) when a game closes."""

    def __init__(self, on_end=lambda session: None, clock=time.time):
        self.on_end, self.clock, self.now, self.missing = on_end, clock, None, 0

    def feed(self, snap):
        game = snap.get("game")
        if self.now and game == self.now["game"]:
            self.missing = 0
        elif self.now:
            self.missing += 1
            if self.missing < GONE:  # a restart or one missed reading is not the end
                return
            self.finish()
        if not game:
            return
        if not self.now:
            self.missing = 0
            self.now = {"game": game, "started": self.clock(), "ended": self.clock(), "rows": [], "id": None,
                        "saved": self.clock(), "heavy": None, "heavy_at": 0}
        s, t = self.now, self.clock()
        s["ended"] = t
        pct = lambda a, b: 100 * a / b if a is not None and b else None
        s["rows"].append((snap.get("fps"), snap.get("cpu"), snap.get("gpu"), snap.get("ram"), snap.get("gpu_temp"),
                          pct(snap.get("gpu_mem_used"), snap.get("gpu_mem_total"))))
        if (snap.get("ram") or 0) >= 85 and t - s["heavy_at"] > 60:
            s["heavy_at"] = t
            try:
                s["heavy"] = _busiest(snap.get("game_exe"))
            except Exception:
                pass
        if t - s["saved"] > 60:  # so a crash loses a minute at most
            self.save()

    def save(self):
        s = self.now
        s["saved"] = self.clock()
        facts = json.dumps(summarise(s["rows"], s["heavy"]))
        with _LOCK:
            if s["id"] is None:
                con = _db()
                with con:
                    s["id"] = con.execute("INSERT INTO game_sessions(game, started, ended, facts) VALUES(?,?,?,?)",
                                          (s["game"], s["started"], s["ended"], facts)).lastrowid
                con.close()
            else:
                _query("UPDATE game_sessions SET ended=?, facts=? WHERE id=?", s["ended"], facts, s["id"])
        return {"game": s["game"], "started": s["started"], "ended": s["ended"], **json.loads(facts)}

    def finish(self):
        if not self.now:
            return
        long_enough = self.now["ended"] - self.now["started"] >= SHORTEST
        session = self.save() if long_enough or self.now["id"] else None
        self.now, self.missing = None, 0
        if session and long_enough:
            self.on_end(session)


def summarise(rows, heavy=None):
    """The numbers of a session, and what the PC was doing whenever the game ran slowly."""
    col = lambda i, of=rows: [r[i] for r in of if r[i] is not None]
    mean = lambda v: sum(v) / len(v) if v else None
    fps = [f for f in col(0) if f > 0]
    out = {"temp_max": max(col(4), default=None), "cpu_avg": mean(col(1)), "gpu_avg": mean(col(2)),
           "ram_max": max(col(3), default=None), "vram_max": max(col(5), default=None), "fps_avg": None, "fps_low": None,
           "slow_share": 0, "causes": [], "heavy": heavy}
    slow = rows
    if len(fps) >= 10:
        out["fps_avg"], out["fps_low"] = round(mean(fps)), round(min(fps))
        slow = [r for r in rows if r[0] and r[0] < 0.75 * out["fps_avg"]]
        out["slow_share"] = len(slow) / len(fps)
        if out["slow_share"] < 0.02:
            slow = []  # it ran steadily, so nothing needs explaining
    for name, i, limit in (("heat", 4, 84), ("vram", 5, 95), ("ram", 3, 90), ("cpu", 1, 90), ("gpu", 2, 96)):
        if slow and sum((r[i] or 0) >= limit for r in slow) >= 0.4 * len(slow):
            out["causes"].append(name)
    if slow and out["fps_avg"] and not out["causes"]:
        out["causes"].append("other")
    return out


CAUSES = {
    "heat": ("the graphics card was hot", "Clear dust from the fans and vents, or limit the frame rate."),
    "vram": ("the graphics card's memory was full", "Lower texture quality by one step."),
    "ram": ("the PC was nearly out of memory", "Close programs you don't need before you play."),
    "cpu": ("the processor was flat out", "Close background programs, and lower view distance, crowds or physics."),
    "gpu": ("the graphics card was flat out", "Lower shadows or resolution scale, or turn on DLSS if the game has it."),
    "other": ("the PC itself wasn't at its limit", "It was more likely loading, the connection, a frame limit or the game itself."),
}


def report(s):
    """Returns (display, spoken) for a session."""
    if not s:
        text = "I haven't recorded a game session yet. I make a report when you quit a game you've played for five minutes."
        return text, text
    played = length(s["ended"] - s["started"])
    lines, spoken = [f"{s['game']}: played for {played}"], [f"You played {s['game']} for {played}."]
    if s["fps_avg"]:
        lines.append(f"FPS: {s['fps_avg']} on average, {s['fps_low']} at its lowest")
        spoken.append(f"It averaged {s['fps_avg']} frames per second and dipped to {s['fps_low']}.")
    else:
        lines.append("FPS: not measured. " + (jarvis_v3.fps_problem() or "Windows gave no frame data for this game."))
    if s["temp_max"] is not None:
        lines.append(f"Graphics card: {s['temp_max']:.0f}\u00b0C at its hottest" +
                     (f", {s['gpu_avg']:.0f}% busy on average" if s["gpu_avg"] is not None else ""))
    if s["ram_max"] is not None:
        lines.append(f"Memory: {s['ram_max']:.0f}% at its fullest")
    if s["causes"]:
        when = f"In the slow moments ({s['slow_share']:.0%} of the time), " if s["fps_avg"] else "Much of the time, "
        lines += [when + " and ".join(CAUSES[c][0] for c in s["causes"][:2]) + "."] + ["Try: " + CAUSES[c][1] for c in s["causes"][:2]]
        spoken.append((when.split(" (")[0].rstrip(", ") + ", ") + CAUSES[s["causes"][0]][0] + ". " + CAUSES[s["causes"][0]][1])
        if "ram" in s["causes"] and s.get("heavy") and s["heavy"][0]:
            lines.append(f"Besides the game, {s['heavy'][0]} used the most memory: {s['heavy'][1]:.1f} GB.")
    elif s["fps_avg"]:
        lines.append("It ran steadily. Nothing needs changing.")
        spoken.append("It ran steadily.")
    return "\n".join(lines), " ".join(spoken)


# ---------------------------------------------------------------- commands
def handle(c, original):
    """Commands about a game's memory or session. Returns (display, spoken), or None."""
    same = lambda text: (text, text)
    words = re.sub(r"^(hey |ok )?jarvis[,.]?\s*", "", original.strip(), flags=re.I)
    m = re.search(r"\bwhere (?:was|were|am) (?:i|we)(?: up to)?(?: in (.+?))?[?.! ]*$|\bwhere did i (?:leave|stop)(?: off)?(?: in (.+?))?[?.! ]*$|"
                  r"\bwhat was i (?:doing|up to)(?: in (.+?))?[?.! ]*$", c)
    if m:
        return same(where_was_i(this_game(next((g for g in m.groups() if g), ""))))
    if re.search(r"\b(session report|game report|last session|how (was|did) my (game|session)( go| run)?)\b", c):
        return report(last_session())
    m = re.match(r"(?:my|set my|the) goal(?: in (?P<game>.+?))? (?:is|to|:)\s*(?:to )?(?P<text>.+)$", words, re.I)
    if m:
        game = this_game(m["game"] or "")
        if not game:
            return same("Which game is that for? Say \"my goal in\", the game, \"is\" and your goal.")
        add(game, "goal", m["text"])
        return same(f"Got it. Your goal in {game}: {_sentence(m['text'])}")
    if re.search(r"\b(goal (is )?(done|complete|completed|reached|finished)|(finished|completed|reached|did) my goal|clear my goal)\b", c):
        game = this_game()
        goal = notes(game, "goal", 1) if game else []
        if not goal:
            return same("You don't have a goal saved for this game.")
        _query("DELETE FROM game_notes WHERE game=? AND kind='goal'", game)
        if "clear" not in c:
            add(game, "note", f"Goal reached: {goal[0][0]}")
        return same("Goal cleared." if "clear" in c else f"Well done. I've ticked off: {_sentence(goal[0][0])} What's next?")
    m = re.match(r"(?:note|remember|save)(?: a note)? (?:for|about|in) (?:this|the|my) game[:,]?\s*(?:that )?(.+)$|"
                 r"(?:game note|note)[:,]?\s+(.+)$|(i(?:'m| am) (?:up to|stuck (?:on|at|in)) .+|i (?:stopped|got) (?:at|to|up to) .+)$", words, re.I)
    if m:
        game = this_game()
        if m[2] and not jarvis_v3.current_game():
            return None  # "note ..." outside a game stays an ordinary memory
        if not game:
            return same("Start the game first, so I know which one this note is for.")
        if m[3] and re.search(r"stuck", m[3], re.I) and not jarvis_v3.current_game():
            return None
        add(game, "note", next(g for g in m.groups() if g))
        if m[3] and "stuck" in m[3].lower():
            return None  # noted, and the AI should still help
        return same(f"Noted for {game}.")
    m = re.match(r"forget (?:this game|about this game|everything about (.+))$", c)
    if m:
        game = this_game(m[1] or "")
        if not game:
            return same("I don't know which game you mean.")
        forget(game)
        return same(f"I've forgotten your goal, notes and sessions for {game}.")
    return None


def forget(game=None):
    for table in ("game_notes", "game_sessions"):
        _query(f"DELETE FROM {table}" + (" WHERE game=?" if game else ""), *([game] if game else []))
