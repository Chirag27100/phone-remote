"""
Laptop power actions for the remote: lock, sleep, hibernate, sign out, restart, shut down.

Nothing is forced: apps with unsaved work can still stop a restart, shut down
or sign out and ask you to save, exactly as when you use the Start menu.
"""

import ctypes
import subprocess
import threading
from ctypes import wintypes

user32 = ctypes.WinDLL("user32")
powrprof = ctypes.WinDLL("powrprof")
powrprof.SetSuspendState.argtypes = [wintypes.BOOLEAN, wintypes.BOOLEAN, wintypes.BOOLEAN]
powrprof.SetSuspendState.restype = wintypes.BOOLEAN

HWND_BROADCAST = 0xFFFF
WM_SYSCOMMAND = 0x0112
SC_MONITORPOWER = 0xF170
CREATE_NO_WINDOW = 0x08000000

ACTIONS = ("lock", "sleep", "hibernate", "logoff", "restart", "shutdown")


def _powercfg_states() -> str:
    try:
        return subprocess.run(["powercfg", "/a"], capture_output=True, text=True, timeout=5,
                              creationflags=CREATE_NO_WINDOW).stdout
    except Exception:
        return ""


def _available_part(text: str) -> str:
    # powercfg /a lists what is available first, then "...not available..."
    return text.split("not available")[0]


def modern_standby() -> bool:
    return "S0 Low Power Idle" in _available_part(_powercfg_states())


def hibernate_available() -> bool:
    return "Hibernate" in _available_part(_powercfg_states())


def _shutdown(*args):
    subprocess.Popen(["shutdown", *args], creationflags=CREATE_NO_WINDOW)


def run(action: str):
    """Do it now. Returns None, or a short reason it can't be done."""
    if action == "lock":
        user32.LockWorkStation()
    elif action == "sleep":
        if modern_standby():
            # Modern Standby laptops: the classic sleep call can hibernate instead.
            # Turning the screen off is what the power button does; Windows then
            # drops into standby by itself.
            user32.PostMessageW(HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER, 2)
        elif not powrprof.SetSuspendState(False, False, False):
            return "This laptop didn't accept sleep."
    elif action == "hibernate":
        if not hibernate_available():
            return "Hibernate is turned off on this laptop."
        if not powrprof.SetSuspendState(True, False, False):
            return "This laptop didn't accept hibernate."
    elif action == "logoff":
        _shutdown("/l")
    elif action == "restart":
        _shutdown("/r", "/t", "0")
    elif action == "shutdown":
        _shutdown("/s", "/t", "0")
    else:
        return "Unknown action."
    return None


_cpu_primed = False


def laptop_status() -> dict:
    """Battery, CPU and memory, for the status card in Settings."""
    import psutil
    global _cpu_primed
    if not _cpu_primed:  # the first reading has nothing to compare with and is always 0
        psutil.cpu_percent(0.3)
        _cpu_primed = True
    b = psutil.sensors_battery()
    vm = psutil.virtual_memory()
    left = b.secsleft if b and isinstance(b.secsleft, int) and b.secsleft > 0 else None
    return {
        "battery": round(b.percent) if b else None,
        "plugged": bool(b.power_plugged) if b else None,
        "minsLeft": round(left / 60) if left else None,
        "cpu": round(psutil.cpu_percent(None)),  # since the last call (the Settings card asks every 3 s)
        "ramUsed": round(vm.used / 2**30, 1), "ramTotal": round(vm.total / 2**30, 1), "ramPct": round(vm.percent),
    }


def check(action: str):
    """Before replying 'doing it': a reason it can't be done, or None."""
    if action not in ACTIONS:
        return "Unknown action."
    if action == "hibernate" and not hibernate_available():
        return "Hibernate is turned off on this laptop."
    return None


# ---------------------------------------------------------------- stay awake
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
kernel32 = ctypes.WinDLL("kernel32")
kernel32.SetThreadExecutionState.argtypes = [wintypes.DWORD]
kernel32.SetThreadExecutionState.restype = wintypes.DWORD


class KeepAwake:
    """Stops Windows from going to sleep on its own while you are away. The screen may still
    turn off and the laptop may lock (the display is not kept on). Closing the lid or pressing
    Sleep still sleeps it. The request belongs to one thread, so that thread lives until stop()."""

    def __init__(self):
        self._stop = None
        self._thread = None

    @property
    def active(self) -> bool:
        return self._stop is not None

    def start(self):
        self.stop()
        stop = threading.Event()

        def hold():
            kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
            stop.wait()
            kernel32.SetThreadExecutionState(ES_CONTINUOUS)  # clears the request

        self._thread = threading.Thread(target=hold, name="keep-awake", daemon=True)
        self._thread.start()
        self._stop = stop

    def stop(self):
        if self._stop is not None:
            self._stop.set()
            self._thread.join(2)
            self._stop = self._thread = None


def low_battery(limit: int):
    """Battery percent if the laptop is on battery at or below `limit` percent, else None."""
    try:
        import psutil
        b = psutil.sensors_battery()
        if b and not b.power_plugged and b.percent <= limit:
            return round(b.percent)
    except Exception:
        pass
    return None
