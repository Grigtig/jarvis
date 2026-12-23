"""The small in-game overlay: what JARVIS heard and his answer, on top of the game."""
import ctypes
import gc
import math
import queue
import sys
import threading
import tkinter as tk

from jarvis_engine import format_card

INK, EDGE, TEXT, DIM, GOLD = "#060d18", "#15304a", "#d9ecfa", "#7f9ab0", "#ffb703"
STATUS = {"listening": "Listening", "thinking": "Thinking", "answer": "Jarvis", "msg": "Jarvis"}


def short(text, lines=8, chars=420):
    """Trims a reply to fit the overlay."""
    s = "\n".join(format_card(text).splitlines()[:lines])
    return s if len(s) <= chars else s[:chars - 1] + "\u2026"


def no_activate(win):
    """Windows: stop the overlay from taking keyboard focus away from your game."""
    try:
        win.update_idletasks()
        user32 = ctypes.windll.user32
        hwnd = user32.GetParent(win.winfo_id()) or win.winfo_id()
        style = user32.GetWindowLongW(hwnd, -20)
        user32.SetWindowLongW(hwnd, -20, style | 0x08000000 | 0x00000080)  # NOACTIVATE + TOOLWINDOW
    except Exception:
        pass


def clean_place(value):
    """A saved place: how far across and down its screen (0 to 1), then that screen's left and top. None if damaged."""
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    if not all(type(v) in (int, float) and math.isfinite(v) and abs(v) < 100000 for v in value):
        return None
    across, down, left, top = value
    return [min(1.0, max(0.0, across)), min(1.0, max(0.0, down)), int(left), int(top)]


def screen_at(win, x, y):
    """The screen nearest to this point: left, top, width, height."""
    if sys.platform == "win32":
        try:
            from ctypes import wintypes

            class Info(ctypes.Structure):
                _fields_ = [("size", wintypes.DWORD), ("screen", wintypes.RECT), ("work", wintypes.RECT), ("flags", wintypes.DWORD)]
            user32 = ctypes.WinDLL("user32")  # its own copy, so these types change nothing elsewhere
            user32.MonitorFromPoint.argtypes, user32.MonitorFromPoint.restype = [wintypes.POINT, wintypes.DWORD], ctypes.c_void_p
            user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(Info)]
            info = Info(size=ctypes.sizeof(Info))
            if user32.GetMonitorInfoW(user32.MonitorFromPoint(wintypes.POINT(int(x), int(y)), 2), ctypes.byref(info)):
                r = info.screen
                return r.left, r.top, r.right - r.left, r.bottom - r.top
        except (OSError, AttributeError):
            pass
    return 0, 0, win.winfo_screenwidth(), win.winfo_screenheight()


