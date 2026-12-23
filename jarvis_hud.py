"""The JARVIS window: ui/index.html shown in Windows' built-in WebView2, joined to the engine.

The page calls `Api` methods. In the other direction it keeps one `events()` call waiting, which
returns as soon as something changed. The engine runs on its own thread, not the window's.
"""
import heapq
import itertools
import os
import queue
import sys
import threading
import time
import webbrowser

import jarvis
import jarvis4_core as j4
import jarvis_ai
import jarvis_sessions
import jarvis_single
import jarvis_update
import jarvis_v3
import jarvis_vision
import jarvis_lookup
from jarvis_coach import COACH
from jarvis_engine import VERSION, Engine, format_card
from jarvis_overlay import OverlayThread
from jarvis_remote import REMOTE

ACCENTS = {"cyan": "#2fd4ff", "blue": "#4f8dff", "violet": "#a06bff", "green": "#35e6a1",
           "gold": "#ffc14d", "red": "#ff3b30"}
READY_TIMEOUT = 40  # seconds; the very first start of WebView2 on a PC can be slow
# Every quick command, by menu. The classic sidebar has the main ones.
COMMANDS = {
    "Discover": [["Daily briefing", "briefing"], ["News", "news"], ["Steam deals", "deals"],
                 ["Trending", "trending"], ["Wishlist", "wishlist"]],
    "Games": [["What should I do?", "what should i do"], ["Look at my screen", "look at my screen"],
              ["Where was I?", "where was i"], ["Session report", "session report"], ["Game tips", "game coach"],
              ["My games", "my games"], ["Save replay", "save highlight"]],
    "PC": [["System status", "system status"], ["System check", "agent system check"],
           ["Maintenance", "maintenance check"]],
    "Extras": [["Plugins", "plugin list"], ["Phone remote", "remote access"]],
}


class Unavailable(Exception):
    """The window could not start. The message says why, in the user's words."""


def page():
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, "ui", "index.html")


class Feed:
    """Events waiting for the page."""

    def __init__(self):
        self.items, self.ready, self.closed = [], threading.Condition(), False

    def put(self, kind, **data):
        with self.ready:
            self.items.append({"kind": kind, **data})
            self.ready.notify_all()

    def take(self, wait=20):
        with self.ready:
            self.ready.wait_for(lambda: self.items or self.closed, wait)
            items, self.items = self.items, []
            return items

    def close(self):
        with self.ready:
            self.closed = True
            self.ready.notify_all()


