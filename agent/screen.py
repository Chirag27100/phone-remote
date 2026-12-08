"""
Screen preview for the remote: a small JPEG of the monitor the cursor is on,
with a ring drawn where the cursor is. Only made when the phone asks for a
frame (it asks again after each one arrives), so nothing runs while nobody
is looking. Blocking: call from a worker thread.

Each phone gets a Framer, which remembers the last frame it sent: when the
screen (and cursor) haven't changed, it skips the JPEG work and sending
entirely, so a still screen costs almost nothing.
"""

import ctypes
import io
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


user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
user32.MonitorFromPoint.restype = wintypes.HMONITOR
user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]


class Framer:
    def __init__(self):
        self.last_sig = None
        self.last_rect = None  # (left, top, width, height) of the last frame, in real screen pixels

    def frame(self, width: int = 720, zoom: float = 1.0):
        """JPEG bytes, or None when nothing changed since the last frame.
        zoom > 1 shows a close-up around the cursor, taken at full resolution
        (so text gets sharper, not just bigger)."""
        from PIL import Image, ImageDraw, ImageGrab
        _dpi_aware()
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        mi = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
        user32.GetMonitorInfoW(user32.MonitorFromPoint(pt, 2), ctypes.byref(mi))  # nearest monitor
        m = mi.rcMonitor
        zoom = max(1.0, min(float(zoom), 4.0))
        mw, mh = m.right - m.left, m.bottom - m.top
        w, h = round(mw / zoom), round(mh / zoom)
        # The close-up follows the cursor but stays inside the monitor
        left = min(max(pt.x - w // 2, m.left), m.right - w)
        top = min(max(pt.y - h // 2, m.top), m.bottom - h)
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
        d = ImageDraw.Draw(img)  # cursor ring, so you can see the pointer on a small screen
        for rad, col, w in ((11, (0, 0, 0), 5), (11, (255, 255, 255), 3), (3, (47, 107, 255), 3)):
            d.ellipse((cx - rad, cy - rad, cx + rad, cy + rad), outline=col, width=w)
        img = img.convert("RGB")
        for q in (60, 45, 32, 22):
            out = io.BytesIO()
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


def snapshot(everything: bool = False):
    """A full-resolution screenshot for the phone: the screen the cursor is on (or every
    screen). PNG keeps text crisp; a very large one is sent as a high-quality JPEG instead."""
    from PIL import ImageGrab
    _dpi_aware()
    if everything:
        img = ImageGrab.grab(all_screens=True)
    else:
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        mi = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
        user32.GetMonitorInfoW(user32.MonitorFromPoint(pt, 2), ctypes.byref(mi))
        m = mi.rcMonitor
        img = ImageGrab.grab(bbox=(m.left, m.top, m.right, m.bottom), all_screens=True)
    img = img.convert("RGB")
    out = io.BytesIO()
    img.save(out, "PNG", compress_level=3)
    if out.tell() <= 12 * 1024 * 1024:
        return out.getvalue(), "png"
    out = io.BytesIO()
    img.save(out, "JPEG", quality=92)
    return out.getvalue(), "jpg"


def frame(width: int = 720, zoom: float = 1.0) -> bytes:
    """One frame, always (no change detection)."""
    return Framer().frame(width, zoom)
