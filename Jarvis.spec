# -*- mode: python ; coding: utf-8 -*-
# Builds dist/JARVIS: Jarvis.exe, the small JarvisUpdater.exe, and the _internal folder they need.
# installer/setup.iss turns that folder into the installer. Run it with: python -m PyInstaller Jarvis.spec
import os
from PyInstaller.utils.hooks import collect_all, collect_data_files

here = os.path.dirname(os.path.abspath(SPEC))
icon = os.path.join(here, 'Jarvis.ico')
icon = icon if os.path.isfile(icon) else None
version = open(os.path.join(here, 'version.txt'), encoding='utf-8').read().strip()

info = None
if os.name == 'nt':  # what Windows shows under Properties, Details
    from PyInstaller.utils.win32.versioninfo import (FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo,
                                                     VarStruct, VSVersionInfo)
    four = tuple((list(map(int, version.split('.'))) + [0] * 4)[:4])
    info = lambda what: VSVersionInfo(FixedFileInfo(filevers=four, prodvers=four), [
        StringFileInfo([StringTable('040904B0', [
            StringStruct('FileDescription', what), StringStruct('FileVersion', version),
            StringStruct('ProductName', 'JARVIS'), StringStruct('ProductVersion', version)])]),
        VarFileInfo([VarStruct('Translation', [1033, 1200])])])

datas = [(os.path.join(here, folder), folder) for folder in ('models', 'ui', 'tools')]
datas += [(os.path.join(here, 'version.txt'), '.')]
binaries = []
hiddenimports = ['keyboard', 'PIL', 'pyaudio', 'winreg', 'clr', 'jarvis4_core', 'jarvis_ai', 'jarvis_apps', 'jarvis_coach', 'jarvis_engine',
                 'jarvis_extras', 'jarvis_games', 'jarvis_hud', 'jarvis_overlay', 'jarvis_remote', 'jarvis_sessions', 'jarvis_single',
                 'jarvis_setups', 'jarvis_update', 'jarvis_vision', 'jarvis_warnings', 'jarvis_lookup', 'paho.mqtt.publish']
hiddenimports += ['jarvis_pilot', 'jarvis_presence']
missing = []
for package in ['edge_tts', 'speech_recognition', 'pygame', 'pystray', 'sounddevice', 'openwakeword', 'onnxruntime',
                'psutil', 'webview', 'pythonnet', 'clr_loader', 'pytesseract', 'winotify', 'paho', 'obsws_python']:
    try:
        d, b, h = collect_all(package)
        datas += d; binaries += b; hiddenimports += h
    except Exception as e:
        missing.append(f'{package}: {e}')
if missing and os.name == 'nt':  # a JARVIS without its voice or window must not be shipped
    raise SystemExit('These packages could not be added:\n' + '\n'.join(missing))
datas += collect_data_files('certifi')

a = Analysis(['jarvis_gui.py'], pathex=[], binaries=binaries, datas=datas, hiddenimports=hiddenimports,
             excludes=['pytest', 'PyInstaller'], noarchive=False)
exe = EXE(PYZ(a.pure), a.scripts, [], exclude_binaries=True, name='Jarvis', console=False, icon=icon, upx=False,
          version=info and info('JARVIS'))

u = Analysis(['jarvis_update.py'], pathex=[], excludes=['tkinter', 'numpy', 'PIL'])
updater = EXE(PYZ(u.pure), u.scripts, u.binaries, u.datas, [], name='JarvisUpdater', console=False, icon=icon, upx=False,
              version=info and info('JARVIS updater'))

COLLECT(exe, updater, a.binaries, a.datas, name='JARVIS', upx=False)
