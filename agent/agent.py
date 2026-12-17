"""
Phone Remote agent - the tiny background program that lets the Phone Remote
web app (hosted on Netlify) move this laptop's mouse and press keys.

It opens no port and runs no server. It connects *out* to a public MQTT relay
and listens on a private channel. Every message is end-to-end encrypted with
AES-256-GCM using a key that only lives on this laptop and inside your pairing
link (in the part after '#', which browsers never send to any server).

Usage:
  pythonw agent.py            run in the background (what auto-start uses)
  python  agent.py --pair     print/open the pairing link
  python  agent.py --new-key  forget all paired phones and make a new link
  python  agent.py --trust-wifi      only accept remotes while on this Wi-Fi (adds it to the list)
  python  agent.py --trust-any-wifi  accept remotes on any Wi-Fi again (the default)
"""

import asyncio
import base64
import ipaddress
import json
import logging
import os
import secrets
import socket
import subprocess
import sys
import time
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from logging.handlers import RotatingFileHandler
from pathlib import Path


def _normal_priority():
    """Task Scheduler starts tasks at "below normal" priority (CPU, disk and memory). Right
    after a cold boot, with everything else starting too, that left the agent loading for
    minutes, so the phone saw "Laptop offline". It also slows the cursor when the laptop is
    busy. Ask for normal priority before loading the heavy libraries below."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        k32, ntdll = ctypes.windll.kernel32, ctypes.windll.ntdll
        proc = k32.GetCurrentProcess()
        k32.SetPriorityClass(proc, 0x20)  # NORMAL_PRIORITY_CLASS
        io, mem = ctypes.c_ulong(2), ctypes.c_ulong(5)  # normal I/O priority, normal memory priority
        ntdll.NtSetInformationProcess(proc, 33, ctypes.byref(io), 4)   # ProcessIoPriority
        ntdll.NtSetInformationProcess(proc, 39, ctypes.byref(mem), 4)  # ProcessPagePriority
    except Exception:
        pass


_normal_priority()

import paho.mqtt.client as mqtt  # noqa: E402  (after the priority bump on purpose)
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pynput.keyboard import Controller as KeyboardController
from pynput.keyboard import Key
from pynput.mouse import Button
from pynput.mouse import Controller as MouseController

import windows as winapps  # open apps and browser tabs (agent/windows.py)
from pointer import Lane, Mover  # smooth cursor + the fast movement lane (agent/pointer.py)
from gamepad import Gamepad  # virtual PS4 controller for Game mode (agent/gamepad.py)
import media  # now playing + volume (agent/media.py)
import screen  # screen preview frames (agent/screen.py)
import share  # links, clipboard, received files (agent/share.py)
import power  # lock, sleep, hibernate, sign out, restart, shut down (agent/power.py)
import session  # is the laptop locked? (agent/session.py)
import fan  # ASUS fan mode through the admin helper tasks (agent/fan.py)
import notify  # Windows notifications: things that arrived from the phone (agent/notify.py)
import brightness  # laptop screen and monitor brightness (agent/brightness.py)
import findme  # Find my laptop: a loud alarm (agent/findme.py)
import laptopfiles  # Downloads, Desktop, Documents... for the phone (agent/laptopfiles.py)
import launcher  # Start menu apps for the phone's shortcuts (agent/launcher.py)

SHARE_COMMANDS = ("notify", "open", "clip", "getclip", "getclipimg", "np", "art", "setvol", "reveal", "mixer", "appvol", "seek", "status", "bright",
                  "find", "ls", "sapps", "launch")

APPS_COMMANDS = ("wins", "focus", "tab", "icon", "closewin", "closetab", "taburl")

# Commands that need the normal desktop: Windows ignores them on the lock screen
INPUT_COMMANDS = ("m", "s", "c", "d", "u", "k", "txt")

TASK_NAME = "PhoneRemote"  # the Task Scheduler task that keeps the agent running

# ---- settings ---------------------------------------------------------------
SITE_URL = os.environ.get("PHONE_REMOTE_SITE", "https://pocket-remote-cg.netlify.app")
BROKER_HOST = "broker.emqx.io"
BROKER_PORT = 8883  # MQTT over TLS
# Wi-Fi only: no STUN or TURN server, so a direct link can only form between devices that can
# reach each other's own (local) addresses. The relay only introduces the two devices.
RELAY_ALLOWED = ("offer", "ping")  # everything else (clicks, keys, files, power) needs the direct link
MAX_AGE_MS = 120_000  # reject messages older than this (replay protection)
START_SLACK_MS = 5_000  # phone clocks may be a little behind until the first pong corrects them
MAX_MSGS_PER_SEC = 400  # relay messages handled per second (the fast lane is separate, and direct)

DATA_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "PhoneRemote"
CONFIG_FILE = DATA_DIR / "config.json"
LOG_FILE = DATA_DIR / "agent.log"
LOCK_PORT = 47613  # localhost-only socket used to keep a single copy running
# Self-repair: after running for days through sleep and Wi-Fi reconnects, the agent was once
# seen answering every direct-link request without any ever connecting, until it was restarted.
# So: when this many attempts in a row fail within the window, the agent restarts itself, at
# most once per REPAIR_MIN_GAP (a restart that doesn't help must not turn into a loop).
REPAIR_AFTER_FAILS = int(os.environ.get("PHONE_REMOTE_REPAIR_FAILS", 5))
REPAIR_WINDOW = 180      # seconds
REPAIR_MIN_GAP = 600     # seconds between self-restarts
LINK_TIMEOUT = 20        # seconds an attempt may take to connect before it counts as failed
REPAIR_FILE = DATA_DIR / "self-repair.json"

# ---- keys the web app may press ---------------------------------------------
KEYS = {
    "playpause": Key.media_play_pause,
    "next": Key.media_next,
    "prev": Key.media_previous,
    "volup": Key.media_volume_up,
    "voldown": Key.media_volume_down,
    "mute": Key.media_volume_mute,
    "left": Key.left,
    "right": Key.right,
    "up": Key.up,
    "down": Key.down,
    "space": Key.space,
    "enter": Key.enter,
    "esc": Key.esc,
    "backspace": Key.backspace,
    "tab": Key.tab,
    "f": "f",  # fullscreen in YouTube / VLC / Netflix / most players
}
COMBOS = {
    "alttab": ([Key.alt], Key.tab),
    "showdesktop": ([Key.cmd], "d"),
}

log = logging.getLogger("phone-remote")


_rtc = None


def rtc():
    """The WebRTC library (aiortc). It is the agent's biggest library (~40 MB of memory
    with its media toolkit). It is loaded in the background a few seconds after start
    (see run_async), so a phone opening the remote doesn't wait ~1.5 s for it."""
    global _rtc
    if _rtc is None:
        import aioice
        import aiortc
        import aiortc.rtcicetransport

        class _IPv4OnlyConnection(aioice.Connection):
            """On Windows, sending on aioice's IPv6 sockets fails (WinError 10022), which
            leaves the direct link stuck in the DTLS handshake. Phone and laptop on the
            same Wi-Fi always reach each other over IPv4, so use only that."""

            def __init__(self, *args, **kwargs):
                kwargs["use_ipv6"] = False
                super().__init__(*args, **kwargs)

        aiortc.rtcicetransport.Connection = _IPv4OnlyConnection
        _rtc = aiortc
        log.info("Direct-link library loaded")
    return _rtc


def _preload_rtc():
    try:
        rtc()
    except Exception as e:  # it loads again on demand
        log.warning("Couldn't preload the direct-link library: %s", e)


