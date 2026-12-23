"""Installs, opens, updates, breaks and uninstalls the real JARVIS on this Windows PC. For GitHub's Windows machines:
it removes JARVIS at the end, so don't run it on a PC where you use JARVIS.

python installer/test_windows.py <folder with JARVIS-Setup-*.exe> <folder for pictures>
The folder has the published 8.1, the new installer and two made from its files: <new>.2 (Jarvis.exe is damaged)
and <new>.3 (the main window can't open).
"""
import functools
import http.server
import json
import os
import subprocess
import sys
import threading
import time
import winreg
from collections import defaultdict
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "installer")]
import jarvis_update as ju
import manifest
from playwright.sync_api import sync_playwright

SETUPS, PICTURES = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
FIRST, NEW = "8.1", ju.installed_version()
APP = Path(os.environ["LOCALAPPDATA"]) / "Programs" / "JARVIS"
DATA = Path(os.environ["APPDATA"]) / "JARVIS"
RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
FEED = SETUPS / "feed"
results = []
LIMIT = 14 * 60  # seconds for the whole test


def check(what, ok, detail=""):
    results.append((what, bool(ok)))
    print(f"[{'PASS' if ok else 'FAIL'}] {what} {detail}", flush=True)
    return bool(ok)


def wait(cond, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            if value := cond():
                return value
        except Exception:
            pass
        time.sleep(0.5)
    return None


def close_all():
    for name in ("JarvisUpdater.exe", "Jarvis.exe"):
        subprocess.run(["taskkill", "/IM", name, "/T", "/F"], capture_output=True)


def finish():
    """Never leaves JARVIS running: the next steps have to save the pictures and logs."""
    close_all()
    print(f"\n{sum(ok for _, ok in results)} of {len(results)} passed", flush=True)
    os._exit(0 if results and all(ok for _, ok in results) else 1)


def watch_pc():
    """Prints what the PC is busy with, and stops the test before the PC gets stuck."""
    began, before = time.monotonic(), {}
    psutil.cpu_percent()
    while True:
        time.sleep(10)
        now, cpu, memory, count, free = {}, defaultdict(float), defaultdict(int), defaultdict(int), psutil.virtual_memory().available
        for p in psutil.process_iter(["pid", "name", "cpu_times", "memory_info"]):
            i = p.info
            if not i["cpu_times"] or not i["memory_info"] or not i["pid"]:
                continue
            now[i["pid"]] = i["cpu_times"].user + i["cpu_times"].system
            cpu[i["name"]] += max(0, now[i["pid"]] - before.get(i["pid"], now[i["pid"]]))
            memory[i["name"]] += i["memory_info"].rss
            count[i["name"]] += 1
        before = now
        names = {*sorted(cpu, key=cpu.get)[-3:], *sorted(memory, key=memory.get)[-3:]}
        spent = time.monotonic() - began
        print(f"  {spent:.0f} s: CPU {psutil.cpu_percent():.0f}%, {free / 1e9:.1f} GB free; " + ", ".join(
            f"{n} x{count[n]} {cpu[n]:.0f}s {memory[n] / 1e6:.0f}MB" for n in sorted(names)), flush=True)
        if spent > LIMIT or free < 1e9:
            check("The PC keeps up and the test finishes in time", False, f"{spent:.0f} s, {free / 1e9:.1f} GB free, {update_log()}")
            try:
                picture("stopped-early")
            finally:
                finish()


def running():
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq Jarvis.exe", "/FO", "CSV", "/NH"], capture_output=True, text=True).stdout
    return out.count("Jarvis.exe")


def opened(version, window="main"):
    d = ju.read_json(ju.UPDATES / "opened.json")
    return d.get("version") == version and d.get("window") == window and ju.is_running(d["pid"]) and d


def startup():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN) as key:
            return winreg.QueryValueEx(key, "JARVIS")[0]
    except FileNotFoundError:
        return ""


