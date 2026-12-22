"""Build the audio image for the ball's `audio` flash partition from WAV files.

Each clip is prepared for the Visaton
K 40 and encoded to MP3, then all clips are packed into one binary that is
written to the partition `audio` (firmware/ball/partitions.csv) with esptool.
The firmware finds a clip by name and decodes it with the Helix MP3 decoder
that comes with the ESP32 core.

    uv run --no-project --with numpy --with scipy --with lameenc python tools/make_audio_image.py \
        --out audio.bin Pikachu=pikachu.wav Glumanda=glumanda.wav ...

Per clip:
- mixed to mono (if needed), kept at its own sample rate (44.1 or 48 kHz; the
  amplifier takes both);
- high-pass 120 Hz, 2nd order: the 40 mm speaker cannot reproduce lower notes,
  it only distorts on them;
- 10 ms fades at both ends, against clicks;
- either (default) scaled down only if a peak would exceed -1.5 dBFS (headroom
  for the MP3 encoder's overshoot), all clips by the same amount, so that the
  loudness matching done beforehand stays;
- or, with --loudness LUFS, each clip brought to that integrated loudness
  (ITU-R BS.1770, measured in mono after the high-pass) and its peaks held at
  --ceiling by a look-ahead limiter (3 ms look-ahead, 60 ms release). That
  makes the clips louder at the same peak level;
- TPDF-dithered to 16 bit, MP3 mono, constant 192 kbit/s, LAME quality 2.

Image layout (little endian):
  0   char[4]  "AUD1"
  4   uint32   number of clips N
  8   N x 32-byte entries: char name[16] (NUL-padded), uint32 offset, uint32 length,
      uint32 sample rate, uint32 samples
  the MP3 data of each clip at its offset, 4096-byte aligned
"""

import argparse
import struct
import sys

import numpy as np
from scipy.ndimage import minimum_filter1d, uniform_filter1d
from scipy.signal import butter, sosfilt

MAGIC = b"AUD1"
ALIGN = 4096
ENTRY = struct.Struct("<16sIIII")
HP_HZ = 120.0
FADE_S = 0.010
PEAK_DBFS = -1.5
BITRATE = 192


def read_wav(path):
    """PCM 16/24/32-bit or 32-bit float WAV -> float64 mono, rate."""
    data = open(path, "rb").read()
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise SystemExit(f"{path}: not a WAV file")
    i, fmt, raw = 12, None, None
    while i + 8 <= len(data):
        cid, size = data[i:i + 4], struct.unpack("<I", data[i + 4:i + 8])[0]
        body = data[i + 8:i + 8 + size]
        if cid == b"fmt ":
            fmt = struct.unpack("<HHIIHH", body[:16])
        elif cid == b"data":
            raw = body
        i += 8 + size + (size & 1)
    tag, ch, rate, _, _, bits = fmt
    if tag == 3 and bits == 32:
        x = np.frombuffer(raw, "<f4").astype(np.float64)
    elif tag in (1, 0xFFFE) and bits == 16:
        x = np.frombuffer(raw, "<i2") / 32768.0
    elif tag in (1, 0xFFFE) and bits == 24:
        b = np.frombuffer(raw, np.uint8).reshape(-1, 3)
        x = ((b[:, 0].astype(np.int32) | (b[:, 1].astype(np.int32) << 8) | (b[:, 2].astype(np.int32) << 16)) << 8 >> 8) / 8388608.0
    elif tag in (1, 0xFFFE) and bits == 32:
        x = np.frombuffer(raw, "<i4") / 2147483648.0
    else:
        raise SystemExit(f"{path}: WAV format {tag}/{bits} bit not supported")
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    return x, rate


def filtered(x, rate, hp_hz=HP_HZ):
    sos = butter(2, hp_hz, btype="highpass", fs=rate, output="sos")
    y = sosfilt(sos, x)
    n = int(FADE_S * rate)
    if len(y) > 2 * n:
        ramp = np.linspace(0.0, 1.0, n)
        y[:n] *= ramp
        y[-n:] *= ramp[::-1]
    return y


def limiter(y, rate, ceiling_db, lookahead_s=0.003, release_s=0.060):
    """Gain that keeps |y| at or below the ceiling. The gain at every sample is the
    mean of window minima that all include that sample, so it never exceeds the
    gain the sample needs; it recovers with a 60 ms release."""
    c = 10 ** (ceiling_db / 20)
    need = np.minimum(1.0, c / np.maximum(np.abs(y), 1e-12))
    w = 2 * int(lookahead_s * rate) + 1
    g = uniform_filter1d(minimum_filter1d(need, size=w, mode="nearest"), size=w, mode="nearest")
    g = np.minimum(g, need)
    k = np.exp(-1.0 / (release_s * rate))
    out = np.empty_like(g)
    prev = 1.0
    for i, v in enumerate(g.tolist()):
        prev = v if v < prev else v + (prev - v) * k
        out[i] = prev
    return out


