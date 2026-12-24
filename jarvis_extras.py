"""JARVIS extras: everyday controls, timers, system checks, routines, memory, smarter gaming help.
Used by jarvis.py (keep the files together)."""
import difflib
import os
import platform
import random
import re
import subprocess
import threading
import time
from pathlib import Path

import jarvis_games

jv = None  # the jarvis module; set by jarvis.handle() and the window
OS = platform.system()
TIMERS = []
_RUNNING = set()
DEFAULT_ROUTINES = {"gaming mode": ["open discord", "open spotify"],
                    "done for the night": ["close discord", "close spotify"]}
SKIP_GAMES = re.compile(r"redistributable|steamworks|proton|steam linux runtime|^steam$|\bsdk\b", re.I)


def ALERT(text, speak=True):
    """The window replaces this so timers and alerts pop up and speak."""
    print(f"({text})")


def _same(msg):
    return msg, msg


# ------------------------------------------------------------ controls
VK = {"mute": 0xAD, "down": 0xAE, "up": 0xAF, "next": 0xB0, "prev": 0xB1, "play": 0xB3}


def press(key, n=1):
    if OS != "Windows":
        raise RuntimeError("media keys are only set up for Windows")
    import ctypes
    user32 = ctypes.windll.user32
    for _ in range(n):
        user32.keybd_event(VK[key], 0, 0, 0)
        user32.keybd_event(VK[key], 0, 2, 0)
        time.sleep(0.01)


def set_volume(pct):
    pct = max(0, min(100, pct))
    press("down", 50)             # each press is about 2 percent, so go to zero first
    press("up", round(pct / 2))
    return _same(f"Volume set to about {pct} percent.")


def nudge_volume(direction, c):
    m = re.search(r"(\d{1,3})", c)
    pct = int(m.group(1)) if m else 10
    press(direction, max(1, round(pct / 2)))
    return _same(f"Volume {direction} by about {pct} percent.")


def parse_seconds(text):
    t = text.lower().replace("half an hour", "30 minutes").replace("half hour", "30 minutes")
    words = {"an": 1, "a": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
             "eight": 8, "nine": 9, "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30,
             "forty five": 45, "forty-five": 45, "sixty": 60}
    pattern = r"\b(" + "|".join(sorted(words, key=len, reverse=True)) + r")\b(?=\s*(?:hours?|hrs?|minutes?|mins?|seconds?|secs?))"
    t = re.sub(pattern, lambda m: str(words[m.group(1)]), t)
    total = 0.0
    for num, unit in re.findall(r"(\d+(?:\.\d+)?)\s*(hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)\b", t):
        total += float(num) * {"h": 3600, "m": 60, "s": 1}[unit[0]]
    return int(total)


