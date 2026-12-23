# -*- mode: python ; coding: utf-8 -*-
import os

_spec_dir = os.path.dirname(os.path.abspath(SPEC))
_icon_path = os.path.join(_spec_dir, 'Jarvis.ico')
_icon = _icon_path if os.path.isfile(_icon_path) else None
from PyInstaller.utils.hooks import collect_all, collect_data_files

datas = [(os.path.join(_spec_dir, 'models'), 'models'), (os.path.join(_spec_dir, 'ui'), 'ui'), (os.path.join(_spec_dir, 'tools'), 'tools')]
binaries = []
hiddenimports = ['edge_tts', 'speech_recognition', 'keyboard', 'psutil',
                'pystray', 'sounddevice', 'openwakeword', 'onnxruntime', 'PIL', 'winreg', 'jarvis4_core', 'jarvis_ai', 'jarvis_engine', 'jarvis_hud', 'jarvis_overlay', 'jarvis_coach', 'jarvis_remote', 'jarvis_sessions', 'jarvis_vision', 'clr', 'pytesseract', 'winotify', 'paho.mqtt.publish', 'obsws_python']
for package in ['edge_tts', 'speech_recognition', 'pygame', 'pystray', 'sounddevice',
                'openwakeword', 'onnxruntime', 'psutil', 'webview', 'pythonnet', 'clr_loader', 'pytesseract', 'winotify', 'paho', 'obsws_python']:
    try:
        d, b, h = collect_all(package)
        datas += d; binaries += b; hiddenimports += h
    except Exception:
        pass
try:
    datas += collect_data_files('certifi')
except Exception:
    pass

a = Analysis(['jarvis_gui.py'], pathex=[], binaries=binaries, datas=datas,
             hiddenimports=hiddenimports, hookspath=[], hooksconfig={},
             runtime_hooks=[], excludes=[], noarchive=False, optimize=0)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name='Jarvis',
         debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
         console=False, icon=_icon, disable_windowed_traceback=False, argv_emulation=False,
         target_arch=None, codesign_identity=None, entitlements_file=None)
