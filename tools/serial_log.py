"""Keep the XIAO's USB serial port open and log every line with a timestamp.

Used instead of the Serial Monitor of the Arduino IDE. Run it from the
repository root:

    uv run --no-project --with pyserial python tools/serial_log.py --log LOG [--port COM8]

- Without --port it finds the board by Espressif's USB vendor id (0x303A).
- It opens the port with DTR and RTS low, so that opening it does not reset the
  chip, and reopens it whenever it disappears (reset, re-plug).
- Lines appended to LOG.cmd are sent to the board, one per line.
- While LOG.pause exists it closes the port and waits, so that an upload can use
  it; delete the file and it reopens the port.
- With --seconds N it stops by itself after N seconds: a bounded read, with
  nothing left running.
Stop it with Ctrl+C.
"""

import argparse
import datetime as dt
import os
import sys
import time

import serial
from serial.tools import list_ports

ESPRESSIF_VID = 0x303A


def now():
    return dt.datetime.now().strftime("%H:%M:%S.%f")[:-3]


def find_port():
    for p in list_ports.comports():
        if p.vid == ESPRESSIF_VID:
            return p.device
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--log", required=True, help="log file, appended to")
    ap.add_argument("--port", help="serial port, e.g. COM8 (default: find the board)")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--seconds", type=float, help="stop after this many seconds (default: run until Ctrl+C)")
    args = ap.parse_args()

    cmd_path = args.log + ".cmd"
    pause_path = args.log + ".pause"
    cmd_offset = os.path.getsize(cmd_path) if os.path.exists(cmd_path) else 0
    deadline = time.monotonic() + args.seconds if args.seconds else None

    with open(args.log, "a", encoding="utf-8", buffering=1) as log:
        def note(text):
            log.write(f"{now()}  --- {text}\n")

        note(f"logger started (pid {os.getpid()})")
        ser = None
        partial = b""
        while True:
            try:
                if deadline and time.monotonic() >= deadline:
                    if ser:
                        ser.close()
                    note("logger stopped: time is up")
                    return 0
                if os.path.exists(pause_path):
                    if ser:
                        ser.close()
                        ser = None
                        note("paused, port released")
                    time.sleep(0.3)
                    continue
                if ser is None:
                    port = args.port or find_port()
                    if not port:
                        time.sleep(0.5)
                        continue
                    s = serial.Serial()
                    s.port, s.baudrate, s.timeout = port, args.baud, 0.1
                    s.dtr = False
                    s.rts = False
                    s.open()
                    ser = s
                    note(f"opened {port}")

                data = ser.read(4096)
                if data:
                    partial += data
                    *lines, partial = partial.split(b"\n")
                    for line in lines:
                        text = line.rstrip(b"\r").decode("utf-8", "replace")
                        log.write(f"{now()}  {text}\n")

                if os.path.exists(cmd_path) and os.path.getsize(cmd_path) > cmd_offset:
                    with open(cmd_path, "rb") as f:
                        f.seek(cmd_offset)
                        new = f.read()
                    cmd_offset += len(new)
                    for c in new.decode("utf-8", "replace").splitlines():
                        ser.write(c.encode() + b"\n")
                        note(f"sent: {c}")
            except (serial.SerialException, OSError) as e:
                if ser:
                    try:
                        ser.close()
                    except Exception:
                        pass
                    ser = None
                    note(f"port lost ({e.__class__.__name__}), waiting for it")
                time.sleep(0.5)
            except KeyboardInterrupt:
                note("logger stopped")
                return 0


if __name__ == "__main__":
    sys.exit(main())
