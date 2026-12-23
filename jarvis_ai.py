"""JARVIS's AI providers: Ollama on this PC first, Groq only as a backup the user switched on."""
import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

OLLAMA_URL = "http://127.0.0.1:11434"
GROQ_URL = "https://api.groq.com/openai/v1/"
OLLAMA_PAGE = "https://ollama.com/download/windows"
DEFAULT_MODEL = "qwen3:8b"
DEFAULT_GROQ_MODEL = "llama-3.3-70b-versatile"
CHAT_TIMEOUT = 180  # the first answer also loads the model into graphics memory

# Name -> what to tell the user. Download sizes are from ollama.com, December 2026.
SUGGESTED = {
    "qwen3:8b": "5.2 GB, best for conversation",
    "qwen3:4b-instruct": "2.5 GB, lighter while gaming",
    "qwen3-vl:4b-instruct": "3.3 GB, can read images",
    "qwen3-vl:8b-instruct": "6.2 GB, reads images in more detail",
}
# These reason before every answer even when told not to -> the version that answers directly.
ALWAYS_THINKS = {name: f"{name}-instruct" for name in ("qwen3:4b", "qwen3-vl:4b", "qwen3-vl:8b")}


class AIError(Exception):
    """A problem worded for the user. `kind` says which one, for code."""

    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind


# ---------------------------------------------------------------- Ollama
# Windows proxy settings must never apply to a service on this PC.
_local = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _open(path, body=None, timeout=5):
    req = urllib.request.Request(OLLAMA_URL + path, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        return _local.open(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read()).get("error", "")
        except Exception:
            detail = ""
        name = (body or {}).get("model", "")
        if e.code == 404 and name:
            raise AIError("no_model", f"The AI model {name} isn't downloaded yet. Open AI model "
                                      "and press Download.") from e
        if "memory" in detail.lower():
            raise AIError("memory", f"There isn't enough free memory to run {name}. Close something or pick a "
                                    f"smaller model. Ollama said: {detail}") from e
        raise AIError("ollama", f"Ollama reported a problem: {detail or 'error ' + str(e.code)}") from e
    except (TimeoutError, urllib.error.URLError, OSError) as e:
        if isinstance(e, TimeoutError) or isinstance(getattr(e, "reason", None), TimeoutError):
            raise AIError("timeout", "Ollama took too long to answer. A smaller model will be quicker.") from e
        if isinstance(e, urllib.error.URLError):
            raise AIError(*_unreachable()) from e
        raise AIError("ollama", "Ollama stopped in the middle of answering. Please ask again.") from e


def _call(path, body=None, timeout=5):
    try:
        with _open(path, body, timeout) as r:
            return json.loads(r.read())
    except TimeoutError as e:  # the connection opened but the answer never came
        raise AIError("timeout", "Ollama took too long to answer. A smaller model will be quicker.") from e
    except (OSError, ValueError) as e:
        raise AIError("ollama", f"Ollama's answer was cut off or unreadable: {e}") from e


def _ollama_app():
    """Path of the installed Ollama program, or None."""
    folder = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama"
    for path in (folder / "ollama app.exe", folder / "ollama.exe"):
        if os.environ.get("LOCALAPPDATA") and path.exists():
            return str(path)
    return shutil.which("ollama")


def _unreachable():
    if _ollama_app():
        return "not_running", ("Ollama is installed but isn't running. Open AI model and press "
                               "Start Ollama.")
    return "not_installed", ("Ollama isn't installed on this PC. It's free: open AI model and "
                             "press Get Ollama.")


def start_ollama(wait=20):
    """Starts the installed Ollama and waits until it answers."""
    exe = _ollama_app()
    if not exe:
        raise AIError(*_unreachable())
    args = [exe] if exe.lower().endswith("app.exe") else [exe, "serve"]
    subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    end = time.monotonic() + wait
    while True:
        try:
            return _call("/api/version", timeout=2)["version"]
        except AIError:
            if time.monotonic() > end:
                raise AIError("not_running", "I started Ollama but it isn't answering yet. "
                                             "Try opening Ollama from the Start menu.") from None
            time.sleep(0.5)


def full_name(model):
    model = model.strip()
    return model if ":" in model.rsplit("/", 1)[-1] else model + ":latest"


def is_cloud(model):
    """Ollama can also pass requests to its own servers. Those models are not local."""
    return full_name(model).lower().endswith("cloud")


def installed_models():
    """Names of the models that run on this PC."""
    return [m["name"] for m in _call("/api/tags").get("models", [])
            if not m.get("remote_host") and not is_cloud(m["name"])]


def capabilities(model):
    """What a model can do according to Ollama, e.g. ["completion", "vision"]."""
    return _call("/api/show", {"model": model}, timeout=15).get("capabilities") or []


def supports_vision(model):
    return "vision" in capabilities(model)


def check_model(model):
    """Raises an AIError saying what is missing, or returns None when the model can answer."""
    if is_cloud(model):
        raise AIError("cloud", f"{model} runs on Ollama's servers, not on your PC. Pick a local model.")
    if full_name(model) not in installed_models():
        if DOWNLOAD.running and full_name(DOWNLOAD.model) == full_name(model):
            raise AIError("downloading", f"{model} is still downloading: {DOWNLOAD.text}.")
        raise AIError("no_model", f"The AI model {model} isn't downloaded yet. Open AI model "
                                  "and press Download.")


def spoken(answer):
    """The answer without the model's reasoning. Some models leave out the opening <think> tag."""
    answer = re.sub(r"^.*</think>", "", answer or "", flags=re.S)
    return re.sub(r"<think>.*", "", answer, flags=re.S).strip()


def chat(messages, model, images=None, schema=None):
    """One answer from a local model. `images` are base64 pictures for the last message.
    With a JSON `schema` the answer is JSON in that shape."""
    check_model(model)
    can = capabilities(model)
    if can and "completion" not in can:
        raise AIError("not_chat", f"{model} can't hold a conversation. Pick another model.")
    if images:
        if "vision" not in can:
            raise AIError("no_vision", f"{model} can't read images. Pick one that can, such as qwen3-vl:4b-instruct.")
        messages = messages[:-1] + [{**messages[-1], "images": images}]
    body = {"model": model, "messages": messages, "stream": False, "options": {"num_predict": 700}}
    if schema:
        body["format"] = schema
    if "thinking" in can:
        body["think"] = False  # answers are spoken, so don't wait for hidden reasoning
        body["options"]["num_predict"] = 2048  # room for models that reason anyway
    reply = _call("/api/chat", body, CHAT_TIMEOUT)
    raw = reply.get("message", {}).get("content", "")
    if "thinking" in can and reply.get("done_reason") == "length" and "</think>" not in raw:
        # Cut off, so this may be unmarked reasoning. With think on, Ollama keeps the two apart.
        body["think"] = True
        raw = _call("/api/chat", body, CHAT_TIMEOUT).get("message", {}).get("content", "")
    answer = spoken(raw)
    if not answer:
        raise AIError("empty", f"{model} gave an empty answer. Please ask again.")
    return answer


class Download:
    """The one model download that can run at a time. The AI window reads these fields."""

    def __init__(self):
        self.running, self.model, self.percent, self.text, self.error = False, "", 0, "", ""
        self.finished = 0  # downloads ended so far, whatever the result
        self._cancel = threading.Event()
        self._lock = threading.Lock()

    def start(self, model, on_done=lambda ok, message: None):
        if is_cloud(model):
            raise AIError("cloud", f"{model} runs on Ollama's servers, not on your PC. Pick a local model.")
        with self._lock:
            if self.running:
                raise AIError("downloading", f"{self.model} is already downloading.")
            self.running, self.model, self.percent, self.text, self.error = True, model, 0, "starting", ""
            self._cancel.clear()
        threading.Thread(target=self._work, args=(on_done,), daemon=True).start()

    def cancel(self):
        self._cancel.set()

    def _work(self, on_done):
        try:
            self._pull()
            ok, message = True, f"{self.model} is downloaded and ready."
        except AIError as e:
            ok, message = False, str(e)
        except Exception as e:
            ok, message = False, f"The download of {self.model} stopped: {e}. Press Download to continue it."
        self.error = "" if ok else message
        self.text = message
        self.running = False
        self.finished += 1
        on_done(ok, message)

    def _pull(self):
        layers, finished = {}, False
        # Checking a finished multi-gigabyte file can be silent for a while on a slow disk.
        with _open("/api/pull", {"model": self.model}, timeout=600) as lines:
            for line in lines:
                if self._cancel.is_set():
                    raise AIError("cancelled", f"Download of {self.model} cancelled. "
                                               "Press Download to continue where it stopped.")
                step = json.loads(line)
                if step.get("error"):
                    raise AIError("download", _pull_problem(self.model, step["error"]))
                if step.get("total"):
                    layers[step.get("digest")] = (step.get("completed", 0), step["total"])
                    done, total = (sum(v[i] for v in layers.values()) for i in (0, 1))
                    self.percent = int(100 * done / total)
                    self.text = f"{self.percent}% of {total / 1e9:.1f} GB"
                else:
                    self.text = step.get("status", self.text)
                finished = step.get("status") == "success"
        if not finished:
            raise AIError("download", f"The download of {self.model} was interrupted. Press Download to continue it.")
        self.percent = 100


def _pull_problem(model, detail):
    low = detail.lower()
    if "file does not exist" in low or "not found" in low:
        return f"Ollama has no model called {model}. Check the name at ollama.com/library."
    if "no space" in low or "not enough space" in low:
        return f"There isn't enough disk space for {model}."
    if "newer version" in low:
        return f"{model} needs a newer Ollama. Update Ollama, then try again."
    return f"The download of {model} failed: {detail}"


DOWNLOAD = Download()


# ------------------------------------------------------------------ Groq
def _groq(path, key, body=None):
    req = urllib.request.Request(
        GROQ_URL + path, data=json.dumps(body).encode() if body else None,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                 "User-Agent": "Mozilla/5.0 JarvisBot"})
    with urllib.request.urlopen(req, timeout=40) as r:
        return json.loads(r.read())


