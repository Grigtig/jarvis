"use strict";
const $ = (id) => document.getElementById(id);
const make = (tag, props = {}, ...kids) => {
  const e = Object.assign(document.createElement(tag), props);
  e.append(...kids);
  return e;
};
let api, state, metrics = {}, activity = "idle", level = null, shown = true;
const cards = { news: "", deals: "", trending: "", wish: "", weather: "" };

// ---------------------------------------------------------------- the orb
// JARVIS's own two looks, in the order of the orb's settings: asleep while you are away, and glowing while the PC runs hot.
OrbLib.ORB_PARAMS.rest = [0, 0, 0.12, 0.04, 0.02, 0.25, 0, 0, 0, 0, 0.42, 0.06, 0, 0, 0, 0];
OrbLib.ORB_PARAMS.hot = [0.15, 0, 0.6, 0.3, 0.35, 1.2, 0.8, 0.7, 0, 0, 1, 0.5, 0, 0.3, 0, 0];
const alive = () => !!state?.switches?.living_orb;
const orb = {
  gl: null, ctx: null, canvas: $("orb"), t: 0, last: 0, since: 0, wake: Infinity, done: Infinity, fail: Infinity,
  amp: 0, was: "", params: new OrbLib.OrbParams(),
  // Where he is looking (-1 to 1 each way), how fast his time runs, and when he next glances around.
  gaze: [0, 0], aim: [0, 0], pace: 1, moved: -1e9, glance: 20, still: matchMedia("(prefers-reduced-motion: reduce)"),
  init() {
    this.gl = OrbLib.NeuralOrb.create(this.canvas);
    if (!this.gl) this.ctx = this.canvas.getContext("2d");
    this.canvas.addEventListener("webglcontextlost", (e) => e.preventDefault());
    this.canvas.addEventListener("webglcontextrestored", () => { this.gl = OrbLib.NeuralOrb.create(this.canvas); });
    document.addEventListener("pointermove", (e) => {
      const b = $("core").getBoundingClientRect(), side = (v) => Math.max(-1, Math.min(1, v));
      this.aim = [side((e.clientX - b.x - b.width / 2) / (innerWidth / 2)), side((e.clientY - b.y - b.height / 2) / (innerHeight / 2))];
      this.moved = this.last;
    });
    this.canvas.addEventListener("pointerdown", () => { if (alive()) this.wake = 0; });
    new ResizeObserver(() => this.fit()).observe($("core"));
    this.fit();
    requestAnimationFrame((now) => this.frame(now));
  },
  fit() {
    const box = $("core").getBoundingClientRect(), ring = Math.min(box.width, box.height);
    $("core").style.setProperty("--ring", ring + "px");
    const size = ring * 1.32;  // the canvas has room for the glow around the cloud
    $("core").style.setProperty("--orb", size + "px");
    this.canvas.width = this.canvas.height = Math.min(1000, Math.round(size * devicePixelRatio));
    this.dirty = true;
  },
  /** Which look to show. One-off beats (failure, wake, done) win for a moment. */
  look() {
    if (this.fail < 2.6) return "error";
    if (this.wake < 0.7) return "wake";
    const look = { listening: "listen", thinking: "normal", working: "tool", speaking: "speak" }[activity];
    return look || (this.done < 1.8 ? "success" : alive() && state.mood === "resting" ? "rest" : alive() && state.mood === "hot" ? "hot" : "idle");
  },
  /** Turn towards the mouse, or glance around now and then when it is still. */
  attend(dt, look) {
    const ease = (from, to, speed) => from + (to - from) * (1 - Math.exp(-dt * speed));
    if (this.last - this.moved > 6000) {
      if (this.t > this.glance) {
        this.aim = Math.abs(this.aim[0]) + Math.abs(this.aim[1]) > 0.05 ? [0, 0] : [Math.random() * 1.4 - 0.7, Math.random() * 0.8 - 0.4];
        this.glance = this.t + (this.aim[0] ? 2 : 12 + Math.random() * 25);
      }
    } else this.glance = this.t + 4;
    const aim = alive() && look !== "rest" && !this.still.matches ? this.aim : [0, 0];
    this.gaze = this.gaze.map((g, i) => ease(g, aim[i], 3.5));
    this.pace = ease(this.pace, look === "rest" ? 0.4 : 1, 1.2);
    this.canvas.style.translate = `${(this.gaze[0] * 2.5).toFixed(2)}% ${(this.gaze[1] * 2.5).toFixed(2)}%`;
    this.params.tau = look === "rest" ? 1.8 : 0.32;  // he drifts off slowly and wakes quickly
  },
  paused() { return !shown || document.hidden || (!!metrics.game && !document.hasFocus()); },
  frame(now) {
    requestAnimationFrame((n) => this.frame(n));
    const paused = this.paused();
    document.body.classList.toggle("paused", paused);
    if (paused && !this.dirty) { this.last = now; return; }
    const gap = now - this.last;
    if (activity === "idle" && gap < 30 && !this.dirty) return;  // half speed is plenty at rest
    this.dirty = false;
    this.last = now;
    const dt = Math.min(gap / 1000, 0.1);
    this.t += dt * this.pace; this.wake += dt; this.done += dt; this.fail += dt; this.since += dt;
    const look = this.look();
    if (look !== this.was) { this.was = look; this.since = 0; }
    this.attend(dt, look);
    const talking = activity === "speaking" || activity === "listening";
    // Without a loudness reading (Windows' basic voice) a gentle pulse still shows he is talking.
    const want = !talking ? 0 : level ?? (activity === "speaking" ? 0.35 + 0.25 * Math.sin(this.t * 9) : 0);
    this.amp += (want - this.amp) * Math.min(1, dt * 14);
    $("rings").style.setProperty("--level", this.amp.toFixed(2));
    const params = this.params.step(look, dt);
    if (this.gl) {
      this.gl.render({ t: this.t, dt, params, stateAge: this.since, accent: state.accents[state.accent],
        amp: activity === "speaking" ? this.amp : 0, listen: activity === "listening" ? this.amp : 0,
        sinceWake: this.wake, sinceDone: this.done, turn: this.gaze[0] * 0.7, tilt: this.gaze[1] * 0.45 });
    } else this.plain();
  },
  /** A simple cloud for PCs without WebGL2. */
  plain() {
    const c = this.ctx, s = this.canvas.width, r = s * 0.24 * (1 + this.amp * 0.15);
    c.clearRect(0, 0, s, s);
    c.fillStyle = state.accents[state.accent];
    for (let i = 0; i < 900; i++) {
      const y = 1 - (2 * i) / 899, a = i * 2.39996 + this.t * 0.3 - this.gaze[0] * 0.7, w = Math.sqrt(1 - y * y);
      const z = w * Math.sin(a), d = 1 + 0.08 * Math.sin(this.t + i);
      c.globalAlpha = (0.25 + 0.35 * (z + 1)) * (0.4 + 0.6 * Math.max(0, (this.pace - 0.4) / 0.6));
      c.fillRect(s / 2 + w * Math.cos(a) * r * d, s / 2 + y * r * d, 1.5 + z, 1.5 + z);
    }
  },
};

