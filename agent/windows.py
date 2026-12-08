"""
Open apps and browser tabs on this Windows laptop, for the remote's "Apps" panel.

- list_windows(): the windows Alt+Tab would show, with app name and exe
- browser_tabs(hwnd): tab titles of a Chrome / Edge / Brave / Firefox window,
  read through Windows UI Automation (the accessibility interface screen
  readers use), without touching the mouse
- focus(hwnd), select_tab(hwnd, index, title): bring a window or tab forward
- close_window(hwnd), close_tab(hwnd, index, title): close them
- WindowWatcher: tells the agent when windows open, close or change (event hooks)
- icon_png(exe): the app's icon as PNG bytes

All functions block, so the agent calls them from a worker thread
(UI Automation is COM: call com_init() once on that thread).
"""

import ctypes
import struct
import threading
import time
import zlib
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")
gdi32 = ctypes.WinDLL("gdi32")
shell32 = ctypes.WinDLL("shell32")
version = ctypes.WinDLL("version")

GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
GW_OWNER = 4
DWMWA_CLOAKED = 14
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SW_RESTORE = 9
VK_MENU = 0x12
KEYEVENTF_KEYUP = 0x0002

user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindow.restype = wintypes.HWND
user32.GetForegroundWindow.restype = wintypes.HWND
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
user32.GetDC.restype = wintypes.HDC
user32.GetDC.argtypes = [wintypes.HWND]
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.DrawIconEx.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.HICON, ctypes.c_int, ctypes.c_int,
                              wintypes.UINT, wintypes.HBRUSH, wintypes.UINT]
user32.DestroyIcon.argtypes = [wintypes.HICON]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateDIBSection.restype = wintypes.HBITMAP
gdi32.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p),
                                   wintypes.HANDLE, wintypes.DWORD]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteDC.argtypes = [wintypes.HDC]
shell32.ExtractIconExW.argtypes = [wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(wintypes.HICON),
                                   ctypes.POINTER(wintypes.HICON), wintypes.UINT]

BROWSERS = {
    "chrome.exe": "Google Chrome", "msedge.exe": "Microsoft Edge", "brave.exe": "Brave",
    "firefox.exe": "Firefox", "opera.exe": "Opera", "vivaldi.exe": "Vivaldi",
}
SKIP_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Windows.UI.Core.CoreWindow"}


# ---------------------------------------------------------------- windows
def _title(hwnd) -> str:
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _class(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def _exe_path(hwnd) -> str:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value
        return ""
    finally:
        kernel32.CloseHandle(h)


_names = {}


def app_name(exe_path: str) -> str:
    """The app's display name from its version info ("Google Chrome"), else the exe name."""
    if exe_path in _names:
        return _names[exe_path]
    exe = exe_path.rsplit("\\", 1)[-1]
    name = BROWSERS.get(exe.lower()) or ""
    if not name:
        try:
            size = version.GetFileVersionInfoSizeW(exe_path, None)
            if size:
                data = ctypes.create_string_buffer(size)
                version.GetFileVersionInfoW(exe_path, 0, size, data)
                ptr, n = ctypes.c_void_p(), wintypes.UINT()
                if version.VerQueryValueW(data, "\\VarFileInfo\\Translation", ctypes.byref(ptr), ctypes.byref(n)) and n.value:
                    lang, cp = struct.unpack("<HH", ctypes.string_at(ptr, 4))
                    key = f"\\StringFileInfo\\{lang:04x}{cp:04x}\\FileDescription"
                    if version.VerQueryValueW(data, key, ctypes.byref(ptr), ctypes.byref(n)) and n.value:
                        name = ctypes.wstring_at(ptr, n.value).rstrip("\0").strip()
        except OSError:
            pass
    name = name or exe.rsplit(".", 1)[0].capitalize()
    _names[exe_path] = name
    return name


def _is_alt_tab_window(hwnd) -> bool:
    if not user32.IsWindowVisible(hwnd) or user32.GetWindowTextLengthW(hwnd) == 0:
        return False
    if user32.GetWindow(hwnd, GW_OWNER):
        return False
    ex = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    if ex & WS_EX_TOOLWINDOW or ex & WS_EX_NOACTIVATE:
        return False
    cloaked = wintypes.DWORD()
    dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
    if cloaked.value:  # hidden UWP frames, windows on other virtual desktops
        return False
    return _class(hwnd) not in SKIP_CLASSES


def list_windows():
    """Open windows in Alt+Tab order (most recently used first)."""
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
        if _is_alt_tab_window(hwnd):
            found.append(hwnd)
        return True

    user32.EnumWindows(cb, 0)
    fg = user32.GetForegroundWindow()
    out = []
    for hwnd in found:
        path = _exe_path(hwnd)
        exe = path.rsplit("\\", 1)[-1].lower()
        if exe in ("pythonw.exe",):
            continue
        out.append({
            "id": int(hwnd), "title": _title(hwnd)[:200], "exe": exe,
            "app": app_name(path) if path else "Window", "path": path,
            "browser": exe in BROWSERS, "front": int(hwnd) == int(fg or 0),
            "min": bool(user32.IsIconic(hwnd)),
        })
    return out


def focus(hwnd) -> bool:
    """Bring a window to the front (restoring it if minimized)."""
    hwnd = wintypes.HWND(hwnd)
    if not user32.IsWindow(hwnd):
        return False
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    # Windows only lets the app that last had input change the foreground
    # window; a harmless Alt tap gives this process that right.
    user32.keybd_event(VK_MENU, 0, 0, 0)
    user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
    user32.SetForegroundWindow(hwnd)
    user32.BringWindowToTop(hwnd)
    return int(user32.GetForegroundWindow() or 0) == int(hwnd.value or 0)


# ---------------------------------------------------------------- watching for changes
WINEVENTPROC = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND,
                                  wintypes.LONG, wintypes.LONG, wintypes.DWORD, wintypes.DWORD)
