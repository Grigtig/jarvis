"""Pilot policy across its public interface; physical input checks run only on Windows."""
import ctypes
import json
import os
import subprocess
import sys
import threading
import time
import types

import pytest

import jarvis
import jarvis_engine
import jarvis_pilot as p


class Desktop:
    def __init__(self):
        self.window = p.Window(1, 55, "An app", (-1600, 100, -400, 900))
        self.targets = [p.Target("Play", (-1500, 200, -1400, 250))]
        self.actions = []
        self.released = 0
        self.blocked = ""
        self.pictures = 0
        self.looks_same = True
        self.change = None
        self.watching = False

    def enable(self, stopped, lost):
        self.speech_stop, self.speech_lost = stopped, lost
        return True
    def watch(self, moved, escaped):
        self.move, self.stop, self.watching = moved, escaped, True
    def unwatch(self, *args): self.watching = False
    def human_move(self):
        if self.watching: self.move()
    def front(self): return self.window
    def safe(self, window):
        if self.blocked: raise p.Refuse(self.blocked)
    def find(self, window, name, fresh=True):
        if self.change:
            fn, self.change = self.change, None
            fn()
        return [t for t in self.targets if p.plain(t.name) == p.plain(name)]
    def picture(self, window, name):
        self.pictures += 1
        return p.Target("Audio", (-1450, 400, -1350, 450), picture=True)
    def still(self, window, target): return self.looks_same
    def act(self, window, target, action, check):
        check(); self.actions.append((action, target.name))
    def scroll(self, count, check): check(); self.actions.append(("scroll", count))
    def release(self): self.released += 1
    def close(self): pass


@pytest.fixture
def pilot():
    jarvis._QUESTION["now"] = None
    d = Desktop(); pilot = p.Pilot(desktop=d)
    token = p.LOCAL_INPUT.set(True)
    yield pilot, d
    p.LOCAL_INPUT.reset(token)
    pilot.close(); jarvis._QUESTION["now"] = None


def test_off_at_start_and_opt_in(pilot):
    pilot, d = pilot
    assert not pilot.on and pilot.handle("click Play") is None
    assert "on" in pilot.handle("pilot mode on")
    assert pilot.handle("click Play") == "Clicked Play."
    assert d.actions == [("click", "Play")]
    assert pilot.handle("stop") == "Pilot mode off." and not pilot.on


@pytest.mark.parametrize("text,action", [("click Play", "click"), ("double click Play", "double-click"), ("double-click Play", "double-click"), ("right click Play", "right-click"), ("right-click Play", "right-click"), ("move to Play", "move"), ("move the mouse to Play", "move"), ("point to Play", "move")])
def test_mouse_actions(pilot, text, action):
    pilot, d = pilot; pilot.set(True)
    assert "Play" in pilot.handle(text) and d.actions == [(action, "Play")]


@pytest.mark.parametrize("text,count", [("scroll down", -2), ("scroll up", 2), ("scroll down a lot", -6), ("scroll up a little", 2)])
def test_scroll(pilot, text, count):
    pilot, d = pilot; pilot.set(True)
    pilot.handle(text)
    assert d.actions == [("scroll", count)]


def test_step_limit_and_fresh_target_each_step(pilot):
    pilot, d = pilot; pilot.set(True)
    assert "three" in pilot.handle("click Play and click Play and click Play and click Play")
    assert not d.actions
    pilot.handle("click Play and then scroll down")
    assert d.actions == [("click", "Play"), ("scroll", -2)]


@pytest.mark.parametrize("text", ["open Spotify", "open Settings", "close Chrome", "type hello", "press enter", "drag Play to Audio", "run a routine", "what is on screen"])
def test_existing_commands_and_keyboard_are_not_stolen(pilot, text):
    pilot, d = pilot; pilot.set(True)
    assert pilot.handle(text) is None and not d.actions


def test_open_menu(pilot):
    pilot, d = pilot; pilot.set(True)
    d.targets = [p.Target("settings", (-1500, 200, -1400, 250))]
    assert pilot.handle("open the settings menu") == "Clicked settings."