// ---------------------------------------------------------------- rings: CPU, GPU and memory load
const LOADS = [["cpu", "CPU", 462], ["gpu", "GPU", 440], ["ram", "RAM", 418]];
function buildRings() {
  const el = (tag, attrs, parent = $("rings")) => {
    const e = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
    parent.append(e);
    return e;
  };
  // each load fills a 100 degree arc on the upper left; the labels sit where the arcs begin
  for (const [key, label, r] of LOADS) {
    const at = (deg) => [r * Math.cos(deg * Math.PI / 180), r * Math.sin(deg * Math.PI / 180)].map((n) => n.toFixed(1));
    const d = `M${at(182)} A${r} ${r} 0 0 1 ${at(268)}`;
    el("path", { class: "track", d, "stroke-width": 6 });
    el("path", { class: "load", id: "load-" + key, d, pathLength: 100, "stroke-dasharray": "0 100" });
    el("text", { x: 14, y: -r + 6 }).textContent = label;
  }
  el("circle", { class: "ticks spin", r: 488, "stroke-width": 8, "stroke-dasharray": "1.5 11.27" });
  el("circle", { class: "ticks spin back", r: 392, "stroke-width": 2, "stroke-dasharray": "210 40 16 40" });
  el("circle", { class: "voice", r: 376 });
}

