# Phone Remote

Control your Windows laptop's mouse, media keys and keyboard from your phone or another computer. It works over any network: Wi-Fi, mobile data or a different building.

- **Web app** (`web/`): a static page hosted on Netlify. It has a touchpad, mouse buttons, media controls, arrow keys and a text box.
- **Agent** (`agent/agent.py`): a small Python program that runs hidden on the laptop and starts when you sign in. It runs no server. It connects *out* to a public MQTT relay (`broker.emqx.io`) and waits for commands.
- **Installable app (PWA)**: install it on iPhone (Share → Add to Home Screen), Android, or a laptop (the Install button in Chrome or Edge).

```
            ┌──────── direct WebRTC link (same Wi-Fi: ~2–30 ms) ────────┐
phone app ──┤                                                           ├──▶ laptop agent ──▶ mouse / keyboard
            └── wss ──▶ MQTT relay ◀── tls ──  (setup + fallback, ~500 ms) ┘
      relay messages are AES-256-GCM end-to-end encrypted; the direct link is DTLS-encrypted
```

The relay introduces the two devices, then they switch to a direct peer-to-peer link. If no direct path exists, for example on a strict network, commands keep going through the relay. The status line shows which one is in use: **Connected directly** or **Connected via internet (slower)**.

## Set up (Windows laptop)

1. Install Python 3 from <https://www.python.org/downloads/>. Tick **Add python.exe to PATH**.
2. Download this repo (Code → Download ZIP), unzip it, and double-click **`install.bat`**.
3. Your browser opens your private link with a QR code. Scan it with your phone.
   On iPhone, tap **Share → Add to Home Screen**. On Android, tap **⋮ → Add to Home screen**.

That's it. The agent now starts by itself each time you sign in.

| File | What it does |
|---|---|
| `install.bat` | Installs or updates the agent in `%LOCALAPPDATA%\PhoneRemote`, sets it to start at sign-in, and opens your pairing link |
| `pair.bat` | Shows your pairing link again |
| `pair.bat --new-key` | Makes a new key. **Every link you shared before stops working.** |
| `uninstall.bat` | Stops the agent, removes it from start-up and deletes its files |

## Security

- Your link looks like `https://…netlify.app/#<channel>.<key>`. The part after `#` never leaves the browser, so Netlify never sees it.
- Each command is encrypted and authenticated with AES-256-GCM using that key. Commands older than 20 seconds, and repeats of a command already received, are rejected.
- Anyone who has your link can control your laptop. Treat it like a password, and use `pair.bat --new-key` if it leaks.

## Notes

- The first time the direct link starts, Windows may ask whether Python can use the network. Allow it on **Private networks**.
- `cryptography` is pinned below 46 because aiortc's DTLS handshake hangs on OpenSSL 4. Without the pin, the direct link never opens.
- Text you send is typed into whichever laptop window has focus. The remote shows which window that was.
- Logs are in `%LOCALAPPDATA%\PhoneRemote\agent.log`.
- `legacy-lan/` holds the original version, which only works on the same Wi-Fi.

## Develop

```powershell
py -3 -m http.server 8099 --directory web
$env:PHONE_REMOTE_SITE = "http://localhost:8099"; py agent\agent.py --pair
```

Deploy: Netlify publishes the `web/` folder (see `netlify.toml`).
