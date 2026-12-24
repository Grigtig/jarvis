"""What JARVIS does, without how it looks. Both windows (jarvis_hud and the classic jarvis_gui) build on this.

Work happens on background threads, which only put items on `self.q`. The window's own thread
drains it with `drain()`, so everything below the "view" line runs on that one thread.
"""
import datetime
import queue
import sys
import threading
import time

import jarvis
import jarvis4_core as j4
import jarvis_ai
import jarvis_sessions
import jarvis_setups
import jarvis_update
import jarvis_v3
import jarvis_vision
import jarvis_pilot
import jarvis_presence
import jarvis_warnings
import jarvis_lookup
from jarvis_coach import COACH, MODES
from jarvis_remote import REMOTE

VERSION = jarvis_update.installed_version()
ORIG_SPEAK = jarvis.speak


def format_card(text):
    """Turns a spoken-style reply into tidy card text (drops the heading, uses bullets)."""
    lines = text.splitlines()
    if len(lines) > 1 and lines[0].rstrip().endswith(":"):
        lines = lines[1:]
    out = []
    for line in lines:
        s = line.strip()
        out.append("\u2022 " + s[2:].strip() if s.startswith("- ") else s)
    return "\n".join(out)


def _weather():
    text = jarvis_v3.weather(jarvis.load_settings().get("weather_location", ""))
    return "Weather\n" + text, text


def print_line(text):
    print(text)  # looked up when called, so it follows sys.stdout into the conversation


class Pipe:
    """Catches print() output from jarvis.py and sends it to the chat panel."""
    def __init__(self, q):
        self.q, self.buf = q, ""

    def write(self, s):
        self.buf += s
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            if line.strip():
                self.q.put(line)

    def flush(self):
        pass