def b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def unb64u(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


# ---- Wi-Fi only ---------------------------------------------------------------
def is_local_peer(remote: str, local: str) -> bool:
    """True when the other device is on this laptop's own network: a private IPv4
    address (192.168.x.x, 10.x.x.x, 172.16-31.x.x), a link-local address, or an IPv6
    address in the same /64 network as the laptop's end of the link (home Wi-Fi often
    hands out public-looking IPv6 addresses, which are reachable from the internet)."""
    try:
        r = ipaddress.ip_address(remote.split("%")[0])
    except ValueError:
        return False
    if r.is_loopback or r.is_link_local:
        return True
    if r.version == 4:
        return r.is_private and not r.is_unspecified
    try:
        loc = ipaddress.ip_address(local.split("%")[0])
    except ValueError:
        return False
    if r.is_private:  # unique local (fd00::/8)
        return True
    return loc.version == 6 and ipaddress.ip_network(f"{loc}/64", strict=False) == ipaddress.ip_network(f"{r}/64", strict=False)


def current_wifi():
    """Name (SSID) of the Wi-Fi the laptop is on, or None (not on Wi-Fi, or unknown)."""
    try:
        out = subprocess.run(["netsh", "wlan", "show", "interfaces"], capture_output=True, text=True,
                             timeout=5, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    connected = False
    for line in out.splitlines():
        k, _, v = line.partition(":")
        k, v = k.strip().lower(), v.strip()
        if k == "state":
            connected = v.lower() == "connected"
        elif k == "ssid" and connected and v:
            return v
    return None


def trusted_wifi() -> list:
    """Wi-Fi names this laptop accepts remotes on; empty = any Wi-Fi (the default)."""
    try:
        w = json.loads(CONFIG_FILE.read_text()).get("wifi", [])
        return [str(x) for x in w] if isinstance(w, list) else []
    except (OSError, ValueError):
        return []


# ---- config -----------------------------------------------------------------
def load_config(new_key: bool = False) -> dict:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    cfg = {}
    if CONFIG_FILE.exists() and not new_key:
        try:
            cfg = json.loads(CONFIG_FILE.read_text())
        except (OSError, ValueError):
            cfg = {}
    if not cfg.get("channel") or not cfg.get("key"):
        cfg = {"channel": secrets.token_hex(12), "key": b64u(secrets.token_bytes(32))}
        CONFIG_FILE.write_text(json.dumps(cfg, indent=2))
    restrict_to_me(CONFIG_FILE)
    return cfg


def restrict_to_me(path: Path):
    """The pairing key is a password: only this Windows user (and the system) may read it."""
    try:
        import subprocess
        user = os.environ.get("USERNAME")
        if user and os.name == "nt":
            subprocess.run(["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:F", "SYSTEM:F"],
                           capture_output=True, timeout=10, creationflags=0x08000000)
    except Exception:
        log.warning("Could not restrict access to %s", path.name)


def pairing_link(cfg: dict) -> str:
    return f"{SITE_URL}/#{cfg['channel']}.{cfg['key']}"


# ---- input ------------------------------------------------------------------
mouse = MouseController()  # clicks
kb = KeyboardController()
mover = Mover()  # cursor movement and scrolling


def tap(key):
    kb.press(key)
    kb.release(key)


def foreground_window_title() -> str:
    """Title of the window that has keyboard focus (where typed text goes)."""
    try:
        import ctypes

        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        buf = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(hwnd, buf, 256)
        return buf.value[:80]
    except Exception:
        return ""


def handle(msg: dict):
    t = msg.get("t")
    if t == "mmode":  # game mouse on/off (Settings): relative movement games can read
        mover.flush()
        mover.raw = bool(msg.get("raw"))
        return
    if t == "m":  # relative move (relay, or a page without the fast lane)
        mover.move(int(msg.get("x", 0)), int(msg.get("y", 0)))
        return
    if t == "s":  # scroll, wheel notches
        mover.scroll(float(msg.get("y", 0)), float(msg.get("x", 0)))
        return
    mover.flush()  # clicks and keys land where the cursor was meant to be
    if t == "c":  # click
        btn = Button.right if msg.get("b") == "r" else Button.left
        mouse.click(btn, max(1, min(int(msg.get("n", 1)), 3)))
    elif t == "d":
        mouse.press(Button.left)
    elif t == "u":
        mouse.release(Button.left)
    elif t == "k":
        name = msg.get("k")
        if name in KEYS:
            tap(KEYS[name])
        elif name in COMBOS:
            mods, key = COMBOS[name]
            for m in mods:
                kb.press(m)
            tap(key)
            for m in reversed(mods):
                kb.release(m)
    elif t == "txt":
        text = str(msg.get("v", ""))[:500]
        if text:
            kb.type(text)


# ---- relay ------------------------------------------------------------------
class Agent:
    TAB_REFRESH = 15  # seconds before a browser's tab list is re-read even if its title is the same

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.notify_on = cfg.get("notify", True)  # Windows notifications for things from the phone
        self.rx_batch = []        # names of files received in a row (one notification for the lot)
        self.rx_batch_timer = None
        self.channel = cfg["channel"]
        self.aad = self.channel.encode()
        self.aes = AESGCM(unb64u(cfg["key"]))
        self.cmd_topic = f"phoneremote/{self.channel}/c"
        self.status_topic = f"phoneremote/{self.channel}/s"
        self.seen = {}  # nonce -> time, to drop replayed messages
        # The nonce list lives in memory, so after a restart it is empty. Refuse anything stamped
        # before this start (minus a little slack for phone clocks) so old captures can't be replayed.
        self.started_ms = time.time() * 1000 - START_SLACK_MS
        self.flood = [0.0, 0]  # [second, messages seen in it]: caps work an attacker can force
        self.last_reject = {}
        self.last_ping_log = 0.0
        self.host = socket.gethostname()
        self.loop = None
        self.locked = False  # lock screen showing: the phone pauses the touchpad
        self.peers = {}  # session id -> RTCPeerConnection
        self.link_fails = []  # when recent direct-link attempts failed (cleared by a success)
        self.lock = None      # the single-instance socket, released before a self-restart
        # Open-apps work blocks (UI Automation is COM), so it gets its own thread
        self.apps_pool = ThreadPoolExecutor(1, thread_name_prefix="apps", initializer=self._apps_init)
        self.bright_pool = ThreadPoolExecutor(1, thread_name_prefix="bright")  # monitors answer slowly (DDC/CI)
        self.bright_want = {}  # screen id -> the newest value asked for (a dragged slider sends many)
        self.bright_busy = False
        self.find_saved = None  # volume and mute before Find my laptop turned them up
        self.find_timer = None
        self.exe_paths = {}  # exe name -> full path, for icons
        self.tab_cache = {}  # browser window -> (title, when read, tabs)
        self.lanes = {}  # fast-lane id -> pointer.Lane
        self.power_timer = None  # pending sleep-timer call (asyncio TimerHandle)
        self.timer_info = None   # {"a": action, "at": laptop time in ms} while one is set
        self.keep_awake = power.KeepAwake()
        self.awake_info = None   # {"at": laptop time in ms} while staying awake
        self.awake_handle = None  # pending end of it (asyncio TimerHandle)
        # Push updates: phones subscribe to "apps" / "np" while that tab is open,
        # and get a message only when something changed.
        self.subs = {"apps": {}, "np": {}}  # topic -> {phone key: (reply, expires at)}
        self.last_sent = {}                 # topic -> fingerprint of what was last pushed
        self.kicked = set()                 # topics with a refresh already scheduled
        self.np_last = None                 # (track/state/volume, position, when): to spot seeking
        self.win_watcher = winapps.WindowWatcher(lambda: self.loop.call_soon_threadsafe(self.kick, "apps"))
        self.media_watcher = media.MediaWatcher(lambda: self.loop.call_soon_threadsafe(self.kick, "np"))
        self.gamepad = Gamepad(log)
        # Screen preview frames are made in a separate process (screen.Worker); this one
        # thread just waits for it, so touches and clicks never wait behind a screenshot
        self.screen_pool = ThreadPoolExecutor(1, thread_name_prefix="screen")
        self.screens = screen.Worker(log)
        self.fan_pool = ThreadPoolExecutor(1, thread_name_prefix="fan")  # one fan change at a time

        self.client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id="pr-agent-" + secrets.token_hex(6),
        )
        self.client.tls_set()
        self.client.reconnect_delay_set(min_delay=1, max_delay=30)
        self.client.on_connect = self.on_connect
        self.client.on_disconnect = self.on_disconnect
        self.client.on_message = self.on_message

    def seal(self, obj: dict) -> bytes:
        nonce = secrets.token_bytes(12)
        return nonce + self.aes.encrypt(nonce, json.dumps(obj).encode(), self.aad)

    def reject(self, reason: str):
        """Log why a message was dropped, at most once per reason every 10 s."""
        now = time.time()
        if now - self.last_reject.get(reason, 0) > 10:
            self.last_reject[reason] = now
            log.warning("Dropped a message: %s", reason)

    def open(self, payload: bytes):
        if len(payload) < 12 + 16:
            self.reject("too short")
            return None
        nonce = payload[:12]
        try:
            msg = json.loads(self.aes.decrypt(nonce, payload[12:], self.aad))
        except (InvalidTag, ValueError):
            self.reject("could not decrypt (link from an old or different key?)")
            return None
        now = time.time() * 1000
        if nonce in self.seen:
            self.reject("duplicate (replayed)")
            return None
        # Pings are harmless, so they skip the clock check: the pong carries
        # this laptop's time, which lets the page correct a phone clock that is off.
        skew = now - float(msg.get("ts", 0))
        if msg.get("t") != "ping" and float(msg.get("ts", 0)) < self.started_ms:
            self.reject("sent before the agent started (possible replay)")
            return None
        if msg.get("t") != "ping" and abs(skew) > MAX_AGE_MS:
            self.reject(f"timestamp off by {skew / 1000:.0f} s (phone clock wrong?)")
            return None
        self.seen[nonce] = now
        if len(self.seen) > 20000:
            self.seen = {n: t for n, t in self.seen.items() if now - t < MAX_AGE_MS}
        return msg

    def status(self, online: bool) -> bytes:
        return self.seal({"ts": int(time.time() * 1000), "online": online, "host": self.host, "locked": self.locked})

    def reply_relay(self, obj: dict):
        obj.update(ts=int(time.time() * 1000), online=True, host=self.host, locked=self.locked)
        self.client.publish(self.status_topic, self.seal(obj), qos=0)

    # -- relay callbacks (these run on paho's thread; hand work to the asyncio loop)
    def on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            log.warning("Relay refused connection: %s", reason_code)
            return
        log.info("Connected to relay")
        client.subscribe(self.cmd_topic, qos=0)
        client.publish(self.status_topic, self.status(True), qos=1, retain=True)

    def on_disconnect(self, client, userdata, flags, reason_code, properties):
        log.info("Disconnected from relay (%s), retrying", reason_code)

    def on_message(self, client, userdata, message):
        sec = int(time.time())
        if self.flood[0] != sec:
            self.flood = [sec, 0]
        self.flood[1] += 1
        if self.flood[1] > MAX_MSGS_PER_SEC:  # before decrypting: junk on the public relay can't eat the CPU
            self.reject("too many messages per second")
            return
        msg = self.open(message.payload)
        if msg is None:
            return
        t = msg.get("t")
        if t == "offer":
            fut = asyncio.run_coroutine_threadsafe(self.answer(msg), self.loop)
            fut.add_done_callback(
                lambda f: f.exception() and log.error("Direct link setup failed", exc_info=f.exception()))
        elif t in RELAY_ALLOWED:
            self.loop.call_soon_threadsafe(self.dispatch, msg, None)
        else:  # Wi-Fi only: the relay never carries a click, key, file or power command
            self.reject(f"'{t}' came through the internet relay (only allowed on the Wi-Fi link)")

    # -- commands, from the relay (reply=None) or a direct link (reply=channel)
    def dispatch(self, msg: dict, channel):
        def reply(obj):
            if channel is not None:
                if channel.readyState == "open":
                    channel.send(json.dumps(obj))
            else:
                self.reply_relay(obj)

        t = msg.get("t")
        via = "direct" if channel is not None else "relay"
        if t == "ping":
            now = time.time()
            if now - self.last_ping_log > 60:  # show remotes in the log, once a minute
                self.last_ping_log = now
                log.info("Remote connected via %s (%s)", via, msg.get("ua", "?"))
            reply({"pong": msg.get("id"), "ts": int(now * 1000), "locked": self.locked})
            return
        if t == "sub":  # the phone opened (or left) the Apps or Media tab
            self.subscribe(str(msg.get("topic", "")), bool(msg.get("on")), reply,
                           id(channel) if channel is not None else "relay")
            return
        if t in SHARE_COMMANDS:
            asyncio.ensure_future(self.share_command(msg, reply, via))
            return
        if t == "power":
            self.power_command(str(msg.get("a", "")), reply, via)
            return
        if t == "timer":
            self.timer_command(msg, reply, via)
            return
        if t == "awake":
            self.awake_command(msg, reply, via)
            return
        if t == "fan":
            asyncio.ensure_future(self.fan_command(msg, reply, via))
            return
        if t in APPS_COMMANDS:
            if t in ("focus", "tab", "closewin", "closetab"):
                log.info("Command %s via %s", t, via)
            asyncio.ensure_future(self.apps_command(msg, reply))
            return
        if self.locked and t in INPUT_COMMANDS:
            if t == "txt":  # say so, instead of "typed" into a window that isn't there
                reply({"locked": True, "typedErr": msg.get("id")})
            return
        if t not in ("m", "s"):  # moves and scrolls are too frequent to log
            log.info("Command %s via %s", t if t != "k" else f"key {msg.get('k')}", via)
        # Clicks carry the fast lane's latest totals, in case that packet was lost
        mv = msg.get("mv")
        if isinstance(mv, list) and len(mv) == 5:
            try:
                self.lane(str(mv[0])).apply(*(int(v) for v in mv[1:]))
            except (TypeError, ValueError):
                pass
        try:
            handle(msg)
        except Exception:
            log.exception("Ignored bad command")
            return
        if t == "txt":
            # Tell the page the text was typed, and into which window
            window = foreground_window_title()
            log.info("Typed %d characters into %r", len(str(msg.get("v", ""))), window)
            reply({"typed": msg.get("id"), "window": window})

    # -- open apps and browser tabs
    def _apps_init(self):
        try:
            self._uia = winapps.com_init()  # keep the COM initializer alive on this thread
        except Exception:
            log.exception("UI Automation unavailable; browser tabs won't be listed")
            self._uia = None

    def _apps_work(self, msg: dict) -> dict:  # runs on the apps thread
        t = msg["t"]
        if t == "wins":
            wins = winapps.list_windows()
            now = time.monotonic()
            live = set()
            for w in wins:
                self.exe_paths[w["exe"]] = w.pop("path")
                if w["browser"] and self._uia is not None:
                    live.add(w["id"])
                    # Reading tabs is the slow part (~150 ms a browser). A browser's
                    # title changes when you switch or open tabs, so re-read only then,
                    # or after TAB_REFRESH seconds (catches tabs closed in the background).
                    cached = self.tab_cache.get(w["id"])
                    if cached and cached[0] == w["title"] and now - cached[1] < self.TAB_REFRESH:
                        w["tabs"] = cached[2]
                        continue
                    try:
                        w["tabs"] = winapps.browser_tabs(w["id"])
                        self.tab_cache[w["id"]] = (w["title"], now, w["tabs"])
                    except Exception:
                        log.exception("Could not read tabs")
            for gone in set(self.tab_cache) - live:  # forget closed windows
                del self.tab_cache[gone]
            return {"wins": wins}
        if t in ("tab", "closetab"):  # this browser's tabs are about to change
            self.tab_cache.pop(int(msg.get("win", 0)), None)
        if t == "focus":
            return {"focused": msg.get("id"), "ok": winapps.focus(int(msg["id"]))}
        if t == "tab":
            ok = self._uia is not None and winapps.select_tab(
                int(msg["win"]), int(msg.get("i", -1)), str(msg.get("title", "")))
            return {"tabbed": msg.get("title"), "ok": bool(ok)}
        if t == "closewin":
            return {"closed": msg.get("id"), "ok": winapps.close_window(int(msg["id"]))}
        if t == "closetab":
            ok = self._uia is not None and winapps.close_tab(
                int(msg["win"]), int(msg.get("i", -1)), str(msg.get("title", "")))
            return {"closed": msg.get("title"), "ok": bool(ok)}
        if t == "taburl":  # the address of a browser window's current tab (to pin it as a shortcut)
            return {"taburl": winapps.active_url(int(msg["win"])) if self._uia is not None else "", "win": msg.get("win")}
        if t == "icon":
            exe = str(msg.get("exe", ""))
            png = winapps.icon_png(self.exe_paths.get(exe, ""))
            return {"icon": exe, "png": base64.b64encode(png).decode() if png else ""}
        return {}

    async def apps_command(self, msg: dict, reply):
        try:
            result = await self.loop.run_in_executor(self.apps_pool, self._apps_work, msg)
        except Exception:
            log.exception("Open-apps command failed")
            result = {"appsError": "Couldn't read the laptop's open apps."}
        reply(result)

    # -- laptop power (lock, sleep, hibernate, sign out, restart, shut down)
    def power_command(self, action: str, reply, via: str):
        err = power.check(action)
        if err:
            reply({"power": action, "ok": False, "err": err})
            return
        log.info("Power: %s (from the phone via %s)", action, via)
        reply({"power": action, "ok": True})

        def go():  # a moment later, so the reply reaches the phone first
            try:
                e = power.run(action)
                if e:
                    log.warning("Power %s failed: %s", action, e)
                    reply({"power": action, "ok": False, "err": e})
            except Exception:
                log.exception("Power %s failed", action)
                reply({"power": action, "ok": False, "err": "Something went wrong on the laptop."})
        self.loop.call_later(1.0, go)

    # -- sleep timer: a power action after some minutes. It runs here on the laptop,
    #    so the phone can be closed. {t:'timer'} asks, {a, min} sets, {cancel} cancels.
    TIMER_ACTIONS = ("sleep", "hibernate", "shutdown")

    def timer_command(self, msg: dict, reply, via: str):
        if msg.get("cancel"):
            if self.power_timer is not None:
                self.power_timer.cancel()
                log.info("Sleep timer cancelled (via %s)", via)
            self.power_timer = self.timer_info = None
        elif msg.get("a"):
            action, minutes = str(msg["a"]), float(msg.get("min", 0))
            err = power.check(action) if action in self.TIMER_ACTIONS else "Unknown action."
            if not err and not 1 <= minutes <= 600:
                err = "Pick between 1 minute and 10 hours."
            if err:
                reply({"timer": self.timer_info, "err": err})
                return
            if self.power_timer is not None:
                self.power_timer.cancel()
            self.timer_info = {"a": action, "at": int((time.time() + minutes * 60) * 1000)}
            self.power_timer = self.loop.call_later(minutes * 60, self._timer_fire, action)
            log.info("Sleep timer: %s in %g min (via %s)", action, minutes, via)
        reply({"timer": self.timer_info})

    # -- stay awake: keep Windows from sleeping by itself for some minutes. It runs here on the
    #    laptop, so the phone can be closed. {t:'awake'} asks, {min} starts, {cancel} stops.
    AWAKE_MIN, AWAKE_MAX = 1, 1440  # one minute to 24 hours
    AWAKE_LOW_BATTERY = 20          # unplugged and at or below this percent: stop by itself

    def awake_command(self, msg: dict, reply, via: str):
        err = None
        if msg.get("cancel"):
            self.awake_stop(f"cancelled via {via}")
        elif msg.get("min") is not None:
            try:
                minutes = float(msg["min"])
            except (TypeError, ValueError):
                minutes = 0
            low = power.low_battery(self.AWAKE_LOW_BATTERY)
            if not self.AWAKE_MIN <= minutes <= self.AWAKE_MAX:
                err = "Pick between 1 minute and 24 hours."
            elif low is not None:
                err = f"Battery is at {low}% and not charging. Plug in first."
            else:
                self.awake_stop("restarted")
                self.keep_awake.start()
                self.awake_info = {"at": int((time.time() + minutes * 60) * 1000)}
                self.awake_handle = self.loop.call_later(minutes * 60, self.awake_stop, "time is up")
                log.info("Stay awake for %g min (via %s)", minutes, via)
        out = {"awake": self.awake_info}
        if err:
            out["err"] = err
        reply(out)

    def awake_stop(self, why: str, notify: str = ""):
        if self.awake_handle is not None:
            self.awake_handle.cancel()
        was = self.awake_info is not None
        self.awake_handle = self.awake_info = None
        self.keep_awake.stop()
        if was:
            log.info("Stay awake ended (%s)", why)
            if notify:
                self.reply_relay({"awake": None, "awakeNote": notify})

    # -- fan mode (ASUS Whisper / Standard / Performance). {t:'fan'} asks, {mode} changes it.
    async def fan_command(self, msg: dict, reply, via: str):
        mode = str(msg.get("mode") or "status")
        if mode != "status":
            log.info("Fan mode: %s (via %s)", mode, via)
        try:
            s = await self.loop.run_in_executor(self.fan_pool, fan.run, mode)
        except Exception:
            log.exception("Fan command failed")
            s = {"err": "Something went wrong on the laptop."}
        if s.get("err"):
            log.warning("Fan %s: %s", mode, s["err"])
        reply({"fan": {"mode": s.get("mode"), "tempC": s.get("tempC")} if s.get("mode") else None,
               **({"err": s["err"]} if s.get("err") else {})})

    def _timer_fire(self, action: str):
        self.power_timer = self.timer_info = None
        log.info("Sleep timer: %s now", action)
        try:
            err = power.run(action)
            if err:
                log.warning("Sleep timer %s failed: %s", action, err)
        except Exception:
            log.exception("Sleep timer %s failed", action)

    def _mixer_out(self, apps: list) -> list:
        """Remember each app's program file (for its icon) and don't send paths to the phone."""
        for a in apps:
            path = a.pop("path", "")
            if path:
                self.exe_paths[a["exe"]] = path
        return apps

    # -- sharing and media (Share tab, Media tab)
    async def share_command(self, msg: dict, reply, via: str):
        t = msg["t"]
        run = lambda fn, *a: self.loop.run_in_executor(self.apps_pool, fn, *a)  # COM-ready thread
        try:
            if t == "notify":  # the phone's switch: Windows notifications on or off (kept in config.json)
                if "on" in msg:
                    self.notify_on = bool(msg["on"])
                    self.cfg["notify"] = self.notify_on
                    try:
                        CONFIG_FILE.write_text(json.dumps(self.cfg, indent=2))
                    except OSError:
                        pass
                reply({"notify": self.notify_on})
            elif t == "open":
                ok = share.open_url(str(msg.get("url", "")))
                log.info("Opened a link from the phone via %s" if ok else "Refused a link (not http/https) via %s", via)
                reply({"opened": ok})
            elif t == "clip":
                text = str(msg.get("text", ""))[:share.MAX_CLIP]
                ok = await run(share.set_clipboard, text)
                log.info("Put %d characters on the clipboard via %s", len(text), via)
                reply({"clipped": ok})
                if ok:  # the text itself isn't shown: it may be a password
                    self.toast("Copied from your phone", f"{len(text):,} characters are on the clipboard. Press Ctrl+V to paste.", tag="clip")
            elif t == "getclip":
                text = await run(share.get_clipboard)
                out = {"clip": text}
                if not text:  # no text: maybe a picture (screenshot, copied image or image file)
                    self.clip_img = await run(share.clipboard_image)
                    if self.clip_img:
                        data, mime, name = self.clip_img
                        out["clipImg"] = {"name": name, "type": mime, "size": len(data)}
                reply(out)
            elif t == "getclipimg":
                # The clipboard image in pieces (works over the direct link and over the relay).
                # The relay can lose pieces: the phone then asks again for just the missing ones.
                part = 48 * 1024
                sent = getattr(self, "clip_send", None)
                again = isinstance(msg.get("parts"), list) and sent and sent["id"] == msg.get("id") \
                    and time.monotonic() - sent["at"] < 300
                if not again:
                    img = getattr(self, "clip_img", None) or await run(share.clipboard_image)
                    self.clip_img = None
                    if not img:
                        reply({"clipImgErr": "The laptop's clipboard no longer holds an image."})
                        return
                    data, mime, name = img
                    sent = self.clip_send = {"id": secrets.token_hex(4), "data": data, "type": mime, "name": name,
                                             "n": max(1, -(-len(data) // part)), "at": time.monotonic()}
                    log.info("Sending the clipboard image to the phone (%d KB) via %s", len(data) // 1024, via)
                n = sent["n"]
                which = [i for i in msg["parts"][:400] if isinstance(i, int) and 0 <= i < n] if again else range(n)
                for i in which:
                    reply({"clipImgPart": sent["id"], "i": i, "n": n, "name": sent["name"], "type": sent["type"],
                           "data": base64.b64encode(sent["data"][i * part:(i + 1) * part]).decode()})
                    await asyncio.sleep(0 if via == "direct" else 0.05)
            elif t == "np":
                try:
                    np = await asyncio.wait_for(media.now_playing(), 3)
                except Exception:
                    np = {}
                reply({"np": np, **(await run(media.get_volume))})
            elif t == "art":
                data = media.artwork(str(msg.get("id", "")))
                reply({"artid": msg.get("id"), "data": base64.b64encode(data).decode() if data else ""})
            elif t == "setvol":
                reply(await run(media.set_volume, float(msg.get("v", 0))))
            elif t == "reveal":
                reply({"revealed": share.reveal(str(msg.get("path", "")))})
            elif t == "mixer":  # per-app volumes
                reply({"mixer": self._mixer_out(await run(media.mixer))})
            elif t == "appvol":
                vol = msg.get("v")
                muted = msg.get("muted")
                reply({"mixer": self._mixer_out(await run(media.set_app_volume, str(msg.get("exe", "")),
                                          None if vol is None else float(vol), None if muted is None else bool(muted)))})
            elif t == "seek":
                ok = await asyncio.wait_for(media.seek(float(msg.get("pos", 0))), 3)
                reply({"seeked": ok})
                self.last_sent.pop("np", None)
                self.kick("np")  # show the new position right away
            elif t == "status":
                reply({"stat": await run(power.laptop_status)})
            elif t == "find":  # Find my laptop: volume up, unmuted, a loud alarm for up to a minute
                if msg.get("on"):
                    if self.find_saved is None:
                        self.find_saved = await run(media.get_volume)
                    await run(media.set_volume, 100)
                    findme.play(DATA_DIR)
                    if self.find_timer:
                        self.find_timer.cancel()
                    self.find_timer = self.loop.call_later(60, lambda: asyncio.ensure_future(self.find_stop()))
                    log.info("Find my laptop: playing the alarm")
                    self.toast("Your phone is looking for this laptop", "Tap Stop on your phone. It stops by itself after a minute.", tag="find")
                    reply({"find": True})
                else:
                    await self.find_stop()
                    reply({"find": False})
            elif t == "sapps":  # the Start menu's apps, for adding shortcuts
                reply({"sapps": await self.loop.run_in_executor(None, launcher.start_apps, bool(msg.get("fresh")))})
            elif t == "launch":  # open a Start menu app (only ids from that list)
                ok = await self.loop.run_in_executor(None, launcher.launch, str(msg.get("id", ""))[:400])
                log.info("Launch %s: %s", str(msg.get("name", ""))[:60] or "app", "opened" if ok else "refused")
                reply({"launched": msg.get("id"), "ok": ok})
            elif t == "ls":  # laptop files: one folder inside Downloads, Desktop, Documents, Pictures or Videos
                try:
                    out = await run(laptopfiles.listing, str(msg.get("root", "downloads")), str(msg.get("path", "")))
                except (ValueError, OSError) as e:
                    out = {"root": msg.get("root"), "path": msg.get("path", ""), "err": str(e)[:200] or "Couldn't open that folder."}
                reply({"files": out})
            elif t == "bright":  # screen brightness: list the screens, or set one
                if "id" not in msg:
                    reply({"bright": {"list": await self.loop.run_in_executor(self.bright_pool, brightness.displays)}})
                    return
                self.bright_want[str(msg["id"])[:80]] = msg.get("v", 0)
                if self.bright_busy:
                    return  # the running loop below picks up the newest value
                self.bright_busy = True
                try:
                    while self.bright_want:
                        did, v = self.bright_want.popitem()
                        res = await self.loop.run_in_executor(self.bright_pool, brightness.set_brightness, did, v)
                        if "err" in res:
                            log.info("Brightness %s: %s", did, res["err"])
                        reply({"bright": {"set": res}})
                finally:
                    self.bright_busy = False
        except Exception:
            log.exception("Share/media command %s failed", t)
            reply({"shareError": t})

    # -- bulk lane: a reliable data channel for big things (files from the phone,
    #    screen preview frames to it), so they never hold up clicks and keys
    # -- Windows notifications for things that arrived from the phone
    def toast(self, title: str, body: str, folder: str = "", tag: str = ""):
        if self.notify_on:
            notify.show(title, body, folder, tag)

    def file_arrived(self, path):
        """Files often come in a batch: one notification once they stop arriving for 2 s."""
        self.rx_batch.append(path.name)
        if self.rx_batch_timer is not None:
            self.rx_batch_timer.cancel()
        self.rx_batch_timer = self.loop.call_later(2.0, self._files_done)

    def _files_done(self):
        names, self.rx_batch, self.rx_batch_timer = self.rx_batch, [], None
        if not names:
            return
        photo = all(n.lower().rsplit(".", 1)[-1] in ("jpg", "jpeg", "png", "heic", "heif", "webp", "gif") for n in names)
        what = ("Photo" if photo else "File") if len(names) == 1 else f"{len(names)} {'photos' if photo else 'files'}"
        body = (names[0] if len(names) == 1 else ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else ""))
        self.toast(f"{what} from your phone", f"{body}\nSaved in Downloads › Phone Remote.", folder=str(share.DOWNLOADS), tag="files")

    async def find_stop(self):
        if self.find_timer:
            self.find_timer.cancel()
            self.find_timer = None
        findme.stop()
        saved, self.find_saved = self.find_saved, None
        if saved:  # put the volume and mute back as they were
            await self.loop.run_in_executor(self.apps_pool, media.set_volume, saved.get("vol", 50))
            if saved.get("muted"):
                await self.loop.run_in_executor(self.apps_pool, media.set_mute, True)
            log.info("Find my laptop: stopped")

    def bulk_lane(self, channel):
        rx = share.Receiver(log)
        sk = f"{id(channel):x}"  # this phone's preview state in the screen process
        stop_get = set()  # downloads the phone cancelled

        async def send_file(fid, root, rel):
            """A laptop file to the phone: a header, the bytes in 60 KB pieces, then an end mark."""
            try:
                p = laptopfiles.resolve(root, rel)
                if not p.is_file():
                    raise ValueError("That file isn't there any more.")
                size = p.stat().st_size
                send({"t": "gs", "id": fid, "name": p.name, "size": size})
                with open(p, "rb") as f:
                    while True:
                        if fid in stop_get:
                            stop_get.discard(fid)
                            return
                        chunk = f.read(60 * 1024)  # under 64 KB: every browser takes a message this size
                        if not chunk:
                            break
                        while channel.readyState == "open" and channel.bufferedAmount > 4 * 1024 * 1024:
                            await asyncio.sleep(0.005)  # let the phone catch up
                        if channel.readyState != "open":
                            return
                        channel.send(chunk)
                send({"t": "ge", "id": fid})
                log.info("Sent %s to the phone (%d KB)", p.name, size // 1024)
            except Exception as e:
                log.warning("Sending a file to the phone failed: %s", e)
                send({"t": "gerr", "id": fid, "err": str(e)[:200] if isinstance(e, (ValueError, OSError)) else "Couldn't read that file."})

        def send(obj):
            if channel.readyState == "open":
                channel.send(obj if isinstance(obj, bytes) else json.dumps(obj))

        async def clip_image(fid, path):
            """Put a received image on the clipboard in a worker thread: converting it and
            waiting for a busy clipboard must not hold up touches and clicks."""
            def work():
                try:
                    data = path.read_bytes()
                    return share.set_clipboard_image(data), len(data)
                finally:
                    path.unlink(missing_ok=True)
            try:
                ok, size = await self.loop.run_in_executor(None, work)
                if not ok:
                    raise IOError("Couldn't reach the laptop's clipboard. Another app is using it; try again.")
            except Exception as e:
                log.warning("Clipboard image failed: %s", e)
                send({"t": "ferr", "id": fid, "err": str(e)[:200] if isinstance(e, (OSError, ValueError)) else "Couldn't put the image on the clipboard."})
                return
            log.info("Put an image on the clipboard (%d KB)", size // 1024)
            send({"t": "fd", "id": fid, "clipped": True})
            self.toast("Image from your phone", "It's on the clipboard. Press Ctrl+V to paste.", tag="clip")

        screens = {"sent": None}  # the screen list the phone was last told about

        async def shot(req):
            try:
                head, img = await self.loop.run_in_executor(self.screen_pool, self.screens.call, req)
                names = head.get("mons", [])
                if req["fresh"] or names != screens["sent"]:  # tell the phone which screens there are, to pick one
                    screens["sent"] = names
                    send({"t": "mons", "list": names})
                send(img if img else {"t": "same"})  # nothing changed: no image to send
            except Exception:
                log.exception("Screen preview frame failed")
                send({"t": "shotError"})

        @channel.on("message")
        def on_bulk(data):
            if isinstance(data, bytes):
                try:
                    got = rx.chunk(data)
                except IOError as e:
                    log.warning("File receive stopped: %s", e)
                    send({"t": "ferr", "err": str(e)[:200]})
                    return
                if got >= 0 and got // 1_000_000 != (got - len(data)) // 1_000_000:
                    send({"t": "fp", "id": rx.cur["id"], "got": got})  # progress every MB
                return
            try:
                m = json.loads(data)
            except ValueError:
                return
            t = m.get("t")
            try:
                if t == "fs":
                    clip = bool(m.get("clip"))
                    if clip and int(m.get("size", 0)) > 50_000_000:
                        raise ValueError("That image is too big for the clipboard (over 50 MB).")
                    rx.start(str(m["id"]), str(m.get("name", "image" if clip else "file")), int(m.get("size", 0)), clip)
                    send({"t": "fok", "id": m["id"]})
                elif t == "fe":
                    clip = bool(rx.cur and rx.cur.get("clip"))
                    path = rx.finish(str(m["id"]))
                    if path and clip:  # an image for the clipboard: put it there, don't keep the file
                        asyncio.ensure_future(clip_image(str(m["id"]), path))
                    elif path:
                        send({"t": "fd", "id": m["id"], "name": path.name, "path": str(path)})
                        self.file_arrived(path)
                elif t == "fx":
                    rx.abort()
                elif t == "shot":  # f: "webp" from newer phones (about half the size of JPEG)
                    asyncio.ensure_future(shot({"op": "frame", "k": sk, "w": int(m.get("w", 720)), "z": float(m.get("z", 1)),
                                                "m": int(m.get("m", -1)), "fresh": bool(m.get("fresh")),
                                                "f": "webp" if m.get("f") == "webp" else "jpeg"}))
                elif t == "get":  # the phone wants a laptop file
                    asyncio.ensure_future(send_file(str(m.get("id", ""))[:40], str(m.get("root", "")), str(m.get("path", ""))))
                elif t == "gx":
                    stop_get.add(str(m.get("id", ""))[:40])
                elif t == "point":  # tapped on the screen preview: put the cursor there
                    mover.flush()
                    fx, fy, click = float(m.get("x", 0)), float(m.get("y", 0)), bool(m.get("click"))
                    self.loop.run_in_executor(self.screen_pool, self.screens.call,
                                              {"op": "point", "k": sk, "x": fx, "y": fy, "click": click})
            except Exception as e:
                log.exception("File receive failed")
                rx.abort()
                send({"t": "ferr", "id": m.get("id"), "err": str(e)[:200]})

        @channel.on("close")
        def on_close():
            rx.abort()  # a half-received file is deleted, not left behind
            self.loop.run_in_executor(self.screen_pool, self.screens.call, {"op": "drop", "k": sk})

    # -- fast lane: a second, unordered data channel that never waits for or resends
    #    lost packets. It only carries pointer totals (see pointer.Lane).
    def lane(self, key: str) -> Lane:
        lane = self.lanes.get(key)
        if lane is None:
            if len(self.lanes) > 8:
                self.lanes.pop(next(iter(self.lanes)))
            lane = self.lanes[key] = Lane(mover)
        return lane

    def fast_lane(self, channel):
        state = {"sent": 0.0, "gp": None, "gp_err": None}

        def stats(lane):
            now = time.monotonic()
            if now - state["sent"] >= 1 and channel.readyState == "open":
                state["sent"] = now
                channel.send(json.dumps({"t": "ms", "got": lane.received, "lost": lane.lost, "late": lane.late}))

        def gamepad_status(kind):
            err = self.gamepad.available(kind)
            if channel.readyState == "open":
                channel.send(json.dumps({"t": "gp", "ok": err is None, "err": err, "ty": self.gamepad.kind}))
            return err

        @channel.on("message")
        def on_move(data):
            try:
                m = json.loads(data)
                t = m.get("t")
                if t == "G":  # game controller state
                    key = str(m.get("k", ""))
                    if state.get("gp") != key:  # first state from this phone: say if it works
                        state["gp"] = key
                        state["gp_err"] = gamepad_status(m.get("ty"))
                        log.info("Game mode started (%s)", "controller ready" if not state["gp_err"] else state["gp_err"])
                    if not state["gp_err"]:
                        self.gamepad.apply(key, m)
                    return
                if t == "gpq":  # page asks whether the controller can work
                    state["gp_err"] = gamepad_status(m.get("ty"))
                    return
                if t != "M":
                    return
                lane = self.lane(str(m["k"]))
                lane.apply(int(m["n"]), int(m["x"]), int(m["y"]), int(m.get("s", 0)))
                stats(lane)
            except (ValueError, KeyError, TypeError):
                pass
            except Exception:
                log.exception("Game controller update failed")

        @channel.on("close")
        def on_close():
            self.gamepad.release()

        @channel.on("open")
        def hello():
            channel.send(json.dumps({"t": "fast", "v": 1}))

        if channel.readyState == "open":
            hello()

    # -- direct link: WebRTC data channel, set up through the encrypted relay
    @staticmethod
    def offer_from_this_laptop(sdp: str) -> bool:
        """True when the offer lists one of this laptop's own addresses (phones send .local names)."""
        try:
            from aioice import ice
            mine = set(ice.get_host_addresses(use_ipv4=True, use_ipv6=True))
        except Exception:
            return False
        for line in sdp.splitlines():
            parts = line.split()
            if line.startswith("a=candidate:") and len(parts) > 4 and parts[4] in mine:
                return True
        return False

    def link_failed(self, sid: str):
        now = time.monotonic()
        self.link_fails = [t for t in self.link_fails if now - t < REPAIR_WINDOW] + [now]
        n = len(self.link_fails)
        log.info("Direct link failed (%s): %d in a row", sid[:6], n)
        if n >= REPAIR_AFTER_FAILS:
            self.link_fails.clear()
            self.self_repair(f"{n} direct-link attempts in a row failed")

    def self_repair(self, why: str):
        """Restart this agent (what fixed the stuck state by hand), unless it did so recently."""
        try:
            last = json.loads(REPAIR_FILE.read_text()).get("at", 0)
        except (OSError, ValueError):
            last = 0
        if time.time() - last < REPAIR_MIN_GAP:
            log.warning("Self-repair skipped (%s): already restarted %d s ago", why, time.time() - last)
            return
        try:
            REPAIR_FILE.write_text(json.dumps({"at": time.time(), "why": why}))
        except OSError:
            pass
        log.warning("Self-repair: %s; restarting the agent", why)
        self.loop.call_later(0.5, self.restart_process)

    def restart_process(self):
        """Start a fresh copy of the agent and exit this one."""
        try:
            self.client.disconnect()  # a clean goodbye: the relay won't announce "offline"
        except Exception:
            pass
        if self.lock is not None:
            self.lock.close()  # let the new copy take the single-instance lock
        args = [sys.executable, os.path.abspath(__file__)] + sys.argv[1:]
        base = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        for flags in (base | 0x01000000, base):  # also break away from a job object, if allowed
            try:
                subprocess.Popen(args, creationflags=flags, close_fds=True,
                                 cwd=os.path.dirname(os.path.abspath(__file__)))
                break
            except OSError:
                continue
        else:
            log.error("Self-repair: couldn't start a new copy; carrying on")
            return
        logging.shutdown()
        os._exit(0)

    @staticmethod
    def peer_address(pc):
        """(remote, local) IP of the link's chosen network path, or None if the library hides it."""
        try:
            conn = pc.sctp.transport.transport._connection  # aiortc -> aioice
            pair = next(iter(conn._nominated.values()))
            return pair.remote_addr[0], pair.local_addr[0]
        except Exception:  # the other two safeguards (no STUN, relay can't command) still hold
            log.warning("Couldn't read the direct link's address", exc_info=True)
            return None

    async def answer(self, msg: dict):
        sid = str(msg.get("id", ""))[:32]
        log.info("Direct link requested (%s)", sid[:6])
        old = self.peers.pop(sid, None)
        if old:
            await old.close()
        while len(self.peers) >= 6:  # keep a few devices at most
            # Make room by dropping a link that isn't working (a phone that went
            # away, an attempt that never connected), else the oldest one - never
            # a newer working link, or two devices end up knocking each other off.
            victim = next((k for k, p in self.peers.items() if p.connectionState != "connected"),
                          next(iter(self.peers)))
            await self.peers.pop(victim).close()

        trusted = trusted_wifi()
        if trusted:
            wifi = await self.loop.run_in_executor(None, current_wifi)
            if wifi not in trusted:
                log.warning("Direct link refused (%s): laptop is on %s, not a trusted Wi-Fi",
                            sid[:6], repr(wifi) if wifi else "no Wi-Fi")
                self.reply_relay({"t": "answer", "id": sid, "err": "wifi"})
                return

        R = await self.loop.run_in_executor(None, rtc)  # first time: loads the library off the event loop
        pc = R.RTCPeerConnection(R.RTCConfiguration([]))  # no STUN/TURN: local network only
        self.peers[sid] = pc

        @pc.on("datachannel")
        def on_datachannel(channel):
            if channel.label == "move":
                self.fast_lane(channel)
                return
            if channel.label == "bulk":
                self.bulk_lane(channel)
                return
            log.info("Direct link open (%s)", sid[:6])

            @channel.on("message")
            def on_dc_message(data):
                try:
                    self.dispatch(json.loads(data), channel)
                except ValueError:
                    pass

        def summary(sdp: str) -> str:
            """Kinds of network addresses in an offer/answer, e.g. 'host(mdns) x2, srflx x1'."""
            kinds = {}
            for line in sdp.splitlines():
                if line.startswith("a=candidate:"):
                    parts = line.split()
                    typ = parts[parts.index("typ") + 1] if "typ" in parts else "?"
                    if parts[2].lower() != "udp":
                        typ += "/tcp"
                    elif parts[4].endswith(".local"):
                        typ += "(mdns)"
                    kinds[typ] = kinds.get(typ, 0) + 1
            return ", ".join(f"{k} x{v}" for k, v in kinds.items()) or "none"

        log.info("Direct link offer (%s): %s", sid[:6], summary(msg.get("sdp", "")))
        # This laptop's own browser (the remote opened on the laptop itself) offers its real
        # addresses; its attempts don't say anything about phones, so they never count.
        attempt = {"ok": False, "counted": False, "own": self.offer_from_this_laptop(msg.get("sdp", ""))}

        def outcome(ok: bool):
            if attempt["counted"]:
                return
            attempt["counted"] = True
            if ok:
                self.link_fails.clear()
            elif not attempt["own"]:
                self.link_failed(sid)

        async def give_up():
            await asyncio.sleep(LINK_TIMEOUT)
            if not attempt["ok"] and pc.connectionState not in ("connected", "closed"):
                log.info("Direct link timed out (%s): not connected after %d s", sid[:6], LINK_TIMEOUT)
                outcome(False)
                if self.peers.get(sid) is pc:
                    del self.peers[sid]
                await pc.close()
        asyncio.ensure_future(give_up())

        @pc.on("iceconnectionstatechange")
        async def on_ice():
            log.info("Direct link network check %s (%s)", pc.iceConnectionState, sid[:6])

        @pc.on("connectionstatechange")
        async def on_state():
            if pc.connectionState == "connected":
                where = self.peer_address(pc)
                if where and not is_local_peer(*where):
                    log.warning("Direct link closed (%s): %s is not on this laptop's network", sid[:6], where[0])
                    if self.peers.get(sid) is pc:
                        del self.peers[sid]
                    await pc.close()
                    return
                log.info("Direct link connected (%s) from %s", sid[:6], where[0] if where else "an unknown address")
                attempt["ok"] = True
                outcome(True)
            if pc.connectionState in ("failed", "closed"):
                outcome(attempt["ok"])  # closed before it ever connected: a failed attempt
                log.info("Direct link %s (%s)", pc.connectionState, sid[:6])
                if self.peers.get(sid) is pc:
                    del self.peers[sid]
                await pc.close()

        try:
            await pc.setRemoteDescription(R.RTCSessionDescription(sdp=msg["sdp"], type="offer"))
            await pc.setLocalDescription(await pc.createAnswer())  # waits for ICE gathering
        except Exception:
            log.exception("Could not set up direct link")
            self.peers.pop(sid, None)
            await pc.close()
            return
        log.info("Direct link answer (%s): %s", sid[:6], summary(pc.localDescription.sdp))
        self.reply_relay({"t": "answer", "id": sid, "sdp": pc.localDescription.sdp})

    # -- push updates for the Apps and Media tabs
    SUB_TTL = 60  # seconds a subscription lasts; the phone renews it every 20 s

    def subscribe(self, topic: str, on: bool, reply, key):
        if topic not in self.subs:
            return
        if on:
            self.subs[topic][key] = (reply, time.monotonic() + self.SUB_TTL)
            self.last_sent.pop(topic, None)  # send the current state straight away
            self.kick(topic)
        else:
            self.subs[topic].pop(key, None)
        reply({"sub": topic, "on": on})
        self.watch()

    def live(self, topic: str):
        now, subs = time.monotonic(), self.subs[topic]
        for k in [k for k, (_, until) in subs.items() if until < now]:
            del subs[k]
        return [r for r, _ in subs.values()]

    def watch(self):
        """Run Windows' change watchers only while some phone is looking."""
        if self.live("apps"):
            self.win_watcher.start()
        else:
            self.win_watcher.stop()
        if self.live("np"):
            if self.media_watcher.mgr is None:
                asyncio.ensure_future(self._start_media_watch())
        elif self.media_watcher.mgr is not None:
            self.media_watcher.stop()

    async def _start_media_watch(self):
        try:
            await self.media_watcher.start()
        except Exception:
            log.exception("Media change events unavailable; the 1 s check still runs")

    def kick(self, topic: str):
        """Something may have changed: re-read it shortly (bursts of events become one read)."""
        if topic in self.kicked:
            return
        self.kicked.add(topic)
        self.loop.call_later(0.25, lambda: asyncio.ensure_future(self.refresh(topic)))

    async def refresh(self, topic: str):
        self.kicked.discard(topic)
        if topic == "apps":
            self.win_watcher.seen()  # report the next change again
        subs = self.live(topic)
        if not subs:
            return
        try:
            if topic == "apps":
                state = await self.loop.run_in_executor(self.apps_pool, self._apps_work, {"t": "wins"})
                sig = json.dumps(state, sort_keys=True)
            else:
                try:
                    np = await asyncio.wait_for(media.now_playing(), 3)
                except Exception:
                    np = {}
                state = {"np": np, **(await self.loop.run_in_executor(self.apps_pool, media.get_volume))}
                sig = self._np_sig(state)
        except Exception:
            log.exception("Could not refresh %s", topic)
            return
        if sig == self.last_sent.get(topic):
            return  # nothing new: send nothing
        self.last_sent[topic] = sig
        for reply in subs:
            try:
                reply(state)
            except Exception:
                pass

    def _np_sig(self, state: dict) -> str:
        """Fingerprint of Now playing that ignores the position ticking forward,
        but changes when the track, play/pause or volume changes, or you seek."""
        np = dict(state.get("np") or {})
        pos = np.pop("pos", 0)
        base = json.dumps([np, state.get("vol"), state.get("muted")], sort_keys=True)
        now = time.monotonic()
        if self.np_last and self.np_last[0] == base:
            expected = self.np_last[1] + (now - self.np_last[2] if np.get("state") == "playing" else 0)
            if abs(pos - expected) < 2.5:
                return self.last_sent.get("np", "")  # just time passing
        self.np_last = (base, pos, now)
        return f"{base}|{pos}"

    def check_lock(self):
        """Notice the lock screen coming and going. The phone also learns it from every
        pong (within ~3 s); the retained status below tells a phone that connects later."""
        try:
            locked = session.is_locked()
        except Exception:
            return
        if locked == self.locked:
            return
        self.locked = locked
        mover.flush()
        log.info("Laptop %s", "locked: touchpad and typing paused" if locked else "unlocked")
        if self.client.is_connected():
            self.client.publish(self.status_topic, self.status(True), qos=1, retain=True)

    async def watch_loop(self):
        """Backstops for what Windows doesn't announce: volume and seeking (every
        second, ~3 ms), and tabs closed in the background (every 15 s)."""
        n = 0
        while True:
            await asyncio.sleep(1)
            n += 1
            if self.subs["np"] and self.live("np"):
                self.kick("np")
            if n % 15 == 0 and self.subs["apps"] and self.live("apps"):
                self.kick("apps")
            if n % 5 == 0:
                self.watch()  # stop watchers once subscriptions expire
            self.check_lock()
            if n % 20 == 0 and self.awake_info is not None:  # a flat battery is worse than a sleeping laptop
                low = power.low_battery(self.AWAKE_LOW_BATTERY)
                if low is not None:
                    self.awake_stop(f"battery at {low}%", f"Stay awake stopped: battery is at {low}%.")

    async def run_async(self):
        self.loop = asyncio.get_running_loop()
        asyncio.ensure_future(self.watch_loop())
        # "Offline" notice the relay publishes for us if we vanish
        self.client.will_set(self.status_topic, self.status(False), qos=1, retain=True)
        self.client.connect_async(BROKER_HOST, BROKER_PORT, keepalive=30)
        self.client.loop_start()  # relay runs on its own thread, reconnecting as needed
        # Load the direct-link library ahead of time, off the main loop: the first phone to
        # connect then gets its direct link ~1.5 s sooner.
        self.loop.call_later(4, lambda: self.loop.run_in_executor(None, _preload_rtc))
        # Re-announce "online" regularly. When the agent is restarted, the relay
        # publishes the old copy's "offline" notice up to ~45 s later, overwriting
        # the new copy's "online" one; phones that connect then would think the
        # laptop is off. Repeating the notice keeps that window to a few seconds.
        while True:
            await asyncio.sleep(20)
            if self.client.is_connected():
                self.client.publish(self.status_topic, self.status(True), qos=1, retain=True)

    def run(self):
        asyncio.run(self.run_async())


def single_instance():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", LOCK_PORT))
    except OSError:
        return None
    s.listen(1)
    return s


def setup_logging(console: bool):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    handlers = [RotatingFileHandler(LOG_FILE, maxBytes=200_000, backupCount=1, encoding="utf-8")]
    if console and sys.stdout:
        handlers.append(logging.StreamHandler(sys.stdout))
    logging.basicConfig(level=logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(message)s")
    for noisy in ("aiortc", "aioice", "comtypes"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def register_task() -> int:
    """Replace the start-at-sign-in Run key with a Task Scheduler task that starts the agent at
    sign-in and, if it ever stops (crash, killed), starts it again within a minute: a trigger
    fires every minute, and "do not start a new instance" makes it a no-op while the agent runs.
    It runs hidden, as you, with no admin rights, also on battery."""
    import subprocess
    import tempfile
    from xml.sax.saxutils import escape

    exe = Path(sys.executable)
    exe = exe.with_name("pythonw.exe") if exe.with_name("pythonw.exe").exists() else exe
    script = Path(__file__).resolve()
    user = "\\".join(x for x in (os.environ.get("USERDOMAIN"), os.environ.get("USERNAME")) if x)
    xml = f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Phone Remote: lets your phone control this laptop. Keeps the agent running.</Description></RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>{escape(user)}</UserId>
    </LogonTrigger>
    <TimeTrigger>
      <Enabled>true</Enabled>
      <StartBoundary>2020-01-01T00:00:00</StartBoundary>
      <Repetition><Interval>PT1M</Interval></Repetition>
    </TimeTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author"><UserId>{escape(user)}</UserId><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <AllowHardTerminate>true</AllowHardTerminate>
    <Enabled>true</Enabled>
    <Hidden>true</Hidden>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>4</Priority>
    <RestartOnFailure><Interval>PT1M</Interval><Count>999</Count></RestartOnFailure>
  </Settings>
  <Actions Context="Author">
    <Exec><Command>{escape(str(exe))}</Command><Arguments>"{escape(str(script))}"</Arguments><WorkingDirectory>{escape(str(script.parent))}</WorkingDirectory></Exec>
  </Actions>
</Task>
"""
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "task.xml"
        f.write_text(xml, encoding="utf-16")
        r = subprocess.run(["schtasks", "/create", "/tn", TASK_NAME, "/xml", str(f), "/f"],
                           capture_output=True, text=True, creationflags=0x08000000)
    if r.returncode:
        print("Could not create the Task Scheduler task:", (r.stdout + r.stderr).strip())
    return r.returncode


def remove_task() -> int:
    import subprocess
    r = subprocess.run(["schtasks", "/delete", "/tn", TASK_NAME, "/f"], capture_output=True, text=True,
                       creationflags=0x08000000)
    return r.returncode


def main():
    args = set(sys.argv[1:])
    if "--register-task" in args:
        sys.exit(register_task())
    if "--remove-task" in args:
        sys.exit(remove_task())
    if "--trust-wifi" in args or "--trust-any-wifi" in args:
        cfg = load_config()
        if "--trust-any-wifi" in args:
            cfg.pop("wifi", None)
            print("\nPhone Remote now works on any Wi-Fi this laptop joins (still only on the same Wi-Fi as the phone).\n")
        else:
            wifi = current_wifi()
            if not wifi:
                print("\nThis laptop isn't on Wi-Fi right now. Connect to the Wi-Fi you want to trust and run this again.\n")
                sys.exit(1)
            cfg["wifi"] = sorted(set(trusted_wifi()) | {wifi})
            print(f"\nPhone Remote now only works on: {', '.join(cfg['wifi'])}\n")
        CONFIG_FILE.write_text(json.dumps(cfg, indent=2))
        restrict_to_me(CONFIG_FILE)
        return
    if "--pair" in args or "--new-key" in args:
        cfg = load_config(new_key="--new-key" in args)
        link = pairing_link(cfg)
        print("\nYour Phone Remote link (keep it private - it controls this laptop):\n")
        print("  " + link + "\n")
        if "--no-browser" not in args:
            print("A page with a QR code is opening in your browser. Point your phone camera at it.\n")
            webbrowser.open(link.replace("/#", "/?pair#", 1))  # the pairing screen: QR code + live status
        return

    setup_logging(console=sys.stdout is not None)
    lock = single_instance()
    if lock is None:
        log.info("Agent already running; exiting")
        return
    cfg = load_config()
    log.info("Agent starting, channel %s...", cfg["channel"][:6])
    agent = Agent(cfg)
    agent.lock = lock
    agent.run()


if __name__ == "__main__":
    main()