def seconds_until(text):
    """Seconds until a clock time like "5 pm", "5:30pm", "17:30" or "noon" (tomorrow if already past). 0 if none."""
    t = text.lower().replace(".", "")
    t = re.sub(r"\bnoon\b|\bmidday\b", "12:00", t)
    t = re.sub(r"\bmidnight\b", "0:00", t)
    m = (re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", t) or re.search(r"\b(\d{1,2}):(\d{2})\b()", t))
    if not m:
        return 0
    hour, minute, half = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if half:
        if not 1 <= hour <= 12:
            return 0
        hour = hour % 12 + (12 if half == "pm" else 0)
    if hour > 23 or minute > 59:
        return 0
    now = time.localtime()
    wait = (hour * 3600 + minute * 60) - (now.tm_hour * 3600 + now.tm_min * 60 + now.tm_sec)
    if re.search(r"\btomorrow\b", t):
        return wait + 86400
    return wait if wait > 0 else wait + 86400


WHEN = r"(?:in|after|for|at)\s+(.+?)"
TASK = r"(?:to|about|that)\s+(.+?)"
STARTS_WITH_TIME = re.compile(  # a duration or clock time, not just any number ("a dozen guests")
    r"(?:(?:about|around|roughly|approximately)\s+)?(?:"
    r"(?:\d+(?:\.\d+)?|an?|one|two|three|four|five|six|seven|eight|nine|ten|fifteen|twenty|thirty|forty[ -]five|sixty)\s*(?:hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)\b|half (?:an )?hour\b|"
    r"\d{1,2}(?::\d{2})?\s*(?:am|pm|a\.m\.|p\.m\.)|\d{1,2}:\d{2}\b|noon\b|midday\b|midnight\b)")
REMINDERS = (  # (pattern, whether the time or the task comes first)
    (rf"\b(?:remind me|set (?:a |an )?(?:reminder|alarm))\s+{WHEN}\s+{TASK}$", "when"),
    (rf"\b(?:remind me|set (?:a |an )?(?:reminder|alarm))\s+{TASK}\s+{WHEN}$", "task"),
    (rf"^{WHEN},?\s+remind me\s+{TASK}$", "when"),
    (rf"\b(?:remind me|set (?:a |an )?(?:reminder|alarm)|wake me(?: up)?)\s+{WHEN}$", "when"),
)


def parse_reminder(c):
    """("in 5 minutes", "stretch") from a reminder request, or None. The task may be empty."""
    c = c.strip().rstrip(".!?")
    for pattern, first in REMINDERS:
        m = re.search(pattern, c)
        if m:
            groups = m.groups() + ("",)
            if first == "when":
                return groups[0], groups[1]
            # A task can say "for" or "at" too ("get ready for my run at 5 pm"), and a time can be
            # followed by more words ("in 10 minutes at the office"): use the last split that is a time.
            said = c[m.start(1):]
            for split in reversed(list(re.finditer(r"\s(?:in|after|for|at)(?=\s)", said))):
                when = said[split.end():].strip()
                if STARTS_WITH_TIME.match(when) and (parse_seconds(when) or seconds_until(when)):
                    return when, said[:split.start()]
            return "", said  # no time that can be set: ask for one
    return None


def _fmt(sec):
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    parts = [f"{h} hour{'s' if h != 1 else ''}" if h else "", f"{m} minute{'s' if m != 1 else ''}" if m else "",
             f"{s} second{'s' if s != 1 else ''}" if s and not h else ""]
    return " ".join(p for p in parts if p) or "0 seconds"


def start_timer(seconds, label):
    def fire():
        TIMERS[:] = [x for x in TIMERS if x[0] is not timer]
        ALERT(label, True)
    timer = threading.Timer(seconds, fire)
    timer.daemon = True
    timer.start()
    TIMERS.append((timer, label))


def screenshot():
    try:
        from PIL import ImageGrab
    except ImportError:
        return _same("Screenshots need the Pillow add-on. Install JARVIS again.")
    folder = Path.home() / "Pictures" / "Jarvis"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / time.strftime("screenshot-%Y%m%d-%H%M%S.png")
    ImageGrab.grab(all_screens=True).save(path)
    return f"Screenshot saved to {path}", "Screenshot saved to your Pictures folder."


def handle_controls(c, orig):
    m = (re.search(r"\bvolume\s*(?:to|at)?\s*(\d{1,3})\s*(?:%|percent)?\s*$", c)
         or re.match(r"(?:set|turn)\s+(?:the\s+)?volume\s+(?:to\s+)?(\d{1,3})", c))
    if m:
        return set_volume(int(m.group(1)))
    if re.search(r"\b(volume up|louder|turn (?:it )?up|raise the volume|increase the volume)\b", c):
        return nudge_volume("up", c)
    if re.search(r"\b(volume down|quieter|turn (?:it )?down|lower the volume|decrease the volume)\b", c):
        return nudge_volume("down", c)
    if re.match(r"^(un)?mute( the)?( sound| volume| audio| pc| computer)?$", c):
        press("mute")
        return _same("Toggled mute.")
    if re.match(r"^(next|skip)( the)?( track| song)?$", c):
        press("next")
        return _same("Next track.")
    if re.match(r"^(previous|last) (track|song)$|^go back a (track|song)$", c):
        press("prev")
        return _same("Previous track.")
    if (re.match(r"^(pause|resume|play pause|toggle)( the)?( music| song| track| media| playback)?$", c)
            or re.match(r"^play (the )?(music|song|track)$", c)):
        press("play")
        return _same("Toggled play and pause.")
    if re.search(r"\b(screenshot|screen shot|capture (my )?screen)\b", c):
        return screenshot()
    if re.search(r"\bcancel (all )?(my )?(timers?|reminders?)\b", c):
        for t, _ in TIMERS:
            t.cancel()
        n = len(TIMERS)
        TIMERS.clear()
        return _same(f"Cancelled {n} timer{'s' if n != 1 else ''}.")
    reminder, task = parse_reminder(c), None
    if reminder:
        dur, task = reminder
        task = re.sub(r"^(?:to|i need to|i have to|that i need to)\s+", "", task).strip()
    elif re.search(r"\btimer\b", c):
        dur = c
    if reminder or re.search(r"\btimer\b", c):
        seconds = parse_seconds(dur) or seconds_until(dur)
        if seconds <= 0:
            return _same("How long should I set it for?" if not reminder else "When should I remind you?")
        if reminder:
            label = f"Reminder: {task}" if task else "Reminder, sir. Your time is up."
        else:
            label = "Your timer is done."
        start_timer(seconds, label)
        if not reminder:
            return _same(f"Timer set for {_fmt(seconds)}.")
        when = (f"in {_fmt(seconds)}" if parse_seconds(dur)
                else "at " + time.strftime("%I:%M %p", time.localtime(time.time() + seconds)).lstrip("0"))
        about = "about" if re.search(r"\babout " + re.escape(task) + "$", c.strip().rstrip(".!?")) else "to"
        return _same(f"I'll remind you {when}" + (f" {about} {task}." if task else "."))
    if re.search(r"what('s| is) the time|what time is it|^time$|^the time$", c):
        return _same("It's " + time.strftime("%I:%M %p").lstrip("0") + ".")
    if re.search(r"what('s| is) (the |today'?s )?date|what day is it", c):
        return _same("It's " + time.strftime("%A, %d %B").lstrip("0") + ".")
    return None


# ------------------------------------------------------------ system check
def _gpu():
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,utilization.gpu,temperature.gpu,memory.used,memory.total",
                              "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=5,
                             creationflags=0x08000000 if OS == "Windows" else 0).stdout.strip().splitlines()[0]
        n, u, t, mu, mt = [x.strip() for x in out.split(",")]
        return f"GPU: {n}, {u}% busy, {t} C, {int(mu) / 1024:.1f} of {int(mt) / 1024:.1f} GB memory"
    except Exception:
        return None


