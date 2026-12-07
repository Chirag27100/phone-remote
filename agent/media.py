"""
Now playing + volume for the remote's Media tab (Windows).

- now_playing(): what Windows' media overlay shows (Spotify, YouTube in a
  browser, VLC...): app, title, artist, playing/paused, position, artwork.
  Read through Windows' media session API (winrt). Async: call from asyncio.
- get_volume() / set_volume(): the speakers' master volume (pycaw, COM).
  Blocking: call from a thread with COM initialized.
"""

import hashlib
import io

PLAYING, PAUSED = 4, 5
_art = {"key": None, "id": "", "jpeg": b""}

APP_NAMES = {  # app ids Windows reports -> friendly names
    "chrome": "Chrome", "msedge": "Edge", "firefox": "Firefox", "brave": "Brave", "opera": "Opera",
    "spotify": "Spotify", "vlc": "VLC", "zunemusic": "Media Player", "microsoft.media.player": "Media Player",
    "applemusic": "Apple Music", "itunes": "iTunes", "amazonmusic": "Amazon Music", "foobar2000": "foobar2000",
}


def app_name(aumid: str) -> str:
    a = (aumid or "").lower()
    for key, name in APP_NAMES.items():
        if key in a:
            return name
    a = (aumid or "").split("!")[-1].rsplit("\\", 1)[-1]
    return a[:-4] if a.lower().endswith(".exe") else a or "Media"


def _secs(v) -> float:
    return v.total_seconds() if hasattr(v, "total_seconds") else float(v or 0)


async def _read_stream(ref) -> bytes:
    from winrt.windows.storage.streams import Buffer, DataReader, InputStreamOptions
    st = await ref.open_read_async()
    buf = Buffer(st.size)
    await st.read_async(buf, buf.capacity, InputStreamOptions.READ_AHEAD)
    return bytes(DataReader.from_buffer(buf).read_buffer(buf.length))


def _small_jpeg(data: bytes) -> bytes:
    from PIL import Image
    im = Image.open(io.BytesIO(data)).convert("RGB")
    im.thumbnail((320, 320))
    out = io.BytesIO()
    im.save(out, "JPEG", quality=80)
    return out.getvalue()


async def now_playing() -> dict:
    """{'app','title','artist','state','pos','end','art'} or {} when nothing is playing."""
    from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Manager
    mgr = await Manager.request_async()
    s = mgr.get_current_session()
    if s is None:
        return {}
    props = await s.try_get_media_properties_async()
    info = s.get_playback_info()
    tl = s.get_timeline_properties()
    status = int(info.playback_status)
    out = {
        "app": app_name(s.source_app_user_model_id),
        "title": props.title or "", "artist": props.artist or props.album_artist or "",
        "state": "playing" if status == PLAYING else "paused" if status == PAUSED else "stopped",
        "pos": round(_secs(tl.position), 1), "end": round(_secs(tl.end_time), 1),
        "art": "",
    }
    # Artwork: only re-read when the track changes; the page fetches it by id
    key = (out["app"], out["title"], out["artist"])
    if key != _art["key"]:
        _art.update(key=key, id="", jpeg=b"")
        if props.thumbnail:
            try:
                jpeg = _small_jpeg(await _read_stream(props.thumbnail))
                _art.update(id=hashlib.sha1(jpeg).hexdigest()[:12], jpeg=jpeg)
            except Exception:
                pass
    out["art"] = _art["id"]
    return out


def artwork(art_id: str) -> bytes:
    return _art["jpeg"] if art_id and art_id == _art["id"] else b""


class MediaWatcher:
    """Calls on_change() (from a Windows thread) when the playing app, the track or
    play/pause changes, using the media service's own change events."""

    def __init__(self, on_change):
        self.on_change = on_change
        self.mgr = None
        self.mgr_token = None
        self.session_tokens = []

    async def start(self):
        if self.mgr is not None:
            return
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Manager
        self.mgr = await Manager.request_async()
        self.mgr_token = self.mgr.add_current_session_changed(lambda *_: self._session_changed())
        self._attach(self.mgr.get_current_session())

    def stop(self):
        self._detach()
        if self.mgr is not None and self.mgr_token is not None:
            try:
                self.mgr.remove_current_session_changed(self.mgr_token)
            except Exception:
                pass
        self.mgr = self.mgr_token = None

    def _session_changed(self):  # another app took over (or playback ended)
        try:
            self._attach(self.mgr.get_current_session())
        except Exception:
            pass
        self.on_change()

    def _attach(self, session):
        self._detach()
        if session is None:
            return
        fire = lambda *_: self.on_change()
        self.session_tokens = [
            (session.remove_media_properties_changed, session.add_media_properties_changed(fire)),  # track
            (session.remove_playback_info_changed, session.add_playback_info_changed(fire)),        # play/pause
        ]

    def _detach(self):
        for remove, token in self.session_tokens:
            try:
                remove(token)
            except Exception:
                pass
        self.session_tokens = []


async def seek(seconds: float) -> bool:
    """Jump the playing app to a position (apps that support it: YouTube, Spotify...)."""
    from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Manager
    s = (await Manager.request_async()).get_current_session()
    if s is None:
        return False
    return bool(await s.try_change_playback_position_async(int(max(0.0, seconds) * 10_000_000)))  # 100 ns ticks


# ---------------------------------------------------------------- per-app volume (mixer)
def _sessions():
    from pycaw.pycaw import AudioUtilities
    for s in AudioUtilities.GetAllSessions():
        p = s.Process
        if p is None:
            yield "system", "System sounds", "", s
            continue
        try:
            yield p.name().lower(), None, p.exe(), s
        except Exception:
            continue


def mixer() -> list:
    """Apps that play sound, one entry per app (an app's several audio streams move together)."""
    import windows
    apps = {}
    for exe, label, path, s in _sessions():
        if exe in apps:
            continue
        v = s.SimpleAudioVolume
        apps[exe] = {"exe": exe, "name": label or (windows.app_name(path) if path else exe),
                     "path": path, "vol": round(v.GetMasterVolume() * 100), "muted": bool(v.GetMute())}
    return list(apps.values())


def set_app_volume(exe: str, vol=None, muted=None) -> list:
    for name, _, _, s in _sessions():
        if name == exe:
            v = s.SimpleAudioVolume
            if vol is not None:
                v.SetMasterVolume(max(0.0, min(1.0, float(vol) / 100)), None)
                if float(vol) > 0 and v.GetMute():
                    v.SetMute(0, None)
            if muted is not None:
                v.SetMute(1 if muted else 0, None)
    return mixer()


def _endpoint():
    from pycaw.pycaw import AudioUtilities
    return AudioUtilities.GetSpeakers().EndpointVolume


def get_volume() -> dict:
    v = _endpoint()
    return {"vol": round(v.GetMasterVolumeLevelScalar() * 100), "muted": bool(v.GetMute())}


def set_mute(muted: bool) -> dict:
    _endpoint().SetMute(1 if muted else 0, None)
    return get_volume()


def set_volume(level: float) -> dict:
    v = _endpoint()
    v.SetMasterVolumeLevelScalar(max(0.0, min(1.0, level / 100)), None)
    if level > 0 and v.GetMute():
        v.SetMute(0, None)
    return get_volume()