def test_ambiguous_target_never_clicks(pilot):
    pilot, d = pilot; pilot.set(True)
    d.targets.append(p.Target("Play", (-1200, 200, -1100, 250)))
    assert "More than one" in pilot.handle("click Play") and not d.actions and not d.pictures


@pytest.mark.parametrize("word", ["Buy", "Pay", "Order", "Delete", "Remove", "Uninstall", "Send", "Post", "Install", "Sign out", "Accept terms", "Shut down"])
def test_risky_names_ask_using_the_existing_yes_no(pilot, word):
    pilot, d = pilot; pilot.set(True)
    d.targets = [p.Target(word, (-1500, 200, -1400, 250))]
    assert "Say yes or no" in pilot.handle("click " + word)
    assert jarvis.question() and not d.actions
    assert pilot.handle("yes") == f"Clicked {word}." and d.actions == [("click", word)]


def test_risky_surroundings_also_ask(pilot):
    pilot, d = pilot; pilot.set(True)
    d.targets = [p.Target("Continue", (-1500, 200, -1400, 250), "Install a program")]
    assert "Say yes or no" in pilot.handle("click Continue") and not d.actions


def test_picture_suggestions_always_ask_and_recheck(pilot):
    pilot, d = pilot; pilot.set(True)
    assert 'possible match for "Audio"' in pilot.handle("click Audio") and not d.actions
    assert "Clicked Audio" in pilot.handle("yes") and d.pictures == 1
    assert d.actions == [("click", "Audio")]


def test_unknown_picture_text_asks(pilot):
    pilot, d = pilot; pilot.set(True)
    d.picture = lambda *args: p.Target("", (-1450, 400, -1350, 450), picture=True)
    assert "Say yes or no" in pilot.handle("click Audio") and not d.actions


@pytest.mark.parametrize("source", ["phone", "plugin", "routine", "coach", "ai", "webpage", "picture"])
def test_nonlocal_sources_cannot_start_or_steer(pilot, source):
    pilot, d = pilot
    token = p.LOCAL_INPUT.set(False)
    try:
        assert pilot.handle("pilot mode on") is None and not pilot.on
        pilot.set(True)
        assert pilot.handle("click Play") is None and not d.actions
    finally:
        p.LOCAL_INPUT.reset(token)


def test_remote_yes_cannot_execute_a_local_confirmation(pilot):
    pilot, d = pilot; pilot.set(True)
    d.targets = [p.Target("Delete", (-1500, 200, -1400, 250))]
    pilot.handle("click Delete")
    token = p.LOCAL_INPUT.set(False)
    try:
        assert "Only you" in jarvis.answer_question("yes") and not d.actions
    finally:
        p.LOCAL_INPUT.reset(token)


@pytest.mark.parametrize("reply", ["no", "cancel", "never mind"])
def test_no_cancels(pilot, reply):
    pilot, d = pilot; pilot.set(True)
    pilot.handle("click Audio")
    assert pilot.handle(reply) == "Cancelled." and not d.actions
    assert pilot.handle("yes") is None and not d.actions


def test_stop_invalidates_old_confirmation(pilot):
    pilot, d = pilot; pilot.set(True)
    pilot.handle("click Audio")
    pilot.stop(); pilot.set(True)
    assert "Stopped" in jarvis.answer_question("yes") and not d.actions


def test_target_change_and_foreground_change_do_not_click(pilot):
    pilot, d = pilot; pilot.set(True)
    original = d.find
    calls = []
    def find(*args, **kwargs):
        calls.append(1)
        if len(calls) > 1:
            return [p.Target("Play", (-1200, 200, -1100, 250))]
        return original(*args)
    d.find = find
    assert "changed" in pilot.handle("click Play") and not d.actions
    d.find = original
    d.change = lambda: setattr(d, "window", p.Window(2, 60, "New", d.window.rect))
    assert "front window changed" in pilot.handle("click Play") and not d.actions


@pytest.mark.parametrize("why", ["Pilot mode pauses while a game is in front.", "Please handle private or security screens yourself."])
def test_blocked_screens_never_find_or_click(pilot, why):
    pilot, d = pilot; pilot.set(True); d.blocked = why
    assert pilot.handle("click Play") == why and not d.actions