user32.SetWinEventHook.restype = wintypes.HANDLE
user32.SetWinEventHook.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE, WINEVENTPROC,
                                   wintypes.DWORD, wintypes.DWORD, wintypes.DWORD]
user32.UnhookWinEvent.argtypes = [wintypes.HANDLE]
user32.GetAncestor.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]

# Window opened / closed / shown / hidden, title changed, came to the front, minimised / restored
_EVENT_RANGES = [(0x0003, 0x0003), (0x0016, 0x0017), (0x8000, 0x8003), (0x800C, 0x800C)]
_WINEVENT_OUTOFCONTEXT, _WINEVENT_SKIPOWNPROCESS = 0x0000, 0x0002
_WM_QUIT, _GA_ROOT = 0x0012, 2


class WindowWatcher:
    """Calls on_change() (from its own thread) when the set of open windows, their
    titles, or which one is in front changes, using Windows event hooks instead of
    asking every few seconds. Calls are throttled: after one, the next only comes
    once the owner has called seen()."""

    def __init__(self, on_change):
        self.on_change = on_change
        self.thread_id = None
        self._waiting = False
        self._proc = WINEVENTPROC(self._event)  # keep a reference: Windows calls it

    @property
    def running(self):
        return self.thread_id is not None

    def start(self):
        if not self.running:
            threading.Thread(target=self._run, name="window-watch", daemon=True).start()

    def stop(self):
        if self.running:
            user32.PostThreadMessageW(self.thread_id, _WM_QUIT, 0, 0)

    def seen(self):
        """The owner has re-read the windows: report the next change again."""
        self._waiting = False

    def _event(self, hook, event, hwnd, id_object, id_child, thread, ms):
        if id_object != 0 or id_child != 0 or not hwnd or self._waiting:
            return  # only whole windows (not buttons, carets, scroll bars...)
        if event in (0x8002, 0x8003, 0x800C) and user32.GetAncestor(hwnd, _GA_ROOT) != hwnd:
            return  # shown / hidden / renamed: top-level windows only
        self._waiting = True
        try:
            self.on_change()
        except Exception:
            self._waiting = False

    def _run(self):
        self.thread_id = kernel32.GetCurrentThreadId()
        hooks = [user32.SetWinEventHook(a, b, None, self._proc, 0, 0,
                                        _WINEVENT_OUTOFCONTEXT | _WINEVENT_SKIPOWNPROCESS)
                 for a, b in _EVENT_RANGES]
        try:
            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:  # the hooks need a message loop
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            for h in hooks:
                if h:
                    user32.UnhookWinEvent(h)
            self.thread_id = None


