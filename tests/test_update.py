"""Updates: what is trusted, what happens when a download or a new version is bad, and that a game comes first."""
import functools
import hashlib
import http.server
import json
import os
import re
import sys
import threading
import types
from pathlib import Path

import pytest

import jarvis_engine
import jarvis_hud
import jarvis_update as ju
from test_hud import HTML, JS, hud, wait  # noqa: F401  (hud is a fixture)

SETUP = os.urandom(700_000)
GOOD = {"version": "99.1", "file": "JARVIS-Setup-99.1.exe", "size": len(SETUP),
        "sha256": hashlib.sha256(SETUP).hexdigest(), "notes": "- faster"}


@pytest.fixture
def site(tmp_path, monkeypatch):
    """A local stand-in for the downloads page."""
    folder = tmp_path / "site"
    folder.mkdir()
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(folder))
    monkeypatch.setattr(http.server.SimpleHTTPRequestHandler, "log_message", lambda *a: None)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("JARVIS_UPDATE_TEST", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setattr(ju, "UPDATES", tmp_path / "updates")
    monkeypatch.setattr(ju, "INSTALLERS", tmp_path / "installers")
    monkeypatch.setattr(ju, "FOLDER", tmp_path)

    def put(manifest=GOOD, setup=SETUP):
        (folder / "latest.json").write_text(json.dumps(manifest))
        (folder / GOOD["file"]).write_bytes(setup)
    yield types.SimpleNamespace(put=put, folder=folder, server=server)
    server.shutdown()
    server.server_close()


def test_versions_compare_as_numbers():
    order = ["6.0", "7.0", "7.0.1", "7.2", "7.10", "10"]
    assert sorted(order, key=ju.number) == order and ju.number("7.0") == ju.number("7.0.0")
    for bad in ("", "7.0-beta", "7..1", "../7", "v7", "1.2.3.4.5", None, 7):
        with pytest.raises(ValueError):
            ju.number(bad)
    assert jarvis_engine.VERSION == (Path(ju.__file__).parent / "version.txt").read_text().strip()


@pytest.mark.parametrize("change", [{"file": "..\\evil.exe"}, {"file": "JARVIS-Setup-99.2.exe"}, {"sha256": "abc"}, {"size": -1},
                                    {"size": True}, {"size": 10 ** 12}, {"version": "latest"}, {"version": None}])
def test_a_strange_manifest_is_refused(change):
    with pytest.raises(ju.UpdateError):
        ju.read_manifest(json.dumps({**GOOD, **change}))
    for raw in ("", "[]", "<html>", "null", b"\xff"):
        with pytest.raises(ju.UpdateError):
            ju.read_manifest(raw)


def test_updates_come_only_from_the_downloads_page(monkeypatch):
    for elsewhere in ("", "http://example.com", "http://127.0.0.1:80@example.com", "http://127.0.0.1:80/x", "https://127.0.0.1:1"):
        monkeypatch.setenv("JARVIS_UPDATE_TEST", elsewhere)
        assert ju.addresses() == "https://github.com/Grigtig/jarvis-downloads/releases/latest/download/latest.json"
        assert ju.addresses("7.1", "a.exe") == "https://github.com/Grigtig/jarvis-downloads/releases/download/v7.1/a.exe"


def test_finds_downloads_and_checks_a_new_version(site):
    site.put()
    u, seen = ju.Updater(), []
    u.changed = lambda: seen.append((u.state, u.percent))
    u.check()
    assert u.state == "available" and u.public()["notes"] == "- faster"
    assert u.download() and u.state == "ready"
    assert (ju.UPDATES / GOOD["file"]).read_bytes() == SETUP
    percents = [p for s, p in seen if s == "downloading"]
    assert percents == sorted(percents) and percents[-1] == 100
    assert not list(ju.UPDATES.glob("*.part"))


@pytest.mark.parametrize("setup", [SETUP[:-1], SETUP + b"x", bytes([SETUP[0] ^ 1]) + SETUP[1:], b""])
def test_a_bad_download_is_thrown_away(site, setup):
    site.put(setup=setup)
    u = ju.Updater()
    u.check()
    assert not u.download() and u.state == "failed" and "thrown away" in u.problem
    assert not list(ju.UPDATES.iterdir()) and not u.install("main")
    site.put()
    assert u.download()  # and it can be tried again


def test_a_download_can_be_stopped(site):
    site.put()
    u = ju.Updater()
    u.check()
    u.changed = lambda: setattr(u, "cancelled", True)
    # the first percent asks to stop; the next block sees it
    assert not u.download() and u.state == "failed" and not list(ju.UPDATES.iterdir())


def test_same_or_older_version_is_not_offered(site):
    for version in (jarvis_engine.VERSION, "1.0"):
        site.put({**GOOD, "version": version, "file": f"JARVIS-Setup-{version}.exe"})
        u = ju.Updater()
        u.check()
        assert u.state == "current" and not u.download()


def test_no_connection_is_only_mentioned_when_asked(site):
    site.server.shutdown(); site.server.server_close()
    u = ju.Updater()
    u.check(quiet=True)
    assert (u.state, u.problem) == ("idle", "")
    u.check()
    assert u.state == "failed" and "internet" in u.problem


def test_no_release_yet_counts_as_up_to_date(site):
    u = ju.Updater()
    u.check()
    assert u.state == "current"


def test_only_the_installed_jarvis_updates_itself(site):
    site.put()
    u = ju.Updater()
    u.check(); u.download()
    assert not u.install("main") and "Only the installed" in u.problem


# --------------------------------------------------------------- JarvisUpdater.exe
@pytest.fixture
def plan(tmp_path, monkeypatch):
    monkeypatch.setattr(ju, "UPDATES", tmp_path / "updates")
    monkeypatch.setattr(ju, "INSTALLERS", tmp_path / "installers")
    ju.UPDATES.mkdir(); ju.INSTALLERS.mkdir()
    new, old = ju.UPDATES / "JARVIS-Setup-2.0.exe", ju.INSTALLERS / "JARVIS-Setup-1.0.exe"
    new.write_bytes(b"new"); old.write_bytes(b"old")
    (ju.INSTALLERS / "JARVIS-Setup-2.0.exe").write_bytes(b"new")
    return {"pid": 1, "exe": "Jarvis.exe", "from": "1.0", "to": "2.0", "window": "main", "setup": str(new),
            "sha256": ju.digest(new), "back": str(old)}


def play(plan, codes=(0, 0), opens=("", ""), closed=True):
    did, codes, opens = [], list(codes), list(opens)

    def setup(path):
        did.append(("setup", Path(path).name))
        return codes.pop(0)

    def start(exe, version, window):
        did.append(("open", version))
        return opens.pop(0)
    return ju.apply_plan(plan, setup, start, lambda pid: closed), did


def test_a_good_update_keeps_only_the_new_installer(plan):
    result, did = play(plan)
    assert result["ok"] and did == [("setup", "JARVIS-Setup-2.0.exe"), ("open", "2.0")]
    assert ju.take_result()["ok"] and ju.take_result() == {}
    assert [p.name for p in ju.INSTALLERS.iterdir()] == ["JARVIS-Setup-2.0.exe"] and not list(ju.UPDATES.glob("*.exe"))


@pytest.mark.parametrize("codes,opens,reason", [((0, 0), ("it closed straight away", ""), "closed straight away"),
                                                ((5, 0), ("",), "code 5")])
def test_a_version_that_fails_is_undone(plan, codes, opens, reason):
    result, did = play(plan, codes, opens)
    assert not result["ok"] and reason in result["reason"]
    assert did[-2:] == [("setup", "JARVIS-Setup-1.0.exe"), ("open", "1.0")]
    saved = ju.take_result()
    assert not saved["ok"] and saved["to"] == "2.0"
    assert Path(plan["back"]).is_file()


def test_nothing_changes_when_jarvis_stays_open_or_the_file_was_swapped(plan):
    result, did = play(plan, closed=False)
    assert not result["ok"] and did == []
    Path(plan["setup"]).write_bytes(b"swapped")
    result, did = play(plan)
    assert not result["ok"] and did == [("open", "1.0")]


@pytest.mark.skipif(os.name == "nt", reason="uses a script as the program; the Windows build tests the real one")
@pytest.mark.parametrize("does,problem", [("write('2.0', 'main')", ""), ("write('2.0', 'classic')", "main window"),
                                          ("write('1.0', 'main')", "in time"), ("sys.exit(3)", "straight away"), ("pass", "in time")])
def test_waits_for_the_new_window(plan, tmp_path, monkeypatch, does, problem):
    monkeypatch.setattr(ju, "FOLDER", tmp_path)
    exe = tmp_path / "jarvis"
    exe.write_text(f"#!{sys.executable}\nimport json, sys, time\n"
                   f"def write(v, w): open({str(ju.UPDATES / 'opened.json')!r}, 'w').write(json.dumps({{'version': v, 'window': w}}))\n"
                   f"{does}\ntime.sleep(20)\n")
    exe.chmod(0o755)
    said = ju.opens(str(exe), "2.0", "main", seconds=3)
    assert problem in said if problem else said == ""
    assert "could not start" in ju.opens(str(tmp_path / "missing"), "2.0", "main")


# --------------------------------------------------------------- in the window
def test_a_game_always_comes_first(hud, monkeypatch):
    done = []
    u = hud.hud.updates
    u.found, u.state = dict(GOOD), "available"
    monkeypatch.setattr(u, "download", lambda: done.append("download") or True)
    monkeypatch.setattr(u, "install", lambda window: done.append(("install", window)) or False)
    hud.hud.metrics_snapshot = {"game": "Roblox"}
    hud.api.get_update()
    assert wait(lambda: hud.got("update")) and "Quit Roblox first" in hud.got("update")[-1]["problem"]
    assert done == []
    hud.hud.metrics_snapshot = {}
    hud.api.get_update()
    assert wait(lambda: done == ["download", ("install", "main")])


def test_a_game_that_starts_during_the_download_is_left_alone(hud, monkeypatch):
    done = []
    u = hud.hud.updates
    u.found, u.state = dict(GOOD), "available"

    def download():
        hud.hud.metrics_snapshot = {"game": "Roblox"}
        u.state = "ready"
        return True
    monkeypatch.setattr(u, "download", download)
    monkeypatch.setattr(u, "install", lambda window: done.append(window))
    hud.api.get_update()
    assert wait(lambda: any("Quit Roblox" in e["problem"] for e in hud.got("update"))) and done == []


def test_after_an_update_jarvis_says_what_happened(hud, monkeypatch, tmp_path):
    said, startup = [], []
    monkeypatch.setattr(ju, "UPDATES", tmp_path)
    monkeypatch.setattr(ju, "is_installed", lambda: True)
    monkeypatch.setattr(jarvis_engine, "print", said.append, raising=False)
    monkeypatch.setattr(jarvis_engine.jarvis_v3, "set_startup", lambda on: startup.append(on))
    monkeypatch.setattr(hud.hud, "look_for_update", lambda: None)
    jarvis_engine.jarvis.save_setting("startup_enabled", True)
    ju.write_json(tmp_path / "result.json", {"ok": False, "from": "7.0", "to": "99.1", "reason": "it closed straight away"})
    hud.hud.after_update()
    assert "99.1 didn't work: it closed straight away" in said[0] and startup == [True]
    assert ju.read_json(tmp_path / "opened.json")["window"] == "main"


def test_a_version_that_failed_here_is_not_pushed_again(hud, site):
    site.put()
    jarvis_engine.jarvis.save_setting("update_failed", "99.1")
    hud.hud.look_for_update()
    assert hud.hud.updates.state == "idle"
    hud.api.check_update()
    assert wait(lambda: hud.hud.updates.state == "available")


def test_page_and_installer_match_the_code():
    root = Path(ju.__file__).parent
    iss, spec = (root / "installer/setup.iss").read_text(encoding="utf-8"), (root / "Jarvis.spec").read_text(encoding="utf-8")
    import jarvis_single
    assert f"AppMutex={jarvis_single.NAME}\n" in iss
    assert "{localappdata}\\JARVIS\\installers" in iss and "OutputBaseFilename=JARVIS-Setup-{#AppVersion}" in iss
    assert set(p.stem for p in root.glob("jarvis*.py")) - {"jarvis", "jarvis_gui", "jarvis_v3"} <= set(re.findall(r"'(jarvis\w+)'", spec))
    for ident in re.findall(r'\$\("((?:update|fps)-[\w-]+)"\)', JS):
        assert f'id="{ident}"' in HTML, ident
    assert 'data-tab="Updates"' in HTML and "Allow FPS.bat" not in (root / "jarvis_v3.py").read_text(encoding="utf-8")
    assert jarvis_hud.jarvis_update is ju