def test_stop_mid_movement_releases_and_cancels_remaining_steps(pilot):
    pilot, d = pilot; pilot.set(True)
    def act(window, target, action, check):
        d.stop()  # same callback as physical mouse movement / Escape / spoken stop
        check()
        d.actions.append((action, target.name))
    d.act = act
    assert "Stopped" in pilot.handle("click Play and scroll down")
    assert not pilot.on and not pilot.moving and not d.actions and d.released


def test_idle_turns_off(pilot):
    pilot, d = pilot; pilot.set(True)
    pilot.last_use -= p.IDLE_SECONDS + 1
    end = time.monotonic() + 2
    while pilot.on and time.monotonic() < end: time.sleep(.02)
    assert not pilot.on


@pytest.mark.parametrize("origin,scale", [((-1600,100),1), ((0,0),1.25), ((2560,-1200),1.5)])
def test_picture_coordinates_are_physical_not_scaled_twice(origin, scale):
    x,y=origin; width,height=round(1200*scale),round(800*scale)
    w=p.Window(1,2,"App",(x,y,x+width,y+height))
    raw=json.dumps(dict(private_screen=False,found=True, unique=True, confidence=.99, text="Play", nearby="", box=[400,400,600,600]))
    t=p.picture_target(raw,w,(width,height))
    assert t.point == (round(x+width/2),round(y+height/2))


@pytest.mark.parametrize("change", [{"unique": False}, {"found": False}, {"confidence": .8}, {"box": [0,0,1500,500]}, {"box": [10,50,5,90]}, {"box": [0,0,float("nan"),10]}, {"box": [1,2]}])
def test_vision_ambiguity_and_invalid_coordinates_refuse(change):
    item=dict(private_screen=False,found=True,unique=True,confidence=.99,text="Play",nearby="",box=[400,400,600,600]);item.update(change)
    with pytest.raises(p.Refuse):
        p.picture_target(json.dumps(item),p.Window(1,2,"App",(0,0,100,100)),(100,100))


def test_engine_remote_run_does_not_enter_pilot(pilot, monkeypatch):
    pilot, d = pilot; pilot.set(True)
    e = jarvis_engine.Engine.__new__(jarvis_engine.Engine)
    e.pilot=pilot; e.q=__import__("queue").Queue(); e.voice_chat_enabled=False
    monkeypatch.setattr(jarvis,"say",lambda *args: None)
    e.command("click Play",run=lambda text:("remote response", "remote response"))
    assert not d.actions
    e.command("click Play")
    assert d.actions == [("click","Play")]


def test_busy_typed_stop_is_not_queued(pilot):
    pilot,d=pilot;pilot.set(True)
    e=jarvis_engine.Engine.__new__(jarvis_engine.Engine);e.pilot=pilot;e.busy=True
    assert e.ask("stop") and not pilot.on