class Engine:
    def __init__(self):
        self.q, self.busy, self.block = queue.Queue(), False, "jarvis"
        self.pilot = jarvis_pilot.Pilot(changed=lambda: self.q.put(("call", self.show_pilot)), notice=lambda text: self.q.put(("alert", text, True)))
        self.listening, self.hk, self.hotkey = False, None, jarvis.HOTKEY
        self.thinking = False               # the AI is working, as opposed to a built-in command
        self.muted = False
        self.tray_icon = None
        self.wake_listener = None
        self.recording = threading.Event()  # set while a command is being recorded
        self.waiting_answer = None          # a Yes or No pressed while busy: answer when free
        self.listen_pending = False         # asked to listen while busy: listen when free
        self.last_hotkey = 0.0
        self.last_wake_message = ""
        self.wake_state = "off"
        self.metrics_snapshot = {}
        self.look_key, self.last_look = None, 0.0
        self.waiting_report = None          # a session report that came while he was busy
        self.waiting_alerts = []            # reminders and alerts that came while he was busy
        sys.stdout = sys.stderr = Pipe(self.q)
        settings = jarvis.load_settings()
        self.hotkey = jarvis.HOTKEY
        if not settings.get("wake_word_v41"):
            # The wake word could never start before 4.1, so an old "off" was not a real choice.
            jarvis.save_setting("wake_word_enabled", True)
            settings = jarvis.save_setting("wake_word_v41", True)
        self.wake_enabled = bool(settings.get("wake_word_enabled", False))
        self.voice_chat_enabled = bool(settings.get("voice_chat_enabled", False))
        self.overlay_enabled = bool(settings.get("overlay", True))
        self.look_hotkey = settings.get("look_hotkey", "f8")
        self.session_spoken = bool(settings.get("session_spoken", True))
        self.warnings = jarvis_warnings.Warnings(settings, changed=lambda state: self.q.put(("warning_settings", state)))
        self.presence = jarvis_presence.Presence(settings, changed=lambda mood: self.show_mood(mood))
        self.tracker = jarvis_sessions.Tracker(on_end=lambda session: self.q.put(("session", session)))
        COACH.set(False)  # it only ever starts when asked
        COACH.say, COACH.busy, COACH.tell = self.coach_say, self.is_busy, print_line
        COACH.changed = lambda: self.q.put(("call", self.show_coach))
        jarvis_vision.ON_LOOK = lambda look: self.q.put(("call", lambda: (self.warnings.saw(look), self.show_look(look))))
        COACH.set_mode(settings.get("coach_mode") if isinstance(settings.get("coach_mode"), str) and settings["coach_mode"] in MODES else "general")
        self.setups = jarvis_setups.Manager(jarvis, tell=lambda text: self.q.put(("alert", text, True)))
        jarvis_setups.MANAGER = self.setups
        jarvis_lookup.ON_SOURCE = lambda source: self.q.put(("call", lambda: getattr(self, "show_source", lambda s: None)(source)))
        REMOTE.ask = lambda text, run: self.call(self.ask, text, run)
        REMOTE.status = lambda: {"activity": self.doing()}
        REMOTE.changed = lambda: self.q.put(("call", self.show_remote))
        self.updates = jarvis_update.Updater()
        self.updates.changed = lambda: self.q.put(("call", self.show_update))
        self.update_told = ""               # the version already announced in the conversation
        self.sources = {
            "news": lambda: jarvis.get_news(5), "deals": lambda: jarvis.get_deals(5),
            "trending": lambda: jarvis.get_trending(5), "wish": lambda: jarvis.get_wishlist_deals(5),
            "weather": _weather}
        try:
            import jarvis_extras
            jarvis_extras.jv = jarvis
            jarvis_extras.ALERT = lambda message, speak=True: self.q.put(("alert", message, speak))
        except Exception:
            pass

    def start(self):
        """Everything that runs in the background. Call once the window is up."""
        self.setup_tray()
        self.bind_hotkey(self.hotkey)
        self.bind_look(self.look_hotkey)
        if jarvis.read_settings().get("remote_on"):
            print(f"({REMOTE.turn(True)})")
        self.refresh_all()
        jarvis_v3.start_monitor(jarvis, callback=lambda snap: self.q.put(("metrics", snap)), interval=2.0)
        j4.start_smart_monitor(30)
        if self.wake_enabled:
            self.start_wake_word()
        self.after_update()

        def hello():
            jarvis.warm_mic()
            jarvis.say(self.presence.hello(VERSION, jarvis.read_settings().get("greeted_day")))
            jarvis.save_setting("greeted_day", datetime.date.today().isoformat())
            issue = jarvis_ai.problem(jarvis.OLLAMA_MODEL)
            print(f"({issue})" if issue else f"(AI: {jarvis.OLLAMA_MODEL}, running on this PC)")
        self.run(hello)

    # ---------------------------------------------------------------- the view fills these in
    def after(self, ms, fn): raise NotImplementedError
    def show_line(self, who, text): pass          # who: jarvis, you or dim
    def show_card(self, key, text): pass
    def show_busy(self): pass                     # busy, listening or thinking changed
    def show_hotkey(self): pass
    def show_metrics(self, snap): pass
    def show_wake(self): pass                     # self.wake_state changed
    def show_error(self): pass
    def show_alert(self): pass
    def show_look(self, look): pass               # he looked at the screen
    def show_coach(self): pass                    # Live Coach changed
    def show_warning_settings(self, state): pass   # warning voice/settings changes
    def show_mood(self, mood): pass               # awake, resting or hot
    def show_remote(self): pass                   # the phone remote or its phones changed
    def show_update(self):                        # self.updates changed
        u = self.updates
        if u.state == "available" and u.found["version"] != self.update_told:
            self.update_told = u.found["version"]
            print(f"(JARVIS {self.update_told} is available. It's in Settings, Updates.)")
    def show_overlay(self, state, text): pass
    def fade_overlay(self): pass
    def show_window(self): pass
    def close_window(self): pass

    # ---------------------------------------------------------------- work
    def refresh(self, key):
        self.show_card(key, "Loading...")

        def job():
            try:
                text = self.sources[key]()[0]
            except Exception:
                text = "Couldn't load this right now."
            self.q.put(("card", key, text))
        threading.Thread(target=job, daemon=True).start()

    def run(self, fn):
        if self.busy:
            return
        self.busy = True
        self.show_busy()

        def wrap():
            try:
                fn()
            except Exception as e:
                print(f"(error: {e})")
            finally:
                self.q.put(("idle",))
        threading.Thread(target=wrap, daemon=True).start()

    def call(self, fn, *args):
        """Run something on the engine's thread, from any other thread, and wait for its result."""
        box, done = {}, threading.Event()

        def job():
            try:
                box["value"] = fn(*args)
            except Exception as e:
                box["error"] = e
            finally:
                done.set()
        self.q.put(("call", job))
        if not done.wait(15):
            raise TimeoutError("JARVIS did not answer. Please try again.")
        if "error" in box:
            raise box["error"]
        return box.get("value")

    def show_pilot(self):
        state = self.pilot.public()
        if state["on"]:
            self.show_overlay("msg", "Moving. Move your mouse to cancel this action. Escape turns pilot mode off." if state["moving"] else "Apps only. Move your mouse freely between requests.")
        else:
            self.show_overlay("msg", "Pilot mode off.")
            self.fade_overlay()

    def set_pilot(self, on):
        was_on = self.pilot.on
        result = self.pilot.set(bool(on))
        if on and not result:
            print("(" + (self.pilot.last_error or "Pilot mode needs Windows and access to your mouse.") + ")")
        if on and not was_on and result and self.pilot.speech_note:
            self.q.put(("alert", self.pilot.speech_note, True))
        return result

    def ask(self, text, run=None):
        """Something typed. Returns False when JARVIS is busy, so the sender can keep it."""
        text = text.strip()
        if run is None and getattr(self, "pilot", None) and self.pilot.on and jarvis_pilot.is_off(text):
            self.pilot.stop()
            jarvis.STOP_SPEAKING.set()
            return True
        if not text or self.busy:
            return False
        self.run(lambda: self.command(text, run=run))
        return True

    def is_busy(self):
        return self.busy or self.listening or self.recording.is_set() or jarvis.SPEAKING.is_set()

    def doing(self):
        speaking = jarvis.SPEAKING.is_set() and not self.muted
        return ("listening" if self.listening else "speaking" if speaking else
                "thinking" if self.thinking else "working" if self.busy else "idle")

    def command(self, text, overlay=False, run=None):
        print(f"You: {text}")
        # Only direct desktop text/microphone input enters the pilot router.
        # Remote, plugins, routines, coaching and AI replies keep the existing router.
        token = jarvis_pilot.LOCAL_INPUT.set(run is None)
        try:
            pilot = getattr(self, "pilot", None)
            answer = pilot.handle(text) if run is None and pilot else None
            warnings = self.call(self.warnings.handle, text, self.metrics_snapshot) if answer is None and getattr(self, "warnings", None) else None
            presence = self.call(self.presence.handle, text, self.metrics_snapshot, self.warnings.heat_limit) if answer is None and not warnings and getattr(self, "presence", None) else None
            res = (answer, answer) if answer is not None else warnings or presence or (run or jarvis.handle)(text)
        finally:
            jarvis_pilot.LOCAL_INPUT.reset(token)
        if res is None:
            jarvis.say("Goodbye.")
            self.q.put(("quit",))
            return
        if overlay:
            self.q.put(("ov", "answer", res[0]))
        jarvis.say(*res)
        asked = jarvis.question()
        if overlay and asked and not self.voice_chat_enabled:  # asked by voice, so answered by voice
            self.q.put(("answer_next", asked["id"]))

    def answer(self, ident, yes):
        """The Yes or No button of one question. An old button does nothing."""
        asked = jarvis.question()
        if not asked or asked["id"] != ident:
            return False
        if self.busy:  # still saying the question, or listening for the answer
            self.waiting_answer = (ident, yes)
            self.listen_pending = False
            jarvis.STOP_SPEAKING.set()
            if self.recording.is_set():
                jarvis.CANCEL.set()
        else:
            self.ask("Yes" if yes else "No")
        return True

    def toggle_mic(self):
        """Hotkey / Speak button: start listening, or cancel if already listening."""
        if jarvis_lookup.ACTIVE.is_set():
            jarvis_lookup.cancel()
            jarvis.STOP_SPEAKING.set()
            return
        if self.recording.is_set():
            jarvis.CANCEL.set()
        else:
            if jarvis.SPEAKING.is_set():
                jarvis.STOP_SPEAKING.set()  # cut the reply short, then listen
            self.mic()

    # ---------------------------------------------------------------- looking and coaching
    def look(self):
        """The look key or button: what should I do, from what is on screen."""
        now = time.monotonic()
        held, self.last_look = now - self.last_look < 0.6, now
        if held or self.busy:
            return False
        self.q.put(("ov", "thinking", "Looking at your screen"))
        self.run(lambda: self.command("What should I do?", overlay=True))
        return True

    def coach_say(self, advice):
        """Called by the coach. Advice that has to wait is out of date, so it is dropped instead."""
        if self.is_busy():
            return False
        self.q.put(("coach_says", advice))
        return True

    def give_report(self, session):
        display, spoken = jarvis_sessions.report(session)
        if self.busy:
            self.waiting_report = session
        elif self.session_spoken:
            self.run(lambda: jarvis.say(display, spoken))
        else:
            print("JARVIS: " + display)

    def bind_look(self, combo):
        """The second global hotkey: look at the game."""
        try:
            import keyboard
            key = keyboard.add_hotkey(combo, lambda: self.q.put(("call", self.look)))
        except ImportError:
            return False
        except Exception as e:
            print(f"(couldn't set the look key '{combo}': {e})")
            return False
        if self.look_key is not None:
            try:
                keyboard.remove_hotkey(self.look_key)
            except Exception:
                pass
        self.look_key, self.look_hotkey = key, combo
        self.q.put(("hotkey_set",))
        return True

    def on_hotkey(self):
        """Holding a key down repeats it. Without this, a long press starts and then cancels."""
        now = time.monotonic()
        held = now - self.last_hotkey < 0.6
        self.last_hotkey = now
        if not held:
            self.toggle_mic()

    def mic(self, max_wait=15):
        if self.pilot.on and self.pilot.active:
            self.pilot.stop()  # the wake word/hotkey never waits behind a moving mouse
        if self.busy:
            self.listen_pending = True  # dispatch() starts it as soon as JARVIS is free
            return
        self.listen_pending = False
        jarvis.CANCEL.clear()
        self.recording.set()

        def job():
            self.q.put(("listening", True))
            self.q.put(("ov", "listening", ""))
            heard, audio, failed = "", None, False
            try:
                if jarvis.load_settings().get("activation_sound", True):
                    try:
                        jarvis_v3.play_activation_sound()
                    except Exception:
                        pass  # no speakers: still listen
                heard, audio = jarvis.listen(None if self.voice_chat_enabled else max_wait)
            except Exception as e:
                failed = True
                print(f"(microphone problem: {e})")
                self.q.put(("ov", "msg", "Microphone problem. Check the chat panel."))
            finally:
                self.recording.clear()
                self.q.put(("listening", False))
            if failed:
                return
            if audio is None:
                stopped = jarvis.CANCEL.is_set()
                print("(cancelled)" if stopped else "(I didn't hear anything)")
                self.q.put(("ov", "msg", "Cancelled" if stopped else "I didn't hear anything"))
                return
            if heard:
                jarvis.update_pace(audio, heard)
                self.q.put(("ov", "thinking", heard))
                try:
                    self.command(heard, overlay=True)
                finally:
                    if self.voice_chat_enabled:
                        self.q.put(("voice_chat_next",))
                return
            print("(I didn't catch that)")
            self.q.put(("ov", "msg", "I didn't catch that"))
            if self.voice_chat_enabled:
                self.q.put(("voice_chat_next",))
        self.run(job)

    def bind_hotkey(self, combo):
        """Global hotkey (works while you're in a game). Needs: pip install keyboard"""
        try:
            import keyboard
        except ImportError:
            print("(global hotkey needs the 'keyboard' add-on. F2 still works while this window is focused.)")
            return False
        if self.hk is not None and combo == self.hotkey:
            return True
        try:
            old, self.hk = self.hk, keyboard.add_hotkey(combo, lambda: self.q.put(("hotkey",)))
            if old is not None:  # only drop the old key once the new one works
                try:
                    keyboard.remove_hotkey(old)
                except Exception:
                    pass
        except Exception as e:
            print(f"(couldn't set hotkey '{combo}': {e})")
            return False
        self.hotkey = combo
        self.q.put(("hotkey_set",))
        return True

    def change_hotkey(self, look=False):
        def job():
            try:
                import keyboard
            except ImportError:
                print("(hotkeys need the 'keyboard' add-on: pip install keyboard)")
                return
            print("(press the key combination you want, then let go...)")
            try:
                combo = keyboard.read_hotkey(suppress=False)
            except Exception as e:
                print(f"(couldn't read your keys: {e})")
                return
            if combo == (self.hotkey if look else self.look_hotkey):
                print("(that key is already used by JARVIS. Pick another one.)")
                self.q.put(("hotkey_set",))
            elif (self.bind_look if look else self.bind_hotkey)(combo):
                jarvis.save_setting("look_hotkey" if look else "hotkey", combo)
                print(f"({'look key' if look else 'hotkey'} set to {combo})")
        threading.Thread(target=job, daemon=True).start()

    def start_wake_word(self):
        if self.wake_listener:
            self.wake_listener.stop()
        self.last_wake_message = ""
        settings = jarvis.load_settings()
        self.wake_listener = jarvis_v3.WakeWordListener(
            on_wake=lambda: self.q.put(("wake",)),
            on_status=lambda state, message: self.q.put(("wake_status", state, message)),
            threshold=float(settings.get("wake_sensitivity", 0.55)),
            microphone=jarvis.MICROPHONE,
            is_muted=lambda: self.recording.is_set() or jarvis.SPEAKING.is_set())
        self.wake_listener.start()

    def refresh_all(self):
        for key in self.sources:
            self.refresh(key)
        self.after(600000, self.refresh_all)  # every 10 minutes

    # ---------------------------------------------------------------- switches and settings
    def set_mute(self, on):
        self.muted = bool(on)
        jarvis.speak = (lambda t: None) if on else ORIG_SPEAK
        if on:
            jarvis.STOP_SPEAKING.set()

    def set_voice_chat(self, on):
        self.voice_chat_enabled = bool(on)
        jarvis.save_setting("voice_chat_enabled", self.voice_chat_enabled)
        print("(Voice chat enabled. Jarvis will listen again after each reply.)" if on else "(Voice chat disabled.)")

    def set_wake(self, on):
        self.wake_enabled = bool(on)
        jarvis.save_setting("wake_word_enabled", self.wake_enabled)
        if on:
            self.start_wake_word()
        elif self.wake_listener:
            self.wake_listener.stop()
            self.wake_state = "off"
            self.show_wake()
            print("(Wake word disabled.)")

    def set_overlay(self, on):
        self.overlay_enabled = bool(on)
        jarvis.save_setting("overlay", self.overlay_enabled)

    def set_startup(self, on):
        """Returns whether Windows startup is on afterwards."""
        try:
            ok, message = jarvis_v3.set_startup(bool(on))
        except OSError as e:
            ok, message = False, f"Windows startup could not be changed: {e}"
        if ok:
            jarvis.save_setting("startup_enabled", bool(on))
        print(f"({message})")
        return bool(on) if ok else not on

    def set_session_spoken(self, on):
        self.session_spoken = bool(on)
        jarvis.save_setting("session_spoken", self.session_spoken)

    def save_vision(self, name):
        name = name.strip()
        if not name or jarvis_ai.is_cloud(name):
            return "Pick a model that runs on this PC."
        jarvis.save_setting("vision_model", name)
        print(f"(Screen vision: {name} on this PC.)")
        return ""

    def save_profile(self, steam, weather):
        jarvis.save_setting("steam_profile", steam.strip())
        jarvis.save_setting("weather_location", weather.strip())
        print(f"(saved. Wishlist profile: {jarvis.STEAM_PROFILE or 'none'})")
        self.refresh("wish")
        self.refresh("weather")

    def save_voice(self, microphone, level, sound):
        """Returns a problem to show, or "" when saved."""
        if self.recording.is_set():
            return "Finish speaking first, then save the voice settings."
        changed = microphone != jarvis.MICROPHONE
        jarvis.save_setting("wake_sensitivity", round(float(level), 2))
        jarvis.save_setting("activation_sound", bool(sound))
        jarvis.save_setting("microphone", microphone)
        if changed:
            jarvis.reset_mic()
        if self.wake_enabled:
            self.start_wake_word()
        print("(Voice settings saved.)")
        return ""

    def save_ai(self, name, backup, key):
        """Returns a problem to show, or "" when saved."""
        name, key = name.strip(), key.strip()
        if not name or jarvis_ai.is_cloud(name):
            return "Pick a model that runs on this PC."
        if backup and not (key or jarvis.API_KEY):
            return "Add a Groq key to use the backup, or turn it off."
        jarvis.save_setting("ollama_model", name)
        jarvis.save_setting("groq_backup", bool(backup))
        if key:
            jarvis.save_setting("groq_api_key", key)
        print(f"(AI: {name} on this PC. Groq backup: {'on' if jarvis.GROQ_BACKUP else 'off'}.)")
        return ""

    def model_note(self, name, installed, facts):
        """One line about a model. `installed` is None until Ollama has answered."""
        if not name:
            return "Pick a model or type a name from ollama.com/library."
        if installed is None:
            return jarvis_ai.SUGGESTED.get(name, "")
        full = jarvis_ai.full_name(name)
        if full not in installed:
            return f"Not downloaded yet. {jarvis_ai.SUGGESTED.get(name, '')}".strip()
        text = "Downloaded. " + ("Can read images." if "vision" in facts.get(full, []) else
                                 "Text only, can't read images.")
        if name in jarvis_ai.ALWAYS_THINKS:
            text += f" Thinks before every answer, so it's slow. {jarvis_ai.ALWAYS_THINKS[name]} answers directly."
        return text

    # ---------------------------------------------------------------- updates
    window_kind = "classic"  # what this window calls itself in jarvis_update.report_open

    def after_update(self):
        """At start: report what the last update did, fix the startup entry and look for a newer version."""
        if not jarvis_update.is_installed():
            return
        jarvis_update.report_open(self.window_kind)
        result = jarvis_update.take_result()
        if result.get("ok"):
            print(f"(Updated from {result.get('from')} to {VERSION}.)")
        elif result:
            jarvis.save_setting("update_failed", result.get("to", ""))
            print(f"(The update to {result.get('to')} didn't work: {result.get('reason')}. You're on {VERSION}.)")
        if jarvis_v3.startup_enabled(jarvis):
            try:
                jarvis_v3.set_startup(True)  # an older JARVIS may have left its own path there
            except OSError:
                pass
        if not j4.is_offline_mode():
            threading.Thread(target=self.look_for_update, daemon=True).start()

    def look_for_update(self):
        self.updates.check(quiet=True)
        found = self.updates.found
        if found and found["version"] == jarvis.read_settings().get("update_failed"):
            self.updates.set("idle")  # it didn't work here before, so only offer it when asked

    def check_update(self):
        threading.Thread(target=self.updates.check, daemon=True).start()

    def get_update(self):
        """Download, then install and reopen. A game always comes first."""
        def job():
            if self.updates.state == "ready" or self.updates.download():
                self.q.put(("call", self.install_update))
        if self.playing():
            return
        threading.Thread(target=job, daemon=True).start()

    def playing(self):
        """True, and says so, when a game is running."""
        game = self.metrics_snapshot.get("game")
        if game:
            self.updates.set(self.updates.state, f"Quit {game} first. JARVIS never updates while you play.")
        return bool(game)

    def install_update(self):
        if not self.playing() and self.updates.install(self.window_kind):
            print("(Installing the update. JARVIS opens again by itself.)")
            self.after(600, self.exit_app)

    def allow_fps(self):
        print(f"({jarvis_v3.allow_fps()})")

    # ---------------------------------------------------------------- tray and exit
    def setup_tray(self):
        try:
            import pystray
            from PIL import Image, ImageDraw
            image = Image.new("RGBA", (64, 64), (7, 11, 20, 255))
            draw = ImageDraw.Draw(image)
            draw.ellipse((7, 7, 57, 57), outline=(0, 212, 255, 255), width=4)
            draw.ellipse((19, 19, 45, 45), outline=(0, 212, 255, 255), width=2)
            draw.line((22, 33, 29, 25, 35, 39, 43, 29), fill=(0, 212, 255, 255), width=3)
            menu = pystray.Menu(
                pystray.MenuItem("Open JARVIS", lambda icon, item: self.q.put(("call", self.show_window)), default=True),
                pystray.MenuItem("Listen now", lambda icon, item: self.q.put(("call", self.toggle_mic))),
                pystray.MenuItem("Exit", lambda icon, item: self.q.put(("call", self.exit_app))))
            self.tray_icon = pystray.Icon("JARVIS", image, f"JARVIS {VERSION}", menu)
            self.tray_icon.run_detached()
        except Exception as e:
            self.tray_icon = None
            print(f"(system tray unavailable: {e})")

    def exit_app(self):
        self.pilot.close()
        jarvis.STOP_SPEAKING.set()
        jarvis.CANCEL.set()
        self.tracker.on_end = lambda session: None
        for stop in (self.setups.close, lambda: COACH.set(False), self.tracker.finish, lambda: self.wake_listener and self.wake_listener.stop(), jarvis_v3.stop_monitor,
                     j4.stop_smart_monitor, REMOTE.stop, lambda: self.tray_icon and self.tray_icon.stop()):
            try:
                stop()
            except Exception:
                pass
        self.close_window()

    # ---------------------------------------------------------------- the queue, on the window's thread
    def add_line(self, line):
        if line.startswith("JARVIS:"):
            self.block = "jarvis"
        elif line.startswith("You:"):
            self.block = "you"
        if line.startswith("(thinking"):
            self.thinking = True
            self.show_busy()
        if line.startswith(("(error:", "(microphone problem")):
            self.show_error()
        who = "dim" if line.startswith("(") else self.block
        first = line.startswith(("You:", "JARVIS:"))
        REMOTE.note(who, line.split(":", 1)[1].strip() if first else line, first)
        self.show_line(who, line)

    def drain(self):
        try:
            while True:
                self.dispatch(self.q.get_nowait())
        except queue.Empty:
            pass

    def dispatch(self, item):
        if not isinstance(item, tuple):
            self.add_line(item)
            return
        kind, *args = item
        if kind == "card":
            self.show_card(*args)
        elif kind == "idle":
            self.busy = self.thinking = False
            self.show_busy()
            self.fade_overlay()
            if getattr(self, "pilot", None) and self.pilot.on:
                self.show_pilot()
            waiting, self.waiting_answer = self.waiting_answer, None
            if waiting and self.answer(*waiting):
                pass
            elif self.listen_pending:
                self.mic()
            elif self.waiting_alerts:
                text = self.waiting_alerts.pop(0)
                self.run(lambda: jarvis.say(text))
            elif self.waiting_report:
                report, self.waiting_report = self.waiting_report, None
                self.give_report(report)
        elif kind == "ov":
            if self.overlay_enabled:
                self.show_overlay(*args)
        elif kind == "quit":
            self.after(300, self.exit_app)
        elif kind == "listening":
            self.listening = args[0]
            self.show_busy()
        elif kind == "hotkey":
            self.on_hotkey()
        elif kind == "hotkey_set":
            self.show_hotkey()
        elif kind == "metrics":
            self.metrics_snapshot = args[0]
            self.show_metrics(args[0])
            self.tracker.feed(args[0])
            self.warnings.deliver(self, args[0])
            self.presence.deliver(self, args[0])
            self.setups.feed(args[0])
        elif kind == "warning_settings":
            self.show_warning_settings(args[0])
        elif kind == "session":
            self.give_report(args[0])
        elif kind == "coach_says":
            if not self.is_busy():
                if self.overlay_enabled:
                    self.show_overlay("answer", args[0])
                self.run(lambda: jarvis.say(args[0]))
        elif kind == "wake":
            if self.wake_enabled:
                self.mic(max_wait=8)
        elif kind == "wake_status":
            state, message = args
            if self.wake_enabled:
                self.wake_state = state
                self.show_wake()
                if state != "starting" and message != self.last_wake_message:
                    self.last_wake_message = message
                    print(f"({message})")  # the full text, in the chat panel
        elif kind == "alert":
            print(f"(ALERT: {args[0]})")
            self.show_alert()
            if self.overlay_enabled:
                self.show_overlay("answer", args[0])  # seen in a game, where the window is hidden
            if args[1]:
                if self.busy:  # never dropped: said as soon as he is free
                    self.waiting_alerts.append(args[0])
                else:
                    self.run(lambda: jarvis.say(args[0]))
        elif kind == "voice_chat_next":
            if self.voice_chat_enabled:
                self.after(350, self.mic)
        elif kind == "answer_next":
            def listen():
                asked = jarvis.question()
                if asked and asked["id"] == args[0] and not self.busy:
                    self.mic(max_wait=8)
            self.after(350, listen)
        elif kind == "call":
            args[0]()
