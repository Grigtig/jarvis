"""Talks real HTTP to a small stand-in for Ollama and Groq, then drives the real window.
Set JARVIS_LIVE_MODEL=<installed model> to also ask a real Ollama."""
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import jarvis
import jarvis_ai as ai
import jarvis4_core as j4
from test_voice_flow import app  # noqa: F401  (window fixture)

REAL_URL = ai.OLLAMA_URL
REAL_HANDLE = jarvis.handle


class Fake:
    """Holds what the server should answer and what it was asked."""
    def __init__(self):
        self.models = {"qwen3:8b": ["completion", "thinking"], "qwen3-vl:4b": ["completion", "vision"],
                       "embedder:latest": ["embedding"]}
        self.answer, self.chat_error, self.groq_error, self.delay = "Good evening, sir.", None, None, 0
        self.pull, self.gate, self.asked, self.groq_asked = [], threading.Event(), [], []
        self.gate.set()


@pytest.fixture
def fake(monkeypatch):
    f = Fake()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def reply(self, data, code=200):
            raw = json.dumps(data).encode()
            self.send_response(code); self.send_header("Content-Length", str(len(raw))); self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if self.path == "/groq/models":
                return self.reply({"data": [{"id": "whisper-x"}, {"id": "new-chat"}]})
            self.reply({"models": [{"name": n} for n in f.models] +
                                  [{"name": "big:cloud", "remote_host": "https://ollama.com"}], "version": "1"})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            name = body.get("model")
            if self.path == "/groq/chat/completions":
                f.groq_asked.append(body)
                if f.groq_error and not (f.groq_error == 404 and name == "new-chat"):
                    return self.reply({}, f.groq_error)
                return self.reply({"choices": [{"message": {"content": "From Groq."}}]})
            if self.path == "/api/show":
                return self.reply({"capabilities": f.models[ai.full_name(name)]})
            if self.path == "/api/chat":
                f.asked.append(body)
                time.sleep(f.delay)
                if f.chat_error:
                    return self.reply({"error": f.chat_error}, 500)
                said = f.answer(body) if callable(f.answer) else {"message": {"content": f.answer}}
                return self.reply(said)
            self.send_response(200); self.end_headers()  # /api/pull
            for i, line in enumerate(f.pull):
                if i == 2:
                    f.gate.wait(5)
                try:
                    self.wfile.write((json.dumps(line) + "\n").encode()); self.wfile.flush()
                except OSError:
                    return
                if line.get("status") == "success":
                    f.models[ai.full_name(name)] = ["completion"]

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    monkeypatch.setattr(ai, "OLLAMA_URL", base)
    monkeypatch.setattr(ai, "GROQ_URL", base + "/groq/")
    monkeypatch.setattr(ai, "DOWNLOAD", ai.Download())
    for name, value in (("OLLAMA_MODEL", "qwen3:8b"), ("GROQ_BACKUP", False), ("API_KEY", ""), ("HISTORY", [])):
        monkeypatch.setattr(jarvis, name, value)
    monkeypatch.setattr(j4, "_OFFLINE_MODE", False)
    ai._ready.clear()
    jarvis.SETTINGS.unlink(missing_ok=True)
    yield f
    jarvis.SETTINGS.unlink(missing_ok=True)
    f.gate.set(); server.shutdown(); server.server_close()


def down(monkeypatch, installed=True):
    monkeypatch.setattr(ai, "OLLAMA_URL", "http://127.0.0.1:1")
    monkeypatch.setattr(ai, "_ollama_app", lambda: "ollama.exe" if installed else None)


def kind(fn, *args, **kw):
    with pytest.raises(ai.AIError) as e:
        fn(*args, **kw)
    return e.value.kind


def finish(job):
    end = time.monotonic() + 5
    while job.running and time.monotonic() < end:
        time.sleep(0.01)
    assert not job.running


ASK = [{"role": "user", "content": "hi"}]


def test_question_goes_to_the_local_model_without_thinking(fake):
    assert jarvis.ask_ai("hello") == ("Good evening, sir.",) * 2
    sent = fake.asked[0]
    assert sent["model"] == "qwen3:8b" and sent["think"] is False
    assert sent["messages"][0]["role"] == "system" and sent["messages"][-1]["content"] == "hello"
    assert not fake.groq_asked and [h["role"] for h in jarvis.HISTORY] == ["user", "assistant"]


