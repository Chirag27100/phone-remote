"""
Screen preview for the remote: a small JPEG of the monitor the cursor is on
(or the one the phone picked, with more than one screen), with a ring drawn
where the cursor is. Only made when the phone asks for a
frame (it asks again after each one arrives), so nothing runs while nobody
is looking. Blocking: call from a worker thread.

Each phone gets a Framer, which remembers the last frame it sent: when the
screen (and cursor) haven't changed, it skips the JPEG work and sending
entirely, so a still screen costs almost nothing.

The agent runs all of this in a separate, lower-priority process (Worker, below:
`python screen.py --worker`). A frame takes ~90 ms of screen grabbing and
encoding; inside the agent that held up touches and clicks for tens of
milliseconds. If the process can't start, the same code runs in the agent.

Frames are WebP when the phone asks for it (about half the size of JPEG at the
same quality), JPEG otherwise.
"""

import ctypes
import io
import json
import os
import struct
import subprocess
import sys
import threading
import time
import zlib
from ctypes import wintypes

user32 = ctypes.WinDLL("user32")
MAX_BYTES = 60_000  # keep each frame inside one data-channel message

_dpi_set = False


def _dpi_aware():
    """Work in real pixels on this thread so monitor rectangles match the screenshot."""
    global _dpi_set
    if not _dpi_set:
        try:
            user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))  # per-monitor v2
        except Exception:
            pass
        _dpi_set = True


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


class MONITORINFOEX(ctypes.Structure):
    _fields_ = MONITORINFO._fields_ + [("szDevice", wintypes.WCHAR * 32)]


user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
user32.MonitorFromPoint.restype = wintypes.HMONITOR
user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.c_void_p]
_MONENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)
user32.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.c_void_p, _MONENUMPROC, wintypes.LPARAM]


# -- monitor names ("Laptop screen", "LG ULTRAGEAR") from Windows' display configuration
class _LUID(ctypes.Structure):
    _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]


class _PATH_SOURCE(ctypes.Structure):
    _fields_ = [("adapterId", _LUID), ("id", ctypes.c_uint32), ("modeInfoIdx", ctypes.c_uint32), ("statusFlags", ctypes.c_uint32)]


class _PATH_TARGET(ctypes.Structure):
    _fields_ = [("adapterId", _LUID), ("id", ctypes.c_uint32), ("modeInfoIdx", ctypes.c_uint32),
                ("outputTechnology", ctypes.c_uint32), ("rotation", ctypes.c_uint32), ("scaling", ctypes.c_uint32),
                ("refreshNum", ctypes.c_uint32), ("refreshDen", ctypes.c_uint32), ("scanLineOrdering", ctypes.c_uint32),
                ("targetAvailable", wintypes.BOOL), ("statusFlags", ctypes.c_uint32)]


class _PATH_INFO(ctypes.Structure):
    _fields_ = [("sourceInfo", _PATH_SOURCE), ("targetInfo", _PATH_TARGET), ("flags", ctypes.c_uint32)]


class _MODE_INFO(ctypes.Structure):
    _fields_ = [("raw", ctypes.c_byte * 64)]


class _HEADER(ctypes.Structure):
    _fields_ = [("type", ctypes.c_uint32), ("size", ctypes.c_uint32), ("adapterId", _LUID), ("id", ctypes.c_uint32)]


class _SOURCE_NAME(ctypes.Structure):
    _fields_ = [("header", _HEADER), ("viewGdiDeviceName", wintypes.WCHAR * 32)]


class _TARGET_NAME(ctypes.Structure):
    _fields_ = [("header", _HEADER), ("flags", ctypes.c_uint32), ("outputTechnology", ctypes.c_uint32),
                ("edidManufactureId", ctypes.c_uint16), ("edidProductCodeId", ctypes.c_uint16),
                ("connectorInstance", ctypes.c_uint32), ("monitorFriendlyDeviceName", wintypes.WCHAR * 64),
                ("monitorDevicePath", wintypes.WCHAR * 128)]


_BUILT_IN = (0x80000000, 11, 13)  # internal, embedded DisplayPort, embedded UDI: the laptop's own panel


