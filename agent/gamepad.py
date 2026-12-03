"""
Virtual game controller for the remote's Game mode: a PS4 DualShock 4 (modern
games, PlayStation prompts) or an Xbox 360 pad (older games and mods such as
GInput for the classic GTA trilogy, which only read Xbox-style controllers).
The phone picks which; switching unplugs one and plugs in the other.

The phone sends the whole controller state (buttons, sticks, triggers) about
30 times a second over the fast lane, with a sequence number. Each message
replaces the last, so a lost packet costs nothing. If messages stop for half a
second (phone locked, Wi-Fi gone), the controller is let go to neutral so
nothing stays held down - no character running off a cliff.

Needs the ViGEmBus driver (free, by Nefarius) and the vgamepad package.
The controller is plugged in on first use and unplugged after 5 idle minutes.
"""

import threading
import time

BITS = [  # bit order the page uses
    "cross", "circle", "square", "triangle", "l1", "r1", "l2", "r2",
    "share", "options", "l3", "r3", "ps", "touchpad", "up", "down", "left", "right",
]
KINDS = {"ds4": "PS4", "x360": "Xbox 360"}
RELEASE_AFTER = 0.5     # seconds without updates before everything is let go
UNPLUG_AFTER = 300.0    # seconds idle before the virtual controller is removed

_vg = None


def _lib():
    global _vg
    if _vg is None:
        import vgamepad  # imported lazily: it fails without the ViGEmBus driver
        _vg = vgamepad
    return _vg