def picture(name):
    from PIL import ImageGrab
    PICTURES.mkdir(parents=True, exist_ok=True)
    ImageGrab.grab().save(PICTURES / f"{name}.png")


def offer(version, notes, spoil=False):
    data = manifest.make(SETUPS / f"JARVIS-Setup-{version}.exe", notes, FEED / "latest.json")
    file = FEED / data["file"]
    file.unlink(missing_ok=True)
    if spoil:
        raw = bytearray((SETUPS / data["file"]).read_bytes())
        raw[len(raw) // 2] ^= 1
        file.write_bytes(raw)
    else:
        os.link(SETUPS / data["file"], file)


class Window:
    """The page inside the running JARVIS, clicked the way a person would."""

    def __enter__(self):
        self.play = sync_playwright().start()
        self.browser = wait(lambda: self.play.chromium.connect_over_cdp("http://127.0.0.1:9222"), 60)
        if not self.browser:
            raise RuntimeError("JARVIS is open, but the test can't reach its window")
        self.page = wait(lambda: next(p for c in self.browser.contexts for p in c.pages if "index.html" in p.url), 30)
        self.page.locator("#open-settings").wait_for(timeout=30000)
        return self.page

    def __exit__(self, *a):
        try:
            self.play.stop()
        except Exception:
            pass


def press_update(page, shot=None):
    page.locator("#open-settings").click()
    page.get_by_role("tab", name="Updates").click()
    if page.locator("#update-get").is_hidden():
        page.locator("#update-check").click()
    page.locator("#update-get").wait_for(timeout=30000)
    if shot:
        picture(shot)
    page.locator("#update-get").click()


def update_log():
    try:
        return (ju.UPDATES / "update.log").read_text(encoding="utf-8").strip().splitlines()[-3:]
    except OSError:
        return []


def closing_asks_first():
    """Types to the installed JARVIS and presses his real Yes and No buttons, with Notepad open."""
    def notepads():
        return [p for p in psutil.process_iter(["name"]) if (p.info["name"] or "").lower() == "notepad.exe"]

    subprocess.Popen(["notepad.exe"])
    if not check("Notepad is open for the test", wait(notepads, 30)):
        return
    time.sleep(3)
    with Window() as page:
        def tell(text):
            def sent():
                page.locator("#text").fill(text)
                page.locator("#ask button").click()
                time.sleep(1)
                return page.locator("#text").input_value() == ""
            wait(sent, 60)
            page.locator("#question").wait_for(timeout=30000)

        tell("force close notepad")
        time.sleep(3)
        picture("5-asks-first")
        check("JARVIS asks before he closes an app", notepads() and "Force close Notepad?" in page.locator("#question-text").inner_text())
        page.locator("#answer-no").click()
        page.locator("#question").wait_for(state="hidden", timeout=60000)
        time.sleep(4)
        check("No leaves it open", notepads() and "leave Notepad open" in page.locator("#log").inner_text())
        tell("force close notepad")
        page.locator("#answer-yes").click()
        check("Yes closes it", wait(lambda: not notepads(), 60))
        check("He says that it is closed", wait(lambda: "Notepad is closed." in page.locator("#log").inner_text(), 20))


def main():
    FEED.mkdir(exist_ok=True)
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(FEED))
    handler.log_message = lambda *a: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    os.environ["JARVIS_UPDATE_TEST"] = f"http://127.0.0.1:{server.server_port}"

    # settings left by JARVIS 6.0, run with Python and started with Windows
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / "jarvis_settings.json").write_text(json.dumps({"memory": ["my dog is called Rex"], "accent": "violet",
                                                           "startup_enabled": True, "wake_word_v41": True}), encoding="utf-8")
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN) as key:
        winreg.SetValueEx(key, "JARVIS", 0, winreg.REG_SZ, r'"C:\Python312\python.exe" "C:\old\jarvis_gui.py" --autostart')

    def kept():
        d = json.loads((DATA / "jarvis_settings.json").read_text(encoding="utf-8"))
        return d.get("memory") == ["my dog is called Rex"] and d.get("accent") == "violet"

    code = ju.run_setup(SETUPS / f"JARVIS-Setup-{FIRST}.exe")
    check("The installer finishes without administrator questions", code == 0, f"code {code}")
    menu = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/JARVIS.lnk"
    check("Start menu entry and program files are there", menu.is_file() and (APP / "Jarvis.exe").is_file())
    check("A copy of the installer is kept to go back to", (ju.INSTALLERS / f"JARVIS-Setup-{FIRST}.exe").is_file())

    started = time.monotonic()
    ju.start_program([APP / "Jarvis.exe"])
    ok = wait(lambda: opened(FIRST), 120)
    check(f"Jarvis.exe {FIRST} opens its main window", ok, f"{time.monotonic() - started:.0f} s, {ju.read_json(ju.UPDATES / 'opened.json')}")
    if not ok:
        picture("did-not-open")
        return
    time.sleep(6)
    picture("1-installed")
    check("Settings and memories from 6.0 are still there", kept())
    check("Start with Windows now starts the installed JARVIS", str(APP / "Jarvis.exe").lower() in startup().lower(), startup())
    ju.start_program([APP / "Jarvis.exe"])
    time.sleep(8)
    check("Opening it twice leaves one running", running() == 1, f"{running()} running")

    offer(NEW, "- Test version.", spoil=True)
    with Window() as page:
        press_update(page)
        said = wait(lambda: "altered" in (page.locator("#update-status").text_content() or "") and page.locator("#update-status").text_content(), 120)
        check("An altered download is refused", said and opened(FIRST), said or "")
        offer(NEW, (ROOT / "installer/notes.txt").read_text(encoding="utf-8"))
        page.locator("#update-check").click()
        page.locator("#update-get").wait_for(timeout=30000)
        picture("2-update-offered")
        page.locator("#update-get").click()
    done = wait(lambda: opened(NEW) or "going back" in " ".join(update_log()), 300)
    if not check(f"Update {FIRST} to {NEW} installs and JARVIS opens again", done and opened(NEW), update_log()):
        for path in (ju.UPDATES / "opened.json", ju.UPDATES / "result.json", ju.UPDATES / "plan.json", APP / "_internal/version.txt"):
            print(f"  {path.name}: {path.read_text(encoding='utf-8') if path.is_file() else 'missing'}")
        print("  " + ", ".join(p.name for p in ju.UPDATES.iterdir()))
        picture("3-not-updated")
        return
    time.sleep(6)
    picture("3-updated")
    check("Settings and memories survive the update", kept())
    check("One JARVIS is running after the update", running() == 1, f"{running()} running")

    closing_asks_first()

    for bad, how in ((f"{NEW}.2", "a version that won't start"), (f"{NEW}.3", "a version whose main window won't open")):
        offer(bad, "- A broken test version.")
        was = ju.read_json(ju.UPDATES / "opened.json").get("pid")
        with Window() as page:
            press_update(page)
        back = wait(lambda: (d := opened(NEW)) and d["pid"] != was, 420)
        check(f"With {how}, JARVIS goes back to {NEW}", back, update_log())
        time.sleep(6)
        picture(f"4-back-from-{bad}")
        with Window() as page:
            said = page.locator("#log").inner_text()
        check(f"It says that {bad} didn't work", f"The update to {bad} didn't work" in said)
        check("Settings and memories survive going back", kept())

    close_all()
    time.sleep(3)
    code = subprocess.run([str(APP / "unins000.exe"), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"]).returncode
    check("Uninstalling removes the program", wait(lambda: not (APP / "Jarvis.exe").exists(), 60), f"code {code}")
    check("Uninstalling removes the Windows startup entry", wait(lambda: not startup(), 10))
    check("Uninstalling leaves settings and memories", kept())


threading.Thread(target=watch_pc, daemon=True).start()
try:
    main()
except Exception as e:
    check("The test ran to the end", False, f"{type(e).__name__}: {e}")
    picture("stopped")
finally:
    finish()
