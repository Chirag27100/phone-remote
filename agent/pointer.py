"""
Fast, smooth cursor movement for the Phone Remote agent (Windows).

The phone sends movement about 60 times a second. Jumping the cursor straight
to each new spot looks steppy on a fast swipe, especially on a 120/144 Hz
screen. Instead, movements go into a "pending" amount that a dedicated thread
glides out in ~2 ms steps (most of it lands within 4-6 ms), so the cursor
moves smoothly at the screen's own rate.

Cursor moves use SetCursorPos directly (not affected by Windows' own pointer
acceleration, so the phone's speed curve is the only one), and scrolling uses
SendInput with fractional wheel amounts, which most apps scroll smoothly.
"""

import ctypes
import math
import threading
import time
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
user32.GetCursorPos.restype = wintypes.BOOL
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.SetCursorPos.restype = wintypes.BOOL
user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT

INPUT_MOUSE = 0
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000
WHEEL_DELTA = 120

kernel32 = ctypes.WinDLL("kernel32")
kernel32.GetCurrentThread.restype = wintypes.HANDLE
kernel32.SetThreadPriority.argtypes = [wintypes.HANDLE, ctypes.c_int]
THREAD_PRIORITY_HIGHEST = 2
winmm = ctypes.WinDLL("winmm")


def _wheel(amount: int, flag: int):
    inp = INPUT(type=INPUT_MOUSE)
    inp.u.mi = MOUSEINPUT(0, 0, amount & 0xFFFFFFFF, flag, 0, 0)
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def _relative(dx: int, dy: int):
    """Move like a physical mouse does (relative counts). Games that read raw
    mouse input see this; they ignore cursor jumps made with SetCursorPos."""
    inp = INPUT(type=INPUT_MOUSE)
    inp.u.mi = MOUSEINPUT(dx, dy, 0, MOUSEEVENTF_MOVE, 0, 0)
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


class Mover:
    TICK = 0.002   # seconds between glide steps
    TAU = 0.0025   # glide time constant: ~80% lands within 4 ms, ~95% within 7.5 ms

    def __init__(self):
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.px = self.py = 0.0          # movement still to glide out
        self.pos = None                  # cursor position we are steering, with sub-pixels
        self.last_set = None             # where we last put the cursor
        self.last_step = time.perf_counter()
        self.wheel_v = self.wheel_h = 0.0  # fractional wheel amounts not sent yet
        # Game mouse: send relative movement (like a real mouse) instead of placing
        # the cursor. Needed by games and 3D apps that read raw mouse input.
        self.raw = False
        self.raw_rest = [0.0, 0.0]       # sub-pixel remainder of relative moves
        self.fine_timer = False          # 1 ms Windows timer requested while gliding
        threading.Thread(target=self._run, name="pointer", daemon=True).start()

    # -- called from any thread
    def move(self, dx: float, dy: float):
        if not dx and not dy:
            return
        with self.lock:
            self.px += dx
            self.py += dy
        self.wake.set()

    def flush(self):
        """Put the cursor where all movement so far says it should be (before a click)."""
        with self.lock:
            if self.px or self.py:
                self._step(1.0)

    def scroll(self, dy: float, dx: float = 0.0):
        """Scroll by wheel notches; fractions are sent as partial wheel steps."""
        with self.lock:
            self.wheel_v += dy * WHEEL_DELTA
            self.wheel_h += dx * WHEEL_DELTA
            v, h = int(self.wheel_v), int(self.wheel_h)
            self.wheel_v -= v
            self.wheel_h -= h
        if v:
            _wheel(v, MOUSEEVENTF_WHEEL)
        if h:
            _wheel(h, MOUSEEVENTF_HWHEEL)

    # -- the glide thread
    def _step(self, frac: float):  # lock held
        if abs(self.px) < 0.5 and abs(self.py) < 0.5:
            frac = 1.0  # finish off the last bit
        mx, my = self.px * frac, self.py * frac
        self.px -= mx
        self.py -= my
        if self.raw:
            rx, ry = self.raw_rest[0] + mx, self.raw_rest[1] + my
            ix, iy = int(rx), int(ry)  # whole counts now, keep the fractions for later
            self.raw_rest = [rx - ix, ry - iy]
            if ix or iy:
                _relative(ix, iy)
            self.pos = None  # cursor-placing mode re-reads the real cursor next time
            return
        cur = POINT()
        user32.GetCursorPos(ctypes.byref(cur))
        here = (cur.x, cur.y)
        # Start from the real cursor if something else moved it (a real mouse)
        # or the screen edge stopped it.
        if self.pos is None or here != self.last_set:
            self.pos = [float(cur.x), float(cur.y)]
        self.pos[0] += mx
        self.pos[1] += my
        target = (round(self.pos[0]), round(self.pos[1]))
        if target != here:
            user32.SetCursorPos(*target)
        self.last_set = target

    def _run(self):
        # The cursor thread runs ahead of normal programs, so a busy laptop (a game,
        # a build) doesn't delay the glide.
        try:
            kernel32.SetThreadPriority(kernel32.GetCurrentThread(), THREAD_PRIORITY_HIGHEST)
        except Exception:
            pass
        while True:
            if not self.wake.is_set() and self.fine_timer:
                winmm.timeEndPeriod(1)  # idle: give back the precise timer (saves battery)
                self.fine_timer = False
            self.wake.wait()
            if not self.fine_timer:
                winmm.timeBeginPeriod(1)  # 1 ms Windows timer while the cursor is moving
                self.fine_timer = True
            with self.lock:
                if abs(self.px) < 0.01 and abs(self.py) < 0.01:
                    self.px = self.py = 0.0
                    self.wake.clear()
                    self.last_step = 0.0
                    continue
                now = time.perf_counter()
                # The first step of a movement goes out at once; later ones by elapsed time
                dt = self.TICK if now - self.last_step > 0.05 else now - self.last_step
                self.last_step = now
                self._step(1.0 - math.exp(-dt / self.TAU))
            time.sleep(self.TICK)


class Lane:
    """One phone's movement on the fast lane. Each message carries running totals
    plus a sequence number, so a lost or late packet costs nothing: the next one
    holds everything it had."""

    def __init__(self, mover: Mover):
        self.mover = mover
        self.n = -1
        self.x = self.y = 0
        self.s = 0
        self.received = 0
        self.lost = 0   # updates that never arrived (the next one covered them)
        self.late = 0   # updates that arrived after a newer one (ignored)

    def apply(self, n: int, x: int, y: int, s: int):
        if n <= self.n:
            if n < self.n:
                self.late += 1
            return  # repeat (keep-alive) or stale
        if self.n >= 0 and n > self.n + 1:
            self.lost += n - self.n - 1
        self.received += 1
        dx, dy, ds = x - self.x, y - self.y, s - self.s
        self.n, self.x, self.y, self.s = n, x, y, s
        if dx or dy:
            self.mover.move(dx, dy)
        if ds:
            self.mover.scroll(ds / 100)