def _clean(name):
    return re.sub(r"\.exe$", "", name, flags=re.I)


def system_report():
    try:
        import psutil
    except ImportError:
        return _same("System checks need the psutil add-on. Install JARVIS again.")
    cpu = psutil.cpu_percent(interval=0.6)
    vm = psutil.virtual_memory()
    drive = (os.environ.get("SystemDrive", "C:") + "\\") if OS == "Windows" else "/"
    du = psutil.disk_usage(drive)
    days, rem = divmod(int(time.time() - psutil.boot_time()), 86400)
    lines = [f"CPU: {cpu:.0f}% busy",
             f"Memory: {vm.percent:.0f}% used ({vm.used / 2**30:.1f} of {vm.total / 2**30:.1f} GB)",
             f"Disk {drive}: {du.free / 2**30:.0f} GB free of {du.total / 2**30:.0f} GB",
             f"Uptime: {days}d {rem // 3600}h"]
    battery = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
    if battery:
        lines.append(f"Battery: {battery.percent:.0f}%" + (" (charging)" if battery.power_plugged else ""))
    gpu = _gpu()
    if gpu:
        lines.append(gpu)
    use = {}
    for p in psutil.process_iter(["name", "memory_info"]):
        try:
            use[p.info["name"]] = use.get(p.info["name"], 0) + p.info["memory_info"].rss
        except Exception:
            pass
    top = sorted(use.items(), key=lambda x: -x[1])[:3]
    if top:
        lines.append("Biggest memory users: " + ", ".join(f"{_clean(n)} {b / 2**30:.1f} GB" for n, b in top))
    spoken = (f"Your CPU is {cpu:.0f} percent busy and memory is {vm.percent:.0f} percent used. "
              f"You have {du.free / 2**30:.0f} gigabytes free on your main drive.")
    if top:
        spoken += f" The biggest memory user is {_clean(top[0][0])}."
    return "System check:\n  - " + "\n  - ".join(lines), spoken


def handle_system(c, orig):
    if re.search(r"\b(system (check|status|report)|pc (check|status|health)|how'?s my (pc|computer)|"
                 r"how is my (pc|computer)|cpu usage|ram usage|memory usage|disk space)\b", c):
        return system_report()
    return None


# ------------------------------------------------------------ routines + memory
def _routines():
    return jv.read_settings().get("routines") or dict(DEFAULT_ROUTINES)