@pytest.mark.skipif(sys.platform != "win32", reason="real Windows pointer and UI Automation")
def test_real_windows_mouse_and_named_button(tmp_path, monkeypatch):
    """Real native WinForms control in another process; no fake mouse or UIA data."""
    import base64
    log=tmp_path/"clicked.txt"
    code=r'''
Add-Type -AssemblyName System.Windows.Forms
$f=[System.Windows.Forms.Form]::new();$f.Text='Pilot mouse test';$f.Width=600;$f.Height=400
$b=[System.Windows.Forms.Button]::new();$b.Text='Play';$b.Left=150;$b.Top=100;$b.Width=100
$b.Add_Click({[IO.File]::WriteAllText('LOG','clicked')});$f.Controls.Add($b)
$f.Add_Shown({$f.Activate();$f.BringToFront()});[System.Windows.Forms.Application]::Run($f)
'''.replace('LOG', str(log).replace("'", "''"))
    process=subprocess.Popen(['powershell.exe','-NoProfile','-EncodedCommand',base64.b64encode(code.encode('utf-16-le')).decode()])
    desktop=p.WindowsDesktop()
    try:
        end=time.monotonic()+20
        while time.monotonic()<end:
            window=desktop.front()
            if window.title=='Pilot mouse test': break
            time.sleep(.2)
        assert window.title=='Pilot mouse test'
        desktop.safe(window)
        targets=desktop.find(window,'Play')
        assert len(targets)==1
        desktop.act(window,targets[0],'click',lambda: None)
        end=time.monotonic()+3
        while not log.exists() and time.monotonic()<end: time.sleep(.02)
        assert log.read_text()=='clicked'
        pos=desktop.w.POINT();desktop.u.GetCursorPos(ctypes.byref(pos))
        assert abs(pos.x-targets[0].point[0])<=1 and abs(pos.y-targets[0].point[1])<=1
        pilot = p.Pilot(desktop=desktop)
        assert pilot.set(True) and desktop.hooks == []
        log.unlink()
        token = p.LOCAL_INPUT.set(True)
        try:
            assert pilot.handle('click Play') == 'Clicked Play.'
        finally:
            p.LOCAL_INPUT.reset(token)
        assert pilot.on and desktop.hooks == [] and desktop.thread is None
        # Windows delivers the click a moment later: let it land, so it can't be mistaken for the next one.
        end=time.monotonic()+3
        while not log.exists() and time.monotonic()<end: time.sleep(.02)
        assert log.read_text()=='clicked'
        # A picture target: only the AI's answer is made up. Screenshot, question, second look and click are real.
        import jarvis_ai, jarvis_vision
        l,t,r,b=window.rect; box=targets[0].rect
        spot=[(box[0]-l)*1000/(r-l),(box[1]-t)*1000/(b-t),(box[2]-l)*1000/(r-l),(box[3]-t)*1000/(b-t)]
        monkeypatch.setattr(jarvis_vision,'model',lambda: 'test')
        monkeypatch.setattr(jarvis_ai,'chat',lambda *a,**k: json.dumps({'private_screen':False,'found':True,'unique':True,'confidence':.99,'text':'the big button','nearby':'','box':spot}))
        log.unlink(); token = p.LOCAL_INPUT.set(True)
        try:
            assert 'possible match for "the big button"' in pilot.handle('click the big button')
            time.sleep(1)
            assert not log.exists()  # nothing is clicked while he waits for the yes
            assert pilot.handle('yes') == 'Clicked the big button.'
        finally:
            p.LOCAL_INPUT.reset(token)
        end=time.monotonic()+3
        while not log.exists() and time.monotonic()<end: time.sleep(.02)
        assert log.read_text()=='clicked'
        # Stop an accepted real job, then confirm the hook handles are gone.
        responses=[]
        def request():
            token=p.LOCAL_INPUT.set(True)
            try: responses.append(pilot.handle('click Play'))
            finally: p.LOCAL_INPUT.reset(token)
        job=threading.Thread(target=request);job.start()
        end=time.monotonic()+5
        while not desktop.hooks and job.is_alive() and time.monotonic()<end: time.sleep(.005)
        pilot.stop();job.join(10)
        assert not job.is_alive() and desktop.hooks == [] and desktop.thread is None and not desktop.held
        assert pilot.set(True) and desktop.hooks == []
        pilot.last_use -= p.IDLE_SECONDS+1
        end=time.monotonic()+2
        while pilot.on and time.monotonic()<end: time.sleep(.02)
        assert not pilot.on and desktop.hooks == [] and desktop.thread is None
        pilot.close()
        # The foreground game's executable is tested through the real Windows gate.
        import psutil,jarvis_v3
        monkeypatch.setattr(jarvis_v3,'latest',lambda:{'game_exe':psutil.Process(window.pid).name()})
        desktop.safety_cache=None
        with pytest.raises(p.Refuse,match='game is in front'): desktop.safe(window)
    finally:
        desktop.close(); process.kill();process.wait()


