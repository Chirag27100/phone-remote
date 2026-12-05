"""
Fan mode for the remote (agent/fan.py): Whisper, Standard or Performance on ASUS laptops.

Changing it needs administrator rights, which the agent doesn't have (and shouldn't). So
setup-fan.ps1 installs a small helper (fan.ps1) that only administrators can change and that
runs as SYSTEM:

  fast path  the helper stays running and waits on the named events Global\\PhoneRemoteFan-<action>.
             Setting one is a signal with no data in it: "do this action". About 0.1 s.
  fallback   one scheduled task per action starts the helper for a single action. About 2 s.

Either way the agent never passes data to anything that runs as admin; it only reads the
helper's answer from %ProgramData%\\PhoneRemote\\fan-status.json.
"""

import ctypes
import json
import os
import subprocess
import time
from ctypes import wintypes
from pathlib import Path

MODES = ("whisper", "standard", "performance")
STATUS = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "PhoneRemote" / "fan-status.json"
TASK = "PhoneRemote-Fan-{}"
EVENT = "Global\\PhoneRemoteFan-{}"
CREATE_NO_WINDOW = 0x08000000
EVENT_MODIFY_STATE = 0x0002
NOT_SET_UP = "Fan control isn't set up on this laptop. Run install.bat again and allow the admin prompt."

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
_k32.OpenEventW.restype = wintypes.HANDLE
_k32.SetEvent.argtypes = [wintypes.HANDLE]
_k32.CloseHandle.argtypes = [wintypes.HANDLE]


def _read():
    try:
        return json.loads(STATUS.read_text(encoding="utf-8-sig"))  # PowerShell 5 writes a BOM
    except (OSError, ValueError):
        return None


def _wait(before: int, timeout: float, step: float):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        time.sleep(step)
        s = _read()
        if s and s.get("at", 0) > before:
            return s
    return None


def _signal(action: str) -> bool:
    """Wake the resident helper. False if it isn't running."""
    h = _k32.OpenEventW(EVENT_MODIFY_STATE, False, EVENT.format(action))
    if not h:
        return False
    try:
        return bool(_k32.SetEvent(h))
    finally:
        _k32.CloseHandle(h)


def _schtasks_run(name: str) -> bool:
    r = subprocess.run(["schtasks", "/run", "/tn", name], capture_output=True, text=True,
                       creationflags=CREATE_NO_WINDOW)
    return r.returncode == 0


def run(action: str, timeout: float = 10.0) -> dict:
    """Read ('status') or set a fan mode and return the helper's answer.
    Blocking (normally ~0.1 s, up to `timeout`): call it from a worker thread."""
    if action != "status" and action not in MODES:
        return {"err": "Unknown fan mode."}
    before = (_read() or {}).get("at", 0)
    if _signal(action):
        s = _wait(before, 3.0, 0.03)
        if s:
            return s
    else:
        _schtasks_run(TASK.format("serve"))  # start the fast helper for next time (it may be stopped)
    # Fallback: the one-shot task for this action
    if not _schtasks_run(TASK.format(action)):
        return {"err": NOT_SET_UP}
    return _wait(before, timeout, 0.2) or {"err": "The laptop didn't answer in time. Try again."}