def test_leaked_thinking_is_not_spoken(fake):
    fake.answer = "<think>hmm\nlet me see</think>\nHello."
    assert ai.chat(ASK, "qwen3:8b") == "Hello."
    fake.answer = "Okay, the user asked something.\nLet me think.\n</think>\n\nHello."  # what qwen3:4b sends
    assert ai.chat(ASK, "qwen3:8b") == "Hello."
    jarvis.ask_ai("what are you doing")
    assert jarvis.HISTORY[-1]["content"] == "Hello."
    fake.answer = "<think>never finished"
    assert kind(ai.chat, ASK, "qwen3:8b") == "empty"


def test_reasoning_cut_off_before_its_end_mark_is_not_spoken(fake):
    def answer(body):
        if body["think"]:
            return {"message": {"content": "Hello.", "thinking": "hmm"}, "done_reason": "stop"}
        return {"message": {"content": "Okay, the user"}, "done_reason": "length"}
    fake.answer = answer
    assert ai.chat(ASK, "qwen3:8b") == "Hello."
    fake.answer = lambda body: {"message": {"content": "" if body["think"] else "Okay"}, "done_reason": "length"}
    assert kind(ai.chat, ASK, "qwen3:8b") == "empty"


def test_suggested_models_answer_directly():
    assert not set(ai.SUGGESTED) & set(ai.ALWAYS_THINKS)
    assert set(ai.ALWAYS_THINKS.values()) <= set(ai.SUGGESTED)


def test_offline_mode_uses_ollama_but_never_groq(fake, monkeypatch):
    monkeypatch.setattr(j4, "_OFFLINE_MODE", True)
    jarvis.save_setting("groq_backup", True); jarvis.save_setting("offline_mode", True)
    monkeypatch.setattr(jarvis, "API_KEY", "k")
    assert jarvis.ask_ai("hello")[0] == "Good evening, sir."
    fake.models.clear()
    assert "isn't downloaded" in jarvis.ask_ai("hello")[0]
    assert not fake.groq_asked


def test_each_ollama_problem_is_named(fake, monkeypatch):
    assert kind(ai.chat, ASK, "missing") == "no_model"
    assert kind(ai.chat, ASK, "big:cloud") == "cloud"
    assert kind(ai.chat, ASK, "embedder") == "not_chat"
    fake.chat_error = "model requires more system memory (9 GiB) than is available"
    assert kind(ai.chat, ASK, "qwen3:8b") == "memory"
    fake.chat_error = "runner crashed"
    assert kind(ai.chat, ASK, "qwen3:8b") == "ollama"
    fake.chat_error, fake.delay = None, 1
    monkeypatch.setattr(ai, "CHAT_TIMEOUT", 0.2)
    assert kind(ai.chat, ASK, "qwen3:8b") == "timeout"
    down(monkeypatch)
    assert kind(ai.chat, ASK, "qwen3:8b") == "not_running"
    down(monkeypatch, installed=False)
    assert "Get Ollama" in jarvis.ask_ai("hello")[0] and jarvis.HISTORY == []


def test_ollama_stopping_mid_answer_is_not_called_missing(fake, monkeypatch):
    import http.client
    def dropped(*a, **k): raise http.client.RemoteDisconnected("gone")
    monkeypatch.setattr(ai._local, "open", dropped)
    assert kind(ai.installed_models) == "ollama"


def test_images_only_go_to_models_that_can_see(fake):
    assert kind(ai.chat, ASK, "qwen3:8b", images=["aGk="]) == "no_vision"
    ai.chat(ASK, "qwen3-vl:4b", images=["aGk="])
    assert fake.asked[-1]["messages"][-1]["images"] == ["aGk="] and "think" not in fake.asked[-1]
    assert not ai.supports_vision("qwen3:8b") and ai.supports_vision("qwen3-vl:4b")


def test_groq_backup_only_when_switched_on(fake, monkeypatch, capsys):
    down(monkeypatch)
    monkeypatch.setattr(jarvis, "API_KEY", "k")
    assert "isn't running" in jarvis.ask_ai("hello")[0] and not fake.groq_asked
    jarvis.save_setting("groq_backup", True)
    assert jarvis.ask_ai("hello")[0] == "From Groq."
    assert "answered by Groq" in capsys.readouterr().out
    fake.groq_error = 404  # a retired model name: a current one is found
    assert jarvis.ask_ai("hello")[0] == "From Groq." and fake.groq_asked[-1]["model"] == "new-chat"
    fake.groq_error = 429
    text = jarvis.ask_ai("hello")[0]
    assert "isn't running" in text and "free limit" in text