def to_pcm(y, gain):
    y = y * gain
    rng = np.random.default_rng(1)
    dither = (rng.random(len(y)) - rng.random(len(y))) / 32768.0
    return np.clip(np.round((y + dither) * 32767.0), -32768, 32767).astype("<i2")


def encode(pcm, rate):
    import lameenc
    enc = lameenc.Encoder()
    enc.set_bit_rate(BITRATE)
    enc.set_in_sample_rate(rate)
    enc.set_channels(1)
    enc.set_quality(2)
    return bytes(enc.encode(pcm.tobytes()) + enc.flush())


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--max-size", type=lambda s: int(s, 0), default=0xCF0000, help="partition size")
    ap.add_argument("--hp", type=float, default=HP_HZ, help="high-pass corner in Hz")
    ap.add_argument("--loudness", type=float, help="bring every clip to this loudness (LUFS) and limit its peaks")
    ap.add_argument("--ceiling", type=float, default=PEAK_DBFS, help="peak ceiling in dBFS")
    ap.add_argument("clips", nargs="+", help="NAME=file.wav")
    args = ap.parse_args()

    clips = []
    for spec in args.clips:
        name, path = spec.split("=", 1)
        if len(name.encode()) > 15:
            raise SystemExit(f"name {name!r} longer than 15 bytes")
        x, rate = read_wav(path)
        if rate not in (32000, 44100, 48000):
            raise SystemExit(f"{path}: {rate} Hz; the amplifier and MP3 want 32, 44.1 or 48 kHz")
        y = filtered(x, rate, args.hp)
        if args.loudness is not None:
            import pyloudnorm
            meter = pyloudnorm.Meter(rate)
            before = meter.integrated_loudness(y)
            y = y * 10 ** ((args.loudness - before) / 20)
            g = limiter(y, rate, args.ceiling)
            y = y * g
            gr = -20 * np.log10(g)
            print(f"{name:10s} {before:6.1f} LUFS -> {args.loudness:.1f} LUFS target, {meter.integrated_loudness(y):6.1f} after the limiter;"
                  f" limiting: max {gr.max():.1f} dB, >1 dB {100 * np.mean(gr > 1):.1f} % of the time, >3 dB {100 * np.mean(gr > 3):.1f} %")
        clips.append((name, rate, y, float(np.abs(y).max())))
    limit = 10 ** (args.ceiling / 20)
    gain = min(1.0, limit / max(p for *_, p in clips)) if args.loudness is None else 1.0
    print(f"common gain {20 * np.log10(gain):+.2f} dB")

    entries, blobs = [], []
    for name, rate, y, peak in clips:
        pcm = to_pcm(y, gain)
        mp3 = encode(pcm, rate)
        entries.append((name, rate, len(pcm)))
        blobs.append(mp3)
        print(f"{name:10s} {len(pcm) / rate:7.2f} s  {rate} Hz  peak {20 * np.log10(peak * gain):6.2f} dBFS"
              f"  ->  MP3 {len(mp3) / 1e6:5.2f} MB")

    header_len = 8 + ENTRY.size * len(entries)
    offset = (header_len + ALIGN - 1) // ALIGN * ALIGN
    table, body = [], bytearray()
    for (name, rate, samples), mp3 in zip(entries, blobs):
        table.append(ENTRY.pack(name.encode(), offset, len(mp3), rate, samples))
        body += mp3
        body += b"\xff" * ((-len(body)) % ALIGN)
        offset += len(mp3) + ((-len(mp3)) % ALIGN)
    head = MAGIC + struct.pack("<I", len(entries)) + b"".join(table)
    head += b"\xff" * ((header_len + ALIGN - 1) // ALIGN * ALIGN - len(head))
    image = head + bytes(body)
    if len(image) > args.max_size:
        raise SystemExit(f"image {len(image)} bytes does not fit the partition ({args.max_size} bytes)")
    open(args.out, "wb").write(image)
    total = sum(s / r for _, r, s in entries)
    print(f"{args.out}: {len(entries)} clips, {total / 60:.1f} min, {len(image) / 1e6:.2f} MB of {args.max_size / 1e6:.2f} MB")


if __name__ == "__main__":
    sys.exit(main())
