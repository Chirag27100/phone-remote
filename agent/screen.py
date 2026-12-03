"""
Screen preview for the remote: a small JPEG of the monitor the cursor is on,
with a ring drawn where the cursor is. Only made when the phone asks for a
frame (it asks again after each one arrives), so nothing runs while nobody
is looking. Blocking: call from a worker thread.
"""

import ctypes
import io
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


def frame(width: int = 720) -> bytes:
    from PIL import ImageDraw, ImageGrab
    _dpi_aware()
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    mi = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
    user32.GetMonitorInfoW(user32.MonitorFromPoint(pt, 2), ctypes.byref(mi))  # nearest monitor
    r = mi.rcMonitor
    img = ImageGrab.grab(bbox=(r.left, r.top, r.right, r.bottom), all_screens=True)
    scale = min(1.0, max(160, min(int(width), 1280)) / img.width)
    if scale < 1:
        img = img.resize((round(img.width * scale), round(img.height * scale)))
    # Cursor ring, so you can see where the pointer is on a small screen
    cx, cy = (pt.x - r.left) * scale, (pt.y - r.top) * scale
    d = ImageDraw.Draw(img)
    for rad, col, w in ((11, (0, 0, 0), 5), (11, (255, 255, 255), 3), (3, (47, 107, 255), 3)):
        d.ellipse((cx - rad, cy - rad, cx + rad, cy + rad), outline=col, width=w)
    img = img.convert("RGB")
    for q in (60, 45, 32, 22):
        out = io.BytesIO()
        img.save(out, "JPEG", quality=q)
        if out.tell() <= MAX_BYTES:
            break
    return out.getvalue()