// ---------------------------------------------------------------- PC stats
const GAUGES = [["cpu", "CPU", (m) => [m.cpu, "%", 90]], ["gpu", "GPU", (m) => [m.gpu, "%", 98]],
  ["temp", "GPU temperature", (m) => [m.gpu_temp, "\u00b0C", 83]], ["ram", "Memory", (m) => [m.ram, "%", 88]],
  ["vram", "Graphics memory", (m) => [m.gpu_mem_total ? 100 * m.gpu_mem_used / m.gpu_mem_total : null, "%", 92]]];
function buildStats() {
  for (const [key, label] of GAUGES)
    $("gauges").append(make("div", { className: "gauge", id: "g-" + key }, make("p", {}, make("span", { textContent: label }), make("b", { textContent: "--" })), make("i")));
}
function showMetrics(m) {
  metrics = m;
  $("game").textContent = m.game || "No game running";
  $("game").title = m.modpack ? `Modpack: ${m.modpack}` : "";
  $("apps").hidden = !m.apps?.length;
  $("apps").textContent = m.apps?.length ? `Also running: ${m.apps.join(", ")}` : "";
  $("fps").textContent = m.fps ?? "--";
  $("fps-note").textContent = m.fps == null ? m.fps_note || "" : "";
  for (const [key, , read] of GAUGES) {
    const [v, unit, hot] = read(m), row = $("g-" + key), known = v != null && !isNaN(v);
    row.querySelector("b").textContent = known ? Math.round(v) + unit : "--";
    row.style.setProperty("--v", (known ? Math.min(100, v) : 0) + "%");
    row.classList.toggle("hot", known && v >= hot);
    const arc = $("load-" + key);
    if (arc) { arc.setAttribute("stroke-dasharray", `${known ? v : 0} 100`); arc.classList.toggle("hot", known && v >= hot); }
  }
  showHint();
}

// ---------------------------------------------------------------- feeds
const FEEDS = [["news", "News"], ["deals", "Deals"], ["trending", "Trending"], ["wish", "Wishlist"], ["weather", "Weather"]];
let feed = "news";
function buildFeeds() {
  for (const [key, label] of FEEDS) {
    const b = make("button", { textContent: label, role: "tab", title: "Click again to refresh" });
    b.onclick = () => { if (feed === key) api.refresh(key); feed = key; showFeed(); };
    b.dataset.key = key;
    $("feed-tabs").append(b);
  }
  showFeed();
}
function showFeed() {
  $("feed").textContent = cards[feed] || "Loading...";
  for (const b of $("feed-tabs").children) b.setAttribute("aria-selected", b.dataset.key === feed);
}

// ---------------------------------------------------------------- conversation and activity
const WORDS = { idle: "Online", listening: "Listening", thinking: "Thinking", working: "Working", speaking: "Speaking" };
let notice = "", noticeTimer;
function showActivity() {
  const failed = orb.fail < 2.6;
  const resting = activity === "idle" && alive() && state.mood === "resting";
  $("activity").textContent = failed ? "Something went wrong" : resting ? "Resting" : WORDS[activity];
  $("activity").classList.toggle("bad", failed);
  $("mic-label").textContent = activity === "listening" ? "Stop" : "Speak";
  $("mic").classList.toggle("on", activity === "listening");
  showHint();
}
function showHint() {
  const wake = state.wake;
  $("hint").textContent = notice || (activity !== "idle" ? "" : metrics.game ? `Playing ${metrics.game}`
    : wake.on && wake.state === "ready" ? 'Say "Hey Jarvis"' : wake.on && wake.state === "error" ? "Hey Jarvis isn't listening. The reason is in the conversation." : "");
}
function tell(text) {
  notice = text; showHint();
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => { notice = ""; showHint(); }, 4000);
}
function addLine({ who, text, first }) {
  if (/^\((thinking|listening)\.\.\.\)$/.test(text)) return;  // the orb already says so
  const log = $("log"), end = log.scrollHeight - log.scrollTop - log.clientHeight < 60, last = log.lastElementChild;
  if (!first && who !== "dim" && last && last.className === who) last.textContent += "\n" + text;
  else log.append(make("div", { className: who, textContent: who === "dim" ? text.replace(/^\((.*)\)$/, "$1") : text }));
  while (log.children.length > 400) log.firstElementChild.remove();
  if (end || who === "you") log.scrollTop = log.scrollHeight;
}
async function send(text) {
  text = text.trim();
  if (!text) return true;
  const ok = await api.send(text);
  if (!ok) tell("One moment, he's still busy.");
  return ok;
}

