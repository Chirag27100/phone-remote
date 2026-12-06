"""
Windows notifications from the agent (agent/notify.py): "Text from your phone is on the
clipboard", "2 photos from your phone saved in Downloads", and so on.

Uses the Windows toast API through winrt (like media.py). An unpackaged program needs an app
identity for its notifications: a small registry entry under HKCU (no admin) gives it the name
"Phone Remote" and an icon in Action Centre. Anything that fails just means no notification.
"""

import logging
import os
import threading
import winreg
from pathlib import Path
from xml.sax.saxutils import escape

log = logging.getLogger("phone-remote")

AUMID = "PhoneRemote.Agent"
DATA_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "PhoneRemote"
ICON = DATA_DIR / "notify-icon.png"
_ready = False
_lock = threading.Lock()


def _make_icon():
    """A simple icon for Action Centre (blue tile with a phone), drawn once."""
    if ICON.exists():
        return
    try:
        from PIL import Image, ImageDraw
        img = Image.new("RGBA", (96, 96), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((4, 4, 92, 92), 20, fill=(47, 107, 255, 255))
        d.rounded_rectangle((32, 18, 64, 78), 7, fill=(255, 255, 255, 255))
        d.rounded_rectangle((36, 24, 60, 64), 3, fill=(47, 107, 255, 255))
        d.ellipse((44, 68, 52, 76), fill=(47, 107, 255, 255))
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        img.save(ICON)
    except Exception:
        pass


def _register():
    global _ready
    if _ready:
        return
    _make_icon()
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\AppUserModelId\{AUMID}") as k:
        winreg.SetValueEx(k, "DisplayName", 0, winreg.REG_SZ, "Phone Remote")
        if ICON.exists():
            winreg.SetValueEx(k, "IconUri", 0, winreg.REG_SZ, str(ICON))
    _ready = True


def _show(title: str, body: str, folder: str = "", tag: str = ""):
    from winrt.windows.data.xml.dom import XmlDocument
    from winrt.windows.ui.notifications import ToastNotification, ToastNotificationManager
    with _lock:
        _register()
        actions = ""
        if folder:  # a button that opens the folder in Explorer (works without any app registration)
            uri = Path(folder).as_uri()
            actions = f'<actions><action content="Open folder" activationType="protocol" arguments="{escape(uri)}"/></actions>'
        xml = (f'<toast><visual><binding template="ToastGeneric"><text>{escape(title)}</text>'
               f'<text>{escape(body)}</text></binding></visual>{actions}</toast>')
        doc = XmlDocument()
        doc.load_xml(xml)
        toast = ToastNotification(doc)
        if tag:
            toast.tag = tag[:16]  # a newer toast with the same tag replaces the older one
        ToastNotificationManager.create_toast_notifier_with_id(AUMID).show(toast)


def show(title: str, body: str, folder: str = "", tag: str = ""):
    """Show a notification without holding up the caller."""
    def run():
        try:
            _show(title, body, folder, tag)
        except Exception:
            log.warning("Could not show a notification", exc_info=True)
    threading.Thread(target=run, name="notify", daemon=True).start()
