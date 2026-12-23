"""The phone remote over real HTTP: pairing, signing and what a phone may do."""
import hashlib
import hmac
import json
import time
import urllib.error
import urllib.request

import pytest

import jarvis
import jarvis_remote


class Phone:
    def __init__(self, key, agent="Mozilla/5.0 (iPhone)"):
        self.key, self.agent, self.number, self.session = key, agent, 0, None

    def post(self, path, data, number=None, body=None):
        self.session = self.session or json.loads(urllib.request.urlopen(BASE + "/session").read())["session"]
        self.number = number if number is not None else self.number + 1
        signed = json.dumps(data).encode()
        sig = hmac.new(self.key.encode(), f"{self.session}\n{path}\n{self.number}\n".encode() + signed, hashlib.sha256).hexdigest()
        r = urllib.request.Request(BASE + path, data=body or signed, headers={
            "X-Phone": hashlib.sha256(b"id" + self.key.encode()).hexdigest()[:16], "X-Number": str(self.number),
            "X-Signature": sig, "User-Agent": self.agent})
        try:
            with urllib.request.urlopen(r) as answer:
                return answer.status, json.loads(answer.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())


@pytest.fixture
def remote(monkeypatch):
    global BASE
    monkeypatch.setattr(jarvis_remote, "PORT", 18765)
    monkeypatch.setattr(jarvis_remote, "lan_ip", lambda: "192.168.1.20")
    BASE = "http://127.0.0.1:18765"
    jarvis.SETTINGS.unlink(missing_ok=True)
    r = jarvis_remote.Remote(ask=lambda text, run: r.asked.append((text, run)) or not r.busy, status=lambda: {"activity": "idle"})
    r.asked, r.busy = [], False
    r.start()
    yield r
    r.stop()


def key_of(link): return link.split("#")[1]


def test_pairing_works_once_and_survives_a_restart(remote):
    key = key_of(remote.new_pairing())
    phone = Phone(key)
    assert phone.post("/state", {})[1]["activity"] == "idle"
    assert [p["name"] for p in remote.phones().values()] == ["iPhone"] and remote.pending is None
    remote.stop(); remote.start()
    assert phone.post("/state", {})[0] == 401  # signed for the session before
    phone.session = None
    assert phone.post("/state", {})[0] == 200
    remote.forget("all")
    assert phone.post("/state", {})[0] == 401


def test_strangers_and_repeats_are_refused(remote):
    assert Phone("a" * 24).post("/state", {})[0] == 401
    phone = Phone(key_of(remote.new_pairing()))
    assert phone.post("/command", {"text": "news"})[0] == 200
    assert phone.post("/command", {"text": "news"}, number=phone.number)[0] == 401  # recorded and sent again
    assert phone.post("/command", {"text": "news"}, body=b'{"text": "deals"}')[0] == 401  # changed on the way
    assert len(remote.asked) == 1
    for path in ("/status", "/state", "/command"):  # nothing about the PC without pairing
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(BASE + path)


def test_an_old_code_stops_working(remote, monkeypatch):
    key = key_of(remote.new_pairing())
    remote.pending = (key, time.monotonic() - 1)
    assert Phone(key).post("/state", {})[0] == 401


@pytest.mark.parametrize("text", ["what should i do", "Hey Jarvis, look at my screen", "live coach on", "open discord", "volume up", "Where was I?"])
def test_allowed_actions_run(remote, text):
    assert remote.command(text)[0] == 200 and remote.asked[0][1] is jarvis.handle


@pytest.mark.parametrize("text", ["confirm clean temp", "force close elden ring", "close discord", "quit", "forget memories",
                                  "offline mode on", "remote access", "create routine x: open steam", "exit",
                                  "open discord; quit", "what is the best sword?"])
def test_anything_else_is_only_a_question(remote, text):
    assert remote.command(text)[0] == 200 and remote.asked[0][1] is jarvis.ask_ai


def test_busy_and_odd_requests(remote):
    phone = Phone(key_of(remote.new_pairing()))
    remote.busy = True
    code, answer = phone.post("/command", {"text": "news"})
    assert code == 409 and "busy" in answer["problem"]
    assert phone.post("/command", {})[0] == 400 and phone.post("/other", {})[0] == 404
    assert phone.post("/command", {"text": "x" * 5000})[0] == 413


def test_conversation_reaches_the_phone(remote):
    remote.note("you", "hello", True); remote.note("dim", "(thinking...)", False)
    remote.note("jarvis", "Good evening.", True); remote.note("jarvis", "Second line.", False)
    assert remote.state()["lines"] == [{"who": "you", "text": "hello"}, {"who": "jarvis", "text": "Good evening.\nSecond line."}]