class Hud(Engine):
    def __init__(self):
        super().__init__()
        REMOTE.shows_code = True
        settings = jarvis.load_settings()
        self.feed, self.window, self.running = Feed(), None, True
        self.accent = settings.get("accent") if settings.get("accent") in ACCENTS else "cyan"
        self.timers, self.order = [], itertools.count()
        self.activity, self.last_level = "idle", None
        self.asked = None  # the question the Yes and No buttons are showing
        self.minimized = False
        self.closing = False  # True once JARVIS is really exiting, not just hiding
        self.overlay = OverlayThread(ACCENTS[self.accent], settings.get("popup_place"),
                                     lambda place: jarvis.save_setting("popup_place", place))
        self.setups.request_edit = lambda: self.feed.put("setup_edit") or True

    window_kind = "main"

    # ---------------------------------------------------------------- the engine's thread
    def after(self, ms, fn):
        heapq.heappush(self.timers, (time.monotonic() + ms / 1000, next(self.order), fn))

    def loop(self):
        self.start()
        if "--autostart" in sys.argv and self.tray_icon:
            self.after(500, self.hide_window)
        while self.running:
            try:
                self.step(self.q.get(timeout=0.04))
            except queue.Empty:
                pass
            while self.timers and self.timers[0][0] <= time.monotonic():
                self.step(("call", heapq.heappop(self.timers)[2]))
            self.watch()

    def step(self, item):
        try:
            self.dispatch(item)
        except Exception as e:  # one bad event must not stop the engine
            self.feed.put("line", who="dim", text=f"(error: {type(e).__name__}: {e})", first=False)

    def watch(self):
        """Tell the page what JARVIS is doing and how loud it is."""
        if jarvis.AI_FAILED.is_set():
            jarvis.AI_FAILED.clear()
            self.show_error()
        now = self.doing()
        if now != self.activity:
            self.activity = now
            self.feed.put("activity", name=now)
        asked = jarvis.question()
        ident = asked["id"] if asked else None
        if ident != self.asked:
            self.asked = ident
            self.feed.put("question", id=ident, text=asked["text"] if asked else "")
        level = jarvis.LEVEL["mic" if self.listening else "voice"] if now in ("listening", "speaking") else None
        level = None if level is None else round(level, 2)
        if level != self.last_level:
            self.last_level = level
            self.feed.put("level", value=level)

    # ---------------------------------------------------------------- what the engine shows
    def show_pilot(self):
        super().show_pilot()
        self.feed.put("pilot", **self.pilot.public())

    def show_line(self, who, text):
        first = text.startswith(("You:", "JARVIS:"))
        self.feed.put("line", who=who, text=text.split(":", 1)[1].strip() if first else text, first=first)

    def show_card(self, key, text):
        self.feed.put("card", key=key, text=format_card(text))

    def show_hotkey(self):
        self.feed.put("hotkey", combo=self.hotkey, look=self.look_hotkey)

    def show_look(self, look):
        self.feed.put("look", **{k: look[k] for k in ("image", "seen", "moment", "game", "seconds", "live")})

    def show_coach(self):
        self.feed.put("coach", on=COACH.on, state=COACH.state, mode=COACH.mode)

    def show_mood(self, mood):
        self.feed.put("mood", name=mood)

    def show_remote(self):
        self.feed.put("remote", **self.remote_state())

    def remote_state(self):
        phones = [{"id": k, "name": v["name"], "since": jarvis_sessions.ago(v["added"])} for k, v in REMOTE.phones().items()]
        return {"on": REMOTE.server is not None, "phones": phones}

    def show_update(self):
        super().show_update()
        self.feed.put("update", **self.updates.public())

    def show_metrics(self, snap):
        self.feed.put("metrics", snap=self.public_metrics())

    def show_wake(self):
        self.feed.put("wake", on=self.wake_enabled, state=self.wake_state)

    def show_error(self):
        self.feed.put("failed")

    def show_alert(self):
        self.feed.put("alert")

    def show_overlay(self, state, text):
        self.overlay.show(state, ("Pilot mode on. " if self.pilot.on else "") + text)

    def fade_overlay(self):
        self.overlay.fade()

    def show_window(self):
        self.window.show()
        if self.minimized:  # restoring any other window would undo maximise
            self.window.restore()
        self.feed.put("visible", on=True)

    def hide_window(self):
        self.feed.put("visible", on=False)
        self.window.hide()

    def on_closing(self):
        self.pilot.stop()
        """The X button. Returning False keeps the window alive. Runs on the window's thread."""
        if self.closing or not self.running:
            return True
        if self.tray_icon:
            self.q.put(("call", self.hide_window))
            print("(JARVIS is still running in the system tray. Use Exit to close it.)")
        else:
            self.q.put(("call", self.exit_app))
        return False

    def close_window(self):
        self.closing, self.running = True, False
        self.overlay.stop()
        self.feed.close()
        self.window.destroy()

    # ---------------------------------------------------------------- what the page asks for
    def show_warning_settings(self, state):
        self.feed.put("warnings", state=state)

    def public_metrics(self):
        m = self.metrics_snapshot
        keys = ("cpu", "ram", "gpu", "gpu_name", "gpu_temp", "gpu_mem_used", "gpu_mem_total", "game", "modpack", "apps", "fps", "fps_note")
        return {k: m.get(k) for k in keys}

    def show_source(self, source):
        self.feed.put("guide_source", source=source)

    def state(self):
        d = jarvis.load_settings()
        return {"version": VERSION, "accent": self.accent, "accents": ACCENTS, "commands": COMMANDS,
                "hotkey": self.hotkey, "activity": self.activity, "metrics": self.public_metrics(),
                "wake": {"on": self.wake_enabled, "state": self.wake_state},
                "pilot": self.pilot.public(),
                "switches": {"pilot": self.pilot.on, "mute": self.muted, "voice_chat": self.voice_chat_enabled, "overlay": self.overlay_enabled,
                             "startup": jarvis_v3.startup_enabled(jarvis), "offline": j4.is_offline_mode(),
                             "coach": COACH.on, "session_spoken": self.session_spoken, "remote": REMOTE.server is not None,
                             "game_lookup": bool(d.get("game_lookup", True)),
                             "greetings": self.presence.greetings, "living_orb": self.presence.living},
                "mood": self.presence.mood,
                "warnings": self.warnings.state(),
                "coach_mode": COACH.mode, "look_hotkey": self.look_hotkey, "coach_state": COACH.state, "update": self.updates.public(), "remote": self.remote_state(),
                "vision": jarvis.read_settings().get("vision_model") or jarvis_vision.DEFAULT_MODEL,
                "steam": jarvis.STEAM_PROFILE, "weather": d.get("weather_location", ""),
                "voice": {"microphone": jarvis.MICROPHONE, "level": float(d.get("wake_sensitivity", 0.55)),
                          "sound": bool(d.get("activation_sound", True))},
                "ai": {"model": jarvis.OLLAMA_MODEL, "backup": jarvis.GROQ_BACKUP, "has_key": bool(jarvis.API_KEY)}}

    def switch(self, name, on):
        """Returns the switch's real position afterwards."""
        if name == "pilot":
            return self.set_pilot(on)
        if name == "game_lookup":
            jarvis.save_setting("game_lookup", bool(on))
            if not on:
                jarvis_lookup.cancel()
            return bool(on)
        if name in ("greetings", "living_orb"):
            return self.presence.configure(name, on)
        if name == "offline":
            print(f"({j4.set_offline_mode(on)})")
            return j4.is_offline_mode()
        if name == "startup":
            return self.set_startup(on)
        if name == "coach":
            COACH.set(on)
            return COACH.on
        if name == "remote":
            print(f"({REMOTE.turn(on)})")
            return REMOTE.server is not None
        {"session_spoken": self.set_session_spoken, "mute": self.set_mute, "voice_chat": self.set_voice_chat, "overlay": self.set_overlay,
         "wake": self.set_wake}[name](on)
        if name == "overlay" and not on:
            self.overlay.hide()
        return on

    def set_accent(self, name):
        if name in ACCENTS:
            self.accent = name
            jarvis.save_setting("accent", name)
            self.overlay.set_accent(ACCENTS[name])


