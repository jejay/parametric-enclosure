"""Export the mixed-down audio of a Tenacity/Audacity 3 project (.aup3) to WAV, read-only.

Useful for recordings made in Tenacity or Audacity. An .aup3 file is an SQLite database: the
table `project` holds the project as binary-encoded XML (a name dictionary plus a
stream of tagged records), the table `sampleblocks` holds the audio in blocks.
This tool decodes the XML, follows every wave track's clips and their block
lists, and mixes all audible tracks to mono at the project rate, applying track
gain, clip offsets and clip envelopes. Pan is ignored (the ball is mono).

    uv run --no-project --with numpy python tools/aup3_export.py PROJECT.aup3 OUT.wav [--xml OUT.xml]

The project file is opened read-only; nothing in it is changed. Anything the
tool does not understand (realtime effects, resampled clips, stretched clips,
time tracks) makes it stop with a message rather than guess.
"""

import argparse
import sqlite3
import struct
import sys
import xml.etree.ElementTree as ET

import numpy as np

# record types of Audacity's ProjectSerializer
FT_CHARSIZE, FT_START, FT_END, FT_STRING, FT_INT, FT_BOOL, FT_LONG, FT_LONGLONG, FT_SIZET, FT_FLOAT, FT_DOUBLE, \
    FT_DATA, FT_RAW, FT_PUSH, FT_POP, FT_NAME = range(16)

SAMPLE_FORMATS = {0x00020001: ("int16", 2), 0x00040001: ("int24", 4), 0x0004000F: ("float32", 4)}


class Reader:
    def __init__(self, data):
        self.d, self.i = data, 0

    def take(self, n):
        if self.i + n > len(self.d):
            raise ValueError("record runs past the end")
        b = self.d[self.i:self.i + n]
        self.i += n
        return b

    def u8(self): return self.take(1)[0]
    def u16(self): return struct.unpack("<H", self.take(2))[0]
    def i32(self): return struct.unpack("<i", self.take(4))[0]
    def i64(self): return struct.unpack("<q", self.take(8))[0]
    def f32(self): return struct.unpack("<f", self.take(4))[0]
    def f64(self): return struct.unpack("<d", self.take(8))[0]


def decode(dict_blob, doc_blob, long_size=4, sizet_size=4):
    """Rebuild the XML text from the dictionary and the document blob."""
    names, char_size = {}, 2

    def text(b):
        return b.decode("utf-16-le" if char_size == 2 else "utf-32-le" if char_size == 4 else "utf-8")

    def run(blob, out):
        nonlocal char_size
        r = Reader(blob)
        open_tag = False
        while r.i < len(blob):
            t = r.u8()
            if t == FT_CHARSIZE:
                char_size = r.u8()
            elif t == FT_NAME:
                i = r.u16(); n = r.u16(); names[i] = text(r.take(n))
            elif t == FT_START:
                if open_tag: out.append(">")
                out.append("<" + names[r.u16()]); open_tag = True
            elif t == FT_END:
                n = names[r.u16()]
                if open_tag: out.append("/>"); open_tag = False
                else: out.append(f"</{n}>")
            elif t in (FT_STRING,):
                n = names[r.u16()]; ln = r.i32(); v = text(r.take(ln))
                v = v.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;")
                out.append(f' {n}="{v}"')
            elif t == FT_INT:
                out.append(f' {names[r.u16()]}="{r.i32()}"')
            elif t == FT_BOOL:
                out.append(f' {names[r.u16()]}="{r.u8()}"')
            elif t == FT_LONG:
                n = names[r.u16()]; out.append(f' {n}="{r.i32() if long_size == 4 else r.i64()}"')
            elif t == FT_LONGLONG:
                out.append(f' {names[r.u16()]}="{r.i64()}"')
            elif t == FT_SIZET:
                n = names[r.u16()]; out.append(f' {n}="{r.i32() if sizet_size == 4 else r.i64()}"')
            elif t == FT_FLOAT:
                n = names[r.u16()]; v = r.f32(); r.i32(); out.append(f' {n}="{v!r}"')
            elif t == FT_DOUBLE:
                n = names[r.u16()]; v = r.f64(); r.i32(); out.append(f' {n}="{v!r}"')
            elif t in (FT_DATA, FT_RAW):
                if open_tag and t == FT_DATA: out.append(">"); open_tag = False
                ln = r.i32(); s = text(r.take(ln))
                if t == FT_DATA: out.append(s)
            elif t in (FT_PUSH, FT_POP):
                pass
            else:
                raise ValueError(f"unknown record type {t} at byte {r.i - 1}")
        if open_tag: out.append(">")

    run(dict_blob, [])
    out = []
    run(doc_blob, out)
    return "".join(out)


def block_samples(db, blockid, cache):
    if blockid in cache:
        return cache[blockid]
    row = db.execute("select sampleformat, samples from sampleblocks where blockid=?", (blockid,)).fetchone()
    if row is None:
        raise SystemExit(f"block {blockid} is referenced but missing")
    fmt, blob = row
    if fmt == 0x0004000F:
        a = np.frombuffer(blob, "<f4").astype(np.float64)
    elif fmt == 0x00020001:
        a = np.frombuffer(blob, "<i2").astype(np.float64) / 32768.0
    elif fmt == 0x00040001:
        a = np.frombuffer(blob, "<i4").astype(np.float64) / 8388608.0
    else:
        raise SystemExit(f"block {blockid}: unknown sample format {fmt:#x}")
    cache[blockid] = a
    return a