@pytest.mark.skipif(sys.platform != "win32", reason="real Windows low-level input hook")
def test_real_stop_hook_ignores_own_mouse_and_catches_escape(monkeypatch):
    """Real hooks receive injected mouse events and Escape, then are uninstalled."""
    d=p.WindowsDesktop(); stopped=threading.Event()
    try:
        d.watch(stopped.set,stopped.set)
        # Injected mouse motion must not be mistaken for Ethan's physical hand.
        d._send(1,1,0)
        time.sleep(.1)
        assert not stopped.is_set()
        # Escape, injected here by the test, goes through the real keyboard hook.
        w=d.w
        class Key(ctypes.Structure):
            _fields_=[('vk',w.WORD),('scan',w.WORD),('flags',w.DWORD),('time',w.DWORD),('extra',ctypes.c_size_t)]
        class Data(ctypes.Union):
            _fields_=[('key',Key),('padding',ctypes.c_byte*32)]
        class Input(ctypes.Structure):
            _fields_=[('type',w.DWORD),('data',Data)]
        for flags in (0,2):
            value=Input(1,Data(key=Key(27,0,flags,0,0)))
            assert d.u.SendInput(1,ctypes.byref(value),ctypes.sizeof(value))==1
        assert stopped.wait(2)
        d.unwatch()
        assert d.hooks == [] and d.thread is None
    finally:
        d.close()


def test_private_picture_is_never_a_target():
    raw=json.dumps(dict(private_screen=True,found=True,unique=True,confidence=1,text='Pay',box=[0,0,100,100]))
    with pytest.raises(p.Refuse,match='private'):
        p.picture_target(raw,p.Window(1,2,'App',(0,0,100,100)),(100,100))


@pytest.fixture
def game_sources(monkeypatch):
    import jarvis_apps, jarvis_games, jarvis_v3
    monkeypatch.setattr(jarvis_apps,'app_of',lambda *args: None)
    monkeypatch.setattr(jarvis_games,'game_of',lambda *args: None)
    monkeypatch.setattr(jarvis_v3,'installed_steam_games',lambda *args: [])
    monkeypatch.setattr(jarvis_v3,'latest',lambda: {'game_exe':'another-game.exe'})
    monkeypatch.setattr(jarvis_v3,'detect_game',lambda *args: {'exe':'another-game.exe'})


def test_a_second_known_game_is_still_blocked(game_sources):
    assert p.foreground_is_game('cs2.exe',r'C:\games\cs2.exe')


def test_a_second_steam_game_is_still_blocked(game_sources,monkeypatch):
    import jarvis_v3
    monkeypatch.setattr(jarvis_v3,'installed_steam_games',lambda *args:[{'root':r'D:\SteamLibrary'}])
    assert p.foreground_is_game('newgame.exe',r'D:\SteamLibrary\steamapps\common\new\newgame.exe')
    assert not p.foreground_is_game('app.exe',r'D:\SteamLibrary\steamapps\commonplace\app.exe')


def test_minecraft_window_is_blocked_even_if_another_game_is_larger(game_sources):
    assert p.foreground_is_game('javaw.exe',r'C:\Java\javaw.exe',['--gameDir','C:/Minecraft/instance'])
    assert not p.foreground_is_game('javaw.exe',r'C:\Java\javaw.exe',['-jar','a-tool.jar'])


def test_the_launcher_itself_is_allowed(game_sources,monkeypatch):
    import jarvis_apps
    monkeypatch.setattr(jarvis_apps,'app_of',lambda *args:{'label':'Steam'})
    assert not p.foreground_is_game('steam.exe',r'C:\Steam\steam.exe')


def test_slow_local_vision_cannot_hold_stop_or_click_later(pilot):
    pilot,d=pilot;pilot.set(True)
    started,finish=threading.Event(),threading.Event()
    def picture(*args):
        started.set();finish.wait(2)
        return p.Target('Audio',(-1450,400,-1350,450),picture=True)
    d.picture=picture
    result=[]
    def request():
        token=p.LOCAL_INPUT.set(True)
        try: result.append(pilot.handle('click Audio'))
        finally: p.LOCAL_INPUT.reset(token)
    job=threading.Thread(target=request);job.start()
    assert started.wait(1)
    pilot.stop();job.join(.3)
    assert not job.is_alive() and result==['Stopped.'] and not d.actions
    finish.set()
    assert not d.actions


