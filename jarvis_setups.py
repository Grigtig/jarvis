"""Optional per-game preferences. Only touches volume, known apps and Live Coach.

Saved beside the other preferences, never in the installation folder. The small
Manager.feed interface is shared by both windows and accepts fakes for tests.
"""
import ctypes
import os
import math
import queue
import re
import threading
import uuid

import jarvis_apps
import jarvis_games
import jarvis_v3
from jarvis_coach import COACH, MODES


class AudioUnavailable(Exception):
    pass


class WindowsVolume:
    """Core Audio endpoint scalar, with change notifications to respect manual edits.

    No optional COM package: ctypes ships with Python. Native pointers and HRESULTs
    are explicitly sized, including on 64-bit Windows. Each caller joins COM's MTA.
    """
    def __init__(self):
        self.lock = threading.RLock()
        self.endpoint, self.device, self.revision = None, "", 0
        self.context = uuid.uuid4().bytes_le
        self.callback = None
        self.requests, self.thread = queue.Queue(), None

    def _com(self):
        ole = ctypes.OleDLL("ole32")
        ole.CoUninitialize.argtypes, ole.CoUninitialize.restype = [], None
        ole.CoTaskMemFree.argtypes, ole.CoTaskMemFree.restype = [ctypes.c_void_p], None
        ole.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        ole.CoInitializeEx.restype = ctypes.c_long
        hr = ole.CoInitializeEx(None, 0)
        if hr not in (0, 1):
            raise AudioUnavailable("Windows audio isn't available on this thread.")
        return ole

    @staticmethod
    def _call(ptr, index, result, args, *values):
        table = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        return ctypes.WINFUNCTYPE(result, ctypes.c_void_p, *args)(table[index])(ptr, *values)

    @staticmethod
    def _ok(hr):
        if hr < 0:
            raise AudioUnavailable("I couldn't reach a sound device. Check Windows sound settings.")

    def _connect(self, ole):
        P, U, L = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_long
        def guid(text): return ctypes.create_string_buffer(uuid.UUID(text).bytes_le, 16)
        enum, dev, endpoint = P(), P(), P()
        ole.CoCreateInstance.argtypes = [P, P, U, P, ctypes.POINTER(P)]
        ole.CoCreateInstance.restype = L
        try:
            self._ok(ole.CoCreateInstance(guid("BCDE0395-E52F-467C-8E3D-C4579291692E"), None, 23,
                                         guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), ctypes.byref(enum)))
            self._ok(self._call(enum, 4, L, [ctypes.c_int, ctypes.c_int, ctypes.POINTER(P)], 0, 1, ctypes.byref(dev)))
            name = P()
            self._ok(self._call(dev, 5, L, [ctypes.POINTER(P)], ctypes.byref(name)))
            try:
                device = ctypes.wstring_at(name)
            finally:
                ole.CoTaskMemFree.argtypes = [P]
                ole.CoTaskMemFree(name)
            # Reconnect after Windows changes the default output device.
            if self.endpoint and self.device == device:
                return
            if self.endpoint:
                self._call(self.endpoint, 4, L, [P], ctypes.byref(self.callback))
                self._call(self.endpoint, 2, U, [])
                self.endpoint = None
                self.revision += 1
            self._ok(self._call(dev, 3, L, [P, U, P, ctypes.POINTER(P)],
                                guid("5CDF2C82-841E-4546-9722-0CF74078229A"), 23, None, ctypes.byref(endpoint)))
            self.endpoint, self.device = endpoint, device
            try:
                self._listen()
            except Exception:
                self._call(self.endpoint, 2, U, [])
                self.endpoint = None
                raise
        finally:
            for ptr in (dev, enum):
                if ptr:
                    self._call(ptr, 2, U, [])

    def _listen(self):
        P, L, U = ctypes.c_void_p, ctypes.c_long, ctypes.c_uint32
        # IUnknown + IAudioEndpointVolumeCallback. Keep functions/vtable/object alive.
        query = ctypes.WINFUNCTYPE(L, P, P, ctypes.POINTER(P))
        ref = ctypes.WINFUNCTYPE(U, P)
        notify = ctypes.WINFUNCTYPE(L, P, P)
        def qi(this, iid, out):
            if ctypes.string_at(iid, 16) in (uuid.UUID("00000000-0000-0000-C000-000000000046").bytes_le,
                                            uuid.UUID("657804FA-D6AD-4496-8A60-352752AF4F89").bytes_le):
                out[0] = this
                return 0
            out[0] = None
            return -2147467262
        def changed(this, data):
            if data and ctypes.string_at(data, 16) != self.context:
                self.revision += 1
            return 0
        self.functions = (query(qi), ref(lambda this: 1), ref(lambda this: 1), notify(changed))
        self.table = (P * 4)(*[ctypes.cast(f, P).value for f in self.functions])
        self.callback = P(ctypes.addressof(self.table))
        self._ok(self._call(self.endpoint, 3, L, [P], ctypes.byref(self.callback)))

    def _run(self):
        # Retain the endpoint and its notifications in one living COM apartment.
        ole = None
        try:
            ole = self._com()
            while True:
                item = self.requests.get()
                if item is None: break
                level, ready, result = item
                try:
                    self._connect(ole)
                    if level is not None:
                        value = max(0, min(100, float(level))) / 100
                        self._ok(self._call(self.endpoint, 7, ctypes.c_long,
                                            [ctypes.c_float, ctypes.c_void_p], value, ctypes.c_char_p(self.context)))
                    value = ctypes.c_float()
                    self._ok(self._call(self.endpoint, 9, ctypes.c_long, [ctypes.POINTER(ctypes.c_float)], ctypes.byref(value)))
                    result.append({"level": round(value.value * 100, 4), "device": self.device, "revision": self.revision})
                except Exception:
                    result.append(AudioUnavailable("No sound device is available. The rest of your setup can still run."))
                finally:
                    ready.set()
        finally:
            if self.endpoint:
                self._call(self.endpoint, 4, ctypes.c_long, [ctypes.c_void_p], ctypes.byref(self.callback))
                self._call(self.endpoint, 2, ctypes.c_uint32, [])
                self.endpoint = None
            if ole: ole.CoUninitialize()

    def snapshot(self, level=None):
        if os.name != "nt":
            raise AudioUnavailable("Exact PC volume is available on Windows only.")
        with self.lock:
            if not self.thread or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._run, name="JarvisAudio", daemon=True)
                self.thread.start()
            ready, result = threading.Event(), []
            self.requests.put((level, ready, result))
            if not ready.wait(10):
                raise AudioUnavailable("Windows sound didn't answer. The rest of your setup can still run.")
            if isinstance(result[0], Exception): raise result[0]
            return result[0]

    def close(self):
        with self.lock:
            if self.thread and self.thread.is_alive():
                self.requests.put(None)
                self.thread.join(3)


