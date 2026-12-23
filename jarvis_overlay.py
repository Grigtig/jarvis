"""The small in-game overlay: what JARVIS heard and his answer, on top of the game."""
import gc
import queue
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
        import ctypes
        win.update_idletasks()
        user32 = ctypes.windll.user32
        hwnd = user32.GetParent(win.winfo_id()) or win.winfo_id()
        style = user32.GetWindowLongW(hwnd, -20)
        user32.SetWindowLongW(hwnd, -20, style | 0x08000000 | 0x00000080)  # NOACTIVATE + TOOLWINDOW
    except Exception:
        pass


class Overlay:
    """Use it only from the thread that owns `parent`."""

    def __init__(self, parent, accent="#2fd4ff"):
        self.visible, self.timer, self.accent, self.waiting = False, None, accent, False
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
        self.pulse()

    def set_accent(self, accent):
        self.accent = accent
        self.bar.config(bg=accent)
        self.dot.itemconfig("ring", outline=accent)
        self.status.config(fg=accent)

    def show(self, state, text):
        self.cancel()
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
        w.geometry(f"+{max(0, (w.winfo_screenwidth() - w.winfo_reqwidth()) // 2)}+24")
        if not self.visible:
            w.deiconify()
            no_activate(w)
            self.visible = True
        w.attributes("-topmost", True)
        w.lift()

    def cancel(self):
        if self.timer:
            self.win.after_cancel(self.timer)
            self.timer = None

    def hide(self):
        self.cancel()
        self.win.withdraw()
        self.visible = False

    def fade(self):
        if self.visible:
            self.cancel()
            self.timer = self.win.after(4500, self.hide)

    def pulse(self, on=False):
        self.dot.itemconfig("core", fill=GOLD if self.waiting and on else self.accent)
        self.win.after(300, self.pulse, not on)


class OverlayThread:
    """The overlay on its own thread, for windows that are not made with tkinter."""

    def __init__(self, accent):
        self.q, self.overlay = queue.Queue(), None
        self.thread = threading.Thread(target=self._run, args=(accent,), name="JarvisOverlay", daemon=True)
        self.thread.start()

    def _run(self, accent):
        self._show_until_stopped(accent)
        self.overlay = None
        gc.collect()  # Tk crashes the whole program if its objects are freed on another thread

    def _show_until_stopped(self, accent):
        try:
            root = tk.Tk()
            root.withdraw()
            self.overlay = Overlay(root, accent)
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
    def set_accent(self, accent): self.q.put(("set_accent", (accent,)))

    def stop(self):
        self.q.put(("stop", ()))
        self.thread.join(2)
