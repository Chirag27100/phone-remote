"""App launcher for the phone's shortcuts: the apps in the Start menu, and opening one.

The list comes from Windows itself (Get-StartApps: every Start menu app, desktop and Store
apps alike, each with the id the shell launches it by). Only an id from that list can be
launched, and it's started through the shell (shell:AppsFolder), never as a command line, so the
phone can open apps but can't run anything else.
"""

import json
import subprocess
import time

_cache = {"at": 0.0, "apps": []}
_TTL = 10 * 60  # re-read the Start menu every 10 minutes at most
_NO_WINDOW = 0x08000000


def start_apps(fresh: bool = False) -> list:
    """[{name, id}] sorted by name."""
    if not fresh and _cache["apps"] and time.monotonic() - _cache["at"] < _TTL:
        return _cache["apps"]
    r = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command",
         "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress"],
        capture_output=True, text=True, encoding="utf-8", timeout=20, creationflags=_NO_WINDOW)
    try:
        raw = json.loads(r.stdout or "[]")
    except ValueError:
        raw = []
    if isinstance(raw, dict):
        raw = [raw]
    seen, apps = set(), []
    for a in raw:
        name, aid = str(a.get("Name") or "").strip(), str(a.get("AppID") or "").strip()
        if not name or not aid or aid in seen:
            continue
        low = name.lower()
        if low.startswith(("uninstall", "readme", "help", "release notes")) or low.endswith((" uninstall", " help", " documentation")):
            continue  # Start menu clutter
        seen.add(aid)
        apps.append({"name": name[:80], "id": aid[:400]})
    apps.sort(key=lambda a: a["name"].lower())
    _cache.update(at=time.monotonic(), apps=apps)
    return apps


def launch(app_id: str) -> bool:
    if app_id not in {a["id"] for a in start_apps()}:
        if app_id not in {a["id"] for a in start_apps(fresh=True)}:
            return False  # not a Start menu app: refuse
    subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + app_id], creationflags=_NO_WINDOW)
    return True