class Gamepad:
    def __init__(self, log):
        self.log = log
        self.lock = threading.Lock()
        self.pad = None
        self.kind = None  # "ds4" or "x360", whichever is plugged in
        self.key = None   # which phone (fast-lane id) is driving it
        self.n = -1
        self.last = 0.0
        self.neutral = True
        self.usage = {}  # what was used since the last log line (for troubleshooting)
        self.usage_logged = time.monotonic()
        threading.Thread(target=self._watchdog, name="gamepad", daemon=True).start()

    def available(self, kind: str = "ds4"):
        """None if a controller can be created, else a short reason."""
        try:
            with self.lock:
                self._ensure(kind)
            return None
        except ImportError:
            return "missing-lib"
        except Exception as e:  # vgamepad raises when the driver isn't installed
            self.log.warning("Virtual controller unavailable: %s", e)
            return "missing-driver"

    def _ensure(self, kind: str = None):  # lock held
        kind = kind if kind in KINDS else (self.kind or "ds4")
        if self.pad is not None and self.kind != kind:
            self.pad = None  # unplugs it (vgamepad removes it when the object goes away)
            self.log.info("Virtual %s controller unplugged (switching)", KINDS[self.kind])
        if self.pad is None:
            vg = _lib()
            self.pad = vg.VX360Gamepad() if kind == "x360" else vg.VDS4Gamepad()
            self.kind = kind
            self.last = time.monotonic()  # count idle time from now, not from never
            self.neutral = True
            self.log.info("Virtual %s controller plugged in", KINDS[kind])

    def apply(self, key: str, m: dict):
        with self.lock:
            n = int(m.get("n", 0))
            if key != self.key:
                self.key, self.n = key, -1
            if n <= self.n:
                return  # older than what we already have
            self.n = n
            self._ensure("x360" if m.get("ty") == "x360" else "ds4")
            self._set(int(m.get("b", 0)),
                      m.get("lx", 0) / 1000, m.get("ly", 0) / 1000,
                      m.get("rx", 0) / 1000, m.get("ry", 0) / 1000,
                      m.get("l2", 0) / 1000, m.get("r2", 0) / 1000)
            self.last = time.monotonic()

    def _set(self, bits, lx, ly, rx, ry, l2, r2):  # lock held
        vg = _lib()
        B, S, D = vg.DS4_BUTTONS, vg.DS4_SPECIAL_BUTTONS, vg.DS4_DPAD_DIRECTIONS
        on = {name for i, name in enumerate(BITS) if bits >> i & 1}
        u = self.usage
        u["left stick"] = max(u.get("left stick", 0), abs(lx) + abs(ly))
        u["right stick"] = max(u.get("right stick", 0), abs(rx) + abs(ry))
        for name in on:
            u.setdefault("buttons", set()).add(name)
        l2 = max(l2, 1.0 if "l2" in on else 0.0)
        r2 = max(r2, 1.0 if "r2" in on else 0.0)
        if self.kind == "x360":
            self._set_x360(on, lx, ly, rx, ry, l2, r2)
            return
        p = self.pad
        p.reset()
        for name, button in (
            ("cross", B.DS4_BUTTON_CROSS), ("circle", B.DS4_BUTTON_CIRCLE),
            ("square", B.DS4_BUTTON_SQUARE), ("triangle", B.DS4_BUTTON_TRIANGLE),
            ("l1", B.DS4_BUTTON_SHOULDER_LEFT), ("r1", B.DS4_BUTTON_SHOULDER_RIGHT),
            ("share", B.DS4_BUTTON_SHARE), ("options", B.DS4_BUTTON_OPTIONS),
            ("l3", B.DS4_BUTTON_THUMB_LEFT), ("r3", B.DS4_BUTTON_THUMB_RIGHT),
        ):
            if name in on:
                p.press_button(button=button)
        if "ps" in on:
            p.press_special_button(special_button=S.DS4_SPECIAL_BUTTON_PS)
        if "touchpad" in on:
            p.press_special_button(special_button=S.DS4_SPECIAL_BUTTON_TOUCHPAD)
        # Triggers: analog value, plus the digital "pressed" bit games also read
        if l2 > 0.05:
            p.press_button(button=B.DS4_BUTTON_TRIGGER_LEFT)
        if r2 > 0.05:
            p.press_button(button=B.DS4_BUTTON_TRIGGER_RIGHT)
        p.left_trigger_float(value_float=min(1.0, max(0.0, l2)))
        p.right_trigger_float(value_float=min(1.0, max(0.0, r2)))
        up, down, left, right = ("up" in on), ("down" in on), ("left" in on), ("right" in on)
        p.directional_pad(direction={
            (True, False, False, False): D.DS4_BUTTON_DPAD_NORTH,
            (False, True, False, False): D.DS4_BUTTON_DPAD_SOUTH,
            (False, False, True, False): D.DS4_BUTTON_DPAD_WEST,
            (False, False, False, True): D.DS4_BUTTON_DPAD_EAST,
            (True, False, True, False): D.DS4_BUTTON_DPAD_NORTHWEST,
            (True, False, False, True): D.DS4_BUTTON_DPAD_NORTHEAST,
            (False, True, True, False): D.DS4_BUTTON_DPAD_SOUTHWEST,
            (False, True, False, True): D.DS4_BUTTON_DPAD_SOUTHEAST,
        }.get((up, down, left, right), D.DS4_BUTTON_DPAD_NONE))
        clamp = lambda v: min(1.0, max(-1.0, float(v)))
        # Screen coordinates: +y is down, which is also "down" on a DS4 stick
        p.left_joystick_float(x_value_float=clamp(lx), y_value_float=clamp(ly))
        p.right_joystick_float(x_value_float=clamp(rx), y_value_float=clamp(ry))
        p.update()
        self.neutral = not on and not (abs(lx) + abs(ly) + abs(rx) + abs(ry) + l2 + r2)

    def _set_x360(self, on, lx, ly, rx, ry, l2, r2):  # lock held
        """Same controls on an Xbox 360 pad: ✕=A ○=B □=X △=Y, Share=Back, Options=Start, PS=Guide."""
        X = _lib().XUSB_BUTTON
        p = self.pad
        p.reset()
        for name, button in (
            ("cross", X.XUSB_GAMEPAD_A), ("circle", X.XUSB_GAMEPAD_B),
            ("square", X.XUSB_GAMEPAD_X), ("triangle", X.XUSB_GAMEPAD_Y),
            ("l1", X.XUSB_GAMEPAD_LEFT_SHOULDER), ("r1", X.XUSB_GAMEPAD_RIGHT_SHOULDER),
            ("share", X.XUSB_GAMEPAD_BACK), ("touchpad", X.XUSB_GAMEPAD_BACK),  # no touchpad on Xbox
            ("options", X.XUSB_GAMEPAD_START), ("ps", X.XUSB_GAMEPAD_GUIDE),
            ("l3", X.XUSB_GAMEPAD_LEFT_THUMB), ("r3", X.XUSB_GAMEPAD_RIGHT_THUMB),
            ("up", X.XUSB_GAMEPAD_DPAD_UP), ("down", X.XUSB_GAMEPAD_DPAD_DOWN),
            ("left", X.XUSB_GAMEPAD_DPAD_LEFT), ("right", X.XUSB_GAMEPAD_DPAD_RIGHT),
        ):
            if name in on:
                p.press_button(button=button)
        p.left_trigger_float(value_float=min(1.0, max(0.0, l2)))
        p.right_trigger_float(value_float=min(1.0, max(0.0, r2)))
        clamp = lambda v: min(1.0, max(-1.0, float(v)))
        # Xbox sticks count "up" as positive; the phone's screen counts down as positive
        p.left_joystick_float(x_value_float=clamp(lx), y_value_float=clamp(-ly))
        p.right_joystick_float(x_value_float=clamp(rx), y_value_float=clamp(-ry))
        p.update()
        self.neutral = not on and not (abs(lx) + abs(ly) + abs(rx) + abs(ry) + l2 + r2)

    def release(self):
        with self.lock:
            if self.pad is not None and not self.neutral:
                self._set(0, 0, 0, 0, 0, 0, 0)

    def _watchdog(self):
        while True:
            time.sleep(0.1)
            with self.lock:
                if self.pad is None:
                    continue
                idle = time.monotonic() - self.last
                if time.monotonic() - self.usage_logged > 10:
                    u, self.usage, self.usage_logged = self.usage, {}, time.monotonic()
                    if u.get("left stick", 0) > 0.05 or u.get("right stick", 0) > 0.05 or u.get("buttons"):
                        self.log.info("Controller used: left stick %s, right stick %s, buttons %s",
                                      "yes" if u.get("left stick", 0) > 0.05 else "no",
                                      "yes" if u.get("right stick", 0) > 0.05 else "no",
                                      ", ".join(sorted(u.get("buttons", ()))) or "none")
                if idle > RELEASE_AFTER and not self.neutral:
                    self._set(0, 0, 0, 0, 0, 0, 0)
                    self.log.info("Controller let go (no updates from the phone)")
                if idle > UNPLUG_AFTER:
                    self.pad = None  # vgamepad unplugs it when the object goes away
                    self.key = None
                    self.log.info("Virtual %s controller unplugged (idle)", KINDS.get(self.kind, ""))
