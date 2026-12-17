"""
Phone <-> laptop sharing for the remote's Share tab (Windows):
- open a link from the phone in the laptop's default browser
- put text on the laptop's clipboard, or read it for the phone
- receive photos and files into Downloads\\Phone Remote
"""

import ctypes
import os
import re
import shutil
import time
import uuid
from ctypes import wintypes
from pathlib import Path

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32")
ole32 = ctypes.WinDLL("ole32")

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
user32.SetClipboardData.restype = wintypes.HANDLE
user32.GetClipboardData.argtypes = [wintypes.UINT]
user32.GetClipboardData.restype = wintypes.HANDLE
kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]

MAX_CLIP = 100_000  # characters sent to the phone


def _open_clipboard() -> bool:
    """Another app may hold the clipboard for a moment (a clipboard manager, a remote desktop,
    an app copying something big). Keep trying for about 3.5 s, more patiently as it goes on.
    Blocking: call from a worker thread, never the agent's event loop."""
    for i in range(40):
        if user32.OpenClipboard(None):
            return True
        time.sleep(min(0.01 * (i + 1), 0.1))
    return False


def set_clipboard(text: str) -> bool:
    data = (text + "\0").encode("utf-16-le")
    h = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
    if not h:
        return False
    p = kernel32.GlobalLock(h)
    ctypes.memmove(p, data, len(data))
    kernel32.GlobalUnlock(h)
    if not _open_clipboard():
        kernel32.GlobalFree(h)
        return False
    try:
        user32.EmptyClipboard()
        if not user32.SetClipboardData(CF_UNICODETEXT, h):
            kernel32.GlobalFree(h)
            return False
        return True  # the clipboard owns the memory now
    finally:
        user32.CloseClipboard()


CF_DIB = 8
user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
user32.RegisterClipboardFormatW.restype = wintypes.UINT


def _global(data: bytes):
    h = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
    if h:
        ctypes.memmove(kernel32.GlobalLock(h), data, len(data))
        kernel32.GlobalUnlock(h)
    return h


def set_clipboard_image(data: bytes) -> bool:
    """Put a picture (PNG/JPEG/GIF/WebP/BMP bytes) on the clipboard, ready for Ctrl+V.
    Stored twice: as a standard bitmap (every app) and as PNG (keeps transparency in
    apps that read it, like browsers, Office and chat apps)."""
    import io
    from PIL import Image
    img = Image.open(io.BytesIO(data))
    img.load()
    rgb = img.convert("RGB")
    bmp = io.BytesIO()
    rgb.save(bmp, "BMP")
    dib = bmp.getvalue()[14:]  # a DIB is a .bmp file without its 14-byte file header
    png = io.BytesIO()
    (img if img.mode in ("RGB", "RGBA", "L", "LA", "P") else rgb).save(png, "PNG")
    if not _open_clipboard():
        return False
    try:
        user32.EmptyClipboard()
        ok = False
        for fmt, blob in ((CF_DIB, dib), (user32.RegisterClipboardFormatW("PNG"), png.getvalue())):
            h = _global(blob)
            if h and user32.SetClipboardData(fmt, h):
                ok = True
            elif h:
                kernel32.GlobalFree(h)
        return ok
    finally:
        user32.CloseClipboard()


def get_clipboard() -> str:
    if not _open_clipboard():
        return ""
    try:
        h = user32.GetClipboardData(CF_UNICODETEXT)
        if not h:
            return ""
        p = kernel32.GlobalLock(h)
        try:
            return ctypes.wstring_at(p)[:MAX_CLIP] if p else ""
        finally:
            kernel32.GlobalUnlock(h)
    finally:
        user32.CloseClipboard()


URL_RE = re.compile(r"^https?://[^\s]+$", re.I)


def open_url(url: str) -> bool:
    """Open an http(s) link in the default browser. Anything else is refused
    (no file:, javascript:, or programs)."""
    url = url.strip()
    if not URL_RE.match(url) or len(url) > 4000:
        return False
    os.startfile(url)
    return True


# ---------------------------------------------------------------- downloads
class _GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]


def downloads_dir() -> Path:
    """The user's Downloads folder (wherever they moved it), plus 'Phone Remote'."""
    base = Path.home() / "Downloads"
    try:
        g = uuid.UUID("{374DE290-123F-4565-9164-39C4925E467B}")  # FOLDERID_Downloads
        guid = _GUID.from_buffer_copy(g.bytes_le)
        out = ctypes.c_wchar_p()
        if shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(out)) == 0:
            base = Path(out.value)
            ole32.CoTaskMemFree(out)
    except Exception:
        pass
    return base / "Phone Remote"