# ---------------------------------------------------------------- browser tabs
_auto = None


def com_init():
    """Call once on the worker thread before using browser_tabs / select_tab."""
    global _auto
    import uiautomation as auto  # imported lazily: it is slow to load
    auto.SetGlobalSearchTimeout(1)
    _auto = auto
    return auto.UIAutomationInitializerInThread(debug=False)


def _tab_items(hwnd):
    """TabItem elements of a browser window, skipping web page content (slow to walk)."""
    auto = _auto
    root = auto.ControlFromHandle(hwnd)
    if root is None:
        return []
    items, stack, deadline = [], [(root, 0)], time.monotonic() + 1.5
    while stack and time.monotonic() < deadline:
        ctrl, depth = stack.pop()
        try:
            ctype = ctrl.ControlTypeName
        except Exception:
            continue
        if ctype == "TabItemControl":
            items.append(ctrl)
            continue
        if ctype == "DocumentControl" or depth >= 16:
            continue
        try:
            children = ctrl.GetChildren()
        except Exception:
            continue
        stack.extend((c, depth + 1) for c in reversed(children))
    return items


def _is_selected(item) -> bool:
    try:
        return bool(item.GetSelectionItemPattern().IsSelected)
    except Exception:
        return False


import re

# Chrome / Edge append hover-card details to a tab's accessible name
_TAB_NOISE = re.compile(r"\s+-\s+(Memory usage - .*|Audio playing|Muted|Pinned|Network error|Crashed)$", re.I)


def clean_tab_title(name: str) -> str:
    prev = None
    while prev != name:
        prev, name = name, _TAB_NOISE.sub("", name)
    return name


def browser_tabs(hwnd):
    tabs = []
    for i, item in enumerate(_tab_items(hwnd)):
        try:
            name = item.Name or ""
        except Exception:
            name = ""
        if name:
            tabs.append({"i": i, "title": clean_tab_title(name)[:200], "active": _is_selected(item)})
    return tabs


def select_tab(hwnd, index: int, title: str) -> bool:
    """Focus the window, then switch to the tab (matched by title, index as a hint)."""
    focus(hwnd)
    items = _tab_items(hwnd)
    target = _find_tab(items, index, title)
    if target is None:
        return False
    for attempt in ("select", "invoke", "legacy"):
        try:
            if attempt == "select":
                target.GetSelectionItemPattern().Select()
            elif attempt == "invoke":
                target.GetInvokePattern().Invoke()
            else:
                target.GetLegacyIAccessiblePattern().DoDefaultAction()
            time.sleep(0.05)
            if _is_selected(target):
                return True
        except Exception:
            continue
    # Last resort: browsers switch to tab N with Ctrl+N (1-8)
    pos = items.index(target)
    if pos < 8:
        VK_CONTROL = 0x11
        digit = 0x31 + pos
        user32.keybd_event(VK_CONTROL, 0, 0, 0)
        user32.keybd_event(digit, 0, 0, 0)
        user32.keybd_event(digit, 0, KEYEVENTF_KEYUP, 0)
        user32.keybd_event(VK_CONTROL, 0, KEYEVENTF_KEYUP, 0)
        return True
    return False


def _find_tab(items, index: int, title: str):
    names = [clean_tab_title(t.Name or "") for t in items]
    if 0 <= index < len(items) and names[index] == title:
        return items[index]
    if title in names:
        return items[names.index(title)]
    return None