class Api:
    """What the page may call. Names starting with _ are hidden from it."""

    def __init__(self, hud, started):
        self._hud, self._started = hud, started

    def hello(self):
        self._started.set()
        return self._hud.state()

    def warning(self, kind, value): return self._hud.call(self._hud.warnings.configure, kind, value)
    def state(self): return self._hud.call(self._hud.state)
    def events(self): return self._hud.feed.take()
    def send(self, text): return self._hud.call(self._hud.ask, str(text))
    def mic(self): self._hud.call(self._hud.toggle_mic)
    def answer(self, ident, yes): return self._hud.call(self._hud.answer, int(ident), bool(yes))
    def switch(self, name, on): return self._hud.call(self._hud.switch, name, bool(on))
    def accent(self, name): self._hud.call(self._hud.set_accent, name)
    def move_popup(self): self._hud.call(self._hud.overlay.move)
    def reset_popup(self): self._hud.call(self._hud.overlay.reset)
    def refresh(self, key): self._hud.call(self._hud.refresh, key)
    def change_hotkey(self, look): self._hud.call(self._hud.change_hotkey, bool(look))
    def look(self): return self._hud.call(self._hud.look)
    def save_vision(self, name): return self._hud.call(self._hud.save_vision, str(name))
    def forget_phone(self, ident): REMOTE.forget(str(ident))
    def pair(self): return REMOTE.new_pairing() if REMOTE.server else ""
    def save_profile(self, steam, weather): self._hud.call(self._hud.save_profile, steam, weather)
    def save_voice(self, microphone, level, sound):
        return self._hud.call(self._hud.save_voice, microphone, level, sound)

    # Game setups use the same manager in both windows and spoken commands.
    def game_setups(self): return self._hud.setups.catalog()
    def save_game_setup(self, setup):
        try: return self._hud.call(self._hud.setups.save, setup)
        except (ValueError, TypeError): return "Check the game, volume and coach choices, then try again."
    def remove_game_setup(self, name): return self._hud.call(self._hud.setups.remove, str(name))
    def try_game_setup(self, name): return self._hud.call(self._hud.setups.try_now, str(name))
    def undo_game_setup(self): return self._hud.call(self._hud.setups.undo_try)
    def coach_mode(self, name):
        def save():
            from jarvis_coach import MODES
            if name not in MODES: return COACH.mode
            COACH.set_mode(name)
            jarvis.save_setting("coach_mode", name)
            return COACH.mode
        return self._hud.call(save)

    def microphones(self):
        try:
            return {"names": jarvis_v3.list_microphones(), "problem": ""}
        except Exception as e:
            return {"names": [], "problem": f"Couldn't list microphones: {e}"}

    def check_update(self): self._hud.call(self._hud.check_update)
    def get_update(self): self._hud.call(self._hud.get_update)
    def cancel_update(self): self._hud.updates.cancelled = True
    def update_page(self): webbrowser.open(jarvis_update.PAGE)
    def allow_fps(self): self._hud.call(self._hud.allow_fps)
    def open_guide_source(self, url): return jarvis_lookup.open_source(url)

    # The AI model panel
    def models(self):
        """What Ollama has. Slow when Ollama is not running, so never on the engine's thread."""
        try:
            names = jarvis_ai.installed_models()
            return {"installed": names, "facts": {n: jarvis_ai.capabilities(n) for n in names},
                    "problem": "", "suggested": jarvis_ai.SUGGESTED}
        except Exception as e:
            return {"installed": None, "facts": {}, "problem": str(e), "suggested": jarvis_ai.SUGGESTED}

    def start_ollama(self):
        try:
            jarvis_ai.start_ollama()
        except Exception as e:
            return {**self.models(), "problem": str(e)}
        return self.models()

    def model_note(self, name, installed, facts): return self._hud.model_note(name, installed, facts)
    def get_ollama(self): webbrowser.open(jarvis_ai.OLLAMA_PAGE)

    def download(self, name):
        try:
            jarvis_ai.DOWNLOAD.start(name, lambda ok, message: print(f"({message})"))
            return ""
        except jarvis_ai.AIError as e:
            return str(e)

    def cancel_download(self): jarvis_ai.DOWNLOAD.cancel()

    def download_state(self):
        d = jarvis_ai.DOWNLOAD
        return {"running": d.running, "model": d.model, "percent": d.percent, "text": d.text, "finished": d.finished}

    def save_ai(self, name, backup, key): return self._hud.call(self._hud.save_ai, name, backup, key)


