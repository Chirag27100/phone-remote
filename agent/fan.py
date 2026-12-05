"""
Fan mode for the remote (agent/fan.py): Whisper, Standard or Performance on ASUS laptops.

Changing it needs administrator rights, which the agent doesn't have (and shouldn't). So
setup-fan.ps1 installs a small helper that only administrators can change, plus one scheduled
task per action that runs it as SYSTEM. This module only starts those tasks and reads the
helper's answer: it never passes data to anything that runs as admin.
"""

import json
import os
import subprocess
import time
from pathlib import Path

MODES = ("whisper", "standard", "performance")
STATUS = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "PhoneRemote" / "fan-status.json"
TASK = "PhoneRemote-Fan-{}"
CREATE_NO_WINDOW = 0x08000000
NOT_SET_UP = "Fan control isn't set up on this laptop. Run install.bat again and allow the admin prompt."


def _read():
    try:
        return json.loads(STATUS.read_text(encoding="utf-8-sig"))  # PowerShell 5 writes a BOM
    except (OSError, ValueError):
        return None


def run(action: str, timeout: float = 10.0) -> dict:
    """Start the helper task for `action` ('status' or a mode) and wait for its answer.
    Blocking (up to `timeout` seconds): call it from a worker thread."""
    if action != "status" and action not in MODES:
        return {"err": "Unknown fan mode."}
    before = (_read() or {}).get("at", 0)
    r = subprocess.run(["schtasks", "/run", "/tn", TASK.format(action)], capture_output=True, text=True,
                       creationflags=CREATE_NO_WINDOW)
    if r.returncode:
        return {"err": NOT_SET_UP}
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        time.sleep(0.2)
        s = _read()
        if s and s.get("at", 0) > before:
            return s
    return {"err": "The laptop didn't answer in time. Try again."}
