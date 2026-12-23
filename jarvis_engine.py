"""What JARVIS does, without how it looks. Both windows (jarvis_hud and the classic jarvis_gui) build on this.

Work happens on background threads, which only put items on `self.q`. The window's own thread
drains it with `drain()`, so everything below the "view" line runs on that one thread.
"""
import queue
import sys
import threading
import time

import jarvis
import jarvis4_core as j4
import jarvis_ai
import jarvis_v3

VERSION = "5.0"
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
        self.listening, self.hk, self.hotkey = False, None, jarvis.HOTKEY
        self.thinking = False               # the AI is working, as opposed to a built-in command
        self.muted = False
        self.tray_icon = None
        self.wake_listener = None
        self.recording = threading.Event()  # set while a command is being recorded
        self.listen_pending = False         # asked to listen while busy: listen when free
        self.last_hotkey = 0.0
        self.last_wake_message = ""
        self.wake_state = "off"
        self.metrics_snapshot = {}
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
        self.refresh_all()
        jarvis_v3.start_monitor(jarvis, callback=lambda snap: self.q.put(("metrics", snap)), interval=2.0)
        j4.start_smart_monitor(30)
        if self.wake_enabled:
            self.start_wake_word()

        def hello():
            jarvis.warm_mic()
            jarvis.say(f"Systems online. JARVIS {VERSION} is ready.")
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

    def command(self, text, overlay=False):
        print(f"You: {text}")
        res = jarvis.handle(text)
        if res is None:
            jarvis.say("Goodbye.")
            self.q.put(("quit",))
            return
        if overlay:
            self.q.put(("ov", "answer", res[0]))
        jarvis.say(*res)

    def toggle_mic(self):
        """Hotkey / Speak button: start listening, or cancel if already listening."""
        if self.recording.is_set():
            jarvis.CANCEL.set()
        else:
            if jarvis.SPEAKING.is_set():
                jarvis.STOP_SPEAKING.set()  # cut the reply short, then listen
            self.mic()

    def on_hotkey(self):
        """Holding a key down repeats it. Without this, a long press starts and then cancels."""
        now = time.monotonic()
        held = now - self.last_hotkey < 0.6
        self.last_hotkey = now
        if not held:
            self.toggle_mic()

    def mic(self, max_wait=15):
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

    def change_hotkey(self):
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
            if self.bind_hotkey(combo):
                jarvis.save_setting("hotkey", combo)
                print(f"(hotkey set to {combo})")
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
        jarvis.STOP_SPEAKING.set()
        jarvis.CANCEL.set()
        for stop in (lambda: self.wake_listener and self.wake_listener.stop(), jarvis_v3.stop_monitor,
                     j4.stop_smart_monitor, j4.stop_remote, lambda: self.tray_icon and self.tray_icon.stop()):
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
        self.show_line("dim" if line.startswith("(") else self.block, line)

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
            if self.listen_pending:
                self.mic()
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
            if args[1] and not self.busy:
                self.run(lambda: jarvis.say(args[0]))
        elif kind == "voice_chat_next":
            if self.voice_chat_enabled:
                self.after(350, self.mic)
        elif kind == "call":
            args[0]()