def _dark_title_bar(window):
    """Windows draws a white title bar otherwise."""
    try:
        import ctypes
        on = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(window.native.Handle.ToInt64()), 20,
                                                   ctypes.byref(on), ctypes.sizeof(on))
    except Exception:
        pass


def run(gui=None):
    """Shows the window and returns when JARVIS exits. Raises Unavailable if it can't be shown."""
    if not os.path.isfile(page()):
        raise Unavailable("The ui folder is missing. Install JARVIS again.")
    try:
        import webview
        if os.name == "nt":
            from webview.platforms import winforms  # what start() is about to use
            if winforms.renderer != "edgechromium":
                raise Unavailable("It needs Microsoft Edge WebView2, which is free: "
                                  "https://go.microsoft.com/fwlink/p/?LinkId=2124703")
    except Unavailable:
        raise
    except Exception as e:
        raise Unavailable(f"Install JARVIS again. Reason: {type(e).__name__}: {e}")
    out = sys.stdout, sys.stderr
    hud, started, gone, failed = Hud(), threading.Event(), threading.Event(), []

    def fallback(reason):
        hud.running = False
        hud.overlay.stop()
        hud.feed.close()
        sys.stdout, sys.stderr = out
        return Unavailable(reason)

    def supervise():
        deadline = time.monotonic() + READY_TIMEOUT
        while not started.wait(0.1):
            if gone.is_set():
                return
            if time.monotonic() > deadline:
                failed.append("The page did not load in time.")
                hud.closing = True
                window.destroy()
                return
        _dark_title_bar(window)
        jarvis_single.on_show(lambda: hud.q.put(("call", hud.show_window)))
        hud.loop()

    try:
        window = hud.window = webview.create_window(
            "J.A.R.V.I.S", page(), js_api=Api(hud, started), width=1320, height=840, min_size=(1040, 680),
            background_color="#04080f", text_select=True)
        window.events.closing += hud.on_closing
        window.events.closed += gone.set
        window.events.minimized += lambda: setattr(hud, "minimized", True)
        window.events.restored += lambda: setattr(hud, "minimized", False)
        hud.closing = True  # until the page is up, X simply closes
        started_set = started.set

        def on_started():
            hud.closing = False
            started_set()
        started.set = on_started
        if jarvis_update.test_address():  # lets the Windows build's test click in this window
            webview.settings["REMOTE_DEBUGGING_PORT"] = 9222
        webview.start(supervise, gui=gui)
    except Exception as e:
        raise fallback(f"Reason: {type(e).__name__}: {e}")
    if failed:
        raise fallback(failed[0])
