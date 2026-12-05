"""
Build web/download/PhoneRemote.zip: just the files a new laptop needs (the agent
and the install / pair / uninstall scripts), so people can set up Phone Remote
without access to the private GitHub repo. Netlify runs this on every deploy
(see netlify.toml), so the download always matches the latest version.

    python tools/build_download.py
"""

import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "web" / "download" / "PhoneRemote.zip"

HOW_TO = """\
Phone Remote - set up on a Windows laptop
=========================================

1. Install Python 3 from https://www.python.org/downloads/
   During setup, tick "Add python.exe to PATH".

2. Unzip this folder anywhere (for example your Desktop), open it and
   double-click install.bat. The first run takes a minute or two.
   (Windows may ask to install the free ViGEmBus controller driver: it is only
   needed for the Game tab. If Windows asks whether Python may use the network,
   allow it.)

3. Your browser opens a page with a QR code. On your phone, open
   https://pocket-remote-cg.netlify.app, tap "Scan QR code" and point it at
   the laptop screen. On iPhone, Share -> Add to Home Screen makes it an app.

That's it: the helper starts by itself whenever you sign in to Windows.

  pair.bat              show the QR code / link again (to add another phone)
  pair.bat --new-key    make a new key; every phone paired before is cut off
  uninstall.bat         remove Phone Remote from this laptop
  install.bat           run again any time to update to the latest version

Your link works like a password for this laptop: only share it with your own devices.
"""


def main():
    files = ["install.bat", "pair.bat", "uninstall.bat", "agent/requirements.txt"]
    files += sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "agent").glob("*.py"))
    files += sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "agent").glob("*.ps1"))  # fan helper (ASUS)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for f in files:
            z.write(ROOT / f, "PhoneRemote/" + f)  # .bat files keep their Windows (CRLF) line endings
        z.writestr("PhoneRemote/HOW TO INSTALL.txt", HOW_TO.replace("\n", "\r\n"))
    print(f"{OUT.relative_to(ROOT)}: {len(files) + 1} files, {OUT.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
