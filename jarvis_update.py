"""Updates JARVIS from its public downloads page, and goes back if the new version won't open.

Two programs share this file. Jarvis.exe uses `Updater` to look for, download and check a new
installer. JarvisUpdater.exe runs `apply_plan`, because Jarvis.exe can't replace its own files:
it waits for JARVIS to close, runs the installer, opens the new JARVIS and waits for it to report
that its window is up. If that never happens, it reinstalls the version that worked.
Only the standard library is used, to keep JarvisUpdater.exe small.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = "Grigtig/jarvis-downloads"
PAGE = f"https://github.com/{REPO}/releases/latest"
FOLDER = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "JARVIS"
UPDATES = FOLDER / "updates"        # downloads and the notes the two programs leave each other
INSTALLERS = FOLDER / "installers"  # setup.iss keeps a copy of each installer here, to go back to
MAX_SIZE = 2_000_000_000
OPEN_TIMEOUT = 180  # seconds; antivirus scans a new program the first time it starts


class UpdateError(Exception):
    """The message is shown to the user."""


def app_folder():
    return Path(getattr(sys, "_MEIPASS", None) or Path(__file__).resolve().parent)


def installed_version():
    try:
        return (app_folder() / "version.txt").read_text(encoding="utf-8").strip()
    except OSError:
        return "0"


def number(version):
    """'7.0' -> (7, 0, 0, 0), so that 7.0 == 7.0.0 < 7.0.1 < 7.10."""
    if not isinstance(version, str) or not re.fullmatch(r"\d{1,5}(\.\d{1,5}){0,3}", version):
        raise ValueError(f"not a version: {version!r}")
    parts = [int(p) for p in version.split(".")]
    return tuple(parts + [0] * (4 - len(parts)))


def is_installed():
    """True in the installed Jarvis.exe, false when run with Python."""
    return bool(getattr(sys, "frozen", False)) and (app_folder().parent / "unins000.exe").is_file()


def test_address():
    """Set only by the Windows build's own test, and only ever an address on this PC."""
    test = os.environ.get("JARVIS_UPDATE_TEST", "")
    return test if re.fullmatch(r"http://127\.0\.0\.1:\d+", test) else ""


def addresses(version=None, file=None):
    """Where the news about the newest version is, or one version's installer."""
    if test := test_address():
        return f"{test}/{file or 'latest.json'}"
    base = f"https://github.com/{REPO}/releases"
    return f"{base}/download/v{version}/{file}" if file else f"{base}/latest/download/latest.json"


def read_manifest(raw):
    """Checks latest.json before anything in it is used."""
    try:
        d = json.loads(raw)
        number(d["version"])
        if d["file"] != f"JARVIS-Setup-{d['version']}.exe":
            raise ValueError("file name")
        if not re.fullmatch(r"[0-9a-f]{64}", d["sha256"]):
            raise ValueError("sha256")
        if type(d["size"]) is not int or not 0 < d["size"] < MAX_SIZE:
            raise ValueError("size")
        return {**{k: d[k] for k in ("version", "file", "sha256", "size")}, "notes": str(d.get("notes", ""))[:4000]}
    except (ValueError, KeyError, TypeError) as e:
        raise UpdateError("The update page sent something JARVIS can't read. Try again later.") from e


def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".part")
    part.write_text(json.dumps(data), encoding="utf-8")
    os.replace(part, path)


