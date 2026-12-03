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


def frame(width: int = 720, zoom: float = 1.0) -> bytes:
    """One frame, always (no change detection)."""
    return Framer().frame(width, zoom)