function showQuestion({ id, text }) {
  $("question").hidden = id == null;
  $("question-text").textContent = text;
  $("answer-yes").onclick = () => api.answer(id, true);
  $("answer-no").onclick = () => api.answer(id, false);
  if (id != null) $("log").scrollTop = $("log").scrollHeight;
}

// ---------------------------------------------------------------- switches and settings
function showSwitch(name, on) {
  for (const b of document.querySelectorAll(`[data-switch=${name}]`)) b.setAttribute(b.classList.contains("switch") ? "aria-checked" : "aria-pressed", on);
}
function showWake() {
  const { on, state: s } = state.wake, chip = document.querySelector(".chip[data-switch=wake]");
  showSwitch("wake", on);
  chip.classList.toggle("wait", on && s !== "ready" && s !== "error");
  chip.classList.toggle("bad", on && s === "error");
  showHint();
}
function showHotkey(combo, look) {
  state.hotkey = combo;
  $("look-key").textContent = $("look-key-now").textContent = look.toUpperCase();
  $("look-help").textContent = "Works in a game. He looks and tells you what to do.";
  $("hotkey").textContent = $("hotkey-now").textContent = combo.toUpperCase();
  $("hotkey-help").textContent = "F2 also works while this window is focused.";
}
function setAccent(name) {
  state.accent = name;
  document.documentElement.style.setProperty("--accent", state.accents[name]);
  for (const b of $("accents").children) b.setAttribute("aria-pressed", b.dataset.name === name);
  orb.dirty = true;
}
let ai = { installed: null, facts: {}, suggested: {} }, aiTimer, aiFinished = 0;
function showSettings(open) {
  $("settings").hidden = !open;
  $("open-settings").setAttribute("aria-expanded", open);
  clearInterval(aiTimer);
  $("pair-code").hidden = true;
  $("pair-note").textContent = "";
  if (open) { loadSetups(); checkModels(); loadMics(); pollDownload(); aiTimer = setInterval(pollDownload, 700); }
  else $("open-settings").focus();
}
function tab(name) {
  for (const s of $("settings").querySelectorAll("section")) s.hidden = s.dataset.tab !== name;
  for (const b of $("settings-tabs").children) b.setAttribute("aria-selected", b.textContent === name);
}
async function loadMics() {
  const { names, problem } = await api.microphones(), now = state.voice.microphone;
  if (now && !names.includes(now)) names.push(now);
  $("mic-name").replaceChildren(new Option("Windows default", ""), ...names.map((n) => new Option(n, n)));
  $("mic-name").value = now;
  $("voice-problem").textContent = problem;
}
async function checkModels(ask = () => api.models()) {
  $("ai-status").textContent = "Checking Ollama...";
  ai = await ask();
  $("ai-status").textContent = ai.problem || "Ollama is running.";
  const names = [...(ai.installed || []), ...Object.keys(ai.suggested).filter((n) => !(ai.installed || []).includes(n))];
  $("ai-list").replaceChildren(...names.map((n) => {
    const b = make("button", { type: "button" }, n, make("span", { textContent: (ai.installed || []).includes(n) ? "Downloaded" : ai.suggested[n] }));
    b.dataset.name = n;
    b.onclick = () => { $("ai-model").value = n; showModel(); };
    return b;
  }));
  showModel();
  showVision();
}
const picked = () => $("ai-model").value.trim();
const has = (n) => (ai.installed || []).some((i) => i === n || i === n + ":latest");
let job = { running: false, text: "", percent: 0 };
async function showModel() {
  const name = picked();
  for (const b of $("ai-list").children) b.setAttribute("aria-pressed", b.dataset.name === name);
  $("ai-download").disabled = !name || ai.installed == null || has(name) || job.running;
  const note = await api.model_note(name, ai.installed, ai.facts);
  if (name === picked()) $("ai-note").textContent = note;
}
async function pollDownload() {
  const was = job;
  job = await api.download_state();
  $("ai-cancel").disabled = !job.running;
  $("ai-bar").hidden = !job.running;
  $("ai-bar").value = job.percent;
  if (job.running || was.running) $("vision-progress").textContent = job.running ? `${job.model}: ${job.text}` : job.text;
  $("vision-download").disabled = $("vision-download").disabled || job.running;
  $("ai-progress").textContent = job.running ? `${job.model}: ${job.text}` : job.text;
  if (job.finished !== aiFinished) { aiFinished = job.finished; checkModels(); } else if (was.running !== job.running) { showModel(); showVision(); }
}
function buildSettings() {
  for (const s of $("settings").querySelectorAll("section")) {
    const b = make("button", { type: "button", textContent: s.dataset.tab, role: "tab", onclick: () => tab(s.dataset.tab) });
    $("settings-tabs").append(b);
  }
  tab("AI model");
  for (const [name, colour] of Object.entries(state.accents)) {
    const b = make("button", { type: "button", onclick: () => { setAccent(name); api.accent(name); } }, make("i"), name);
    b.dataset.name = name;
    b.style.setProperty("--c", colour);
    $("accents").append(b);
  }
  const flip = (b) => b.setAttribute("aria-checked", b.getAttribute("aria-checked") !== "true");
  const isOn = (id) => $(id).getAttribute("aria-checked") === "true";
  $("open-settings").onclick = () => showSettings($("settings").hidden);
  $("close-settings").onclick = () => showSettings(false);
  $("steam").value = state.steam;
  $("weather").value = state.weather;
  $("profile-save").onclick = async () => { await api.save_profile($("steam").value, $("weather").value); tell("Saved."); };
  $("popup-move").onclick = () => api.move_popup();
  $("popup-reset").onclick = () => api.reset_popup();
  $("hotkey-change").onclick = () => { $("hotkey-help").textContent = "Press the keys you want, then let go."; api.change_hotkey(false); };
  buildGaming();
  buildSetups();
  buildUpdates();

  $("mic-level").value = state.voice.level;
  $("mic-level").oninput = () => { $("mic-level-out").textContent = Number($("mic-level").value).toFixed(2); };
  $("mic-level").oninput();
  $("mic-sound").setAttribute("aria-checked", state.voice.sound);
  $("mic-sound").onclick = () => flip($("mic-sound"));
  $("voice-save").onclick = async () => {
    const name = $("mic-name").value;
    const problem = await api.save_voice(name, Number($("mic-level").value), isOn("mic-sound"));
    if (!problem) state.voice.microphone = name;
    $("voice-problem").textContent = problem || "Saved.";
  };

  $("ai-model").value = state.ai.model;
  $("ai-model").oninput = showModel;
  $("ai-key").placeholder = state.ai.has_key ? "Leave blank to keep the saved one" : "From console.groq.com";
  $("ai-backup").setAttribute("aria-checked", state.ai.backup);
  $("ai-backup").onclick = () => flip($("ai-backup"));
  $("ai-get").onclick = () => api.get_ollama();
  $("ai-start").onclick = () => { checkModels(() => api.start_ollama()); $("ai-status").textContent = "Starting Ollama..."; };
  $("ai-check").onclick = () => checkModels();
  $("ai-download").onclick = async () => { $("ai-problem").textContent = await api.download(picked()); pollDownload(); };
  $("ai-cancel").onclick = () => api.cancel_download();
  $("ai-save").onclick = async () => {
    const problem = await api.save_ai(picked(), isOn("ai-backup"), $("ai-key").value);
    $("ai-problem").textContent = problem || "Saved.";
    if (!problem) $("ai-key").value = "";
  };
}
// ---------------------------------------------------------------- the screen panel, Live Coach and the phone
function showLook({ image, seen, seconds, game }) {
  $("screen-image").src = $("big-image").src = "data:image/jpeg;base64," + image;
  $("screen-note").textContent = seen;
  $("screen-note").title = seen;
  $("screen").hidden = false;
  $("screen-open").title = `${game || "Your screen"}, ${new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}. Took ${seconds} seconds.`;
}
function showCoach(on) {
  $("coach-note").textContent = on ? `Live Coach is ${state.coach_state}.` : "He looks more often in fights and less in menus, and slows down if your PC needs the power.";
  document.querySelector(".chip[data-switch=coach]").title = on ? `Live Coach is ${state.coach_state}` : "";
}
let later = "";
const UPDATE_TEXT = { idle: "", checking: "Checking...", current: "You have the newest version.", available: "", failed: "",
  ready: "Downloaded and checked. Ready to install.", installing: "Installing. JARVIS opens again by itself." };