DOWNLOADS = downloads_dir()
MAX_FILE = 4 * 1024**3          # largest file the phone may send
MAX_CLIP_IMAGE = 50_000_000     # largest image for the clipboard
MIN_FREE = 512 * 1024**2        # always leave this much free on the disk
_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def safe_name(name: str) -> str:
    name = _BAD.sub("_", os.path.basename(name.replace("\\", "/"))).strip(" .")
    if not name or name.upper().split(".")[0] in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(10)), *(f"LPT{i}" for i in range(10))}:
        name = "file_" + (name or "unnamed")
    stem, dot, ext = name.rpartition(".")
    if not dot:
        stem, ext = name, ""
    stem, ext = stem[:120], ext[:16]
    return f"{stem}.{ext}" if ext else stem


def unique_path(folder: Path, name: str) -> Path:
    p = folder / name
    stem, ext = p.stem, p.suffix
    n = 1
    while p.exists():
        p = folder / f"{stem} ({n}){ext}"
        n += 1
    return p


class Receiver:
    """Receives one file at a time: a start message, binary chunks, an end message."""

    def __init__(self, log):
        self.log = log
        self.cur = None  # dict(id, path, tmp, fh, size, got)

    def start(self, fid: str, name: str, size: int, clip: bool = False):
        """clip=True: an image for the clipboard, kept in the temp folder, not Downloads."""
        self.abort()
        size = int(size)
        if size < 0 or size > (MAX_CLIP_IMAGE if clip else MAX_FILE):
            raise ValueError("That file is too big to receive.")
        folder = Path(os.environ.get("TEMP", Path.home())) / "PhoneRemote" if clip else DOWNLOADS
        folder.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(folder).free < size + MIN_FREE:
            raise ValueError("Not enough free space on the laptop.")
        path = unique_path(folder, safe_name(name))
        tmp = path.with_name(path.name + ".part")
        self.cur = {"id": fid, "path": path, "tmp": tmp, "fh": open(tmp, "wb"), "size": int(size), "got": 0, "clip": clip}
        self.log.info("Receiving %s%s (%.1f MB)", "a clipboard image " if clip else "", path.name, size / 1e6)

    def chunk(self, data: bytes) -> int:
        c = self.cur
        if c is None:
            return -1
        if c["got"] + len(data) > c["size"]:  # more than it announced: stop, don't fill the disk
            self.abort()
            raise IOError("More data than announced.")
        c["fh"].write(data)
        c["got"] += len(data)
        return c["got"]

    def finish(self, fid: str):
        c = self.cur
        if c is None or c["id"] != fid:
            return None
        c["fh"].close()
        self.cur = None
        if c["got"] != c["size"]:
            c["tmp"].unlink(missing_ok=True)
            raise IOError(f"received {c['got']} of {c['size']} bytes")
        path = unique_path(c["path"].parent, c["path"].name)  # in case one appeared meanwhile
        c["tmp"].rename(path)
        self.log.info("Saved %s", path.name)
        return path

    def abort(self):
        c, self.cur = self.cur, None
        if c is not None:
            try:
                c["fh"].close()
                c["tmp"].unlink(missing_ok=True)
            except OSError:
                pass


def reveal(path: str) -> bool:
    """Show a received file in Explorer (only files inside the Phone Remote folder)."""
    try:
        p = Path(path).resolve()
        if DOWNLOADS.resolve() not in p.parents or not p.exists():
            return False
        import subprocess
        subprocess.Popen(["explorer", "/select,", str(p)])
        return True
    except OSError:
        return False


# ---------------------------------------------------------------- clipboard images (laptop -> phone)
IMAGE_TYPES = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif", "webp": "image/webp",
               "heic": "image/heic", "heif": "image/heif", "bmp": "image/bmp"}
MAX_CLIP_SEND = 50 * 1048576  # largest clipboard image sent to the phone


def clipboard_image():
    """The image on the laptop's clipboard, ready to send: (bytes, mime type, file name), or None.
    A copied picture (screenshot, image copied in a browser) is sent as PNG, losslessly; an image
    file copied in Explorer is sent as the original file."""
    try:
        from PIL import ImageGrab
        grabbed = ImageGrab.grabclipboard()
    except Exception:
        return None
    if grabbed is None:
        return None
    if isinstance(grabbed, list):  # files copied in Explorer: the first image among them
        for path in grabbed:
            p = Path(path)
            mime = IMAGE_TYPES.get(p.suffix.lower().lstrip("."))
            if mime and p.is_file() and p.stat().st_size <= MAX_CLIP_SEND:
                return p.read_bytes(), mime, p.name
        return None
    import io
    buf = io.BytesIO()
    img = grabbed if grabbed.mode in ("RGB", "RGBA", "L", "LA", "P") else grabbed.convert("RGBA")
    img.save(buf, "PNG")
    data = buf.getvalue()
    if len(data) > MAX_CLIP_SEND:
        return None
    return data, "image/png", "Laptop clipboard.png"