@pytest.mark.parametrize('program,folder', [('wallpaper64.exe','wallpaper_engine'),('LosslessScaling.exe','Lossless Scaling'),('vrmonitor.exe','SteamVR')])
def test_steam_tools_are_not_games_even_if_the_monitor_says_so(game_sources,monkeypatch,program,folder):
    import jarvis_v3
    monkeypatch.setattr(jarvis_v3,'installed_steam_games',lambda *args:[{'root':r'D:\SteamLibrary'}])
    monkeypatch.setattr(jarvis_v3,'latest',lambda:{'game_exe':program})
    monkeypatch.setattr(jarvis_v3,'detect_game',lambda *args:{'exe':program})
    assert not p.foreground_is_game(program,rf'D:\SteamLibrary\steamapps\common\{folder}\bin\{program}')


def test_interrupt_is_set_before_release(pilot):
    pilot,d=pilot;pilot.set(True)
    events=[]
    d.interrupt=lambda:events.append('interrupt')
    d.release=lambda:events.append('release')
    pilot.stop()
    assert events[:2]==['interrupt','release']


def test_interrupted_native_adapter_never_injects_a_new_action():
    d=p.WindowsDesktop.__new__(p.WindowsDesktop)
    d.interrupted=threading.Event();d.interrupted.set()
    with pytest.raises(p.Refuse,match='Stopped'):
        d._send(2)


def test_idle_mouse_movement_does_not_turn_pilot_off(pilot):
    pilot,d=pilot;assert pilot.set(True)
    d.human_move()
    assert pilot.on and not d.watching
    assert pilot.handle('click Play')=='Clicked Play.'
    assert pilot.on and not d.watching
    d.human_move()
    assert pilot.on


def test_user_takeover_cancels_only_the_running_job(pilot):
    pilot,d=pilot;pilot.set(True)
    def act(window,target,action,check):
        d.human_move();check()
        d.actions.append((action,target.name))
    d.act=act
    assert 'Stopped.' in pilot.handle('click Play and scroll down')
    assert pilot.on and not d.watching and not d.actions
    d.act=lambda window,target,action,check:(check(),d.actions.append((action,target.name)))
    assert pilot.handle('click Play')=='Clicked Play.'


def test_mouse_movement_while_confirmation_waits_does_not_cancel_it(pilot):
    pilot,d=pilot;pilot.set(True)
    pilot.handle('click Audio')
    asked=jarvis.question()
    assert asked and not d.watching
    d.human_move()
    assert pilot.on and jarvis.question() is asked
    assert pilot.handle('yes')=='Clicked Audio.'


def test_unrelated_risky_window_text_does_not_make_library_ask(pilot):
    pilot,d=pilot;pilot.set(True)
    d.targets=[p.Target('Library',(-1500,200,-1400,250),'Download Play Order')]
    assert pilot.handle('click Library')=='Clicked Library.'
    assert jarvis.question() is None


def test_generic_ok_in_delete_dialog_always_asks(pilot):
    pilot,d=pilot;pilot.set(True)
    d.targets=[p.Target('OK',(-1500,200,-1400,250),'Delete this file?')]
    assert 'Say yes or no' in pilot.handle('click OK') and not d.actions


def test_missing_speech_still_allows_typed_control(pilot):
    pilot,d=pilot;d.enable=lambda *args:False
    assert p.SPEECH_NOTE in pilot.handle('pilot mode on')
    assert pilot.on and not d.watching
    assert pilot.handle('click Play')=='Clicked Play.'


def test_losing_speech_cancels_the_job_and_notifies_once(pilot):
    pilot,d=pilot;notices=[];pilot.notice=notices.append;pilot.set(True)
    def act(window,target,action,check):
        d.speech_lost();check()
    d.act=act
    assert pilot.handle('click Play')=='Stopped.'
    assert pilot.on and notices==[p.SPEECH_NOTE]
    d.speech_lost()
    assert notices==[p.SPEECH_NOTE]


