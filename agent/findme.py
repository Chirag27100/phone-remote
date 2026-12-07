"""Find my laptop: a loud, repeating two-tone alarm.

The agent turns the volume up and unmutes first (and puts both back afterwards); this only
makes and plays the sound. It plays through Windows' own sound player, looped, until stopped.
"""

import math
import struct
import wave
import winsound
from pathlib import Path


def _alarm(path: Path):
    rate, amp = 22050, 0.85
    frames = bytearray()

    def tone(freq, secs):
        n = int(rate * secs)
        for i in range(n):
            fade = min(1.0, i / 220, (n - i) / 220)  # no clicks at the edges
            frames.extend(struct.pack("<h", int(32767 * amp * fade * math.sin(2 * math.pi * freq * i / rate))))

    def gap(secs):
        frames.extend(b"\x00\x00" * int(rate * secs))

    for _ in range(3):  # beep-beep-beep, high-low, then a breath
        tone(1320, 0.16); gap(0.05); tone(880, 0.16); gap(0.05)
    gap(0.35)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(bytes(frames))


def play(data_dir: Path):
    path = Path(data_dir) / "find-my-laptop.wav"
    if not path.exists():
        _alarm(path)
    winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_LOOP)


def stop():
    winsound.PlaySound(None, 0)