def _names() -> dict:
    """GDI device name (\\\\.\\DISPLAY1) -> (friendly name, built in?). Empty if Windows won't say."""
    out = {}
    try:
        n_path, n_mode = ctypes.c_uint32(), ctypes.c_uint32()
        if user32.GetDisplayConfigBufferSizes(2, ctypes.byref(n_path), ctypes.byref(n_mode)):  # active paths only
            return out
        paths, modes = (_PATH_INFO * n_path.value)(), (_MODE_INFO * n_mode.value)()
        if user32.QueryDisplayConfig(2, ctypes.byref(n_path), paths, ctypes.byref(n_mode), modes, None):
            return out
        for p in paths[:n_path.value]:
            src = _SOURCE_NAME()
            src.header = _HEADER(1, ctypes.sizeof(_SOURCE_NAME), p.sourceInfo.adapterId, p.sourceInfo.id)
            tgt = _TARGET_NAME()
            tgt.header = _HEADER(2, ctypes.sizeof(_TARGET_NAME), p.targetInfo.adapterId, p.targetInfo.id)
            if user32.DisplayConfigGetDeviceInfo(ctypes.byref(src)) or user32.DisplayConfigGetDeviceInfo(ctypes.byref(tgt)):
                continue
            out.setdefault(src.viewGdiDeviceName, (tgt.monitorFriendlyDeviceName.strip(), tgt.outputTechnology in _BUILT_IN))
    except Exception:
        pass
    return out


def monitors() -> list:
    """Every screen, left to right: {"rect": (l, t, r, b), "name": ..., "main": bool}. Real pixels."""
    _dpi_aware()
    found = []

    def cb(hmon, _hdc, _rc, _lp):
        mi = MONITORINFOEX(cbSize=ctypes.sizeof(MONITORINFOEX))
        if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            r = mi.rcMonitor
            found.append({"rect": (r.left, r.top, r.right, r.bottom), "dev": mi.szDevice, "main": bool(mi.dwFlags & 1)})
        return True

    user32.EnumDisplayMonitors(None, None, _MONENUMPROC(cb), 0)
    found.sort(key=lambda m: (m["rect"][0], m["rect"][1]))
    names = _names()
    for m in found:
        name, built_in = names.get(m.pop("dev"), ("", False))
        m["name"] = "Laptop screen" if built_in else (name or "Monitor")
    seen = {}
    for m in found:  # two of the same monitor: "DELL U2419H 1", "DELL U2419H 2"
        seen[m["name"]] = seen.get(m["name"], 0) + 1
    count = {}
    for m in found:
        if seen[m["name"]] > 1:
            count[m["name"]] = count.get(m["name"], 0) + 1
            m["name"] += f" {count[m['name']]}"
    return found