def test_pilot_answer_does_not_run_warning_handler(pilot,monkeypatch):
    pilot,d=pilot;pilot.set(True)
    e=jarvis_engine.Engine.__new__(jarvis_engine.Engine)
    e.pilot=pilot;e.q=__import__('queue').Queue();e.voice_chat_enabled=False
    e.warnings=types.SimpleNamespace(handle=lambda *args:pytest.fail('warnings ran after pilot answer'))
    e.metrics_snapshot={};e.call=lambda fn,*args:fn(*args)
    monkeypatch.setattr(jarvis,'say',lambda *args:None)
    e.command('click Play')
    assert d.actions==[('click','Play')]


def test_a_picture_target_that_changed_after_the_question_is_not_clicked(pilot):
    pilot, d = pilot; pilot.set(True); d.targets = []
    assert 'possible match for "Audio"' in pilot.handle("click Audio")
    d.looks_same = False
    assert "changed" in pilot.handle("yes") and not d.actions


def test_changing_text_elsewhere_does_not_stop_a_click(pilot):
    """A clock or download counter in the same window, and Spotify's song title."""
    pilot, d = pilot; pilot.set(True); seconds = iter(range(100))
    def find(window, name, fresh=True):
        n = next(seconds)
        d.window = p.Window(1, 55, f"Song {n}", d.window.rect)
        return [p.Target("Delete", (-1500, 200, -1400, 250), f"0:{n}")]
    d.find = find
    assert "Delete?" in pilot.handle("click Delete")
    assert pilot.handle("yes") == "Clicked Delete." and d.actions == [("click", "Delete")]


def test_a_named_target_that_moved_after_the_question_is_not_clicked(pilot):
    pilot, d = pilot; pilot.set(True)
    d.targets = [p.Target("Delete", (-1500, 200, -1400, 250))]
    pilot.handle("click Delete")
    d.targets = [p.Target("Delete", (-1500, 300, -1400, 350))]
    assert "changed" in pilot.handle("yes") and not d.actions


def test_a_title_that_turns_private_is_checked_again(pilot):
    pilot, d = pilot; pilot.set(True); seen = []
    d.safe = lambda window: seen.append(window.title)
    d.change = lambda: setattr(d, "window", p.Window(1, 55, "Sign in", d.window.rect))
    pilot.handle("click Play")
    assert "Sign in" in seen


def test_looks_compare_the_spot_not_the_exact_pixels():
    from PIL import Image, ImageDraw
    a = Image.new("RGB", (300, 200), "navy"); ImageDraw.Draw(a).rectangle((100, 80, 200, 110), fill="cyan")
    ImageDraw.Draw(a).text((130, 88), "PLAY", fill="black")
    spot = (100, 80, 200, 110)
    b = a.copy(); ImageDraw.Draw(b).text((5, 5), "12:01", fill="white")
    assert p.same_look(p.small_look(a, spot), p.small_look(b, spot))
    assert not p.same_look(p.small_look(a, spot), p.small_look(Image.new("RGB", (300, 200), "navy"), spot))
    assert not p.same_look(b"", b"")


@pytest.mark.parametrize("text", ["turn on pilot mode", "Hey Jarvis, enable pilot mode", "start pilot", "pilot on"])
def test_natural_ways_to_turn_pilot_on_and_off(pilot, text):
    pilot, d = pilot
    assert "Pilot mode on" in pilot.handle(text) and pilot.on
    assert pilot.handle("turn off pilot mode") == "Pilot mode off." and not pilot.on


@pytest.mark.parametrize("text", ["click the Play button", "click on Play", "click the play tab"])
def test_spoken_filler_words_around_a_target(pilot, text):
    pilot, d = pilot; pilot.set(True)
    assert pilot.handle(text) == "Clicked Play." and d.actions == [("click", "Play")]


def test_partial_name_asks_first(pilot):
    pilot, d = pilot; pilot.set(True)
    d.targets.append(p.Target("LIBRARY 3 new", (-1500, 300, -1400, 350)))
    d.find_partial = lambda window, name: [p.Target("LIBRARY 3 new", (-1500, 300, -1400, 350), exact=False)] if name == "library" else []
    answer = pilot.handle("click library")
    assert "LIBRARY 3 new" in answer and not d.actions
    assert "Clicked LIBRARY 3 new" in jarvis.answer_question("yes")
    assert d.actions == [("click", "LIBRARY 3 new")]