def _volume_same(a, b, revision=True):
    return (isinstance(a, dict) and isinstance(b, dict) and a.get("device") == b.get("device")
            and abs(a.get("level", -1000) - b.get("level", 1000)) < .05
            and (not revision or a.get("revision") == b.get("revision")))


def _key(name):
    return str(name).strip().casefold()


class KnownApps:
    def __init__(self, jv): self.jv = jv

    def names(self):
        return list(dict.fromkeys([a["name"] for a in jarvis_apps.APPS] + list(self.jv.APPS)))

    def opened(self):
        out = jarvis_apps.running()
        for name in self.jv.APPS:
            target = self.jv.closable(name)
            if target and self.jv.running(target):
                out.append(name)
        return out

    def start(self, name):
        """Ask Windows to start without activating. Some apps ignore this request."""
        if name not in self.names():
            return False
        app = next((a for a in jarvis_apps.APPS if a["name"] == name), None)
        target = jarvis_apps.locate(app) if app else os.path.expandvars(self.jv.APPS[name])
        if not target or os.name != "nt":
            return False
        args = None
        if not app:
            match = re.fullmatch(r'"?(.+?\.exe)"?(?:\s+(.*))?', target, re.I)
            if match:
                target, args = match.groups()
        return self._launch(target, args)

    @staticmethod
    def _launch(target, args):
        from ctypes import wintypes as w
        P = ctypes.c_void_p
        class Info(ctypes.Structure):
            _fields_ = [("size", w.DWORD), ("mask", w.ULONG), ("window", P), ("verb", w.LPCWSTR),
                        ("file", w.LPCWSTR), ("parameters", w.LPCWSTR), ("directory", w.LPCWSTR),
                        ("show", ctypes.c_int), ("instance", P), ("items", P), ("kind", w.LPCWSTR),
                        ("key", P), ("hotkey", w.DWORD), ("icon", P), ("process", P)]
        info = Info()
        info.size, info.mask, info.verb = ctypes.sizeof(Info), 0x500, "open"  # no error dialog; finish the launch request
        info.file, info.parameters, info.show = target, args, 7  # SW_SHOWMINNOACTIVE
        info.directory = os.path.dirname(target) if target.lower().endswith(".exe") else None
        shell = ctypes.WinDLL("shell32")
        shell.ShellExecuteExW.argtypes = [ctypes.POINTER(Info)]
        shell.ShellExecuteExW.restype = w.BOOL
        # Let Windows resolve registered apps (Chrome need not be on PATH).
        return bool(shell.ShellExecuteExW(ctypes.byref(info)))


