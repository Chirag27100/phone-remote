"""
Phone Remote - control your laptop's mouse, media and keyboard from your phone.

Run this on the laptop, then open the printed link (or scan the QR code)
on your phone. Phone and laptop must be on the same Wi-Fi / hotspot.
"""

import json
import secrets
import socket
import sys
from pathlib import Path

from aiohttp import WSMsgType, web
from pynput.keyboard import Controller as KeyboardController
from pynput.keyboard import Key
from pynput.mouse import Button
from pynput.mouse import Controller as MouseController

PORT = 8765
HERE = Path(__file__).resolve().parent
TOKEN_FILE = HERE / "remote_token.txt"

mouse = MouseController()
kb = KeyboardController()

# Single keys the phone can press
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

# Key combos: (modifiers, key)
COMBOS = {
    "alttab": ([Key.alt], Key.tab),
    "showdesktop": ([Key.cmd], "d"),
    "closetab": ([Key.ctrl], "w"),
}


def get_token() -> str:
    """Keep the same secret between runs so a phone bookmark keeps working."""
    try:
        tok = TOKEN_FILE.read_text().strip()
        if tok:
            return tok
    except OSError:
        pass
    tok = secrets.token_urlsafe(6)
    try:
        TOKEN_FILE.write_text(tok)
    except OSError:
        pass
    return tok


TOKEN = get_token()


def local_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))  # no packets are actually sent
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def tap(key):
    kb.press(key)
    kb.release(key)


def handle(msg: dict):
    t = msg.get("t")
    if t == "m":  # relative mouse move
        mouse.move(int(msg.get("x", 0)), int(msg.get("y", 0)))
    elif t == "s":  # scroll (in wheel notches, fractions allowed)
        mouse.scroll(0, float(msg.get("y", 0)))
    elif t == "c":  # click
        btn = Button.right if msg.get("b") == "r" else Button.left
        mouse.click(btn, int(msg.get("n", 1)))
    elif t == "d":  # left button down (for dragging)
        mouse.press(Button.left)
    elif t == "u":  # left button up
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


def authorized(request) -> bool:
    return secrets.compare_digest(request.query.get("t", ""), TOKEN)


async def index(request):
    if not authorized(request):
        return web.Response(status=403, text="Wrong or missing link. Use the link printed on the laptop.")
    return web.Response(text=PAGE, content_type="text/html")


async def ws_handler(request):
    if not authorized(request):
        return web.Response(status=403)
    ws = web.WebSocketResponse(heartbeat=20)
    await ws.prepare(request)
    peer = request.remote
    print(f"  Phone connected ({peer})")
    async for msg in ws:
        if msg.type == WSMsgType.TEXT:
            try:
                handle(json.loads(msg.data))
            except Exception as e:  # never let one bad message kill the session
                print("  Ignored message:", e)
    print(f"  Phone disconnected ({peer})")
    return ws


def print_banner(url: str):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    print("\n  Phone Remote is running")
    print("  ------------------------------------------")
    print(f"  Open on your phone:  {url}")
    print("  (Phone must be on the same Wi-Fi as this laptop)\n")
    try:
        import qrcode

        qr = qrcode.QRCode(border=1)
        qr.add_data(url)
        qr.print_ascii(invert=True)
        print("  Scan with the iPhone camera ^\n")
    except Exception:
        pass
    print("  Press Ctrl+C to stop.\n")


PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no, viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="Remote">
<title>Remote</title>
<style>
  :root { --bg:#0e0f12; --card:#1b1d23; --card2:#252832; --fg:#eef0f4; --dim:#8a8f9c; --acc:#4f8cff; }
  * { box-sizing:border-box; -webkit-tap-highlight-color:transparent; -webkit-user-select:none; user-select:none; }
  html,body { margin:0; height:100%; background:var(--bg); color:var(--fg);
    font-family:-apple-system,BlinkMacSystemFont,"SF Pro Text",system-ui,sans-serif; overscroll-behavior:none; }
  body { display:flex; flex-direction:column; gap:8px;
    padding:calc(env(safe-area-inset-top) + 8px) 10px calc(env(safe-area-inset-bottom) + 8px); }
  header { display:flex; align-items:center; gap:10px; font-size:14px; color:var(--dim); }
  .dot { width:9px; height:9px; border-radius:50%; background:#e5484d; flex:none; }
  .dot.on { background:#30a46c; }
  header input[type=range] { flex:1; accent-color:var(--acc); }
  #pad { flex:1; min-height:220px; background:var(--card); border-radius:18px; touch-action:none;
    display:flex; align-items:center; justify-content:center; color:#3a3e48; font-size:13px; text-align:center;
    line-height:1.6; border:1px solid #262932; }
  #pad.active { border-color:#3a4256; }
  .row { display:grid; gap:8px; }
  .r2 { grid-template-columns:1fr 1fr; }
  .r3 { grid-template-columns:repeat(3,1fr); }
  .r4 { grid-template-columns:repeat(4,1fr); }
  button { background:var(--card2); color:var(--fg); border:0; border-radius:14px; height:52px;
    font-size:15px; font-weight:500; touch-action:manipulation; font-family:inherit; }
  button:active, button.down { background:var(--acc); }
  .mouse button { height:58px; }
  .big { font-size:22px; }
  .kbd { display:grid; grid-template-columns:1fr auto; gap:8px; }
  .kbd input { background:var(--card2); color:var(--fg); border:0; border-radius:14px; padding:0 14px;
    font-size:16px; height:46px; -webkit-user-select:text; user-select:text; }
  .kbd button { height:46px; padding:0 18px; }
</style>
</head>
<body>
  <header>
    <span class="dot" id="dot"></span><span id="status">Connecting...</span>
    <span style="margin-left:auto">Speed</span>
    <input type="range" id="sens" min="0.5" max="4" step="0.1" value="1.6">
  </header>

  <div id="pad">1 finger: move &middot; tap: click<br>2 fingers: scroll &middot; 2-finger tap: right-click<br>hold L + move: drag</div>

  <div class="row r2 mouse">
    <button id="lbtn">L</button>
    <button id="rbtn">R</button>
  </div>
  <div class="row r3">
    <button class="big" data-k="prev">&#9198;</button>
    <button class="big" data-k="playpause">&#9199;</button>
    <button class="big" data-k="next">&#9197;</button>
  </div>
  <div class="row r4">
    <button data-k="left">&#8722;5s</button>
    <button data-k="right">+5s</button>
    <button data-k="voldown">Vol &#8722;</button>
    <button data-k="volup">Vol +</button>
  </div>
  <div class="row r4">
    <button data-k="f">Full</button>
    <button data-k="esc">Esc</button>
    <button data-k="mute">Mute</button>
    <button data-k="alttab">Alt+Tab</button>
  </div>
  <div class="row r4">
    <button data-k="up">&uarr;</button>
    <button data-k="down">&darr;</button>
    <button data-k="space">Space</button>
    <button data-k="enter">Enter</button>
  </div>
  <div class="kbd">
    <input id="txt" placeholder="Type to send to laptop..." autocomplete="off" autocorrect="off" autocapitalize="off" spellcheck="false">
    <button id="sendTxt">Send</button>
  </div>

<script>
const tok = new URLSearchParams(location.search).get('t') || '';
const $ = id => document.getElementById(id);
let ws = null;

function setStatus(on) {
  $('dot').classList.toggle('on', on);
  $('status').textContent = on ? 'Connected' : 'Reconnecting...';
}
function connect() {
  ws = new WebSocket(`ws://${location.host}/ws?t=${encodeURIComponent(tok)}`);
  ws.onopen = () => setStatus(true);
  ws.onclose = () => { setStatus(false); setTimeout(connect, 1000); };
  ws.onerror = () => { try { ws.close(); } catch (e) {} };
}
function send(o) { if (ws && ws.readyState === 1) ws.send(JSON.stringify(o)); }
connect();
// iOS suspends the socket when the screen locks; reconnect when back.
document.addEventListener('visibilitychange', () => {
  if (!document.hidden && (!ws || ws.readyState > 1)) connect();
});

// ---- speed setting (remembered on this phone) ----
const sens = $('sens');
try { const s = localStorage.getItem('sens'); if (s) sens.value = s; } catch (e) {}
sens.addEventListener('input', () => { try { localStorage.setItem('sens', sens.value); } catch (e) {} });

// ---- touchpad ----
const pad = $('pad');
let accX = 0, accY = 0, accS = 0, scheduled = false;
let last = null, startT = 0, moved = 0, maxTouches = 0;

function centroid(touches) {
  let x = 0, y = 0;
  for (const t of touches) { x += t.clientX; y += t.clientY; }
  return { x: x / touches.length, y: y / touches.length };
}
function flush() {
  scheduled = false;
  const mx = Math.trunc(accX), my = Math.trunc(accY);
  if (mx || my) { send({ t: 'm', x: mx, y: my }); accX -= mx; accY -= my; }
  if (Math.abs(accS) >= 0.05) { send({ t: 's', y: +accS.toFixed(2) }); accS = 0; }
}
function schedule() { if (!scheduled) { scheduled = true; requestAnimationFrame(flush); } }

pad.addEventListener('touchstart', e => {
  e.preventDefault();
  if (e.touches.length === e.changedTouches.length) { // first finger(s) of a new gesture
    startT = performance.now(); moved = 0; maxTouches = 0;
  }
  maxTouches = Math.max(maxTouches, e.touches.length);
  last = centroid(e.touches);
  pad.classList.add('active');
}, { passive: false });

pad.addEventListener('touchmove', e => {
  e.preventDefault();
  const c = centroid(e.touches);
  const dx = c.x - last.x, dy = c.y - last.y;
  last = c;
  moved += Math.abs(dx) + Math.abs(dy);
  if (e.touches.length === 1) {
    const v = Math.hypot(dx, dy);
    const f = parseFloat(sens.value) * (1 + Math.min(v, 40) * 0.07); // acceleration
    accX += dx * f; accY += dy * f;
  } else {
    accS += dy * 0.06; // natural scrolling, like a Mac trackpad
  }
  schedule();
}, { passive: false });

function endTouch(e) {
  e.preventDefault();
  if (e.touches.length === 0) {
    pad.classList.remove('active');
    const dur = performance.now() - startT;
    if (dur < 250 && moved < 12) {
      if (maxTouches === 1) send({ t: 'c', b: 'l' });
      else if (maxTouches === 2) send({ t: 'c', b: 'r' });
    }
  } else {
    last = centroid(e.touches); // avoid a jump when one finger lifts
  }
}
pad.addEventListener('touchend', endTouch, { passive: false });
pad.addEventListener('touchcancel', endTouch, { passive: false });

// ---- mouse buttons (hold L while moving on the pad to drag) ----
const lbtn = $('lbtn');
lbtn.addEventListener('touchstart', e => { e.preventDefault(); lbtn.classList.add('down'); send({ t: 'd' }); }, { passive: false });
const lUp = e => { e.preventDefault(); lbtn.classList.remove('down'); send({ t: 'u' }); };
lbtn.addEventListener('touchend', lUp, { passive: false });
lbtn.addEventListener('touchcancel', lUp, { passive: false });
$('rbtn').addEventListener('click', () => send({ t: 'c', b: 'r' }));

// ---- keys ----
document.querySelectorAll('[data-k]').forEach(b =>
  b.addEventListener('click', () => send({ t: 'k', k: b.dataset.k })));

// ---- typing ----
function sendText() {
  const v = $('txt').value;
  if (v) { send({ t: 'txt', v }); $('txt').value = ''; }
}
$('sendTxt').addEventListener('click', sendText);
$('txt').addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); sendText(); } });

// block page zoom / bounce from stray gestures
document.addEventListener('gesturestart', e => e.preventDefault());
</script>
</body>
</html>
"""


def main():
    url = f"http://{local_ip()}:{PORT}/?t={TOKEN}"
    app = web.Application()
    app.router.add_get("/", index)
    app.router.add_get("/ws", ws_handler)
    print_banner(url)
    web.run_app(app, host="0.0.0.0", port=PORT, print=None)


if __name__ == "__main__":
    main()
