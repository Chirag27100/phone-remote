"""Laptop files for the phone: list Downloads, Desktop, Documents, Pictures and Videos, and
open a file in them to send it to the phone.

Only these folders (and what's inside them) can be listed or sent. Every path from the phone
is resolved and checked to still be inside its folder, so "..", links or junctions can't reach
anything else. Hidden and system files are left out.
"""

import ctypes
import os
import stat
import uuid
from ctypes import wintypes
from pathlib import Path

# Windows' own locations (they follow OneDrive or a moved folder)
_FOLDERS = {
    "downloads": ("Downloads", "{374DE290-123F-4565-9164-39C4925E467B}"),
    "desktop": ("Desktop", "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}"),
    "documents": ("Documents", "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}"),
    "pictures": ("Pictures", "{33E28130-4E1E-4676-835A-98395C3BC3BB}"),
    "videos": ("Videos", "{18989B1D-99B5-455B-841C-AB7C74E4DDFC}"),
}
MAX_ITEMS = 500


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]


def _known(guid: str):
    u = uuid.UUID(guid)
    g = _GUID(u.time_low, u.time_mid, u.time_hi_version, (ctypes.c_ubyte * 8)(*u.bytes[8:]))
    out = ctypes.c_wchar_p()
    try:
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(out)) != 0:
            return None
        return Path(out.value)
    finally:
        ctypes.windll.ole32.CoTaskMemFree(out)


def root_dir(root: str) -> Path:
    if root not in _FOLDERS:
        raise ValueError("Unknown folder.")
    name, guid = _FOLDERS[root]
    p = _known(guid) or (Path.home() / name)
    if not p.is_dir():
        raise ValueError(f"This laptop has no {name} folder.")
    return p.resolve()


def resolve(root: str, rel: str) -> Path:
    """The real path of `rel` inside `root`, or an error if it would lead outside."""
    base = root_dir(root)
    rel = str(rel or "").replace("\\", "/").strip("/")
    if any(part in ("..", "") for part in rel.split("/")) and rel:
        raise ValueError("Not allowed.")
    p = (base / rel).resolve() if rel else base
    if p != base and base not in p.parents:
        raise ValueError("Not allowed.")
    return p


def _hidden(entry: os.DirEntry) -> bool:
    if entry.name.startswith(".") or entry.name.lower() in ("desktop.ini", "thumbs.db"):
        return True
    try:
        attrs = entry.stat(follow_symlinks=False).st_file_attributes
        return bool(attrs & (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM))
    except (OSError, AttributeError):
        return False


def listing(root: str, rel: str) -> dict:
    p = resolve(root, rel)
    if not p.is_dir():
        raise ValueError("That folder isn't there any more.")
    items = []
    with os.scandir(p) as it:
        for e in it:
            if _hidden(e):
                continue
            try:
                st = e.stat()
                is_dir = e.is_dir()
            except OSError:
                continue
            items.append({"n": e.name, "d": is_dir, "s": 0 if is_dir else st.st_size, "m": int(st.st_mtime * 1000)})
    # folders first; then the newest first (Downloads: what you just got is on top)
    items.sort(key=lambda i: (not i["d"], -i["m"]))
    base = root_dir(root)
    return {"root": root, "name": _FOLDERS[root][0], "path": p.relative_to(base).as_posix() if p != base else "",
            "items": items[:MAX_ITEMS], "more": max(0, len(items) - MAX_ITEMS)}


def roots() -> list:
    out = []
    for key, (name, _) in _FOLDERS.items():
        try:
            root_dir(key)
            out.append({"id": key, "name": name})
        except ValueError:
            pass
    return out