def _game_name(snap):
    # Existing detection calls Java Minecraft, with the Modrinth pack separately.
    return snap.get("modpack") or snap.get("game")


def _identity(snap):
    """A process lifetime, not the foreground window. Roblox works like any game."""
    name, exe = _game_name(snap), snap.get("game_exe")
    if not name:
        return None
    found = []
    for p in jarvis_v3.psutil.process_iter(["name", "create_time"]) if jarvis_v3.psutil and exe else ():
        try:
            if (p.info.get("name") or "").casefold() == exe.casefold():
                if snap.get("modpack") and jarvis_apps.modpack_of(p) != snap["modpack"]:
                    continue
                found.append((p.info["create_time"], p.pid))
        except (jarvis_v3.psutil.Error, OSError):
            pass
    lifetime = list(min(found)) if found else []
    return {"name": name, "exe": exe, "lifetime": lifetime}


def _alive(identity):
    life = identity.get("lifetime") if identity else None
    if not life or not jarvis_v3.psutil:
        return False
    try:
        return abs(jarvis_v3.psutil.Process(life[1]).create_time() - life[0]) < .01
    except (jarvis_v3.psutil.Error, OSError):
        return False


class Manager:
    def __init__(self, jv, coach=COACH, audio=None, apps=None, tell=print, identity=_identity, alive=_alive):
        self.jv, self.coach, self.audio = jv, coach, audio or WindowsVolume()
        self.apps, self.tell, self.identity, self.alive = apps or KnownApps(jv), tell, identity, alive
        self.lock = threading.RLock()
        self.first, self.active = True, None
        self.boot_coach_revision = self.coach.revision
        self.session = self._session(jv.read_settings().get("game_setup_session"))
        self.request_edit = lambda: False

    @staticmethod
    def _session(value):
        # Old/broken runtime data is expendable; preferences must always load.
        if not isinstance(value, dict) or not isinstance(value.get("identity"), dict):
            return None
        ident = value["identity"]
        if not isinstance(ident.get("name"), str) or not isinstance(ident.get("lifetime", []), list):
            return None
        life = ident.get("lifetime", [])
        if life and (len(life) != 2 or not isinstance(life[0], (int, float)) or not isinstance(life[1], int) or not 0 < life[1] < 2 ** 32):
            return None
        for k in ("before_volume", "applied_volume"):
            v = value.get(k)
            if v is not None and (not isinstance(v, dict) or not isinstance(v.get("level"), (int, float))
                                  or isinstance(v["level"], bool) or not 0 <= v["level"] <= 100 or not math.isfinite(v["level"])
                                  or not isinstance(v.get("device"), str)):
                return None
        for k in ("before_coach", "applied_coach"):
            v = value.get(k)
            if v is not None and (not isinstance(v, list) or len(v) != 2 or not isinstance(v[0], bool) or not isinstance(v[1], str) or v[1] not in MODES):
                return None
        return dict(value)

    def close(self):
        # Capture any last manual edits before the audio notifications stop.
        with self.lock:
            self._observe()
            self.audio.close()

    def _saved(self):
        raw = self.jv.read_settings().get("game_setups", {})
        if not isinstance(raw, dict): return {}
        result = {}
        for value in raw.values():
            try:
                clean = self._clean(value)
                result[_key(clean["name"])] = clean
            except (ValueError, TypeError, AttributeError):
                pass
        return result

    def _clean(self, value):
        if not isinstance(value, dict) or not isinstance(value.get("name"), str) or not value["name"].strip():
            raise ValueError("Choose a game first.")
        level = value.get("volume")
        if level is not None and (isinstance(level, bool) or not isinstance(level, (int, float)) or not 0 <= level <= 100 or not math.isfinite(level)):
            raise ValueError("Choose a volume between 0 and 100, or leave it unchanged.")
        coach = value.get("coach")
        if coach is not None and coach not in ("off", *MODES):
            raise ValueError("Choose a coach mode, Off, or Leave as is.")
        apps = value.get("apps", [])
        if not isinstance(apps, list): raise ValueError("Choose apps from the list.")
        mode = value.get("mode")
        if mode is not None and (not isinstance(mode, str) or mode not in MODES):
            raise ValueError("Choose a coach mode.")
        return {"name": value["name"].strip()[:160], "volume": level,
                "apps": list(dict.fromkeys(a for a in apps if isinstance(a, str) and a in self.apps.names())),
                "coach": coach, "mode": mode}

    def save(self, value):
        with self.lock:
            clean = self._clean(value)
            saved = self._saved(); saved[_key(clean["name"])] = clean
            self.jv.save_setting("game_setups", saved)
        return f"Saved the setup for {clean['name']}."

    def remove(self, name):
        with self.lock:
            saved = self._saved()
            found = saved.pop(_key(name), None)
            self.jv.save_setting("game_setups", saved)
        return f"Removed the setup for {name}." if found else f"There's no setup for {name}."

    def describe(self, name):
        setup = self._saved().get(_key(name))
        if not setup: return f"There's no setup for {name}."
        pieces = ([f"volume {setup['volume']:g} percent"] if setup["volume"] is not None else [])
        pieces += (["open " + ", ".join(setup["apps"])] if setup["apps"] else [])
        pieces += (["Live Coach off" if setup["coach"] == "off" else f"{setup['coach'].title()} Live Coach"] if setup["coach"] else [])
        return f"{setup['name']}: " + ("; ".join(pieces) if pieces else "leave everything as it is") + "."

    def catalog(self):
        names = []
        for source in (lambda: jarvis_v3.installed_steam_games(self.jv), jarvis_games.games):
            try: names += [g["name"] for g in source()]
            except Exception: pass
        current = _game_name(jarvis_v3.latest())
        names += ([current] if current else []) + [v["name"] for v in self._saved().values()]
        return {"games": sorted(set(names), key=str.casefold), "current": current, "setups": self._saved(),
                "apps": self.apps.names(), "mode": self.coach.mode, "modes": list(MODES)}

    def _persist(self):
        self.jv.save_setting("game_setup_session", self.session)

    def _observe(self):
        if not self.session: return
        dirty = False
        expected = self.session.get("applied_volume")
        if expected:
            try: now = self.audio.snapshot()
            except AudioUnavailable: now = None
            if not _volume_same(now, expected):
                self.session["applied_volume"] = None; dirty = True
        if self.session.get("applied_coach") and self.coach.revision != self.session.get("coach_revision"):
            self.session["applied_coach"] = None; dirty = True
        if dirty: self._persist()

    def _finish(self):
        if not self.session: return
        self._observe()
        restored = []
        if self.session.get("applied_volume") and self.session.get("before_volume"):
            try:
                self.audio.snapshot(self.session["before_volume"]["level"])
                restored.append("volume")
            except AudioUnavailable: pass
        if self.session.get("applied_coach") and self.session.get("before_coach"):
            on, mode = self.session["before_coach"]
            self.coach.set_mode(mode); self.coach.set(on)
            restored.append("coach")
        self.session = None; self._persist()
        if restored: self.tell("Restored your " + " and ".join(restored) + ".")

    def _resume_coach(self):
        if not self.session.get("applied_coach"): return
        # Engine starts with coaching off. Own that reset, but never a manual
        # choice made since this manager started. Do not switch it on here.
        if self.coach.revision == self.boot_coach_revision:
            self.session["applied_coach"] = [self.coach.on, self.coach.mode]
            self.session["coach_revision"] = self.coach.revision
        else:
            self.session["applied_coach"] = None

    def feed(self, snap):
        with self.lock:
            identity = self.identity(snap)
            if self.first:
                self.first = False
                self.active = identity
                if self.session:
                    # No launches or setting changes at startup. Rebase only the
                    # volume ownership check; callbacks cannot span a restart.
                    if self.session["identity"] == identity:
                        expected = self.session.get("applied_volume")
                        if expected:
                            try: now = self.audio.snapshot()
                            except AudioUnavailable: now = None
                            self.session["applied_volume"] = now if _volume_same(now, expected, False) else None
                        self._resume_coach()
                        self._persist()
                    else:
                        self._resume_coach()
                        if self.session.get("applied_volume"):
                            try: now = self.audio.snapshot()
                            except AudioUnavailable: now = None
                            self.session["applied_volume"] = now if _volume_same(now, self.session["applied_volume"], False) else None
                        self._finish()
                return  # a game already running is not a new start
            self._observe()
            if identity == self.active: return
            if self.active and self.alive(self.active): return  # alt-tab / temporarily missed detection
            self._finish()
            self.active = identity
            if identity:
                setup = self._saved().get(_key(identity["name"]))
                if setup: self._apply(setup, identity)

    def _apply(self, setup, identity):
        # An explicit Try while playing becomes part of this session too, without
        # losing the original settings if it is pressed twice.
        self._observe()
        session = self.session or {"identity": identity, "before_volume": None, "before_coach": None}
        self.session = session
        done, problems = [], []
        if setup["volume"] is not None:
            try:
                before = self.audio.snapshot()
                if not session.get("applied_volume"): session["before_volume"] = before
                session["applied_volume"] = self.audio.snapshot(setup["volume"])
                done.append(f"volume {session['applied_volume']['level']:g} percent")
            except AudioUnavailable:
                problems.append("no sound device available")
        try: opened = self.apps.opened()
        except Exception: opened = None
        for name in setup["apps"]:
            if opened is None:
                problems.append(f"couldn't check {name}")
            elif name not in opened:
                try: started = self.apps.start(name)
                except (OSError, ValueError): started = False
                (done if started else problems).append(f"opened {name}" if started else f"couldn't open {name}")
        if setup["coach"] is not None:
            if not session.get("applied_coach"): session["before_coach"] = [self.coach.on, self.coach.mode]
            if setup["coach"] != "off": self.coach.set_mode(setup["coach"])
            elif setup.get("mode"): self.coach.set_mode(setup["mode"])
            self.coach.set(setup["coach"] != "off")
            session["applied_coach"] = [self.coach.on, self.coach.mode]
            session["coach_revision"] = self.coach.revision
            done.append("coach off" if not self.coach.on else f"{self.coach.mode.title()} coach")
        self._persist()
        text = f"{setup['name']}: " + ("; ".join(done + problems) if done or problems else "nothing to change") + "."
        self.tell(text)
        return text

    def try_now(self, name):
        with self.lock:
            setup = self._saved().get(_key(name))
            if not setup: return "Save a setup first, then try it."
            current = self.identity(jarvis_v3.latest())
            self.first = False
            if current and _key(current["name"]) != _key(name):
                return "Quit the other game before trying this setup."
            if self.session and self.session["identity"] != current: self._finish()
            text = self._apply(setup, current or {"name": name, "exe": None, "lifetime": []})
            self.active = current
            return text + (" Volume and coach will return when this game quits." if current else
                           " This is a preview; use Undo try to restore volume and coach.")

    def undo_try(self):
        with self.lock:
            self._finish()
        return "Restored any settings you hadn't changed yourself. Apps stay open."

    def handle(self, c, original):
        c = c.strip(" .!?")
        if c in ("set up this game", "save this setup"):
            name = _game_name(jarvis_v3.latest())
            if not name: text = "Start a game first, then ask me again."
            elif c == "set up this game":
                if self.request_edit():
                    text = f"Choose your settings in Game setups for {name}, then press Save."
                else:
                    text = "Say save this setup to remember your current volume, open apps and coach. The new window also has a Game setups tab."
            else:
                try: volume = self.audio.snapshot()["level"]
                except AudioUnavailable: volume = None
                try: apps = self.apps.opened()
                except Exception: apps = []
                text = self.save({"name": name, "volume": volume, "apps": apps,
                                  "coach": self.coach.mode if self.coach.on else "off", "mode": self.coach.mode})
                if volume is None: text += " No sound device was available, so volume stays unchanged."
        else:
            match = re.fullmatch(r"(?:what(?:'s| is) my setup for|remove the setup for) (.+)", c)
            if not match: return None
            name = match.group(1)
            text = self.remove(name) if c.startswith("remove ") else self.describe(name)
        return text, text


MANAGER = None


def handle(c, original):
    return MANAGER.handle(c, original) if MANAGER else None
