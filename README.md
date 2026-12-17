# Phone Remote

Control your Windows laptop from your phone (or another computer): touchpad, keys and typing,
media with "now playing", open apps and browser tabs, links and files, a PS4/Xbox game
controller, and power options. **It only works on the same Wi-Fi as the laptop**: control never goes over the internet.

- **Web app** (`web/`): a static page hosted on Netlify, installable as an app (PWA) on iPhone
  (Share → Add to Home Screen), Android, or a laptop (Install in Chrome or Edge).
- **Agent** (`agent/`): a small Python program that runs hidden on the laptop and starts when you
  sign in. It runs no server. It connects *out* to a public MQTT relay (`broker.emqx.io`), which only
  introduces the phone to the laptop.

```
            ┌──────── direct WebRTC link (same Wi-Fi only: ~2–30 ms) ───┐
phone app ──┤                                                           ├──▶ laptop agent ──▶ mouse / keyboard / …
            └── wss ──▶ MQTT relay ◀── tls ──  (introduction only)      ┘
      relay messages are AES-256-GCM end-to-end encrypted; the direct link is DTLS-encrypted
```

The relay introduces the two devices (an encrypted "let's connect" and an online check), then every
command goes over the direct link on your Wi-Fi. There is no fallback through the internet:

- Neither side uses a STUN or TURN server, so a direct link can only form between devices that can
  reach each other's own addresses, that is, on the same network.
- The agent refuses every command that arrives through the relay (clicks, keys, files, power).
- When a link opens, the agent checks the phone's address is on its network (a private IPv4 address,
  or IPv6 in the laptop's own /64) and closes it otherwise.
- Optionally, `pair.bat --trust-wifi` limits it to Wi-Fi networks you approved (see below).

On another network the app says **Same Wi-Fi needed**. Guest networks that keep devices apart block it too.

## What's in the app

| Tab | What it does |
|---|---|
| **Touchpad** | Touchpad with speed boost, scroll strip, left/right click. **Keys** opens Esc, Tab, Switch app, Desktop, arrows, Enter and a typing box. **Screen** shows a live preview of the laptop screen. |
| **Media** | Play/pause, next/previous, seek, fullscreen; now playing (title, artist, artwork) and the real volume level. |
| **Apps** | Open windows and browser tabs: tap to switch, × to close. |
| **Share** | Open a link on the laptop, copy text either way, send photos and files to Downloads › Phone Remote. |
| **Game** | Phone becomes a virtual PS4 or Xbox 360 controller (needs the free ViGEmBus driver). |
| Notifications | Settings: **Notifications on the laptop** (Windows notifications when text, an image or files from the phone arrive) and **Notifications on this device** ("Copied to the laptop", "3 photos saved on the laptop"). On iPhone the second needs the app on the Home Screen. |
| ⏻ (top bar) | Lock, Sleep, Hibernate, Sign out, Restart, Shut down. Also Stay awake, a sleep timer, and on ASUS laptops the fan mode (Whisper, Standard, Performance). |

## Set up (Windows laptop)

1. Install Python 3 from <https://www.python.org/downloads/>. Tick **Add python.exe to PATH**.
2. Download **PhoneRemote.zip** from the site (<https://pocket-remote-cg.netlify.app/download/PhoneRemote.zip>,
   also linked on its setup page), unzip it, and double-click **`install.bat`**. The zip holds only the
   laptop files; Netlify builds it on every deploy with `tools/build_download.py`.
   It also offers to install the ViGEmBus controller driver (only needed for the Game tab).
3. Your browser opens your private link with a QR code. In the app on your phone, tap **Scan QR code**.

The agent now starts by itself each time you sign in, as a Task Scheduler task ("PhoneRemote") that also starts it
again within a minute if it ever stops. If Windows doesn't let your account create tasks, install.bat puts a
"Phone Remote" shortcut in your Startup folder instead (Task Manager > Startup apps lists it). Run `install.bat`
again to update it.

While the laptop is **locked** the agent keeps running: Media, Apps, Share and the power menu still work, but Windows
doesn't accept mouse, keys or typing on the lock screen, so the app shows "Laptop is locked" on the Touchpad tab.
When the laptop is **signed out, asleep or hibernating**, nothing can run, so the phone shows "Laptop offline".

| File | What it does |
|---|---|
| `install.bat` | Installs or updates the agent in `%LOCALAPPDATA%\PhoneRemote\app` (settings, logs and Python stay in `%LOCALAPPDATA%\PhoneRemote`), sets it to start at sign-in, and opens your pairing link. Stops with a clear message if its files can't be copied. |
| `pair.bat` | Shows your pairing link again |
| `pair.bat --new-key` | Makes a new key. **Every link you shared before stops working.** |
| `pair.bat --trust-wifi` | Only accept the remote while the laptop is on this Wi-Fi (run it on each network you want to add) |
| `pair.bat --trust-any-wifi` | Accept the remote on any Wi-Fi again (the default; still only the same Wi-Fi as the phone) |
| `uninstall.bat` | Removes the scheduled task, stops the agent and deletes its files |

## Security

- Your link looks like `https://…netlify.app/#<channel>.<key>`. The part after `#` never leaves the browser, so Netlify never sees it.
- Control only works on the laptop's own network (see above): the relay can only carry the encrypted introduction.
- Each relay message is encrypted and authenticated with AES-256-GCM using that key. Messages older than 2 minutes, and repeats of a message already received, are rejected.
- Only http/https links can be opened on the laptop, and received files can only be saved inside Downloads › Phone Remote.
- The site sends a strict Content-Security-Policy (no inline script or style, no eval; it may only connect to itself and the relay), so a script-injection bug can't send your key elsewhere. Text from the laptop (window titles) is always escaped before it is shown.
- The agent ignores messages stamped before it started (so old captures can't be replayed after a restart), drops floods of messages before decrypting them, refuses files over 4 GB or that would fill the disk, and keeps `config.json` readable only by your Windows user.
- Anyone who has your link *and is on the same Wi-Fi* can control your laptop. Treat it like a password, and use `pair.bat --new-key` if it leaks.

## Notes

- The first time the direct link starts, Windows may ask whether Python can use the network. Allow it.
- The screen preview is made in a separate, lower-priority process (`screen.py --worker`), so grabbing and encoding
  frames (~90 ms each) never holds up the touchpad. Frames are WebP (about half the size of JPEG) for current apps.
  The process only runs while someone is watching: it stops a minute after the preview closes (freeing ~30 MB)
  and starts again when it reopens (first picture in under a second).
- Self-repair: if 5 Wi-Fi links in a row fail to connect within 3 minutes (seen once after days of sleep and
  Wi-Fi reconnects, until a restart fixed it), the agent restarts itself, at most once every 10 minutes.
  Attempts from the laptop's own browser don't count. The log says why (`Self-repair: ...`).
- `cryptography` was held below 46 because older aiortc hung in the DTLS handshake on OpenSSL 4. With aiortc 1.17.2 that
  works (tested with cryptography 51 / OpenSSL 4.1), so the requirements now ask for the patched versions instead.
- Typed text goes into whichever laptop window has focus. The remote shows which window that was.
- Logs are in `%LOCALAPPDATA%\PhoneRemote\agent.log`.

## Develop

```powershell
py -3 -m http.server 8099 --directory web
$env:PHONE_REMOTE_SITE = "http://localhost:8099"; py agent\agent.py --pair
```

The page is `index.html` plus `style.css`, `app.js` and `theme-boot.js` (kept separate so the CSP can forbid inline code).

Deploy: Netlify publishes the `web/` folder (see `netlify.toml`).
