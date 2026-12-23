"""Used by the install and build files: checks Python, then that every package really loads."""
import importlib
import struct
import sys

PACKAGES = {"numpy": "numpy", "edge_tts": "edge-tts", "speech_recognition": "SpeechRecognition", "pyaudio": "pyaudio",
            "keyboard": "keyboard", "pygame": "pygame", "psutil": "psutil", "pystray": "pystray", "PIL": "Pillow",
            "sounddevice": "sounddevice", "openwakeword": "openwakeword", "onnxruntime": "onnxruntime",
            "webview": "pywebview",
            "PyInstaller": "pyinstaller"}


def python_problem(version=sys.version_info, bits=struct.calcsize("P") * 8):
    if not (3, 11) <= tuple(version[:2]) <= (3, 13) or bits != 64:
        return (f"This PC runs {bits}-bit Python {version[0]}.{version[1]}. JARVIS needs 64-bit Python 3.11, 3.12 "
                "or 3.13.\nInstall Python 3.12 from https://www.python.org/downloads/release/python-31210/\n"
                "Tick \"Add python.exe to PATH\" in its installer, then run this file again.")
    return ""


def broken_packages(load=importlib.import_module):
    broken = []
    for module, package in PACKAGES.items():
        try:
            load(module)
        except Exception as e:
            broken.append(f"{package}: {type(e).__name__}: {e}")
    return broken


if __name__ == "__main__":
    if "--python" in sys.argv:
        problem = python_problem()
        print(problem or f"Python {sys.version.split()[0]} is suitable.")
        sys.exit(1 if problem else 0)
    broken = broken_packages()
    print("\n".join(["These packages did not install:"] + broken) if broken else "Every package loads.")
    sys.exit(1 if broken else 0)