def read_json(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def report_open(window):
    """JARVIS calls this once its window is up. JarvisUpdater.exe is waiting for it."""
    report = {"version": installed_version(), "window": window, "pid": os.getpid()}
    for _ in range(20):  # antivirus or a backup program can hold the file for a moment
        try:
            return write_json(UPDATES / "opened.json", report)
        except OSError as e:
            reason = e
            time.sleep(0.1)
    log(f"{report['version']} opened but could not say so: {reason}")


def take_result():
    """What the last update did, once: {"ok", "from", "to", "reason"} or {}."""
    path = UPDATES / "result.json"
    result = read_json(path)
    path.unlink(missing_ok=True)
    return result


def start_program(args):
    """Starts another program that outlives this one."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("_PYI")}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"  # it has its own Python, not this one's
    kw = {}
    if os.name == "nt":
        import ctypes
        ctypes.windll.kernel32.SetDllDirectoryW(None)
        kw["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    return subprocess.Popen([str(a) for a in args], env=env, cwd=str(FOLDER), close_fds=True, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kw)


# --------------------------------------------------------------- in Jarvis.exe
class Updater:
    """state: idle, checking, current, available, downloading, ready, installing or failed."""

    def __init__(self):
        self.lock = threading.Lock()
        self.changed = lambda: None
        self.state, self.problem, self.percent, self.found, self.cancelled = "idle", "", 0, None, False

    def public(self):
        found = self.found or {}
        return {"state": self.state, "problem": self.problem, "percent": self.percent, "installed": is_installed(),
                "version": found.get("version", ""), "notes": found.get("notes", ""),
                "size": round(found.get("size", 0) / 1e6)}

    def set(self, state, problem=""):
        self.state, self.problem = state, problem
        self.changed()

    def _begin(self, state, allowed):
        with self.lock:
            if self.state not in allowed:
                return False
            self.state, self.problem = state, ""
        self.changed()
        return True

    def check(self, quiet=False):
        """Blocks. `quiet` is the check at start: no connection is not worth a message then."""
        if not self._begin("checking", ("idle", "current", "available", "failed")):
            return
        try:
            with urllib.request.urlopen(self._request(addresses()), timeout=15) as r:
                found = read_manifest(r.read(100_000))
            if number(found["version"]) > number(installed_version()):
                self.found = found
                self.set("available")
            else:
                self.found = None
                self.set("current")
        except urllib.error.HTTPError as e:
            self.found = None
            missing = e.code == 404
            self.set("current" if missing else "idle" if quiet else "failed",
                     "" if missing or quiet else f"The update page answered with error {e.code}. Try again later.")
        except UpdateError as e:
            self.set("idle" if quiet else "failed", "" if quiet else str(e))
        except (OSError, ValueError):
            self.set("idle" if quiet else "failed", "" if quiet else "Couldn't reach the update page. Check your internet.")

    @staticmethod
    def _request(url):
        return urllib.request.Request(url, headers={"User-Agent": "JARVIS", "Cache-Control": "no-cache"})

    def download(self):
        """Blocks. Ends as "ready", with a complete and unaltered installer, or "failed"."""
        if not self.found or not self._begin("downloading", ("available", "failed")):
            return False
        self.percent, self.cancelled = 0, False
        found, path = self.found, UPDATES / self.found["file"]
        part = path.with_suffix(".part")
        try:
            UPDATES.mkdir(parents=True, exist_ok=True)
            if not (path.is_file() and digest(path) == found["sha256"]):
                if shutil.disk_usage(UPDATES).free < found["size"] * 6:
                    raise UpdateError("There isn't enough free space on this drive for the update.")
                h, got = hashlib.sha256(), 0
                with urllib.request.urlopen(self._request(addresses(found["version"], found["file"])), timeout=30) as r, open(part, "wb") as f:
                    while block := r.read(1 << 18):
                        if self.cancelled:
                            raise UpdateError("Download stopped.")
                        got += len(block)
                        if got > found["size"]:
                            break
                        f.write(block)
                        h.update(block)
                        percent = got * 100 // found["size"]
                        if percent != self.percent:
                            self.percent = percent
                            self.changed()
                if got != found["size"] or h.hexdigest() != found["sha256"]:
                    raise UpdateError("The download was incomplete or altered, so it was thrown away. Please try again.")
                os.replace(part, path)
            self.set("ready")
            return True
        except UpdateError as e:
            self.set("failed", str(e))
        except OSError as e:
            self.set("failed", f"The download stopped: {e}. Your JARVIS is unchanged.")
        finally:
            try:
                part.unlink(missing_ok=True)
            except OSError:
                pass
        return False

    def install(self, window):
        """Hands over to JarvisUpdater.exe. JARVIS has to close straight after this returns True."""
        if not self._begin("installing", ("ready",)):
            return False
        try:
            now, exe = installed_version(), Path(sys.executable)
            back = INSTALLERS / f"JARVIS-Setup-{now}.exe"
            if not is_installed():
                raise UpdateError("Only the installed JARVIS can update itself.")
            if not back.is_file():
                raise UpdateError(f"The copy of version {now} to go back to is missing. Download the new installer once from {PAGE}")
            helper = UPDATES / "JarvisUpdater.exe"
            shutil.copy2(exe.parent / "JarvisUpdater.exe", helper)
            (UPDATES / "result.json").unlink(missing_ok=True)
            plan = UPDATES / "plan.json"
            write_json(plan, {"pid": os.getpid(), "exe": str(exe), "from": now, "to": self.found["version"], "window": window,
                              "setup": str(UPDATES / self.found["file"]), "sha256": self.found["sha256"], "back": str(back)})
            start_program([helper, plan])
            return True
        except UpdateError as e:
            self.set("failed", str(e))
        except OSError as e:
            self.set("failed", f"The update couldn't start: {e}. Your JARVIS is unchanged.")
        return False


# --------------------------------------------------------------- in JarvisUpdater.exe
def log(text):
    try:
        with open(UPDATES / "update.log", "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}\n")
    except OSError:
        pass


def is_running(pid):
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    import ctypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = ctypes.c_void_p
    k.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    k.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = k.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not handle:
        return False
    try:
        return k.WaitForSingleObject(handle, 0) == 0x102  # still running
    finally:
        k.CloseHandle(handle)


def wait_closed(pid, seconds=60):
    end = time.monotonic() + seconds
    while is_running(pid):
        if time.monotonic() > end:
            return False
        time.sleep(0.2)
    return True


def run_setup(path):
    """0 when it worked. /SP- and the rest: no questions, no restart of Windows."""
    args = [str(path), "/SP-", "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/NOCANCEL",
            f"/LOG={UPDATES / 'setup.log'}"]
    try:
        UPDATES.mkdir(parents=True, exist_ok=True)  # the installer stops if it can't write its log
        return subprocess.run(args, timeout=900).returncode
    except (OSError, subprocess.TimeoutExpired) as e:
        log(f"installer: {e}")
        return -1


def opens(exe, version, window, seconds=OPEN_TIMEOUT):
    """Starts JARVIS and returns "" once its window is up, or what went wrong."""
    seen = UPDATES / "opened.json"
    seen.unlink(missing_ok=True)
    try:
        process = start_program([exe])
    except OSError as e:
        return f"it could not start ({e})"
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        report = read_json(seen)
        if report.get("version") == version:
            if window == "main" and report.get("window") != "main":
                stop(process)
                return "its main window did not open"
            return ""
        if process.poll() is not None:
            return "it closed straight away"
        time.sleep(0.25)
    log(f"waited for {version} ({window or 'any'} window), last heard: {read_json(seen) or 'nothing'}")
    stop(process)
    return "its window did not open in time"


def stop(process):
    try:
        if os.name == "nt":  # and the browser window it started
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], timeout=30, creationflags=subprocess.CREATE_NO_WINDOW,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            process.kill()
        process.wait(30)
    except (OSError, subprocess.TimeoutExpired):
        pass


def apply_plan(plan, setup=run_setup, start=opens, closed=wait_closed):
    """Returns the result that JARVIS shows when it opens again."""
    result = {"ok": False, "from": plan["from"], "to": plan["to"], "reason": ""}

    def finish(ok, reason=""):
        result.update(ok=ok, reason=reason)
        log(f"{plan['from']} -> {plan['to']}: {'updated' if ok else reason}")
        write_json(UPDATES / "result.json", result)
        return result

    if not closed(plan["pid"]):
        return finish(False, "JARVIS did not close, so nothing was changed")
    try:
        intact = digest(plan["setup"]) == plan["sha256"]
    except OSError:
        intact = False
    if not intact:  # nothing was touched, so the old version only has to open again
        finish(False, "the downloaded installer was changed or removed")
        start(plan["exe"], plan["from"], "")
        return result
    code = setup(plan["setup"])
    reason = f"its installer stopped with code {code}" if code else ""
    if not reason:
        write_json(UPDATES / "result.json", {**result, "ok": True})  # JARVIS reads it as it opens
        reason = start(plan["exe"], plan["to"], plan["window"])
    if not reason:
        result["ok"] = True
        log(f"{plan['from']} -> {plan['to']}: updated")
        tidy(plan["to"])
        return result
    log(f"going back to {plan['from']}: {reason}")
    if setup(plan["back"]) != 0:
        reason += f", and going back failed too. Run {plan['back']}"
    finish(False, reason)
    start(plan["exe"], plan["from"], "")
    return result


def tidy(version):
    """Keeps only the installer of the version now in use."""
    for path in [*INSTALLERS.glob("JARVIS-Setup-*.exe"), *UPDATES.glob("JARVIS-Setup-*.exe")]:
        if path.parent == UPDATES or path.name != f"JARVIS-Setup-{version}.exe":
            try:
                path.unlink()
            except OSError:
                pass


if __name__ == "__main__":
    if len(sys.argv) == 2:
        try:
            apply_plan(read_json(Path(sys.argv[1])))
        except Exception as e:
            log(f"stopped: {type(e).__name__}: {e}")