class Framer:
    def __init__(self):
        self.last_sig = None
        self.last_rect = None  # (left, top, width, height) of the last frame, in real screen pixels

    def frame(self, width: int = 720, zoom: float = 1.0, mon: int = -1, mons: list = None, fmt: str = "jpeg"):
        """JPEG (or WebP) bytes, or None when nothing changed since the last frame.
        zoom > 1 shows a close-up around the cursor, taken at full resolution
        (so text gets sharper, not just bigger). mon: which screen (an index into
        monitors()), or -1 for the one the cursor is on."""
        from PIL import Image, ImageDraw, ImageGrab
        _dpi_aware()
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        if mons and 0 <= mon < len(mons):
            m = wintypes.RECT(*mons[mon]["rect"])
        else:
            mi = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
            user32.GetMonitorInfoW(user32.MonitorFromPoint(pt, 2), ctypes.byref(mi))  # nearest monitor
            m = mi.rcMonitor
        zoom = max(1.0, min(float(zoom), 4.0))
        mw, mh = m.right - m.left, m.bottom - m.top
        w, h = round(mw / zoom), round(mh / zoom)
        # The close-up follows the cursor (or sits in the middle when the cursor is on another screen),
        # but stays inside the monitor
        on_it = m.left <= pt.x < m.right and m.top <= pt.y < m.bottom
        fx, fy = (pt.x, pt.y) if on_it else ((m.left + m.right) // 2, (m.top + m.bottom) // 2)
        left = min(max(fx - w // 2, m.left), m.right - w)
        top = min(max(fy - h // 2, m.top), m.bottom - h)
        r = wintypes.RECT(left, top, left + w, top + h)
        self.last_rect = (left, top, w, h)  # what the phone is looking at, for tap-to-point
        img = ImageGrab.grab(bbox=(r.left, r.top, r.right, r.bottom), all_screens=True)
        target = max(160, min(int(width), 1280))
        # Fast shrink: a whole-number box reduce first (cheap), then a small bilinear step
        k = img.width // target
        if k >= 2:
            img = img.reduce(k)
        scale = (target / img.width) if img.width > target else 1.0
        if scale < 1:
            img = img.resize((round(img.width * scale), round(img.height * scale)), Image.BILINEAR)
        full = (r.right - r.left) / img.width  # screen pixels per preview pixel
        cx, cy = (pt.x - r.left) / full, (pt.y - r.top) / full
        # Skip unchanged frames: a cheap fingerprint of a tiny copy, plus where the cursor is
        sig = (zlib.crc32(img.resize((64, 36), Image.NEAREST).tobytes()), round(cx), round(cy), img.size, left, top)
        if sig == self.last_sig:
            return None
        self.last_sig = sig
        if on_it:
            d = ImageDraw.Draw(img)  # cursor ring, so you can see the pointer on a small screen
            for rad, col, w in ((11, (0, 0, 0), 5), (11, (255, 255, 255), 3), (3, (47, 107, 255), 3)):
                d.ellipse((cx - rad, cy - rad, cx + rad, cy + rad), outline=col, width=w)
        img = img.convert("RGB")
        for q in (60, 45, 32, 22):
            out = io.BytesIO()
            if fmt == "webp":
                img.save(out, "WEBP", quality=q, method=2)  # method 2: ~20 ms, half of JPEG's size
            else:
                img.save(out, "JPEG", quality=q)
            if out.tell() <= MAX_BYTES:
                break
        return out.getvalue()


    def point(self, fx: float, fy: float, click: bool = False) -> bool:
        """Put the cursor where the phone tapped on the preview (fx, fy: 0..1 across the
        last frame), and click there if asked. Runs on the screen thread, which works
        in real pixels, so this matches the picture on scaled (125 %, 150 %) screens too."""
        if not self.last_rect:
            return False
        _dpi_aware()
        left, top, w, h = self.last_rect
        x = left + round(min(max(fx, 0.0), 1.0) * (w - 1))
        y = top + round(min(max(fy, 0.0), 1.0) * (h - 1))
        user32.SetCursorPos(x, y)
        if click:
            from pointer import INPUT, MOUSEINPUT
            for flag in (0x0002, 0x0004):  # left button down, up
                inp = INPUT(type=0)
                inp.u.mi = MOUSEINPUT(0, 0, 0, flag, 0, 0)
                user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
        self.last_sig = None  # the cursor moved: send the next frame
        return True


def frame(width: int = 720, zoom: float = 1.0, mon: int = -1) -> bytes:
    """One frame, always (no change detection)."""
    return Framer().frame(width, zoom, mon, monitors() if mon >= 0 else None)


# ---- frames for several phones, with the list of screens --------------------
class Screens:
    """Framers by phone, and the laptop's screens (re-read every few seconds).
    Used inside the worker process, or in the agent itself as a fallback."""

    def __init__(self):
        self.framers = {}
        self.mons, self.at = None, 0.0

    def handle(self, req: dict):
        """(header dict, image bytes or b"") for one request."""
        op, k = req.get("op"), str(req.get("k", ""))
        if op == "drop":
            self.framers.pop(k, None)
            return {}, b""
        f = self.framers.get(k)
        if f is None:
            if len(self.framers) > 8:
                self.framers.pop(next(iter(self.framers)))
            f = self.framers[k] = Framer()
        if op == "point":
            return {"ok": f.point(float(req.get("x", 0)), float(req.get("y", 0)), bool(req.get("click")))}, b""
        fresh = bool(req.get("fresh"))
        if fresh:
            f.last_sig = None  # the phone shows nothing yet: always send one
        if fresh or time.monotonic() - self.at > 3:
            self.mons, self.at = monitors(), time.monotonic()
        img = f.frame(int(req.get("w", 720)), float(req.get("z", 1)), int(req.get("m", -1)), self.mons,
                      "webp" if req.get("f") == "webp" else "jpeg")
        names = [{"name": m["name"], "main": m["main"]} for m in self.mons or []]
        return {"same": img is None, "mons": names}, img or b""


def _read(stream, n: int) -> bytes:
    buf = b""
    while len(buf) < n:
        part = stream.read(n - len(buf))
        if not part:
            raise EOFError
        buf += part
    return buf


def serve():
    """Worker process: requests on stdin, answers on stdout, until the agent goes away."""
    _dpi_aware()
    screens = Screens()
    rd, wr = sys.stdin.buffer, sys.stdout.buffer
    while True:
        try:
            req = json.loads(_read(rd, struct.unpack("<I", _read(rd, 4))[0]))
        except (EOFError, OSError):
            return  # the agent closed the pipe (it stopped): stop too
        try:
            head, img = screens.handle(req)
        except Exception as e:  # report it, keep serving
            head, img = {"err": f"{type(e).__name__}: {e}"[:300]}, b""
        h = json.dumps(head).encode()
        wr.write(struct.pack("<II", len(h), len(img)) + h + img)
        wr.flush()


class Worker:
    """The agent's side: one screen process, restarted if it dies; in-process if it can't run.
    It only exists while a phone is watching: after IDLE_SECONDS without a frame request it
    is stopped (frees ~30 MB), and the next request starts it again (~0.6 s).
    Blocking calls, one at a time: use from a single worker thread."""

    IDLE_SECONDS = 60

    def __init__(self, log=None):
        self.log = log
        self.proc = None
        self.local = None  # Screens() here, once the process has failed to start twice
        self.fails = 0
        self.lock = threading.Lock()
        self.last = 0.0  # when the last frame was asked for
        threading.Thread(target=self._reaper, name="screen-reaper", daemon=True).start()

    def _reaper(self):
        while True:
            time.sleep(10)
            if self.proc is None or time.monotonic() - self.last < self.IDLE_SECONDS:
                continue
            with self.lock:  # not in the middle of a frame
                if self.proc is not None and time.monotonic() - self.last >= self.IDLE_SECONDS:
                    self.close()
                    if self.log:
                        self.log.info("Screen preview process stopped (not used for %d s)", self.IDLE_SECONDS)

    def _start(self):
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
        self.proc = subprocess.Popen([sys.executable, os.path.abspath(__file__), "--worker"],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     cwd=os.path.dirname(os.path.abspath(__file__)), creationflags=flags)
        if self.log:
            self.log.info("Screen preview process started (pid %d)", self.proc.pid)

    def call(self, req: dict):
        with self.lock:
            if self.local is not None:
                return self.local.handle(req)
            if req.get("op") == "frame":
                self.last = time.monotonic()
            elif self.proc is None:  # "drop" or "point" with no process: nothing to forget or point at
                return {"ok": False}, b""
            for attempt in (1, 2):
                try:
                    if self.proc is None or self.proc.poll() is not None:
                        self._start()
                    body = json.dumps(req).encode()
                    self.proc.stdin.write(struct.pack("<I", len(body)) + body)
                    self.proc.stdin.flush()
                    hl, il = struct.unpack("<II", _read(self.proc.stdout, 8))
                    head = json.loads(_read(self.proc.stdout, hl))
                    img = _read(self.proc.stdout, il) if il else b""
                    self.fails = 0
                    if head.get("err"):
                        raise RuntimeError(head["err"])
                    return head, img
                except (OSError, EOFError, ValueError) as e:
                    self.close()
                    self.fails += 1
                    if self.log:
                        self.log.warning("Screen preview process stopped (%s); %s", e,
                                         "restarting it" if attempt == 1 else "giving up for now")
            if self.fails >= 4:  # it keeps failing: do the work here instead
                if self.log:
                    self.log.warning("Screen preview runs inside the agent from now on")
                self.local = Screens()
                return self.local.handle(req)
            raise RuntimeError("screen preview process unavailable")

    def close(self):
        p, self.proc = self.proc, None
        if p:
            try:
                p.kill()
            except OSError:
                pass


if __name__ == "__main__" and "--worker" in sys.argv:
    serve()