def run_routine(name, steps):
    if name in _RUNNING:
        return _same("That routine is already running.")
    _RUNNING.add(name)
    try:
        results = []
        for i, step in enumerate(steps):
            r = jv.handle(step)
            results.append((step, r[0] if r else "(skipped)"))
            if i < len(steps) - 1:
                time.sleep(1.5)
    finally:
        _RUNNING.discard(name)
    problems = [t for _, t in results if re.search(r"couldn't|don't know|only close|doesn't seem|still running", t)]
    display = f"Routine {name}:\n  - " + "\n  - ".join(f"{s}: {t}" for s, t in results)
    spoken = f"{name.capitalize()} done." if not problems else f"{name.capitalize()} done, but {problems[0]}"
    return display, spoken


def handle_routines(c, orig):
    routines = _routines()
    m = re.match(r"(?:create|make|save|add) (?:a |new )?routine (.+?)\s*(?::|=| to | that )\s*(.+)$", c)
    if m:
        steps = [s.strip() for s in re.split(r"[;,]| then ", m.group(2)) if s.strip()]
        routines[m.group(1).strip()] = steps
        jv.save_setting("routines", routines)
        return _same(f"Saved routine {m.group(1).strip()} with {len(steps)} steps.")
    if re.match(r"^(list|show|what are)?\s*(my )?routines$", c):
        body = "\n  - ".join(f"{n}: {', '.join(s)}" for n, s in routines.items())
        return f"Your routines:\n  - {body}", "Your routines are: " + ", ".join(routines) + "."
    m = re.match(r"(?:delete|remove) routine (.+)$", c)
    if m:
        if routines.pop(m.group(1).strip(), None) is None:
            return _same("I don't have a routine with that name.")
        jv.save_setting("routines", routines)
        return _same("Routine deleted.")
    name = re.sub(r"^(run|start|activate|do|enable)\s+(the\s+)?(routine\s+)?", "", c)
    name = re.sub(r"\s+routine$", "", name).strip()
    hit = name if name in routines else next(iter(difflib.get_close_matches(name, routines.keys(), n=1, cutoff=0.85)), None)
    if hit:
        return run_routine(hit, routines[hit])
    return None


def handle_memory(c, orig):
    facts = jv.read_settings().get("memory", [])
    m = re.match(r"(?:please )?(?:remember|note|keep in mind)(?: that)?\s+(.+)", orig.strip(), re.I)
    if m:
        facts = (facts + [m.group(1).strip()])[-30:]
        jv.save_setting("memory", facts)
        return _same("Noted.")
    if re.search(r"what do you (remember|know about me)", c):
        if not facts:
            return _same("You haven't asked me to remember anything yet.")
        return "I remember:\n  - " + "\n  - ".join(facts), "I remember: " + ". ".join(facts) + "."
    if re.search(r"^(forget everything|forget all|clear my memory|clear memory)$", c):
        jv.save_setting("memory", [])
        return _same("Memory cleared.")
    return None


# ------------------------------------------------------------ gaming help
def library_stats():
    out = []
    for lib in jv.steam_libraries():
        for acf in (lib / "steamapps").glob("appmanifest_*.acf"):
            text = acf.read_text(errors="ignore")
            name = re.search(r'"name"\s+"([^"]+)"', text)
            appid = re.search(r'"appid"\s+"(\d+)"', text)
            last = re.search(r'"LastPlayed"\s+"(\d+)"', text)
            if name and appid and not SKIP_GAMES.search(name.group(1)) and not jarvis_games.is_tool(name.group(1)):
                out.append({"name": name.group(1), "appid": appid.group(1), "last": int(last.group(1)) if last else 0})
    return out


