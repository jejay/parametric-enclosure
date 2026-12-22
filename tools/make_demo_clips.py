"""Synthesise four short demo jingles, one per figure, as WAV files.

The ball plays one recording per figure. The repository ships no recordings:
these jingles stand in for them, so that a freshly built ball can be tested
end to end. They are computed here from sine waves, so they contain no
recorded material and no third-party music; they are free to use (CC0).

    uv run --no-project --with numpy python tools/make_demo_clips.py OUT_DIR

writes OUT_DIR/Pikachu.wav, Glumanda.wav, Bisasam.wav and Schiggy.wav (48 kHz,
16-bit mono, 2.5 to 3.5 s each). Each figure gets its own instrument and tune:

| Figure   | Instrument | Tune                                              |
| -------- | ---------- | ------------------------------------------------- |
| Pikachu  | brass      | rising fanfare that ends on a chord; it opens the lid |
| Glumanda | bell       | warm descending call                              |
| Bisasam  | marimba    | bouncing figure                                   |
| Schiggy  | flute      | wave-like line with vibrato                       |

Then build the audio image with tools/make_audio_image.py (see firmware/ball/README.md).
The names of the files are the clip names the firmware looks for.
"""

import struct
import sys
from pathlib import Path

import numpy as np

RATE = 48000
A4 = 440.0
NOTES = {"C": -9, "D": -7, "E": -5, "F": -4, "G": -2, "A": 0, "B": 2}


def freq(name: str) -> float:
    """'C5', 'F#4', 'Bb4' -> Hz."""
    letter, rest = name[0], name[1:]
    shift = 0
    if rest[0] in "#b":
        shift = 1 if rest[0] == "#" else -1
        rest = rest[1:]
    octave = int(rest)
    return A4 * 2 ** ((NOTES[letter] + shift + 12 * (octave - 4)) / 12)


def env(n: int, attack: float, decay: float, sustain: float, release: float) -> np.ndarray:
    """Attack/decay/sustain/release envelope over n samples (times in seconds)."""
    t = np.arange(n) / RATE
    dur = n / RATE
    e = np.where(t < attack, t / max(attack, 1e-6), 1.0)
    e = np.where((t >= attack) & (t < attack + decay), 1 - (1 - sustain) * (t - attack) / max(decay, 1e-6), e)
    e = np.where(t >= attack + decay, sustain, e)
    rel = np.clip((dur - t) / max(release, 1e-6), 0, 1)
    return e * rel


def brass(f: float, dur: float) -> np.ndarray:
    n = int(dur * RATE)
    t = np.arange(n) / RATE
    swell = 1 + 0.004 * np.sin(2 * np.pi * 5.5 * t)
    y = sum((1.0 / k) * np.sin(2 * np.pi * f * k * t * swell) for k in range(1, 8))
    return y * env(n, 0.03, 0.08, 0.75, 0.06)


def bell(f: float, dur: float) -> np.ndarray:
    n = int(dur * RATE)
    t = np.arange(n) / RATE
    parts = [(1.0, 1.0, 1.6), (2.76, 0.5, 2.6), (5.40, 0.25, 4.0), (8.93, 0.12, 6.0)]
    y = sum(a * np.exp(-d * t) * np.sin(2 * np.pi * f * r * t) for r, a, d in parts)
    return y * env(n, 0.004, 0.0, 1.0, 0.05)


def marimba(f: float, dur: float) -> np.ndarray:
    n = int(dur * RATE)
    t = np.arange(n) / RATE
    y = np.exp(-6 * t) * np.sin(2 * np.pi * f * t) + 0.35 * np.exp(-14 * t) * np.sin(2 * np.pi * 4 * f * t)
    return y * env(n, 0.003, 0.0, 1.0, 0.03)


def flute(f: float, dur: float) -> np.ndarray:
    n = int(dur * RATE)
    t = np.arange(n) / RATE
    vib = 1 + 0.006 * np.sin(2 * np.pi * 5.0 * t) * np.clip(t / 0.25, 0, 1)
    phase = 2 * np.pi * f * np.cumsum(vib) / RATE
    breath = np.random.default_rng(int(f)).normal(0, 0.02, n)
    y = np.sin(phase) + 0.18 * np.sin(2 * phase) + 0.06 * np.sin(3 * phase) + breath
    return y * env(n, 0.06, 0.1, 0.8, 0.12)


def tune(instrument, notes, gap: float = 0.0, tail: float = 0.4) -> np.ndarray:
    """notes: list of (note or [chord notes], duration in s); notes overlap by their release."""
    total = sum(d + gap for _, d in notes) + tail
    out = np.zeros(int(total * RATE) + RATE)
    pos = 0.0
    for name, d in notes:
        chord = name if isinstance(name, list) else [name]
        ring = d + (tail if instrument in (bell, marimba) else 0.0)
        for c in chord:
            s = instrument(freq(c), ring) / len(chord) ** 0.5
            i = int(pos * RATE)
            out[i:i + len(s)] += s
        pos += d + gap
    out = out[:int(total * RATE)]
    return out / np.abs(out).max() * 10 ** (-1 / 20)


CLIPS = {
    "Pikachu": lambda: tune(brass, [("G4", 0.16), ("C5", 0.16), ("E5", 0.16), ("G5", 0.32), ("E5", 0.16),
                                    (["C5", "E5", "G5", "C6"], 1.3)], gap=0.02),
    "Glumanda": lambda: tune(bell, [("E6", 0.35), ("C6", 0.35), ("A5", 0.35), ("E5", 0.9)], tail=1.2),
    "Bisasam": lambda: tune(marimba, [("C5", 0.14), ("G5", 0.14), ("E5", 0.14), ("G5", 0.14),
                                      ("D5", 0.14), ("G5", 0.14), ("F5", 0.14), ("A5", 0.14),
                                      ("C6", 0.5)], tail=0.6),
    "Schiggy": lambda: tune(flute, [("D5", 0.4), ("F#5", 0.25), ("A5", 0.4), ("F#5", 0.25),
                                    ("D6", 0.7)], gap=0.03),
}


def write_wav(path: Path, x: np.ndarray) -> None:
    pcm = np.clip(np.round(x * 32767), -32768, 32767).astype("<i2").tobytes()
    fmt = struct.pack("<HHIIHH", 1, 1, RATE, RATE * 2, 2, 16)
    with open(path, "wb") as f:
        f.write(b"RIFF" + struct.pack("<I", 4 + 8 + len(fmt) + 8 + len(pcm)) + b"WAVE")
        f.write(b"fmt " + struct.pack("<I", len(fmt)) + fmt)
        f.write(b"data" + struct.pack("<I", len(pcm)) + pcm)


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    for name, make in CLIPS.items():
        x = make()
        write_wav(out / f"{name}.wav", x)
        print(f"{name:9s} {len(x) / RATE:4.1f} s -> {out / (name + '.wav')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
