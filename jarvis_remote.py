"""Control JARVIS from a phone on the same Wi-Fi.

Pairing: the QR code holds a random key, so the key goes from screen to camera and never over the
network. The phone then signs every request with it, together with a number that only goes up, so
someone listening on the Wi-Fi can't act as your phone or repeat what it did. They could still read
the messages, because a home page like this has no https.
A phone can only do what ALLOWED lists. Anything else it sends goes to the AI as a plain question.
"""
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import socket
import sys
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import jarvis
import jarvis_coach
import jarvis_vision
import jarvis_v3

PORT = 8765
PAIR_SECONDS = 600
ALLOWED = re.compile(
    r"^(system status|session report|where was i|news|briefing|deals|trending|wishlist|my games|what game am i playing|"
    r"live coach (on|off)|save replay|volume (up|down)|mute|unmute|pause|next|previous track|"
    r"open [a-z0-9][a-z0-9 .:'&+-]{1,40})$", re.I)


def lan_ip():
    """This PC's address on the home network. Nothing is sent; Windows only picks the route."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))
            return s.getsockname()[0]
        except OSError:
            return ""


def _page(name="remote.html"):
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(base, "ui", name), "rb") as f:
        return f.read()


def _ident(key):
    return hashlib.sha256(b"id" + key.encode()).hexdigest()[:16]


class Remote:
    """`ask(text, run)` runs a command as if typed and returns False when JARVIS is busy."""

    def __init__(self, ask=lambda text, run: False, status=lambda: {}, changed=lambda: None):
        self.ask, self.status, self.changed = ask, status, changed
        self.server, self.session, self.pending = None, "", None
        self.lines, self.counters, self.lock = deque(maxlen=40), {}, threading.Lock()
        self.number, self.shows_code = 0, False

    # ---------------------------------------------------------------- on and off
    def start(self):
        """Raises OSError when the port is taken."""
        if self.server:
            return
        self.session, self.counters = secrets.token_hex(8), {}
        self.server = ThreadingHTTPServer(("0.0.0.0", PORT), type("Handler", (Handler,), {"remote": self}))
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, name="JarvisRemote", daemon=True).start()

    def stop(self):
        server, self.server, self.pending = self.server, None, None
        if server:
            server.shutdown()
            server.server_close()

    def turn(self, on):
        """Switches it on or off and remembers that. Returns a sentence about it."""
        if on:
            try:
                self.start()
            except OSError as e:
                return f"The phone remote could not start: {e}"
        else:
            self.stop()
        jarvis.save_setting("remote_on", bool(on))
        self.changed()
        if not on:
            return "The phone remote is off."
        if self.shows_code:
            return "The phone remote is on. To add a phone, open Settings, Phone and scan the code."
        return f"The phone remote is on. To add a phone, open this private link on it: {self.new_pairing()}"

    def new_pairing(self):
        """A link for one new phone. It works once, for ten minutes."""
        key = secrets.token_urlsafe(18)
        self.pending = (key, time.monotonic() + PAIR_SECONDS)
        ip = lan_ip()
        return f"http://{ip}:{PORT}/#{key}" if ip else ""

    # ---------------------------------------------------------------- phones
    def phones(self):
        return jarvis.read_settings().get("phones") or {}

    def forget(self, ident):
        """One phone, or all of them with "all"."""
        with jarvis.SETTINGS_LOCK:
            jarvis.save_setting("phones", {} if ident == "all" else {k: v for k, v in self.phones().items() if k != ident})
        self.changed()

    def _key(self, ident):
        """(key, is this a phone pairing now)"""
        known = self.phones().get(ident)
        if known:
            return known["key"], False
        if self.pending and time.monotonic() < self.pending[1] and _ident(self.pending[0]) == ident:
            return self.pending[0], True
        return None, False

    def check(self, path, ident, number, signature, body, agent):
        """True when a paired phone really sent this, once."""
        with self.lock:
            key, pairing = self._key(ident)
            if not key or not number.isdigit() or len(number) > 16:
                return False
            message = "\n".join((self.session, path, number)).encode() + b"\n" + body
            if not hmac.compare_digest(hmac.new(key.encode(), message, hashlib.sha256).hexdigest(), signature):
                return False
            if int(number) <= self.counters.get(ident, 0):
                return False
            self.counters[ident] = int(number)
            if pairing:
                self.pending = None
                name = next((n for word, n in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android phone"))
                             if word in agent), "Browser")
                with jarvis.SETTINGS_LOCK:
                    jarvis.save_setting("phones", {**self.phones(), ident: {"key": key, "name": name, "added": time.time()}})
        if pairing:
            self.changed()
        return True

    # ---------------------------------------------------------------- what a phone can do
    def note(self, who, text, first):
        """One line of the conversation, for the phone."""
        if who == "dim":
            return
        if not first and self.lines and self.lines[-1]["who"] == who:
            self.lines[-1]["text"] = (self.lines[-1]["text"] + "\n" + text)[:4000]
        else:
            self.lines.append({"who": who, "text": text[:4000]})
        self.number += 1

    def command(self, text):
        """(HTTP status, answer) for something typed or tapped on the phone."""
        text = re.sub(r"\s+", " ", text).strip()[:300]
        if not text:
            return 400, "Nothing to send."
        plain = re.sub(r"^(hey |ok )?jarvis[,.]?\s*", "", text, flags=re.I).strip(" .!?")
        trusted = ALLOWED.fullmatch(plain) or jarvis_vision.WHAT_NOW.fullmatch(plain.lower()) or \
            jarvis_vision.ASK.fullmatch(plain.lower())
        if not self.ask(plain if trusted else text, jarvis.handle if trusted else jarvis.ask_ai):
            return 409, "He's still busy. Try again in a moment."
        return 200, ""

    def state(self):
        m = jarvis_v3.latest()
        return {**{k: m.get(k) for k in ("cpu", "gpu", "gpu_temp", "ram", "fps", "game")}, "coach": jarvis_coach.COACH.on,
                "lines": list(self.lines)[-20:], "number": self.number, **self.status()}


class Handler(BaseHTTPRequestHandler):
    remote = None
    timeout = 10  # a phone that stops halfway must not hold a connection

    def log_message(self, *args): pass

    def reply(self, code, data, kind="application/json"):
        raw = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(code)
        for name, value in (("Content-Type", kind + "; charset=utf-8"), ("Content-Length", str(len(raw))),
                            ("Cache-Control", "no-store"), ("X-Frame-Options", "DENY"), ("X-Content-Type-Options", "nosniff"),
                            ("Referrer-Policy", "no-referrer"),
                            ("Content-Security-Policy", "default-src 'self' 'unsafe-inline'; img-src 'self' blob:; frame-ancestors 'none'")):
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(raw)

    def from_home(self):
        ip = ipaddress.ip_address(self.client_address[0])
        return ip.is_private or ip.is_loopback or ip.is_link_local

    def do_GET(self):
        if not self.from_home():
            return self.reply(403, {})
        if self.path == "/":
            return self.reply(200, _page(), "text/html")
        assets = {"/jsqr.js": "third_party/jsqr/jsQR.js", "/pair-scanner.js": "pair-scanner.js"}
        if self.path in assets:
            return self.reply(200, _page(assets[self.path]), "application/javascript")
        if self.path == "/session":  # only lets a phone sign its first request
            return self.reply(200, {"session": self.remote.session})
        self.reply(404, {})

    def do_POST(self):
        if not self.from_home():
            return self.reply(403, {})
        try:
            size = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            size = -1
        if not 0 <= size <= 4000:
            return self.reply(413, {})
        body = self.rfile.read(size)
        h = self.headers
        if not self.remote.check(self.path, h.get("X-Phone", ""), h.get("X-Number", ""), h.get("X-Signature", ""), body,
                                 h.get("User-Agent", "")):
            return self.reply(401, {})
        if self.path == "/state":
            return self.reply(200, self.remote.state())
        if self.path == "/command":
            try:
                text = str(json.loads(body)["text"])
            except (ValueError, KeyError, TypeError):
                return self.reply(400, {})
            code, problem = self.remote.command(text)
            return self.reply(code, {"problem": problem})
        self.reply(404, {})


REMOTE = Remote()  # the window fills in ask, status and changed