def _ago(ts):
    if not ts:
        return "never"
    d = int((time.time() - ts) // 86400)
    if d <= 0:
        return "today"
    if d == 1:
        return "yesterday"
    return f"{d} days ago" if d < 60 else f"{d // 30} months ago"


def library_text(n=40):
    games = sorted(library_stats(), key=lambda g: -g["last"])[:n]
    return "Installed games (last launched): " + "; ".join(f"{g['name']} ({_ago(g['last'])})" for g in games) if games else ""


def game_news(count=4):
    games = [g for g in sorted(library_stats(), key=lambda g: -g["last"]) if g["last"]][:count]
    if not games:
        return _same("I couldn't find recently played games to check.")
    lines = []
    for g in games:
        try:
            d = jv.fetch("https://api.steampowered.com/ISteamNews/GetNewsForApp/v0002/"
                         f"?appid={g['appid']}&count=1&maxlength=150&format=json", True)
            item = d["appnews"]["newsitems"][0]
            lines.append(f"{g['name']}: {item['title']} ({_ago(item['date'])})")
        except Exception:
            lines.append(f"{g['name']}: couldn't load news")
    return ("Latest news for your recent games:\n  - " + "\n  - ".join(lines),
            "Here's the latest for your recent games. " + ". ".join(lines) + ".")


def handle_gaming(c, orig):
    if re.search(r"\b(backlog|never played|haven'?t played|unplayed)\b", c):
        games = library_stats()
        new = [g["name"] for g in games if not g["last"]]
        if not games:
            return _same("I couldn't find any installed Steam games.")
        if not new:
            return _same("You've launched every game you have installed.")
        shown = new[:8]
        return (f"{len(new)} installed games you've never launched:\n  - " + "\n  - ".join(shown),
                f"You have {len(new)} installed games you've never launched, including " + ", ".join(shown[:4]) + ".")
    if re.search(r"recently played|what did i play|what have i been playing|last played", c):
        games = sorted((g for g in library_stats() if g["last"]), key=lambda g: -g["last"])[:6]
        if not games:
            return _same("I couldn't find recently played games.")
        return ("Recently launched:\n  - " + "\n  - ".join(f"{g['name']} ({_ago(g['last'])})" for g in games),
                "You recently played " + ", ".join(g["name"] for g in games[:4]) + ".")
    if re.search(r"patch notes|game updates|what'?s new in my games|any updates for my games", c):
        return game_news()
    if re.search(r"what should i play|what to play|pick (me )?a game|recommend (me )?a game|something to play", c):
        if jv.ai_ready():
            return None  # the AI answers this, using your library as context
        games = library_stats()
        if not games:
            return _same("I couldn't find any installed Steam games.")
        pool = [g for g in games if not g["last"]] or sorted(games, key=lambda g: g["last"])[:5]
        g = random.choice(pool)
        return _same(f"How about {g['name']}? You last launched it {_ago(g['last'])}.")
    return None


def ai_context(text):
    """Live data handed to the AI so it can answer about your deals, news, and library."""
    t = text.lower()
    parts = []
    if re.search(r"deal|sale|discount|cheap|price|buy|under \$", t):
        parts.append(jv.get_deals(12)[0])
    if re.search(r"trend|popular|hot|play|recommend|should i", t):
        parts.append(jv.get_trending(12)[0])
    if re.search(r"news|announce|release|patch|update", t):
        parts.append(jv.get_news(8)[0])
    if "wishlist" in t and jv.STEAM_PROFILE:
        parts.append(jv.get_wishlist_deals(8)[0])
    if re.search(r"play|library|installed|backlog|my games|recommend|should i|bored", t):
        parts.append(library_text(40))
    return "\n\n".join(p for p in parts if p)[:3500]


def check_alerts():
    """Background check: wishlist games on big sale, and free-to-keep games. Returns new alert texts."""
    s = jv.read_settings()
    threshold = s.get("alert_discount", 50)
    alerted = s.get("alerted", {})
    texts, current = [], {}
    rows, _ = jv.wishlist_sales(25)
    for name, pct, po, appid in rows or []:
        if pct >= threshold:
            key = f"w:{appid}"
            current[key] = pct
            if pct > alerted.get(key, 0):
                texts.append(f"{name} on your wishlist is {pct}% off, now {po.get('final_formatted', '')}.")
    try:
        d = jv.fetch(f"https://store.steampowered.com/api/featuredcategories?cc={jv.REGION}&l=english", True, ttl=1500)
        for item in d["specials"]["items"]:
            if item.get("final_price") == 0 and item.get("discount_percent") == 100:
                key = f"f:{item['id']}"
                current[key] = 100
                if key not in alerted:
                    texts.append(f"{item['name']} is free on Steam right now.")
    except Exception:
        pass
    if current != alerted:
        jv.save_setting("alerted", current)
    return texts


def handle(c, orig=""):
    orig = re.sub(r"^(hey |ok )?jarvis[,.]?\s*", "", orig.strip(), flags=re.I)
    for fn in (handle_memory, handle_routines, handle_controls, handle_system, handle_gaming):
        try:
            r = fn(c, orig)
        except Exception as e:
            return _same(f"Sorry, that didn't work: {e}")
        if r is not None:
            return r
    return None