function showUpdate(u) {
  state.update = u;
  const found = u.version && u.state !== "current";
  $("update-now").textContent = `JARVIS ${state.version}`;
  $("update-status").textContent = u.problem || (!u.installed ? "Updates work in the installed JARVIS, not when it runs with Python."
    : u.state === "downloading" ? `Downloading, ${u.percent}% of ${u.size} MB` : UPDATE_TEXT[u.state]);
  $("update-news").hidden = !found;
  $("update-title").textContent = found ? `What's new in ${u.version}` : "";
  $("update-notes").textContent = u.notes;
  $("update-bar-progress").hidden = u.state !== "downloading";
  $("update-bar-progress").value = u.percent;
  $("update-get").hidden = !found || !["available", "ready", "failed"].includes(u.state);
  $("update-stop").hidden = u.state !== "downloading";
  $("update-check").disabled = !u.installed || ["checking", "downloading", "ready", "installing"].includes(u.state);
  $("update-bar").hidden = u.state !== "available" || later === u.version || !!metrics.game;
  $("update-bar-text").textContent = `JARVIS ${u.version} is available`;
}
function buildUpdates() {
  $("update-check").onclick = () => api.check_update();
  $("update-get").onclick = () => api.get_update();
  $("update-stop").onclick = () => api.cancel_update();
  $("update-page").onclick = () => api.update_page();
  $("update-see").onclick = () => { later = state.update.version; showUpdate(state.update); tab("Updates"); showSettings(true); };
  $("update-later").onclick = () => { later = state.update.version; showUpdate(state.update); };
  $("fps-allow").onclick = () => api.allow_fps();
  showUpdate(state.update);
}
function showRemote() {
  const { on, phones } = state.remote;
  $("pairing").hidden = !on;
  if (phones.length !== $("phones").children.length) $("pair-code").hidden = true;  // the code has been used
  $("phones").replaceChildren(...phones.map((p) => make("div", { className: "row" }, make("span", { textContent: `${p.name}, added ${p.since}` }),
    make("button", { type: "button", textContent: "Remove", onclick: () => api.forget_phone(p.id) }))));
  if (!phones.length) $("phones").replaceChildren();
}
async function pair() {
  const link = await api.pair();
  if (!link) { $("pair-note").textContent = "This PC isn't connected to a network."; return; }
  const code = qrcode(0, "M");
  code.addData(link); code.make();
  $("pair-code").innerHTML = code.createSvgTag({ cellSize: 4, margin: 16, scalable: true });
  $("pair-code").hidden = false;
  $("pair-note").textContent = "Scan this with your phone's camera. It works for one phone, for ten minutes.";
}
function showVision() {
  const now = $("vision-model").value || state.vision, have = ai.installed || [], sees = (n) => (ai.facts[n] || []).includes("vision");
  const names = [...new Set([...have.filter(sees), ...Object.keys(ai.suggested).filter((n) => n.includes("-vl")), state.vision])];
  $("vision-model").replaceChildren(...names.map((n) => new Option(have.some((h) => h === n || h === n + ":latest") ? n : `${n} (not downloaded)`, n)));
  $("vision-model").value = now;
  const missing = ai.installed != null && !has(now);
  $("vision-download").disabled = !missing || job.running;
  $("vision-note").textContent = ai.installed == null ? ai.problem || "" : missing ? `Not downloaded yet. ${ai.suggested[now] || ""}` : "Ready.";
}
function showWarnings() {
  $("warning-heat").setAttribute("aria-checked", state.warnings.heat);
  $("warning-fps").setAttribute("aria-checked", state.warnings.fps);
  $("warning-limit").value = state.warnings.limit;
}
let setups = { games: [], setups: {}, apps: [] };
async function loadSetups(preferCurrent = false) {
  try {
    const previous = $("setup-game").value;
    setups = await api.game_setups();
    $("setup-game").replaceChildren(...setups.games.map((n) => new Option(n, n)));
    const wanted = preferCurrent ? setups.current : previous;
    $("setup-game").value = setups.games.includes(wanted) ? wanted : setups.current || setups.games[0] || "";
    $("setup-apps").replaceChildren(...setups.apps.map((name) => {
      const input = make("input", { type: "checkbox", value: name });
      return make("label", {}, input, document.createTextNode(name.replace(/\b\w/g, (c) => c.toUpperCase())));
    }));
    showSetup();
  } catch (e) { $("setup-note").textContent = "Couldn't load game setups. Try Refresh games."; }
}
function showSetup() {
  const name = $("setup-game").value, saved = Object.values(setups.setups).find((s) => s.name === name);
  $("setup-empty").textContent = !name ? "No games found yet. Start your game, then press Refresh games. Roblox is included while running." : saved ? "Your saved choices are below." : "No setup saved for this game yet. Leave any choice off to keep it unchanged.";
  for (const id of ["setup-save", "setup-remove", "setup-try"]) $(id).disabled = !name;
  $("setup-remove").disabled = !saved;
  $("setup-try").disabled = !saved;
  $("setup-volume-on").checked = saved?.volume != null;
  $("setup-volume").value = saved?.volume ?? 50;
  $("setup-volume").disabled = !$("setup-volume-on").checked;
  $("setup-volume-out").textContent = $("setup-volume").value + "%";
  $("setup-coach").value = saved?.coach ?? "";
  for (const input of $("setup-apps").querySelectorAll("input")) input.checked = (saved?.apps || []).includes(input.value);
}
function buildSetups() {
  $("coach-mode").value = state.coach_mode || "general";
  $("coach-mode").onchange = async () => { $("coach-mode").value = await api.coach_mode($("coach-mode").value); };
  $("setup-game").onchange = () => { $("setup-note").textContent = ""; showSetup(); };
  $("setup-refresh").onclick = () => loadSetups();
  $("setup-volume-on").onchange = () => { $("setup-volume").disabled = !$("setup-volume-on").checked; };
  $("setup-volume").oninput = () => { $("setup-volume-out").textContent = $("setup-volume").value + "%"; };
  $("setup-save").onclick = async () => {
    const value = { name: $("setup-game").value, volume: $("setup-volume-on").checked ? Number($("setup-volume").value) : null,
      apps: [...$("setup-apps").querySelectorAll("input:checked")].map((n) => n.value), coach: $("setup-coach").value || null, mode: state.coach_mode || "general" };
    $("setup-note").textContent = await api.save_game_setup(value);
    await loadSetups();
  };
  $("setup-remove").onclick = async () => { $("setup-note").textContent = await api.remove_game_setup($("setup-game").value); await loadSetups(); };
  $("setup-try").onclick = async () => { $("setup-note").textContent = await api.try_game_setup($("setup-game").value); };
  $("setup-undo").onclick = async () => { $("setup-note").textContent = await api.undo_game_setup(); };
}
function buildGaming() {
  for (const kind of ["heat", "fps"]) document.getElementById(`warning-${kind}`).onclick = async () => {
    state.warnings = await api.warning(kind, !state.warnings[kind]); showWarnings();
  };
  $("warning-save").onclick = async () => {
    const value = Number($("warning-limit").value);
    if (!Number.isInteger(value) || value < 60 || value > 89) { $("warning-problem").textContent = "Choose a whole number from 60 to 89."; return; }
    state.warnings = await api.warning("limit", value); showWarnings(); $("warning-problem").textContent = "Saved.";
  };
  showWarnings();
  $("look-change").onclick = () => { $("look-help").textContent = "Press the key you want, then let go."; api.change_hotkey(true); };
  $("vision-model").onchange = async () => { state.vision = $("vision-model").value; await api.save_vision(state.vision); showVision(); };
  $("vision-download").onclick = async () => { $("vision-progress").textContent = await api.download($("vision-model").value); pollDownload(); };
  $("pair-new").onclick = pair;
  $("look").onclick = async () => { if (!await api.look()) tell("One moment, he's still busy."); };
  $("screen-open").onclick = () => $("big").showModal();
  $("big").onclick = () => $("big").close();
  showCoach(state.switches.coach);
  showRemote();
}
function buildMenus() {
  const closeAll = () => { for (const m of $("menus").children) { m.lastChild.hidden = true; m.firstChild.setAttribute("aria-expanded", false); } };
  for (const [title, items] of Object.entries(state.commands)) {
    const list = make("div", { hidden: true }, ...items.map(([label, command]) => make("button", { textContent: label, onclick: () => { closeAll(); send(command); } })));
    const b = make("button", { textContent: title, onclick: (e) => { const open = list.hidden; closeAll(); list.hidden = !open; b.setAttribute("aria-expanded", open); e.stopPropagation(); } });
    $("menus").append(make("div", { className: "menu" }, b, list));
  }
  document.addEventListener("click", closeAll);
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !$("big").open) { closeAll(); if (!$("settings").hidden) showSettings(false); }
    if (e.key === "F2") { e.preventDefault(); api.mic(); }
  });
}