def close_tab(hwnd, index: int, title: str) -> bool:
    """Close one tab using its own close button, without switching to it.
    Falls back to switching to it and pressing Ctrl+W."""
    items = _tab_items(hwnd)
    target = _find_tab(items, index, title)
    if target is None:
        return False
    try:
        buttons = [c for c in target.GetChildren()
                   if c.ControlTypeName == "ButtonControl" and (c.Name or "").lower().startswith("close")]
    except Exception:
        buttons = []
    # Pressing the tab's own close button is done once the call goes through.
    # (The browser removes the tab a moment later; don't press anything else.)
    for b in buttons[:1]:
        for attempt in ("invoke", "legacy"):
            try:
                if attempt == "invoke":
                    b.GetInvokePattern().Invoke()
                else:
                    b.GetLegacyIAccessiblePattern().DoDefaultAction()
                return True
            except Exception:
                continue
    if not select_tab(hwnd, index, title):
        return False
    time.sleep(0.05)
    VK_CONTROL, VK_W = 0x11, 0x57
    user32.keybd_event(VK_CONTROL, 0, 0, 0)
    user32.keybd_event(VK_W, 0, 0, 0)
    user32.keybd_event(VK_W, 0, KEYEVENTF_KEYUP, 0)
    user32.keybd_event(VK_CONTROL, 0, KEYEVENTF_KEYUP, 0)
    return True


WM_CLOSE = 0x0010
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]


def close_window(hwnd) -> bool:
    """Ask a window to close, exactly like clicking its X (apps can still ask to save)."""
    hwnd = wintypes.HWND(hwnd)
    if not user32.IsWindow(hwnd):
        return False
    return bool(user32.PostMessageW(hwnd, WM_CLOSE, 0, 0))


# ---------------------------------------------------------------- icons
class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


def _png(width, height, rgba: bytes) -> bytes:
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    rows = b"".join(b"\0" + rgba[y * width * 4:(y + 1) * width * 4] for y in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b""))


def icon_png(exe_path: str, size: int = 32):
    """The exe's icon as PNG bytes, or None."""
    large = wintypes.HICON()
    if not exe_path or not shell32.ExtractIconExW(exe_path, 0, ctypes.byref(large), None, 1) or not large:
        return None
    hdc = user32.GetDC(None)
    mem = gdi32.CreateCompatibleDC(hdc)
    bmi = _BITMAPINFOHEADER(ctypes.sizeof(_BITMAPINFOHEADER), size, -size, 1, 32, 0, 0, 0, 0, 0, 0)
    bits = ctypes.c_void_p()
    dib = gdi32.CreateDIBSection(hdc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
    old = gdi32.SelectObject(mem, dib)
    try:
        user32.DrawIconEx(mem, 0, 0, large, size, size, 0, None, 3)  # DI_NORMAL
        bgra = ctypes.string_at(bits, size * size * 4)
        px = bytearray(bgra)
        px[0::4], px[2::4] = bgra[2::4], bgra[0::4]  # BGRA -> RGBA
        if not any(px[3::4]):  # icon without alpha: make it opaque
            px[3::4] = b"\xff" * (size * size)
        return _png(size, size, bytes(px))
    finally:
        gdi32.SelectObject(mem, old)
        gdi32.DeleteObject(dib)
        gdi32.DeleteDC(mem)
        user32.ReleaseDC(None, hdc)
        user32.DestroyIcon(large)


def active_url(hwnd) -> str:
    """The address of a browser window's current tab, from its address bar (Chrome, Edge,
    Brave, Opera: "Address and search bar"; Firefox: the urlbar). Doesn't switch tabs."""
    import uiautomation as auto
    root = auto.ControlFromHandle(hwnd)
    if root is None:
        return ""
    stack, deadline = [(root, 0)], time.monotonic() + 1.5
    while stack and time.monotonic() < deadline:
        ctrl, depth = stack.pop()
        try:
            ctype = ctrl.ControlTypeName
        except Exception:
            continue
        if ctype == "EditControl":
            try:
                name, aid = (ctrl.Name or "").lower(), (ctrl.AutomationId or "").lower()
            except Exception:
                name = aid = ""
            if "address" in name or aid == "urlbar-input" or "search or enter address" in name:
                try:
                    url = (ctrl.GetValuePattern().Value or "").strip()
                except Exception:
                    url = ""
                if url and " " not in url and "." in url:
                    return url if "://" in url else "https://" + url
                return ""
        if ctype == "DocumentControl" or depth >= 14:
            continue
        try:
            children = ctrl.GetChildren()
        except Exception:
            continue
        stack.extend((c, depth + 1) for c in reversed(children))
    return ""
