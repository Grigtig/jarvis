#!/usr/bin/env python3
"""JARVIS - dashboard interface. Uses jarvis.py as its brain (keep both files together)."""
import json
import os
import queue
import sys
import threading
import time
import math
import tkinter as tk
import webbrowser
from tkinter import scrolledtext, simpledialog, ttk

import jarvis
import jarvis_ai
import jarvis_v3
import jarvis4_core as j4

ORIG_SPEAK = jarvis.speak
BG, SIDE, PANEL, EDGE = "#0a0f1a", "#070b14", "#111a2b", "#1e2d45"
CYAN, TEXT, DIM, GOLD = "#00d4ff", "#cfe8ff", "#5d7a99", "#ffb703"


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


def short(text, lines=8, chars=420):
    """Trims a reply to fit the small in-game overlay."""
    s = "\n".join(format_card(text).splitlines()[:lines])
    return s if len(s) <= chars else s[:chars - 1] + "\u2026"


def no_activate(win):
    """Windows: stop the overlay from taking keyboard focus away from your game."""
    try:
        import ctypes
        win.update_idletasks()
        user32 = ctypes.windll.user32
        hwnd = user32.GetParent(win.winfo_id()) or win.winfo_id()
        style = user32.GetWindowLongW(hwnd, -20)
        user32.SetWindowLongW(hwnd, -20, style | 0x08000000 | 0x00000080)  # NOACTIVATE + TOOLWINDOW
    except Exception:
        pass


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


