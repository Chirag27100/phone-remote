"""Screen brightness: the laptop's own screen and external monitors.

- The laptop screen goes through Windows' own brightness control (WMI, root\\wmi:
  WmiMonitorBrightness / WmiSetBrightness), the same one as the brightness keys.
- External monitors are asked over their cable (DDC/CI, through dxva2.dll). Most monitors
  answer; some have DDC/CI switched off in their own menu, and TVs and many docks don't pass
  it through. Those are listed as "can't be changed from here".

Runs on one worker thread (COM is set up there). Reading a monitor over DDC/CI takes ~50-200 ms.
"""

import ctypes
import logging
import re
from ctypes import wintypes

log = logging.getLogger("phone-remote")

_com = False


def _com_init():
    global _com
    if not _com:
        import comtypes
        comtypes.CoInitialize()
        _com = True


def _wmi():
    _com_init()
    from comtypes.client import CoGetObject
    return CoGetObject("winmgmts:root/wmi", dynamic=True)


def _wmi_items(svc, cls):
    try:
        return list(svc.ExecQuery(f"SELECT * FROM {cls} WHERE Active=TRUE"))
    except Exception:
        return []


def _prop(obj, name):
    try:
        return obj.Properties_.Item(name).Value
    except Exception:
        return None


def _model(instance: str) -> str:
    """'DISPLAY\\GSM5B7F\\5&28a5&0&UID4352_0' or '\\\\?\\DISPLAY#GSM5B7F#5&28a5&0&UID4352#{...}' -> 'gsm5b7f|5&28a5&0&uid4352'"""
    parts = [p for p in re.split(r"[\\#]", instance or "") if p and p not in ("?", ".")]
    if len(parts) >= 3:
        return (parts[1] + "|" + re.sub(r"_\d+$", "", parts[2])).lower()
    return ""


def _friendly_names(svc) -> dict:
    """model key -> the monitor's own name ("LG ULTRAGEAR"), from WmiMonitorID."""
    out = {}
    for it in _wmi_items(svc, "WmiMonitorID"):
        raw = _prop(it, "UserFriendlyName") or []
        name = "".join(chr(c) for c in raw if c).strip()
        if name:
            out[_model(_prop(it, "InstanceName") or "")] = name
    return out


# ---- DDC/CI (external monitors)
class _PM(ctypes.Structure):
    _fields_ = [("h", wintypes.HANDLE), ("desc", wintypes.WCHAR * 128)]


class _MONITORINFOEX(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD), ("szDevice", wintypes.WCHAR * 32)]


class _DISPLAY_DEVICE(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("DeviceName", wintypes.WCHAR * 32), ("DeviceString", wintypes.WCHAR * 128),
                ("StateFlags", wintypes.DWORD), ("DeviceID", wintypes.WCHAR * 128), ("DeviceKey", wintypes.WCHAR * 128)]


_MonitorEnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)


def _physical_monitors():
    """[(handle, key, model)] for every physical monitor; the caller frees the handles."""
    user32, dxva2 = ctypes.windll.user32, ctypes.windll.dxva2
    hmons = []
    user32.EnumDisplayMonitors(None, None, _MonitorEnumProc(lambda h, dc, r, l: hmons.append(h) or True), 0)
    out = []
    for i, hm in enumerate(hmons):
        info = _MONITORINFOEX(); info.cbSize = ctypes.sizeof(info)
        user32.GetMonitorInfoW(hm, ctypes.byref(info))
        dd = _DISPLAY_DEVICE(); dd.cb = ctypes.sizeof(dd)
        model = ""
        if user32.EnumDisplayDevicesW(info.szDevice, 0, ctypes.byref(dd), 1):  # EDD_GET_DEVICE_INTERFACE_NAME
            model = _model(dd.DeviceID)
        n = wintypes.DWORD()
        if not dxva2.GetNumberOfPhysicalMonitorsFromHMONITOR(hm, ctypes.byref(n)) or not n.value:
            continue
        arr = (_PM * n.value)()
        if not dxva2.GetPhysicalMonitorsFromHMONITOR(hm, n.value, arr):
            continue
        for j in range(n.value):
            out.append((arr[j].h, f"ddc:{info.szDevice.strip(chr(92) + '.')}:{j}", model))
    return out


def _free(mons):
    dxva2 = ctypes.windll.dxva2
    for h, _, _ in mons:
        try:
            dxva2.DestroyPhysicalMonitor(h)
        except Exception:
            pass


def _ddc_get(h):
    mn, cur, mx = wintypes.DWORD(), wintypes.DWORD(), wintypes.DWORD()
    if not ctypes.windll.dxva2.GetMonitorBrightness(h, ctypes.byref(mn), ctypes.byref(cur), ctypes.byref(mx)):
        return None
    lo, hi = mn.value, mx.value
    return round(100 * (cur.value - lo) / (hi - lo)) if hi > lo else None, lo, hi


# ---- what the phone asks for
def displays() -> list:
    """[{id, name, kind: 'laptop'|'monitor', value: 0-100 or None}]"""
    out = []
    svc = None
    try:
        svc = _wmi()
    except Exception:
        log.warning("Brightness: WMI unavailable", exc_info=True)
    names = _friendly_names(svc) if svc else {}
    laptop_models = set()
    if svc:
        for it in _wmi_items(svc, "WmiMonitorBrightness"):
            laptop_models.add(_model(_prop(it, "InstanceName") or ""))
            out.append({"id": "wmi", "name": "Laptop screen", "kind": "laptop", "value": _prop(it, "CurrentBrightness")})
            break  # one built-in screen
    mons = _physical_monitors()
    try:
        n = 0
        for h, key, model in mons:
            if model and model in laptop_models:
                continue  # the built-in screen, already listed (it doesn't speak DDC/CI)
            got = _ddc_get(h)
            n += 1
            name = names.get(model) or f"Monitor {n}"
            out.append({"id": key, "name": name, "kind": "monitor", "value": got[0] if got else None})
    finally:
        _free(mons)
    return out


def set_brightness(did: str, value) -> dict:
    """Set one screen (0-100). Returns {id, value} on success, {id, err} if it couldn't."""
    value = max(0, min(100, int(round(float(value)))))
    if did == "wmi":
        svc = _wmi()
        done = False
        for m in _wmi_items(svc, "WmiMonitorBrightnessMethods"):
            ip = m.Methods_.Item("WmiSetBrightness").InParameters.SpawnInstance_()
            ip.Properties_.Item("Timeout").Value = 1
            ip.Properties_.Item("Brightness").Value = value
            m.ExecMethod_("WmiSetBrightness", ip)
            done = True
        return {"id": did, "value": value} if done else {"id": did, "err": "This laptop's screen can't be dimmed from here."}
    mons = _physical_monitors()
    try:
        for h, key, _ in mons:
            if key != did:
                continue
            got = _ddc_get(h)
            if not got:
                break
            _, lo, hi = got
            if ctypes.windll.dxva2.SetMonitorBrightness(h, lo + round((hi - lo) * value / 100)):
                return {"id": did, "value": value}
            break
    finally:
        _free(mons)
    return {"id": did, "err": "That monitor didn't accept it. Turn on DDC/CI in the monitor's own menu."}
