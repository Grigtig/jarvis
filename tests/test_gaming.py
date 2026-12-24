"""Saving settings, screen vision, Live Coach, session reports, memory for each game and frame rate."""
import json
import threading
import types

import pytest
from PIL import Image

import jarvis
import jarvis4_core as j4
import jarvis_ai
import jarvis_coach
import jarvis_sessions as sessions
import jarvis_v3
import jarvis_vision as vision


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    jarvis.SETTINGS.unlink(missing_ok=True)
    sessions.forget()
    monkeypatch.setattr(jarvis_v3, "_METRICS", {"game": None, "game_exe": None, "fps": None})
    monkeypatch.setattr(jarvis, "HISTORY", [])
    vision.LAST.clear()
    vision.ON_LOOK = lambda look: None
    yield
    jarvis.AI_FAILED.clear()


def playing(game="Elden Ring", **readings):
    jarvis_v3._METRICS.update({"game": game, "game_exe": "eldenring.exe", **readings})


# ---------------------------------------------------------------- settings
def test_saving_from_many_threads_loses_nothing():
    jarvis.save_setting("memory", ["fact"] * 50)

    def save(key):
        for n in range(25):
            jarvis.save_setting(key, n)
    threads = [threading.Thread(target=save, args=(f"k{i}",)) for i in range(6)]
    [t.start() for t in threads]; [t.join() for t in threads]
    d = jarvis.load_settings()
    assert len(d["memory"]) == 50 and all(d[f"k{i}"] == 24 for i in range(6))


def test_damaged_settings_come_back_from_the_copy():
    jarvis.save_setting("steam_profile", "ethan"); jarvis.save_setting("accent", "red")
    jarvis.SETTINGS.write_text("{\"steam_pro", encoding="utf-8")
    assert jarvis.load_settings()["steam_profile"] == "ethan"
    jarvis.save_setting("accent", "gold")
    assert jarvis.load_settings() == {"steam_profile": "ethan", "accent": "gold"}


def test_plugins_start_once(monkeypatch):
    monkeypatch.setattr(j4, "load_plugins", lambda: pytest.fail("plugins were started again"))
    jarvis.load_settings(); jarvis.save_setting("overlay", True)


# ---------------------------------------------------------------- screen vision
@pytest.fixture
def eyes(monkeypatch):
    e = types.SimpleNamespace(models={vision.DEFAULT_MODEL: ["completion", "vision"]}, asked=[],
                              image=Image.effect_noise((1920, 1080), 90).convert("RGB"),
                              answer={"seen": "A boss at half health.", "moment": "action", "advice": "Roll left.", "worth_saying": True})
    monkeypatch.setattr(jarvis_ai, "installed_models", lambda: list(e.models))
    monkeypatch.setattr(jarvis_ai, "capabilities", lambda m: e.models.get(jarvis_ai.full_name(m), []))
    monkeypatch.setattr(jarvis_ai, "groq_chat", lambda *a: pytest.fail("a picture must never lead to Groq"))

    def call(path, body=None, timeout=None):
        e.asked.append(body)
        if isinstance(e.answer, Exception):
            raise e.answer
        return {"message": {"content": e.answer if isinstance(e.answer, str) else json.dumps(e.answer)}}
    monkeypatch.setattr(jarvis_ai, "_call", call)
    monkeypatch.setattr(vision, "capture", lambda exe=None: e.image)
    return e


@pytest.mark.parametrize("said", ["What should I do?", "hey jarvis, look at my screen", "what's on my screen", "read screen",
                                  "Jarvis look at my game and tell me where the boss is", "what do i do now"])
def test_looking_answers_and_remembers(eyes, said):
    playing()
    sessions.add("Elden Ring", "goal", "beat Margit")
    assert jarvis.handle(said) == ("Roll left.", "Roll left.")
    body = eyes.asked[0]
    assert body["model"] == vision.DEFAULT_MODEL and body["format"]["required"] and len(body["messages"][-1]["images"]) == 1
    assert "beat Margit" in body["messages"][-1]["content"] and "Elden Ring" in body["messages"][-1]["content"]
    assert vision.LAST["image"] == body["messages"][-1]["images"][0]  # the panel shows exactly what he saw
    assert sessions.notes("Elden Ring", "seen")[0][0] == "A boss at half health."
    assert "Roll left." in jarvis.HISTORY[-1]["content"]


@pytest.mark.parametrize("said", ["what should i play tonight", "what should i do about my homework", "screenshot", "my games"])
def test_other_questions_do_not_look(said):
    assert vision.handle(said, said) is None


def test_missing_model_is_explained(eyes):
    eyes.models = {"qwen3:8b": ["completion"]}
    assert "Settings, Gaming" in jarvis.handle("look at my screen")[0]
    jarvis.save_setting("ollama_model", "qwen3-vl:4b"); eyes.models = {"qwen3-vl:4b": ["completion", "vision"]}
    assert vision.model() == "qwen3-vl:4b"  # the chat model can see, so no second download


