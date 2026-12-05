"""
Is the laptop locked? (agent/session.py)

While Windows shows the lock screen (or a security prompt) it switches to a separate
"Winlogon" desktop. Programs running as the user can't open that desktop, can't
send it mouse or keys, and can't see its screen. Media, volume, open apps and the
power menu keep working, so the phone is told about it and pauses the touchpad.
"""

import ctypes
from ctypes import wintypes

DESKTOP_SWITCHDESKTOP = 0x0100
UOI_NAME = 2

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.OpenInputDesktop.restype = wintypes.HANDLE
_user32.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_user32.CloseDesktop.argtypes = [wintypes.HANDLE]
_user32.GetUserObjectInformationW.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                              ctypes.POINTER(wintypes.DWORD)]


def input_desktop() -> str:
    """Name of the desktop that receives input right now: 'Default' while you work,
    'Winlogon' on the lock screen, '' when it can't be opened (also the lock screen)."""
    h = _user32.OpenInputDesktop(0, False, DESKTOP_SWITCHDESKTOP)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(64)
        need = wintypes.DWORD()
        if _user32.GetUserObjectInformationW(h, UOI_NAME, buf, ctypes.sizeof(buf), ctypes.byref(need)):
            return buf.value
        return "Default"
    finally:
        _user32.CloseDesktop(h)


def is_locked() -> bool:
    return input_desktop().lower() not in ("default", "screen-saver")