def _pick_groq_model(key):
    """Finds a current chat model, in case model names have changed."""
    ids = [m["id"] for m in _groq("models", key).get("data", [])]
    for preferred in (DEFAULT_GROQ_MODEL, "openai/gpt-oss-120b", "llama-3.1-8b-instant"):
        if preferred in ids:
            return preferred
    chat_ids = [i for i in ids if not re.search(r"whisper|tts|guard|orpheus|compound|embed|playai", i)]
    return chat_ids[0] if chat_ids else None


def groq_chat(messages, key, model):
    try:
        try:
            data = _groq("chat/completions", key, {"model": model, "max_tokens": 700, "messages": messages})
        except urllib.error.HTTPError as e:
            newer = _pick_groq_model(key) if e.code in (400, 404) else None
            if not newer or newer == model:
                raise
            data = _groq("chat/completions", key, {"model": newer, "max_tokens": 700, "messages": messages})
        answer = spoken(data["choices"][0]["message"].get("content"))
    except urllib.error.HTTPError as e:
        reasons = {401: "the Groq key was rejected", 403: "the Groq key was rejected",
                   404: "that Groq model isn't available to your key",
                   429: "Groq's free limit has been reached, so try again in a minute"}
        raise AIError("groq", reasons.get(e.code, f"Groq returned an error ({e.code})")) from e
    except Exception as e:
        raise AIError("groq", f"Groq couldn't be reached ({e})") from e
    if not answer:
        raise AIError("groq", "Groq gave an empty answer")
    return answer


# ---------------------------------------------------------------- choosing
_ready = {}


def ask(messages, model, groq_key="", groq_model=DEFAULT_GROQ_MODEL):
    """Returns (answer, note). Pass groq_key only when the backup is allowed; note says why it was used."""
    try:
        return chat(messages, model), ""
    except AIError as e:
        if not groq_key:
            raise
        try:
            return groq_chat(messages, groq_key, groq_model), f"answered by Groq. {e}"
        except AIError as g:
            raise AIError(e.kind, f"{e} The backup failed too: {g}.") from g


def problem(model):
    """Why the local AI can't answer right now, or "" when it can."""
    try:
        check_model(model)
        return ""
    except AIError as e:
        return str(e)


def ready(model):
    """Quick yes or no, remembered for 10 seconds."""
    hit = _ready.get(model)
    if not hit or time.monotonic() - hit[0] > 10:
        hit = _ready[model] = (time.monotonic(), not problem(model))
    return hit[1]