def test_groq_never_steps_in_for_a_picture(eyes):
    jarvis.save_setting("groq_backup", True); jarvis.save_setting("groq_api_key", "gsk_x")
    eyes.answer = jarvis_ai.AIError("down", "Ollama isn't running.")
    assert jarvis.handle("look at my screen")[0] == "Ollama isn't running."
    eyes.answer = "not json"
    assert "couldn't use" in jarvis.handle("look at my screen")[0]


def test_black_pictures_are_noticed():
    assert vision.is_blank(Image.new("RGB", (800, 600), (4, 4, 4)))
    dark = Image.new("RGB", (800, 600), (4, 4, 4)); dark.paste((200, 200, 200), (0, 0, 200, 60))
    assert not vision.is_blank(dark)


# ---------------------------------------------------------------- Live Coach
@pytest.fixture
def coach(eyes, monkeypatch):
    c = types.SimpleNamespace(now=1000.0, said=[], told=[], busy=False, eyes=eyes, looks=0)
    monkeypatch.setattr(vision, "in_front", lambda exe: c.front)
    c.front = True
    c.coach = jarvis_coach.Coach(say=lambda t: c.said.append(t) or True, tell=c.told.append, busy=lambda: c.busy, clock=lambda: c.now)

    def capture(exe=None):
        eyes.image = Image.effect_noise((320, 180), 90).convert("RGB") if c.moving else eyes.image
        return eyes.image
    c.moving = True
    monkeypatch.setattr(vision, "capture", capture)

    def run(seconds):
        end, before = c.now + seconds, len(eyes.asked)
        while c.now < end:
            c.now += max(1, c.coach.step())
        return len(eyes.asked) - before
    c.run = run
    playing()
    return c


def grey(level): return Image.new("RGB", (320, 180), (level,) * 3)


def paced(c, moment):
    """Looks per ten minutes, while the picture drifts slowly."""
    c.moving, shade = False, [0]

    def capture(exe=None):
        shade[0] = (shade[0] + 5) % 200
        return grey(shade[0])
    vision.capture = capture
    c.eyes.answer = {**c.eyes.answer, "moment": moment}
    c.run(60)
    return c.run(600)


def test_coach_looks_more_in_a_fight_than_in_a_menu(coach, monkeypatch):
    counts = [paced(coach, m) for m in ("action", "quiet", "menu")]
    assert counts[0] > 1.5 * counts[1] > 1.5 * counts[2] > 0


def test_coach_leaves_a_still_picture_alone(coach):
    coach.run(5)
    coach.moving = False
    coach.run(60)
    assert coach.run(600) == 0


def test_coach_waits_for_the_game_and_for_you(coach):
    playing(None)
    assert coach.run(120) == 0
    playing(); coach.front = False
    assert coach.run(120) == 0
    coach.front, coach.busy = True, True
    assert coach.run(120) == 0
    coach.busy = False
    assert coach.run(60) > 0


def test_coach_speaks_only_when_it_is_worth_it_and_never_twice(coach):
    coach.run(300)
    assert coach.said == ["Roll left."]
    coach.eyes.answer = {**coach.eyes.answer, "advice": "Grab the ammo behind you.", "worth_saying": False}
    coach.run(300)
    assert coach.said == ["Roll left."]


def test_coach_slows_down_on_a_slow_pc(coach, monkeypatch):
    fast = coach.run(600)
    real = vision.look

    def slow_look(**k):
        coach.now += 15
        return real(**k)
    monkeypatch.setattr(vision, "look", slow_look)
    coach.run(60)
    assert coach.run(600) * 15 <= 0.3 * 660 and fast > 20


def test_coach_backs_off_when_looking_costs_frames(coach, monkeypatch):
    playing(fps=100)
    coach.run(60)
    real = vision.look

    def costly(**k):
        playing(fps=60); found = real(**k); return found
    monkeypatch.setattr(vision, "look", costly)
    before = coach.coach.slow
    for _ in range(40):
        playing(fps=100); coach.now += max(1, coach.coach.step())
    assert before == 1 and coach.coach.slow > 1


def test_coach_switches_off_without_a_model(coach):
    coach.coach.on, coach.eyes.models = True, {}
    coach.run(20)
    assert not coach.coach.on and "Settings, Gaming" in coach.told[0] and len(coach.told) == 1


def test_coach_commands(eyes):
    assert "is on" in jarvis.handle("turn on live coach")[0] and jarvis_coach.COACH.on
    assert "is off" in jarvis.handle("live coach off")[0] and not jarvis_coach.COACH.on
    assert jarvis_coach.handle("coach me in minecraft", "") is None