class App:
    def __init__(self, root):
        self.root, self.q, self.busy, self.block = root, queue.Queue(), False, "jarvis"
        self.listening, self.hk, self.hotkey, self.pulse = False, None, jarvis.HOTKEY, 0
        self.tray_icon = None
        self.wake_listener = None
        self.wake_enabled = False
        self.voice_chat_enabled = False
        self.recording = threading.Event()  # set while a command is being recorded
        self.listen_pending = False         # asked to listen while busy: listen when free
        self.last_hotkey = 0.0
        self.last_wake_message = ""
        self.metrics_snapshot = {}
        sys.stdout = sys.stderr = Pipe(self.q)
        jarvis.load_settings()
        self.hotkey = jarvis.HOTKEY
        if not jarvis.load_settings().get("wake_word_v41"):
            # The wake word could never start before 4.1, so an old "off" was not a real choice.
            jarvis.save_setting("wake_word_enabled", True)
            jarvis.save_setting("wake_word_v41", True)
        try:
            import jarvis_extras
            jarvis_extras.jv = jarvis
            jarvis_extras.ALERT = lambda message, speak=True: self.q.put(("alert", message, speak))
        except Exception:
            pass

        root.title("J.A.R.V.I.S")
        root.geometry("1180x760")
        root.minsize(1040, 690)
        root.configure(bg=BG)
        root.columnconfigure(1, weight=1)
        root.rowconfigure(0, weight=1)

        self.build_sidebar()
        self.build_center()
        self.build_chat()
        self.ov_visible, self.ov_after = False, None
        self.build_overlay()
        self.setup_tray()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        self.bind_hotkey(self.hotkey)
        root.bind("<F2>", lambda e: self.toggle_mic())
        self.poll()
        self.animate()
        self.refresh_all()
        jarvis_v3.start_monitor(jarvis, callback=lambda snap: self.q.put(("metrics", snap)), interval=2.0)
        j4.start_smart_monitor(30)
        settings = jarvis.load_settings()
        self.wake_enabled = bool(settings.get("wake_word_enabled", False))
        self.voice_chat_enabled = bool(settings.get("voice_chat_enabled", False))
        if self.wake_enabled:
            self.start_wake_word()

        def hello():
            jarvis.warm_mic()
            jarvis.say("Systems online. JARVIS 4.2.1 is ready.")
            issue = jarvis_ai.problem(jarvis.OLLAMA_MODEL)
            print(f"({issue})" if issue else f"(AI: {jarvis.OLLAMA_MODEL}, running on this PC)")
        self.run(hello)
        if "--autostart" in sys.argv and self.tray_icon:
            self.root.after(500, self.root.withdraw)

    # ---------------------------------------------------------------- layout
    def flat(self, parent, text, cmd, fg=CYAN, bg=PANEL, anchor="center", slim=False, **kw):
        return tk.Button(parent, text=text, command=cmd, bg=bg, fg=fg, activebackground=CYAN,
                         activeforeground=BG, relief="flat", bd=0, cursor="hand2", anchor=anchor,
                         font=("Consolas", 10, "bold"), padx=10, pady=1 if slim else 6, **kw)

    def build_sidebar(self):
        side = tk.Frame(self.root, bg=SIDE, width=120)
        side.grid(row=0, column=0, sticky="ns")
        side.grid_propagate(False)
        tk.Label(side, text="J.A.R.V.I.S", bg=SIDE, fg=CYAN, font=("Consolas", 13, "bold")).pack(pady=(12, 8))
        for label, cmd in [("Home", "briefing"), ("News", "news"), ("Deals", "deals"),
                           ("Trending", "trending"), ("Wishlist", "wishlist"), ("My games", "my games"),
                           ("System", "system status"), ("Game coach", "game coach"),
                           ("Read screen", "read screen"), ("Agent", "agent system check"),
                           ("Plugins", "plugin list"), ("Remote", "remote access"),
                           ("Maintenance", "maintenance check"), ("Save replay", "save highlight")]:
            self.flat(side, label, lambda c=cmd: self.send(c), bg=SIDE, anchor="w", slim=True).pack(fill="x", padx=6)
        bottom = tk.Frame(side, bg=SIDE)
        bottom.pack(side="bottom", fill="x", pady=(0, 6))
        self.flat(bottom, "AI model", self.ai_settings, fg=DIM, bg=SIDE, anchor="w", slim=True).pack(fill="x", padx=6)
        self.flat(bottom, "Settings", self.settings, fg=DIM, bg=SIDE, anchor="w", slim=True).pack(fill="x", padx=6)
        self.flat(bottom, "Hotkey", self.change_hotkey, fg=DIM, bg=SIDE, anchor="w", slim=True).pack(fill="x", padx=6)
        self.flat(bottom, "Voice", self.voice_settings, fg=DIM, bg=SIDE, anchor="w", slim=True).pack(fill="x", padx=6)
        self.overlay_on = tk.BooleanVar(value=jarvis.load_settings().get("overlay", True))
        tk.Checkbutton(bottom, text="Game overlay", variable=self.overlay_on, command=self.save_overlay, bg=SIDE,
                       fg=DIM, selectcolor=PANEL, activebackground=SIDE, activeforeground=CYAN,
                       font=("Consolas", 10)).pack(anchor="w", padx=10)
        self.mute = tk.BooleanVar()
        tk.Checkbutton(bottom, text="Mute voice", variable=self.mute, command=self.toggle_mute, bg=SIDE, fg=DIM,
                       selectcolor=PANEL, activebackground=SIDE, activeforeground=CYAN,
                       font=("Consolas", 10)).pack(anchor="w", padx=10)
        self.wake_var = tk.BooleanVar(value=bool(jarvis.load_settings().get("wake_word_enabled", False)))
        self.wake_box = tk.Checkbutton(bottom, text="Hey Jarvis", variable=self.wake_var, command=self.toggle_wake_word, bg=SIDE,
                       fg=DIM, selectcolor=PANEL, activebackground=SIDE, activeforeground=CYAN,
                       font=("Consolas", 10))
        self.wake_box.pack(anchor="w", padx=10)
        self.voice_chat_var = tk.BooleanVar(value=bool(jarvis.load_settings().get("voice_chat_enabled", False)))
        tk.Checkbutton(bottom, text="Voice chat", variable=self.voice_chat_var, command=self.toggle_voice_chat,
                       bg=SIDE, fg=DIM, selectcolor=PANEL, activebackground=SIDE, activeforeground=CYAN,
                       font=("Consolas", 10)).pack(anchor="w", padx=10)
        self.startup_var = tk.BooleanVar(value=jarvis_v3.startup_enabled(jarvis))
        tk.Checkbutton(bottom, text="Start with Windows", variable=self.startup_var, command=self.toggle_startup,
                       bg=SIDE, fg=DIM, selectcolor=PANEL, activebackground=SIDE, activeforeground=CYAN,
                       font=("Consolas", 9)).pack(anchor="w", padx=10)
        self.offline_var = tk.BooleanVar(value=bool(jarvis.load_settings().get("offline_mode", False)))
        tk.Checkbutton(bottom, text="Offline mode", variable=self.offline_var,
                       command=lambda: self.send("offline mode on" if self.offline_var.get() else "offline mode off"),
                       bg=SIDE, fg=DIM, selectcolor=PANEL, activebackground=SIDE, activeforeground=CYAN,
                       font=("Consolas", 9)).pack(anchor="w", padx=10)

    def build_center(self):
        center = tk.Frame(self.root, bg=BG)
        center.grid(row=0, column=1, sticky="nsew", padx=12, pady=12)
        center.columnconfigure((0, 1), weight=1, uniform="c")
        center.rowconfigure((1, 2, 3, 4, 5), weight=1, uniform="r")

        head = tk.Frame(center, bg=BG)
        head.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        self.dot = tk.Canvas(head, width=22, height=22, bg=BG, highlightthickness=0)
        self.dot.pack(side="left")
        self.dot.create_oval(3, 3, 19, 19, outline=CYAN, width=2, tags="dot")
        tk.Label(head, text="JARVIS 4.2.1  /  COMMAND CENTRE", bg=BG, fg=TEXT,
                 font=("Consolas", 14, "bold")).pack(side="left", padx=8)
        self.avatar = tk.Canvas(head, width=74, height=74, bg=BG, highlightthickness=0)
        self.avatar.pack(side="left", padx=14)
        self.avatar.create_oval(5, 5, 69, 69, outline=CYAN, width=1, tags="avatar_ring")
        self.avatar.create_oval(12, 12, 62, 62, outline="#17617a", width=2, tags="avatar_halo")
        self.avatar.create_oval(21, 21, 53, 53, fill="#087caa", outline="#9beaff", width=2, tags="avatar_core")
        self.avatar.create_oval(27, 25, 39, 36, fill="#d8fbff", outline="", tags="avatar_shine")
        self.avatar.create_arc(17, 17, 57, 57, start=35, extent=115, style="arc", outline="#9beaff", width=2, tags="avatar_arc")
        self.status = tk.Label(head, text="ONLINE", bg=BG, fg=GOLD, font=("Consolas", 10, "bold"))
        self.status.pack(side="right")

        self.cards = {}
        self.sources = {
            "news": lambda: jarvis.get_news(5), "deals": lambda: jarvis.get_deals(5),
            "trending": lambda: jarvis.get_trending(5), "wish": lambda: jarvis.get_wishlist_deals(5),
            "system": lambda: (jarvis_v3.dashboard_text(), jarvis_v3.dashboard_text()),
            "game": lambda: (jarvis_v3.game_context(jarvis), jarvis_v3.game_context(jarvis)),
            "weather": lambda: ((lambda w: ("Weather\n" + w, w))(jarvis_v3.weather(jarvis.load_settings().get("weather_location", ""))))}
        layout = [("news", "Gaming headlines", 1, 0, 2), ("deals", "Steam deals", 2, 0, 1),
                  ("trending", "Trending games", 2, 1, 1), ("wish", "Wishlist on sale", 3, 0, 2),
                  ("system", "Live system telemetry", 4, 0, 1), ("game", "Detected game / coach", 4, 1, 1),
                  ("weather", "Weather / daily briefing", 5, 0, 2)]
        for key, title, row, col, span in layout:
            self.make_card(center, key, title).grid(row=row, column=col, columnspan=span,
                                                    sticky="nsew", padx=4, pady=4)

    def make_card(self, parent, key, title):
        f = tk.Frame(parent, bg=PANEL, highlightbackground=EDGE, highlightthickness=1)
        head = tk.Frame(f, bg=PANEL)
        head.pack(fill="x", padx=10, pady=(8, 2))
        tk.Label(head, text=title, bg=PANEL, fg=CYAN, font=("Consolas", 11, "bold")).pack(side="left")
        tk.Button(head, text="\u21BB", command=lambda: self.refresh(key), bg=PANEL, fg=DIM, relief="flat", bd=0,
                  cursor="hand2", activebackground=PANEL, activeforeground=CYAN,
                  font=("Consolas", 12)).pack(side="right")
        t = tk.Text(f, bg=PANEL, fg=TEXT, font=("Consolas", 10), relief="flat", wrap="word", height=4,
                    padx=10, pady=0, bd=0, highlightthickness=0, state="disabled", cursor="arrow")
        t.pack(fill="both", expand=True, pady=(0, 8))
        self.cards[key] = t
        return f

    def build_chat(self):
        chat = tk.Frame(self.root, bg=PANEL, width=330)
        chat.grid(row=0, column=2, sticky="ns", padx=(0, 12), pady=12)
        chat.grid_propagate(False)
        chat.rowconfigure(1, weight=1)
        chat.columnconfigure(0, weight=1)
        tk.Label(chat, text="Chat", bg=PANEL, fg=CYAN, font=("Consolas", 11, "bold"),
                 anchor="w").grid(row=0, column=0, sticky="ew", padx=12, pady=(10, 4))
        self.log = scrolledtext.ScrolledText(chat, bg=SIDE, fg=TEXT, font=("Consolas", 10), wrap="word",
                                             relief="flat", padx=10, pady=8, state="disabled", width=10)
        self.log.grid(row=1, column=0, sticky="nsew", padx=8)
        self.log.tag_config("jarvis", foreground=CYAN)
        self.log.tag_config("you", foreground="#ffffff")
        self.log.tag_config("dim", foreground=DIM)
        self.entry = tk.Entry(chat, bg=SIDE, fg=TEXT, insertbackground=CYAN, relief="flat", font=("Consolas", 11))
        self.entry.grid(row=2, column=0, sticky="ew", padx=8, pady=(8, 4), ipady=7)
        self.entry.bind("<Return>", lambda e: self.send())
        self.entry.focus()
        self.mic_btn = self.flat(chat, "\U0001F3A4 Speak", self.toggle_mic)
        self.mic_btn.grid(row=3, column=0, sticky="ew", padx=8, pady=(0, 10))

    # ---------------------------------------------------------------- cards
    def refresh(self, key):
        self.set_card(key, "Loading...")

        def job():
            try:
                text = self.sources[key]()[0]
            except Exception:
                text = "Couldn't load this right now."
            self.q.put(("card", key, text))
        threading.Thread(target=job, daemon=True).start()

    def refresh_all(self):
        for key in self.cards:
            self.refresh(key)
        self.root.after(600000, self.refresh_all)  # every 10 minutes

    def set_card(self, key, text):
        t = self.cards[key]
        t.config(state="normal")
        t.delete("1.0", "end")
        t.insert("end", format_card(text))
        t.config(state="disabled")

    # ---------------------------------------------------------------- work
    def run(self, fn):
        if self.busy:
            return
        self.busy = True
        self.status.config(text="WORKING...")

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

    def send(self, text=None):
        text = (text or self.entry.get()).strip()
        if not text or self.busy:
            return
        self.entry.delete(0, "end")
        self.run(lambda: self.command(text))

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
            self.listen_pending = True  # poll() starts it as soon as JARVIS is free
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
        self.q.put(("mic_label", f"\U0001F3A4 Speak ({combo})"))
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

    def toggle_mute(self):
        jarvis.speak = (lambda t: None) if self.mute.get() else ORIG_SPEAK

    def settings(self):
        d = jarvis.load_settings()
        v = simpledialog.askstring("Settings", "Steam profile name or ID (for wishlist deals):",
                                   initialvalue=jarvis.STEAM_PROFILE, parent=self.root)
        if v is not None:
            d["steam_profile"] = v.strip()
        weather = simpledialog.askstring("Settings", "Weather location (city or suburb, e.g. Penrith, Australia):",
                                         initialvalue=d.get("weather_location", ""), parent=self.root)
        if weather is not None:
            d["weather_location"] = weather.strip()
        jarvis.SETTINGS.write_text(json.dumps(d, indent=2))
        jarvis.load_settings()
        print(f"(saved. Wishlist profile: {jarvis.STEAM_PROFILE or 'none'})")
        self.refresh("wish")

    # ----------------------------------------------------------- JARVIS 4.1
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
                pystray.MenuItem("Open JARVIS", lambda icon, item: self.root.after(0, self.show_window), default=True),
                pystray.MenuItem("Listen now", lambda icon, item: self.root.after(0, self.toggle_mic)),
                pystray.MenuItem("Exit", lambda icon, item: self.root.after(0, self.exit_app)))
            self.tray_icon = pystray.Icon("JARVIS", image, "JARVIS 4.2.1", menu)
            self.tray_icon.run_detached()
        except Exception as e:
            self.tray_icon = None
            print(f"(system tray unavailable: {e})")

    def show_window(self):
        self.root.deiconify()
        self.root.lift()
        try:
            self.root.focus_force()
        except Exception:
            pass

    def on_close(self):
        if self.tray_icon:
            self.root.withdraw()
            print("(JARVIS is still running in the system tray. Use Exit to close it.)")
        else:
            self.exit_app()

    def exit_app(self):
        try:
            if self.wake_listener:
                self.wake_listener.stop()
            jarvis_v3.stop_monitor()
            j4.stop_smart_monitor()
            j4.stop_remote()
            if self.tray_icon:
                self.tray_icon.stop()
        except Exception:
            pass
        self.root.destroy()

    def toggle_startup(self):
        enabled = self.startup_var.get()
        ok, message = jarvis_v3.set_startup(enabled)
        if ok:
            jarvis.save_setting("startup_enabled", enabled)
        else:
            self.startup_var.set(not enabled)
        print(f"({message})")

    def toggle_voice_chat(self):
        self.voice_chat_enabled = self.voice_chat_var.get()
        jarvis.save_setting("voice_chat_enabled", self.voice_chat_enabled)
        if self.voice_chat_enabled:
            print("(Voice chat enabled. Jarvis will listen again after each reply.)")
        else:
            print("(Voice chat disabled.)")

    def toggle_wake_word(self):
        self.wake_enabled = self.wake_var.get()
        jarvis.save_setting("wake_word_enabled", self.wake_enabled)
        if self.wake_enabled:
            self.start_wake_word()
        elif self.wake_listener:
            self.wake_listener.stop()
            self.wake_box.config(text="Hey Jarvis", fg=DIM)
            print("(Wake word disabled.)")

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

    def wake_status(self, state, message):
        if not self.wake_enabled:
            return
        color = {"ready": CYAN, "error": "#ff5d5d"}.get(state, GOLD)
        self.wake_box.config(text="Hey Jarvis" + {"ready": " \u2713", "error": " !"}.get(state, ""), fg=color)
        if state != "starting" and message != self.last_wake_message:
            self.last_wake_message = message
            print(f"({message})")  # the full text, in the chat panel

    def voice_settings(self):
        """Microphone, wake-word sensitivity and activation sound."""
        try:
            mics = jarvis_v3.list_microphones()
        except Exception as e:
            mics = []
            print(f"(couldn't list microphones: {e})")
        settings = jarvis.load_settings()
        default = "Windows default"
        win = tk.Toplevel(self.root, bg=PANEL, padx=16, pady=14)
        win.title("Voice")
        win.transient(self.root)
        win.resizable(False, False)
        font = ("Consolas", 10)

        def label(text):
            tk.Label(win, text=text, bg=PANEL, fg=TEXT, font=font, anchor="w").pack(fill="x", pady=(8, 2))

        label("Microphone")
        mic = tk.StringVar(value=jarvis.MICROPHONE or default)
        choices = [default] + mics
        if mic.get() not in choices:
            choices.append(mic.get())
        menu = tk.OptionMenu(win, mic, *choices)
        menu.config(bg=SIDE, fg=CYAN, font=font, relief="flat", highlightthickness=0, width=36, anchor="w")
        menu.pack(fill="x")
        label("Trigger level (lower = easier to wake, more false alarms)")
        level = tk.DoubleVar(value=float(settings.get("wake_sensitivity", 0.55)))
        tk.Scale(win, variable=level, from_=0.2, to=0.9, resolution=0.05, orient="horizontal", bg=PANEL, fg=TEXT,
                 troughcolor=SIDE, highlightthickness=0, font=font).pack(fill="x")
        sound = tk.BooleanVar(value=settings.get("activation_sound", True))
        tk.Checkbutton(win, text="Activation sound", variable=sound, bg=PANEL, fg=TEXT, selectcolor=SIDE,
                       activebackground=PANEL, activeforeground=CYAN, font=font).pack(anchor="w", pady=8)

        def save():
            if self.recording.is_set():
                print("(finish speaking first, then save the voice settings)")
                return
            name = "" if mic.get() == default else mic.get()
            changed = name != jarvis.MICROPHONE
            jarvis.save_setting("wake_sensitivity", round(level.get(), 2))
            jarvis.save_setting("activation_sound", bool(sound.get()))
            jarvis.save_setting("microphone", name)
            if changed:
                jarvis.reset_mic()
            if self.wake_enabled:
                self.start_wake_word()
            print("(Voice settings saved.)")
            win.destroy()

        self.flat(win, "Save", save, bg=SIDE).pack(side="right", pady=(6, 0))
        self.flat(win, "Cancel", win.destroy, fg=DIM, bg=SIDE).pack(side="right", padx=8, pady=(6, 0))
        return win

    def ai_settings(self):
        """Local model choice and download, Ollama's state, and the Groq backup."""
        win = tk.Toplevel(self.root, bg=PANEL, padx=16, pady=14)
        win.title("AI model")
        win.transient(self.root)
        win.resizable(False, False)
        font = ("Consolas", 10)
        inbox = queue.Queue()  # worker threads hand results over here; only this thread touches the window
        # `installed` is None until Ollama has answered; `facts` maps a model to its capabilities.
        state = {"installed": None, "facts": {}, "finished": jarvis_ai.DOWNLOAD.finished}

        def label(text="", fg=TEXT):
            w = tk.Label(win, text=text, bg=PANEL, fg=fg, font=font, anchor="w", justify="left", wraplength=430)
            w.pack(fill="x", pady=(8, 2))
            return w

        def background(fn, *args):
            def work():
                try:
                    inbox.put(fn(*args))
                except Exception as e:
                    inbox.put({"status": str(e), "installed": None})
            threading.Thread(target=work, daemon=True).start()

        def look():
            names = jarvis_ai.installed_models()
            facts = {n: jarvis_ai.capabilities(n) for n in names}
            return {"status": "Ollama is running.", "installed": names, "facts": facts}

        def refresh():
            status.config(text="Checking Ollama...")
            background(look)

        def start():
            status.config(text="Starting Ollama...")
            background(lambda: (jarvis_ai.start_ollama(), look())[1])

        def picked():
            return model.get().split(" ")[0].strip()

        def has(name):
            return bool(name) and jarvis_ai.full_name(name) in (state["installed"] or [])

        def show(*_):
            name, job = picked(), jarvis_ai.DOWNLOAD
            if not name:
                text = "Pick a model or type a name from ollama.com/library."
            elif state["installed"] is None:
                text = jarvis_ai.SUGGESTED.get(name, "")
            elif has(name):
                can = state["facts"].get(jarvis_ai.full_name(name), [])
                text = "Downloaded. " + ("Can read images." if "vision" in can else "Text only, can't read images.")
                if name in jarvis_ai.ALWAYS_THINKS:
                    text += f" Thinks before every answer, so it's slow. {jarvis_ai.ALWAYS_THINKS[name]} answers directly."
            else:
                text = f"Not downloaded yet. {jarvis_ai.SUGGESTED.get(name, '')}"
            detail.config(text=text)
            get.config(state="normal" if name and state["installed"] is not None and not has(name)
                       and not job.running else "disabled")
            stop.config(state="normal" if job.running else "disabled")
            bar["value"] = job.percent if job.running else 0
            progress.config(text=f"{job.model}: {job.text}" if job.running else job.text)

        def download():
            try:
                jarvis_ai.DOWNLOAD.start(picked(), lambda ok, message: print(f"({message})"))
            except jarvis_ai.AIError as e:
                status.config(text=str(e))
            show()

        def save():
            name = picked()
            if not name or jarvis_ai.is_cloud(name):
                status.config(text="Pick a model that runs on this PC.")
                return
            if backup.get() and not (key.get().strip() or jarvis.API_KEY):
                status.config(text="Add a Groq key to use the backup, or untick it.")
                return
            jarvis.save_setting("ollama_model", name)
            jarvis.save_setting("groq_backup", bool(backup.get()))
            if key.get().strip():
                jarvis.save_setting("groq_api_key", key.get().strip())
            print(f"(AI: {name} on this PC. Groq backup: {'on' if jarvis.GROQ_BACKUP else 'off'}.)")
            win.destroy()

        def tick():
            if not win.winfo_exists():
                return
            try:
                while True:
                    got = inbox.get_nowait()
                    state.update(got)
                    status.config(text=got["status"])
                    names = state["installed"] or []
                    box["values"] = names + [f"{n}  ({why})" for n, why in jarvis_ai.SUGGESTED.items() if n not in names]
            except queue.Empty:
                pass
            if state["finished"] != jarvis_ai.DOWNLOAD.finished:
                state["finished"] = jarvis_ai.DOWNLOAD.finished
                refresh()
            show()
            win.after(200, tick)

        status = label("Checking Ollama...", CYAN)
        row = tk.Frame(win, bg=PANEL)
        row.pack(fill="x", pady=4)
        for text, cmd in (("Get Ollama", lambda: webbrowser.open(jarvis_ai.OLLAMA_PAGE)),
                          ("Start Ollama", start), ("Check again", refresh)):
            self.flat(row, text, cmd, bg=SIDE).pack(side="left", padx=(0, 6))
        gpu = (self.metrics_snapshot or {}).get("gpu_mem_total")
        label("Model" + (f" (your graphics card has {gpu / 1024:.0f} GB, shared with your game)" if gpu else ""))
        model = tk.StringVar(value=jarvis.OLLAMA_MODEL)
        box = ttk.Combobox(win, textvariable=model, font=font, width=50,
                           values=[f"{n}  ({why})" for n, why in jarvis_ai.SUGGESTED.items()])
        box.pack(fill="x")
        detail = label(fg=DIM)
        row = tk.Frame(win, bg=PANEL)
        row.pack(fill="x", pady=4)
        get = self.flat(row, "Download", download, bg=SIDE)
        get.pack(side="left", padx=(0, 6))
        stop = self.flat(row, "Cancel download", jarvis_ai.DOWNLOAD.cancel, fg=DIM, bg=SIDE)
        stop.pack(side="left")
        bar = ttk.Progressbar(win, maximum=100)
        bar.pack(fill="x", pady=4)
        progress = label(fg=DIM)
        backup = tk.BooleanVar(value=jarvis.GROQ_BACKUP)
        tk.Checkbutton(win, text="Use Groq online if Ollama can't answer", variable=backup, bg=PANEL, fg=TEXT,
                       selectcolor=SIDE, activebackground=PANEL, activeforeground=CYAN, font=font).pack(anchor="w", pady=(10, 0))
        label("This sends your question, saved memories and PC status to Groq. Offline mode blocks it.", DIM)
        label("Groq key (leave blank to keep the saved one)" if jarvis.API_KEY else "Groq key (from console.groq.com)")
        key = tk.StringVar()
        tk.Entry(win, textvariable=key, show="*", bg=SIDE, fg=TEXT, insertbackground=CYAN, relief="flat",
                 font=font).pack(fill="x", ipady=4)
        self.flat(win, "Save", save, bg=SIDE).pack(side="right", pady=(12, 0))
        self.flat(win, "Close", win.destroy, fg=DIM, bg=SIDE).pack(side="right", padx=8, pady=(12, 0))
        win.controls = {"model": model, "status": status, "detail": detail, "download": get, "cancel": stop,
                        "progress": progress, "backup": backup, "key": key, "save": save, "box": box}
        refresh()
        tick()
        return win

    def update_metrics(self, snap):
        self.metrics_snapshot = snap
        if "system" in self.cards:
            self.set_card("system", jarvis_v3.dashboard_text())
        if "game" in self.cards:
            self.set_card("game", jarvis_v3.game_context(jarvis))
        game = snap.get("game") or "NO GAME DETECTED"
        self.status.config(text=("PLAYING: " + game[:22]) if snap.get("game") else "ONLINE")

    # ---------------------------------------------------------------- game overlay
    def build_overlay(self):
        w = self.ov = tk.Toplevel(self.root)
        w.withdraw()
        w.overrideredirect(True)
        w.attributes("-topmost", True)
        try:
            w.attributes("-alpha", 0.95)
        except tk.TclError:
            pass
        w.configure(bg=EDGE)
        box = tk.Frame(w, bg=SIDE)
        box.pack(padx=1, pady=1)
        top = tk.Frame(box, bg=SIDE)
        top.pack(fill="x", padx=12, pady=(10, 4))
        self.ov_dot = tk.Canvas(top, width=18, height=18, bg=SIDE, highlightthickness=0)
        self.ov_dot.pack(side="left")
        self.ov_dot.create_oval(3, 3, 15, 15, outline=CYAN, width=2, tags="dot")
        self.ov_status = tk.Label(top, text="", bg=SIDE, fg=GOLD, font=("Consolas", 10, "bold"))
        self.ov_status.pack(side="left", padx=8)
        self.ov_heard = tk.Label(top, text="", bg=SIDE, fg=DIM, font=("Consolas", 10), anchor="w",
                                 justify="left", wraplength=360)
        self.ov_heard.pack(side="left", fill="x")
        self.ov_answer = tk.Label(box, text="", bg=SIDE, fg=TEXT, font=("Consolas", 10), anchor="w",
                                  justify="left", wraplength=440)

    def save_overlay(self):
        d = jarvis.load_settings()
        d["overlay"] = self.overlay_on.get()
        jarvis.SETTINGS.write_text(json.dumps(d, indent=2))
        if not self.overlay_on.get():
            self.ov_hide()

    def ov_update(self, state, text):
        if not self.overlay_on.get():
            return
        if self.ov_after:
            self.root.after_cancel(self.ov_after)
            self.ov_after = None
        status = {"listening": ("Listening", GOLD), "thinking": ("Thinking", GOLD),
                  "answer": ("Jarvis", CYAN), "msg": ("Jarvis", CYAN)}[state]
        self.ov_status.config(text=status[0], fg=status[1])
        if state == "listening":
            self.ov_heard.config(text="")
            self.ov_answer.config(text="")
        elif state == "thinking":
            self.ov_heard.config(text=text)
        else:
            self.ov_answer.config(text=short(text))
        if self.ov_answer.cget("text"):
            self.ov_answer.pack(fill="x", padx=14, pady=(0, 10))
        else:
            self.ov_answer.pack_forget()
        w = self.ov
        w.update_idletasks()
        x = max(0, (w.winfo_screenwidth() - w.winfo_reqwidth()) // 2)
        w.geometry(f"+{x}+24")
        if not self.ov_visible:
            w.deiconify()
            no_activate(w)
            self.ov_visible = True
        w.attributes("-topmost", True)
        w.lift()

    def ov_hide(self):
        if self.ov_after:
            self.root.after_cancel(self.ov_after)
            self.ov_after = None
        self.ov.withdraw()
        self.ov_visible = False

    def ov_schedule_hide(self):
        if self.ov_visible and not self.listening:
            if self.ov_after:
                self.root.after_cancel(self.ov_after)
            self.ov_after = self.root.after(4500, self.ov_hide)

    # ---------------------------------------------------------------- UI updates
    def add_line(self, line):
        if line.startswith("JARVIS:"):
            self.block = "jarvis"
        elif line.startswith("You:"):
            self.block = "you"
        if line.startswith("(listening"):
            self.status.config(text="LISTENING...")
        elif line.startswith("You:"):
            self.status.config(text="THINKING...")
        tag = "dim" if line.startswith("(") else self.block
        self.log.config(state="normal")
        self.log.insert("end", line + "\n", tag)
        self.log.see("end")
        self.log.config(state="disabled")

    def poll(self):
        try:
            while True:
                item = self.q.get_nowait()
                if not isinstance(item, tuple):
                    self.add_line(item)
                elif item[0] == "card":
                    self.set_card(item[1], item[2])
                elif item[0] == "idle":
                    self.busy = False
                    self.status.config(text="ONLINE")
                    self.ov_schedule_hide()
                    if self.listen_pending:
                        self.mic()
                elif item[0] == "ov":
                    self.ov_update(item[1], item[2])
                elif item[0] == "quit":
                    self.root.after(300, self.root.destroy)
                elif item[0] == "listening":
                    self.listening = item[1]
                    self.mic_btn.config(text="\U0001F6D1 Stop listening" if item[1]
                                        else f"\U0001F3A4 Speak ({self.hotkey})")
                elif item[0] == "hotkey":
                    self.on_hotkey()
                elif item[0] == "mic_label" and not self.listening:
                    self.mic_btn.config(text=item[1])
                elif item[0] == "metrics":
                    self.update_metrics(item[1])
                elif item[0] == "wake":
                    if self.wake_enabled:
                        self.mic(max_wait=8)
                elif item[0] == "wake_status":
                    self.wake_status(item[1], item[2])
                elif item[0] == "alert":
                    print(f"(ALERT: {item[1]})")
                    self.root.bell()
                    if item[2] and not self.busy:
                        self.run(lambda message=item[1]: jarvis.say(message))
                elif item[0] == "voice_chat_next":
                    if self.voice_chat_enabled:
                        self.root.after(350, self.mic)
        except queue.Empty:
            pass
        self.root.after(100, self.poll)

    def animate(self):
        self.pulse = (self.pulse + 1) % 2
        color = GOLD if (self.busy or self.listening) and self.pulse else CYAN
        self.dot.itemconfig("dot", outline=color)
        self.ov_dot.itemconfig("dot", outline=color)
        if hasattr(self, "avatar"):
            self.avatar.itemconfig("avatar_ring", outline=color)
            self.avatar.itemconfig("avatar_core", fill="#0aa6cf" if self.busy or self.listening else "#087caa")
            phase = getattr(self, "avatar_phase", 0.0) + 0.16
            self.avatar_phase = phase
            grow = 2 + (math.sin(phase) + 1) * 2
            self.avatar.coords("avatar_core", 21-grow/2, 21-grow/2, 53+grow/2, 53+grow/2)
            self.avatar.itemconfig("avatar_arc", start=int((phase * 40) % 360))
        self.root.after(120, self.animate)


if __name__ == "__main__":
    if "--voice-check" in sys.argv:
        report = jarvis_v3.voice_check(jarvis.load_settings())
        (jarvis.APP_DATA / "voice_check.txt").write_text(report, encoding="utf-8")
        if sys.stdout:  # the EXE has no console; the report file is always written
            print(report)
        sys.exit(1 if "[FAIL]" in report else 0)
    root = tk.Tk()
    App(root)
    root.mainloop()
