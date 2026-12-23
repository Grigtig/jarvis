"""Only one JARVIS at a time. Opening it again shows the one that is already running."""
import os
import threading

NAME = "JARVIS-Desktop-Assistant"  # setup.iss looks for the same name
_kept = []


def first():
    """True when no other JARVIS is running. Always true outside Windows."""
    if os.name != "nt":
        return True
    import ctypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateMutexW.restype = ctypes.c_void_p
    k.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    handle = k.CreateMutexW(None, False, NAME)
    _kept.append(handle)  # Windows lets go of it when JARVIS exits
    return ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS


def _event():
    import ctypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateEventW.restype = ctypes.c_void_p
    k.CreateEventW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_bool, ctypes.c_wchar_p]
    k.SetEvent.argtypes = [ctypes.c_void_p]
    k.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    return k, k.CreateEventW(None, False, False, NAME + "-Show")


def show_the_other():
    k, event = _event()
    k.SetEvent(event)


def on_show(fn):
    """Calls fn whenever someone opens JARVIS again."""
    if os.name != "nt":
        return
    k, event = _event()

    def wait():
        while k.WaitForSingleObject(event, 0xFFFFFFFF) == 0:
            fn()
    threading.Thread(target=wait, daemon=True).start()
