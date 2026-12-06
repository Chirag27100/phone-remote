# Phone Remote

Control your Windows laptop from your phone (or another computer): touchpad, keys and typing,
media with "now playing", open apps and browser tabs, links and files, a PS4/Xbox game
controller, and power options. It works over any network: Wi-Fi, mobile data or a different building.

- **Web app** (`web/`): a static page hosted on Netlify, installable as an app (PWA) on iPhone
  (Share → Add to Home Screen), Android, or a laptop (Install in Chrome or Edge).
- **Agent** (`agent/`): a small Python program that runs hidden on the laptop and starts when you
  sign in. It runs no server. It connects *out* to a public MQTT relay (`broker.emqx.io`) and waits for commands.

```
            ┌──────── direct WebRTC link (same Wi-Fi: ~2–30 ms) ────────┐
phone app ──┤                                                           ├──▶ laptop agent ──▶ mouse / keyboard / …
            └── wss ──▶ MQTT relay ◀── tls ──  (setup + fallback, ~500 ms) ┘
      relay messages are AES-256-GCM end-to-end encrypted; the direct link is DTLS-encrypted
```

The relay introduces the two devices, then they switch to a direct peer-to-peer link. If no direct
path exists, commands keep going through the relay. The status pill shows **Direct** or **Internet**.
File transfer, screen preview and the game controller need the direct link.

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

## Drop: send photos and files to friends

`/drop/` (<https://pocket-remote-cg.netlify.app/drop/>) is a separate page for sending full-quality photos, videos
and files between any iPhone, Android phone or laptop. No laptop agent is needed.

- **Add a friend once:** one of you opens Add friend and shows the code, the other taps Scan their code.
- **Send:** tap Send next to a friend and pick files. They tap Accept. Both need Drop open, with the screen on.
- **Fastest when together:** turn on Personal Hotspot on one phone and join it on the other (no mobile data used).
  Far apart, any internet connection works when the networks allow a direct link (a relay for the rest is planned).
- **Security:** each device has its own key pair (the private key can't leave the browser). Only paired friends can
  reach you. Files go over a direct encrypted link, each 60 KB piece is also encrypted with AES-256-GCM under a key
  only the two devices share, and every file is checked with SHA-256. Interrupted transfers resume.
- **Folders:** on iPhone, zip them in the Files app first (long-press → Compress).
- **Notifications:** tap **Turn on** under Notifications so friends can ping you ("Chirag wants to send you 3 files")
  when your Drop is closed. On iPhone this needs Drop added to the Home Screen and opened from there. The ping goes
  through `netlify/functions/ping.mjs`, which only sees a push address, a friend id and a count. One-time setup of
  its keys: `node tools/setup-push.mjs` (stores them in the Netlify site settings), then deploy.

## Set up (Windows laptop)

1. Install Python 3 from <https://www.python.org/downloads/>. Tick **Add python.exe to PATH**.
2. Download **PhoneRemote.zip** from the site (<https://pocket-remote-cg.netlify.app/download/PhoneRemote.zip>,
   also linked on its setup page), unzip it, and double-click **`install.bat`**. The zip holds only the
   laptop files; Netlify builds it on every deploy with `tools/build_download.py`.
   It also offers to install the ViGEmBus controller driver (only needed for the Game tab).
3. Your browser opens your private link with a QR code. In the app on your phone, tap **Scan QR code**.

The agent now starts by itself each time you sign in, as a Task Scheduler task ("PhoneRemote") that also starts it
again within a minute if it ever stops. Run `install.bat` again to update it.

While the laptop is **locked** the agent keeps running: Media, Apps, Share and the power menu still work, but Windows
doesn't accept mouse, keys or typing on the lock screen, so the app shows "Laptop is locked" on the Touchpad tab.
When the laptop is **signed out, asleep or hibernating**, nothing can run, so the phone shows "Laptop offline".

| File | What it does |
|---|---|
| `install.bat` | Installs or updates the agent in `%LOCALAPPDATA%\PhoneRemote`, sets it to start at sign-in, and opens your pairing link |
| `pair.bat` | Shows your pairing link again |
| `pair.bat --new-key` | Makes a new key. **Every link you shared before stops working.** |
| `uninstall.bat` | Removes the scheduled task, stops the agent and deletes its files |

## Security

- Your link looks like `https://…netlify.app/#<channel>.<key>`. The part after `#` never leaves the browser, so Netlify never sees it.
- Each relay command is encrypted and authenticated with AES-256-GCM using that key. Commands older than 2 minutes, and repeats of a command already received, are rejected.
- Only http/https links can be opened on the laptop, and received files can only be saved inside Downloads › Phone Remote.
- The site sends a strict Content-Security-Policy (no inline script or style, no eval; it may only connect to itself and the relay), so a script-injection bug can't send your key elsewhere. Text from the laptop (window titles) is always escaped before it is shown.
- The agent ignores messages stamped before it started (so old captures can't be replayed after a restart), drops floods of messages before decrypting them, refuses files over 4 GB or that would fill the disk, and keeps `config.json` readable only by your Windows user.
- Anyone who has your link can control your laptop. Treat it like a password, and use `pair.bat --new-key` if it leaks.

## Notes

- The first time the direct link starts, Windows may ask whether Python can use the network. Allow it.
- `cryptography` is pinned below 46 because aiortc's DTLS handshake hangs on OpenSSL 4. Without the pin, the direct link never opens.
- Typed text goes into whichever laptop window has focus. The remote shows which window that was.
- Logs are in `%LOCALAPPDATA%\PhoneRemote\agent.log`.

## Develop

```powershell
py -3 -m http.server 8099 --directory web
$env:PHONE_REMOTE_SITE = "http://localhost:8099"; py agent\agent.py --pair
```

The page is `index.html` plus `style.css`, `app.js` and `theme-boot.js` (kept separate so the CSP can forbid inline code).

Deploy: Netlify publishes the `web/` folder (see `netlify.toml`).