# ---------------------------------------------------------------- sessions
def session(readings, game="Elden Ring", seconds=600):
    clock, ended = [1e9], []
    t = sessions.Tracker(on_end=ended.append, clock=lambda: clock[0])
    for n in range(seconds // 2):
        t.feed({"game": game, "game_exe": "x.exe", **readings(n)}); clock[0] += 2
    for _ in range(sessions.GONE):
        t.feed({"game": None})
    return ended


def test_session_report_names_the_real_cause():
    def readings(n):
        slow = n % 5 == 0
        return {"fps": 40 if slow else 120, "gpu": 80, "cpu": 50, "ram": 60, "gpu_temp": 70,
                "gpu_mem_used": 7900 if slow else 6000, "gpu_mem_total": 8000}
    ended = session(readings)
    display, spoken = sessions.report(ended[0])
    assert "10 minutes" in display and "104 on average, 40 at its lowest" in display and "70\u00b0C" in display
    assert "graphics card's memory was full" in display and "Lower texture quality" in spoken and "20% of the time" in display
    assert sessions.last_session("Elden Ring")["fps_avg"] == 104
    assert jarvis.handle("how was my session")[0] == display


def test_steady_and_unmeasured_sessions():
    assert "ran steadily" in sessions.report(session(lambda n: {"fps": 60, "gpu": 99})[0])[0]
    text = sessions.report(session(lambda n: {"gpu": 50, "gpu_temp": 88})[0])[0]
    assert "FPS: not measured" in text and "Clear dust" in text


def test_short_runs_and_brief_gaps():
    assert session(lambda n: {"fps": 60}, seconds=120) == []
    ended, clock = [], [1e9]
    t = sessions.Tracker(on_end=ended.append, clock=lambda: clock[0])
    for n in range(400):
        t.feed({"game": None if n % 50 == 0 else "Roblox"}); clock[0] += 2
    t.finish()
    assert len(ended) == 1 and ended[0]["ended"] - ended[0]["started"] > 700


# ---------------------------------------------------------------- memory for each game
def test_where_was_i(monkeypatch):
    assert "haven't seen you play" in jarvis.handle("where was i")[0]
    session(lambda n: {"fps": 60})
    playing()
    jarvis.handle("my goal is beat Margit"); jarvis.handle("note the shortcut is behind the church")
    sessions.saw({"game": "Elden Ring", "moment": "quiet", "seen": "Standing at a site of grace"})
    playing(None)
    text = jarvis.handle("Hey Jarvis, where was I?")[0]
    for part in ("Elden Ring", "10 minutes", "beat Margit.", "the shortcut is behind the church.", "Standing at a site of grace."):
        assert part in text
    playing("Roblox")
    assert "beat Margit" not in jarvis.handle("where was i")[0]
    assert "beat Margit" in jarvis.handle("where was i in elden ring?")[0]


def test_goals_can_be_reached_and_games_forgotten():
    playing()
    jarvis.handle("My goal in Elden Ring is to reach level 50")
    assert sessions.context().startswith("The user's goal in Elden Ring: reach level 50")
    assert "Well done" in jarvis.handle("I finished my goal")[0] and not sessions.notes("Elden Ring", "goal")
    jarvis.handle("forget this game")
    assert not sessions.notes("Elden Ring", "note")
    jarvis.handle("my goal is win"); jarvis.handle("forget memories")
    assert not sessions.notes("Elden Ring", "goal")


def test_memory_leaves_other_commands_alone():
    assert sessions.handle("remember my dog is called rex", "remember my dog is called Rex") is None
    assert sessions.handle("note buy milk", "note buy milk") is None  # no game is running


# ---------------------------------------------------------------- frames per second
def test_frame_reader_follows_the_main_picture():
    r = jarvis_v3.FrameReader()
    r.line("Application,ProcessID,SwapChainAddress,PresentRuntime,MsBetweenPresents,MsCPUBusy")
    assert r.fps() is None
    for n in range(100):
        r.line("game.exe,1,0xA,DXGI,10.0,2")
        if n % 10 == 0:
            r.line("game.exe,1,0xB,DXGI,100.0,2")
    r.line("a broken line"); r.line("game.exe,1,0xA,DXGI,NA,2")
    assert r.fps() == 100


def test_fps_tool_is_included():
    exe = jarvis_v3._presentmon_exe()
    assert exe and exe.replace("\\", "/").endswith("tools/PresentMon.exe") and open(exe, "rb").read(2) == b"MZ"


@pytest.mark.parametrize("advice, spoken", [
    ("Be cautious.", False), ("Stay alert and watch your surroundings.", False),
    ("I see a forest with some trees.", False), ("The screen shows a shop menu.", False),
    ("Keep going.", False), ("", False),
    ("Heal now, your health bar is nearly empty.", True), ("Reload before you go through that door.", True)])
def test_live_coach_only_speaks_specific_actions(monkeypatch, advice, spoken):
    """The live coach described the screen and said "be cautious" instead of coaching."""
    answer = {"seen": "A forest.", "moment": "action", "advice": advice, "worth_saying": True}
    monkeypatch.setattr(vision, "model", lambda: "qwen3-vl:4b-instruct")
    monkeypatch.setattr(jarvis_v3, "latest", lambda: {"game": "Test Game"})
    monkeypatch.setattr(jarvis_ai, "chat", lambda *args, **kwargs: json.dumps(answer))
    monkeypatch.setattr(vision, "ON_LOOK", lambda found: None)
    found = vision.look(live=True, image=Image.new("RGB", (64, 36)))
    assert found["worth_saying"] is spoken


def test_live_coach_is_told_to_give_an_action_not_a_description():
    task = vision._task("", live=True)
    assert "starting with a verb" in task and "be cautious" in task and "empty advice and false" in task