def envelope_gain(env, t_rel, default=1.0):
    """Piecewise-linear clip envelope (Audacity interpolates in linear gain by default)."""
    pts = sorted((float(p.get("t")), float(p.get("val"))) for p in env.findall("controlpoint")) if env is not None else []
    if not pts:
        return np.full_like(t_rel, default)
    ts, vs = zip(*pts)
    return np.interp(t_rel, ts, vs)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("project")
    ap.add_argument("out")
    ap.add_argument("--xml", help="also write the decoded project XML here")
    args = ap.parse_args()

    db = sqlite3.connect(f"file:{args.project}?mode=ro", uri=True)
    dict_blob, doc_blob = db.execute("select dict, doc from project").fetchone()
    xml_text = None
    for ls in (4, 8):
        for ss in (4, 8):
            try:
                xml_text = decode(dict_blob, doc_blob, ls, ss)
                root = ET.fromstring(xml_text[xml_text.index("<project"):])
                break
            except (ValueError, KeyError, ET.ParseError):
                xml_text = None
        if xml_text:
            break
    if not xml_text:
        raise SystemExit("could not decode the project document")
    if args.xml:
        open(args.xml, "w", encoding="utf-8").write(xml_text)

    ns = ""
    if root.tag.startswith("{"):
        ns = root.tag[:root.tag.index("}") + 1]
    rate = int(float(root.get("rate")))
    for unsupported in ("timetrack", "effects", "realtimeeffects"):
        if root.find(f".//{ns}{unsupported}") is not None:
            raise SystemExit(f"project uses <{unsupported}>, which this tool does not apply")

    tracks = root.findall(f"{ns}wavetrack")
    mix = np.zeros(0)
    cache = {}
    report = []
    for tr in tracks:
        if tr.get("mute") == "1":
            report.append(f"track {tr.get('name')!r}: muted, skipped")
            continue
        gain = float(tr.get("gain", "1"))
        trate = int(float(tr.get("rate", rate)))
        if not tr.findall(f"{ns}waveclip"):
            report.append(f"track {tr.get('name')!r}: empty, skipped")
            continue
        track = np.zeros(0)
        spans = []
        nclips = 0
        for clip in tr.findall(f"{ns}waveclip"):
            if any(clip.get(k) not in (None, "0", "0.0", "1", "1.0") for k in ("clipStretchRatio",)):
                raise SystemExit("stretched clip: not supported")
            offset = float(clip.get("offset", "0"))
            trim_l = float(clip.get("trimLeft", "0")); trim_r = float(clip.get("trimRight", "0"))
            seq = clip.find(f"{ns}sequence")
            parts = []
            have = 0
            for wb in seq.findall(f"{ns}waveblock"):
                if int(wb.get("start")) != have:
                    raise SystemExit(f"block list of clip {clip.get('name')!r} has a gap or overlap at {have}")
                bid = int(wb.get("blockid"))
                if bid < 0:   # silent block: length is in the attribute
                    parts.append(np.zeros(int(wb.get("len", "0"))))
                else:
                    parts.append(block_samples(db, bid, cache))
                have += len(parts[-1])
            audio = np.concatenate(parts) if parts else np.zeros(0)
            numsamples = int(seq.get("numsamples", len(audio)))
            audio = audio[:numsamples]
            first = int(round(trim_l * trate)); last = len(audio) - int(round(trim_r * trate))
            audio = audio[first:last]
            t_rel = np.arange(len(audio)) / trate + trim_l
            env = clip.find(f"{ns}envelope")
            audio = audio * envelope_gain(env, t_rel)
            start = int(round((offset + trim_l) * trate))
            end = start + len(audio)
            spans.append((start / trate, end / trate, clip.get("name")))
            if end > len(track):
                track = np.concatenate([track, np.zeros(end - len(track))])
            track[start:end] += audio
            nclips += 1
        spans.sort()
        for (a0, a1, an), (b0, b1, bn) in zip(spans, spans[1:]):
            if b0 < a1 - 1e-3:
                raise SystemExit(f"clips {an!r} and {bn!r} overlap ({a1:.3f} > {b0:.3f}): clip positions misread")
        if trate != rate:
            from math import gcd
            from scipy.signal import resample_poly
            g = gcd(rate, trate)
            track = resample_poly(track, rate // g, trate // g)
        if len(track) > len(mix):
            mix = np.concatenate([mix, np.zeros(len(track) - len(mix))])
        mix[:len(track)] += track * gain
        report.append(f"track {tr.get('name')!r}: {nclips} clip(s) at {trate} Hz, gain {gain}; "
                      + ", ".join(f"{a:.2f}-{b:.2f}" for a, b, _ in spans))

    # leading silence before the first clip is not part of the recording
    nz = np.nonzero(np.abs(mix) > 0)[0]
    if len(nz):
        mix = mix[nz[0]:nz[-1] + 1]
    peak = float(np.abs(mix).max()) if len(mix) else 0.0
    # 32-bit float WAV (WAVE_FORMAT_IEEE_FLOAT): keeps the project's float samples as they are
    write_float_wav(args.out, mix, rate)
    for line in report:
        print(line)
    print(f"{args.project}: rate {rate} Hz, {len(mix) / rate:.2f} s, peak {20 * np.log10(peak + 1e-12):.2f} dBFS -> {args.out}")


def write_float_wav(path, x, rate):
    data = x.astype("<f4").tobytes()
    fmt = struct.pack("<HHIIHH", 3, 1, rate, rate * 4, 4, 32)
    with open(path, "wb") as f:
        f.write(b"RIFF" + struct.pack("<I", 4 + 8 + len(fmt) + 8 + len(data)) + b"WAVE")
        f.write(b"fmt " + struct.pack("<I", len(fmt)) + fmt)
        f.write(b"data" + struct.pack("<I", len(data)) + data)


if __name__ == "__main__":
    sys.exit(main())