class Overlay:
    """Use it only from the thread that owns `parent`."""

    def __init__(self, parent, accent="#2fd4ff", place=None, on_place=None):
        self.visible, self.timer, self.accent, self.waiting = False, None, accent, False
        self.place, self.on_place = clean_place(place), on_place  # None: the top middle of the main screen
        self.moving, self.grab = False, None  # moving: Settings asked for a drag. grab: where the mouse holds it
        w = self.win = tk.Toplevel(parent)
        w.withdraw()
        w.overrideredirect(True)
        w.attributes("-topmost", True)
        try:
            w.attributes("-alpha", 0.94)
        except tk.TclError:
            pass
        w.configure(bg=EDGE)
        self.bar = tk.Frame(w, bg=accent, width=3)
        self.bar.pack(side="left", fill="y")
        box = tk.Frame(w, bg=INK)
        box.pack(side="left", padx=(0, 1), pady=1)
        top = tk.Frame(box, bg=INK)
        top.pack(fill="x", padx=14, pady=(10, 6))
        self.dot = tk.Canvas(top, width=18, height=18, bg=INK, highlightthickness=0)
        self.dot.pack(side="left")
        self.dot.create_oval(2, 2, 16, 16, outline=accent, tags="ring")
        self.dot.create_oval(6, 6, 12, 12, outline="", fill=accent, tags="core")
        self.status = tk.Label(top, bg=INK, fg=accent, font=("Bahnschrift", 11, "bold"))
        self.status.pack(side="left", padx=8)
        self.heard = tk.Label(top, bg=INK, fg=DIM, font=("Bahnschrift", 10), anchor="w", justify="left", wraplength=360)
        self.heard.pack(side="left", fill="x")
        self.answer = tk.Label(box, bg=INK, fg=TEXT, font=("Bahnschrift", 11), anchor="w", justify="left", wraplength=460)
        for event, action in (("<ButtonPress-1>", self.press), ("<B1-Motion>", self.drag), ("<ButtonRelease-1>", self.drop)):
            w.bind(event, action)  # the labels inside pass their clicks on to the window
        self.pulse()

    def set_accent(self, accent):
        self.accent = accent
        self.bar.config(bg=accent)
        self.dot.itemconfig("ring", outline=accent)
        self.status.config(fg=accent)

    def show(self, state, text):
        self.cancel()
        if self.moving:
            self.moving = False
            self.win.config(cursor="")
        self.waiting = state in ("listening", "thinking")
        self.status.config(text=STATUS[state])
        if state == "listening":
            self.heard.config(text="")
            self.answer.config(text="")
        elif state == "thinking":
            self.heard.config(text=text)
        else:
            self.answer.config(text=short(text))
        if self.answer.cget("text"):
            self.answer.pack(fill="x", padx=16, pady=(0, 12))
        else:
            self.answer.pack_forget()
        w = self.win
        w.update_idletasks()
        if not self.grab:
            self.put()
        if not self.visible:
            w.deiconify()
            no_activate(w)
            self.visible = True
        w.attributes("-topmost", True)
        w.lift()

    def put(self):
        """Moves it to its saved place. Long answers grow away from the nearest edge, so they stay on the screen."""
        w = self.win
        wide, high = w.winfo_reqwidth(), w.winfo_reqheight()
        if self.place:
            across, down, x, y = self.place
            left, top, width, height = screen_at(w, x + 1, y + 1)  # the nearest one if that screen is unplugged
            x, y = left + round(max(0, width - wide) * across), top + round(max(0, height - high) * down)
        else:
            x, y = max(0, (w.winfo_screenwidth() - wide) // 2), 24
        w.geometry(f"+{x}+{y}")

    def move(self):
        """Shows it so that you can drag it. It hides again by itself."""
        self.show("msg", "Drag me where you want me.")
        self.moving = True
        self.win.config(cursor="fleur")
        self.timer = self.win.after(20000, self.hide)

    def reset(self):
        self.grab = self.place = None
        saved = self.save()
        self.show("msg", "I'm back at the top of your main screen." if saved else "I couldn't save that. Please try again.")
        self.fade()

    def save(self):
        try:
            if self.on_place:
                self.on_place(self.place)
            return True
        except Exception as e:
            print(f"(the pop-up's place could not be saved: {e})")
            return False

    def press(self, event):
        if self.moving:
            self.cancel()
            self.grab = event.x_root - self.win.winfo_x(), event.y_root - self.win.winfo_y()

    def drag(self, event):
        if self.grab:
            self.win.geometry(f"+{event.x_root - self.grab[0]}+{event.y_root - self.grab[1]}")

    def drop(self, event):
        if not self.grab:
            return
        x, y = event.x_root - self.grab[0], event.y_root - self.grab[1]
        self.grab, w = None, self.win
        if self.moving:  # first, because the new words change its size
            self.answer.config(text="Saved. Drag me again if you like.")
            w.update_idletasks()
        wide, high = w.winfo_reqwidth(), w.winfo_reqheight()
        left, top, width, height = screen_at(w, x + wide // 2, y + high // 2)
        self.place = clean_place([(x - left) / max(1, width - wide), (y - top) / max(1, height - high), left, top])
        if not self.save() and self.moving:
            self.answer.config(text="I couldn't save that. Please try again.")
            w.update_idletasks()
        self.put()
        self.cancel()
        self.timer = w.after(4500, self.hide)

    def cancel(self):
        if self.timer:
            self.win.after_cancel(self.timer)
            self.timer = None

    def hide(self):
        self.cancel()
        self.win.withdraw()
        self.win.config(cursor="")
        self.visible = self.moving = False
        self.grab = None

    def fade(self):
        if self.visible and not self.moving and not self.grab:
            self.cancel()
            self.timer = self.win.after(4500, self.hide)

    def pulse(self, on=False):
        self.dot.itemconfig("core", fill=GOLD if self.waiting and on else self.accent)
        self.win.after(300, self.pulse, not on)


class OverlayThread:
    """The overlay on its own thread, for windows that are not made with tkinter."""

    def __init__(self, accent, place=None, on_place=None):
        self.q, self.overlay = queue.Queue(), None
        self.thread = threading.Thread(target=self._run, args=(accent, place, on_place), name="JarvisOverlay", daemon=True)
        self.thread.start()

    def _run(self, *settings):
        self._show_until_stopped(*settings)
        self.overlay = None
        gc.collect()  # Tk crashes the whole program if its objects are freed on another thread

    def _show_until_stopped(self, *settings):
        try:
            root = tk.Tk()
            root.withdraw()
            self.overlay = Overlay(root, *settings)
        except tk.TclError as e:
            print(f"(the in-game overlay could not start: {e})")
            return

        def poll():
            try:
                while True:
                    name, args = self.q.get_nowait()
                    if name == "stop":
                        root.destroy()
                        return
                    getattr(self.overlay, name)(*args)
            except queue.Empty:
                pass
            root.after(50, poll)
        poll()
        root.mainloop()

    def show(self, state, text): self.q.put(("show", (state, text)))
    def fade(self): self.q.put(("fade", ()))
    def hide(self): self.q.put(("hide", ()))
    def move(self): self.q.put(("move", ()))
    def reset(self): self.q.put(("reset", ()))
    def set_accent(self, accent): self.q.put(("set_accent", (accent,)))

    def stop(self):
        self.q.put(("stop", ()))
        self.thread.join(2)