// ---------------------------------------------------------------- what JARVIS sends
function showPilot(p) {
  showSwitch("pilot", p.on);
  $("pilot-status").hidden = !p.on;
  $("pilot-status").textContent = p.moving ? "Pilot moving. Move your mouse to cancel this action. Escape turns pilot mode off" : "Pilot mode on. Apps only";
}
const HANDLERS = {
  pilot(p) { state.pilot = p; showPilot(p); },
  warnings(e) { state.warnings = e.state; showWarnings(); },
  guide_source({ source }) {
    const old = document.getElementById("guide-source");
    if (old) old.remove();
    if (!source || !/^https?:\/\//i.test(source.url)) return;
    const button = make("button", { id: "guide-source", className: "text", textContent: `Source: ${source.title}`,
      title: source.url, onclick: () => api.open_guide_source(source.url) });
    $("log").append(button);
    $("log").scrollTop = $("log").scrollHeight;
  },
  line: addLine,
  question: showQuestion,
  card({ key, text }) { cards[key] = text; if (key === feed) showFeed(); },
  activity({ name }) {
    if (name === "listening") orb.wake = 0;
    if (activity === "speaking" && name === "idle") orb.done = 0;
    activity = name;
    showActivity();
  },
  level({ value }) { level = value; },
  metrics({ snap }) { const was = metrics.game; showMetrics(snap); if (was !== metrics.game) showUpdate(state.update); },
  wake({ on, state: s }) { state.wake = { on, state: s }; showWake(); },
  hotkey({ combo, look }) { showHotkey(combo, look); },
  look: showLook,
  coach({ on, state: s, mode }) { if (mode) { state.coach_mode = mode; $("coach-mode").value = mode; } state.coach_state = s; showSwitch("coach", on); showCoach(on); },
  setup_edit() { showSettings(true); tab("Game setups"); loadSetups(true); },
  mood({ name }) {
    if (state.mood === "resting" && name !== "resting") orb.wake = 0;  // he notices you are back
    state.mood = name;
    showActivity();
  },
  remote(r) { state.remote = r; showSwitch("remote", r.on); showRemote(); },
  update({ kind, ...u }) { showUpdate(u); },
  failed() { orb.fail = 0; showActivity(); setTimeout(showActivity, 2700); },
  alert() { orb.wake = 0; },
  visible({ on }) { shown = on; },
};
async function listen() {
  for (;;) {
    try {
      for (const e of await api.events()) HANDLERS[e.kind]?.(e);
    } catch (e) {
      console.error(e);
      await new Promise((r) => setTimeout(r, 500));
    }
  }
}

async function start() {
  api = window.pywebview.api;
  state = await api.hello();
  showHotkey(state.hotkey, state.look_hotkey);
  buildMenus(); buildStats(); buildRings(); buildFeeds(); buildSettings();
  setAccent(state.accent);
  for (const [name, on] of Object.entries(state.switches)) showSwitch(name, on);
  for (const b of document.querySelectorAll("[data-switch]")) b.onclick = async () => {
    const name = b.dataset.switch, on = b.getAttribute(b.classList.contains("switch") ? "aria-checked" : "aria-pressed") !== "true";
    const now = await api.switch(name, on);
    if (name in state.switches) state.switches[name] = now;
    showSwitch(name, now);
  };
  showWake();
  showPilot(state.pilot);
  showMetrics(state.metrics);
  if (state.metrics.gpu_mem_total) $("ai-gpu").textContent = `(${Math.round(state.metrics.gpu_mem_total / 1024)} GB graphics card, shared with your game)`;
  $("ask").onsubmit = async (e) => { e.preventDefault(); const box = $("text"), text = box.value; if (await send(text)) box.value = ""; };
  $("mic").onclick = () => api.mic();
  const clock = () => { $("clock").textContent = new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }); };
  clock(); setInterval(clock, 5000);
  orb.init();
  showActivity();
  $("text").focus();
  listen();
}
if (window.pywebview?.api?.hello) start(); else window.addEventListener("pywebviewready", start);