def test_ai_ready_decides_who_answers(fake, monkeypatch):
    monkeypatch.setattr(jarvis, "launch", lambda name: f"I don't know {name}")
    assert REAL_HANDLE("open the pod bay doors")[0] == "Good evening, sir."
    ai._ready.clear(); down(monkeypatch)
    assert REAL_HANDLE("open the pod bay doors")[0].startswith("I don't know")


def test_download_reports_progress_and_finishes(fake):
    fake.gate.clear()
    fake.pull = [{"status": "pulling manifest"}, {"status": "pulling a", "digest": "a", "total": 4_000_000_000,
                 "completed": 1_000_000_000}, {"status": "verifying"}, {"status": "success"}]
    done = []
    job = ai.DOWNLOAD
    job.start("tiny", lambda *a: done.append(a))
    end = time.monotonic() + 5
    while job.percent != 25 and time.monotonic() < end:
        time.sleep(0.01)
    assert job.text == "25% of 4.0 GB"
    assert kind(job.start, "other") == "downloading"
    fake.gate.set(); finish(job)
    assert done == [(True, "tiny is downloaded and ready.")] and job.percent == 100


@pytest.mark.parametrize("last, words", [
    ({"error": "pull model manifest: file does not exist"}, "no model called"),
    ({"error": "write: no space left on device"}, "disk space"),
    ({"status": "pulling"}, "interrupted")])
def test_failed_downloads_say_why(fake, last, words):
    fake.pull = [last]
    ai.DOWNLOAD.start("tiny"); finish(ai.DOWNLOAD)
    assert words in ai.DOWNLOAD.error


def test_download_can_be_cancelled(fake):
    fake.gate.clear()
    fake.pull = [{"status": "a"}, {"status": "b"}, {"status": "c"}, {"status": "success"}]
    ai.DOWNLOAD.start("tiny"); ai.DOWNLOAD.cancel(); finish(ai.DOWNLOAD)
    assert "cancelled" in ai.DOWNLOAD.error and "tiny:latest" not in fake.models


def test_window_downloads_saves_and_shows_abilities(fake, app):  # noqa: F811
    win = app.app.ai_settings(); c = win.controls
    assert app.until(lambda: c["status"]["text"] == "Ollama is running.")
    assert app.until(lambda: "Text only" in c["detail"]["text"]) and c["download"]["state"] == "disabled"
    c["model"].set("qwen3-vl:4b  (3.3 GB, can read images)")
    assert app.until(lambda: "Can read images" in c["detail"]["text"])
    c["model"].set("fresh:1b")
    assert app.until(lambda: c["download"]["state"] == "normal")
    fake.pull = [{"status": "success"}]
    c["download"].invoke()
    assert app.until(lambda: "Downloaded" in c["detail"]["text"])
    c["backup"].set(True); c["save"]()
    assert "Groq key" in c["status"]["text"] and win.winfo_exists()  # no key yet, so not saved
    c["key"].set("secret"); c["save"]()
    assert (jarvis.OLLAMA_MODEL, jarvis.GROQ_BACKUP, jarvis.API_KEY) == ("fresh:1b", True, "secret")


def test_window_explains_a_stopped_ollama(fake, app, monkeypatch):  # noqa: F811
    down(monkeypatch)
    c = app.app.ai_settings().controls
    assert app.until(lambda: "isn't running" in c["status"]["text"])
    assert c["download"]["state"] == "disabled"


@pytest.mark.skipif(not os.environ.get("JARVIS_LIVE_MODEL"), reason="no real Ollama asked for")
def test_real_ollama(monkeypatch):
    name = os.environ["JARVIS_LIVE_MODEL"]
    monkeypatch.setattr(ai, "OLLAMA_URL", REAL_URL)
    assert ai.problem(name) == "" and not ai.supports_vision(name)
    answer = ai.chat([{"role": "user", "content": "Say hello in five words."}], name)
    assert answer and "think>" not in answer
    ai.DOWNLOAD.start("no-such-model-xyz"); finish(ai.DOWNLOAD)
    assert "no model called" in ai.DOWNLOAD.error
    ai.DOWNLOAD.start(name); finish(ai.DOWNLOAD)
    assert ai.DOWNLOAD.error == "" and ai.DOWNLOAD.percent == 100
