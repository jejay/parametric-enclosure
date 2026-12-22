# Firmware of the ball

The firmware for the Seeed XIAO ESP32-S3 Plus in the ball, wired as in `docs/electronics.md`. It is the software the first ball ran when it was used for the proposal, with the pins of the plan.

## What it does

| Event | Reaction |
| --- | --- |
| A figure is put down | Its recording plays once, all the way through. The button LED shows the figure's colour while it plays and goes dark at the end. |
| Pikachu's recording has ended | 100 ms later the latch servo ramps to release, stays there one second and ramps back to rest: the lid jumps open. Every time Pikachu is put down. |
| The figure is lifted during its recording | Nothing: the recording plays to the end, and Pikachu's opening follows. The reader is off while a recording plays. |
| The figure is lifted and put back | It plays again only after it was away for at least 2 s, so a reader that misses a few polls does not replay it. Another figure plays at once. |
| An unknown tag, or a misread | Ignored; the figure on the spot stays what it was. |
| A figure already stands on the spot at power-on, reset or flashing | It is taken as known and not played. |
| Nothing happens for 30 s, no computer on USB | Deep sleep: 5 V off, amplifier off, reader in hard power-down. |
| Asleep, a magnet arrives at the hall switch (figure put down) | Wake, start, read, play. |
| Asleep, the magnet leaves (figure lifted) | Wake for a moment, note the time, sleep again. |
| Asleep for 30 min | Wake by its own timer, measure the battery at rest, broadcast it for 6 s, sleep again, without switching on 5 V, reader or servo. |

The wake is armed for the opposite of the hall level at the time the ball falls asleep, so a figure left standing on the spot does not keep waking it (`docs/electronics.md`, "A figure that stays"). With USB to a computer the ball stays awake, so that it can be flashed and its console read.

## Battery broadcast

While awake the ball measures the battery between two reader polls every 20 s and broadcasts it for 1.5 s, one advertisement every 100 ms; on a timer wake the broadcast lasts 6 s, longer than a phone's background scan cycle. It is a non-connectable Bluetooth LE advertisement without a name, so nothing has to be paired and nothing reveals what the ball is:

| Bytes | Content |
| --- | --- |
| `02 01 04` | flags |
| `0C FF FF FF` | manufacturer data, company id 0xFFFF (the id reserved for tests) |
| `42 42 01` | `B` `B`, version 1 |
| 1 byte | bit 0: reading plausible; bit 1: taken on a timer wake, at rest; bit 2: USB connected |
| 2 bytes | battery in mV, little endian |
| 1 byte | charge in percent, from a resting Li-ion curve (255 = not plausible) |
| 2 bytes | sequence number of the reading, little endian |

The Android app in `android/ball_battery` shows these readings. Percent is estimated from the voltage: it reads high while charging and a little low under load.

## Recordings

The recordings are MP3 files in a flash partition of their own, `audio` (`partitions.csv`: 3 MB for the firmware, 13.5 MB for audio, about 9 minutes at 192 kbit/s). A firmware upload never touches it: the recordings are written once with esptool and stay. The firmware decodes them with the Helix MP3 decoder that comes with the ESP32 core and plays each at its own sample rate (32, 44.1 or 48 kHz). The image holds one clip per figure, found by the `clip` name in the `FIGURES` table.

The repository ships no recordings. `tools/make_demo_clips.py` synthesises four short jingles, one per figure, so that a new ball can be tested at once:

```powershell
$w = "$env:TEMP\ball_audio"
uv run --no-project --with numpy python tools/make_demo_clips.py $w
uv run --no-project --with numpy --with scipy --with lameenc --with pyloudnorm python tools/make_audio_image.py `
    --hp 200 --loudness -17 --out "$w\audio.bin" `
    Pikachu="$w\Pikachu.wav" Glumanda="$w\Glumanda.wav" Bisasam="$w\Bisasam.wav" Schiggy="$w\Schiggy.wav"
$esptool = (Get-ChildItem "$env:LOCALAPPDATA\Arduino15\packages\esp32\tools\esptool_py" -Recurse -Filter esptool.exe)[0].FullName
& $esptool --chip esp32s3 --port COM8 --baud 921600 write-flash 0x310000 "$w\audio.bin"
```

For your own messages, record one WAV per figure (mono or stereo, 32, 44.1 or 48 kHz) and give those files to `make_audio_image.py` instead. It prepares them for the 40 mm speaker: a high-pass at 200 Hz (the speaker plays nothing below and only distorts on it), 10 ms fades, every clip brought to the same loudness (`--loudness`, in LUFS) with a look-ahead limiter holding the peaks at −1.5 dBFS, then MP3 mono at 192 kbit/s. Without `--loudness` it only scales all clips down together when a peak would clip. Recordings kept as Tenacity or Audacity projects can be exported without opening them: `uv run --no-project --with numpy --with scipy python tools/aup3_export.py project.aup3 clip.wav` mixes the project as the program would, read-only.

The first ball played messages of 39 to 96 s, matched to −17 LUFS, at volume 100.

## Build and flash

Arduino core `esp32` 3.3.x, board **XIAO_ESP32S3_Plus**. `partitions.csv` in this folder is picked up by the core automatically. The reader library, `tueddy/PN5180-Library` at tag `2.3.7`, is not in the Arduino library index; clone it and pass it to the compiler. Everything else (BLE on NimBLE, I2S, the MP3 decoder) comes with the core.

```powershell
git clone --branch 2.3.7 https://github.com/tueddy/PN5180-Library $env:TEMP\PN5180-Library
$cli = "$env:LOCALAPPDATA\Programs\Arduino IDE\resources\app\lib\backend\resources\arduino-cli.exe"
& $cli compile --fqbn esp32:esp32:XIAO_ESP32S3_Plus --library $env:TEMP\PN5180-Library firmware\ball --build-path $env:TEMP\build_ball
& $cli upload -p COM8 --fqbn esp32:esp32:XIAO_ESP32S3_Plus --input-dir $env:TEMP\build_ball firmware\ball
```

The first upload writes the partition table; write the audio image after it. The ball has to be awake to be flashed: with USB to a computer it stays awake once it is; if it sleeps, put a figure down or press the reset button of the XIAO.

## Setting up a new ball

1. **Flash** the firmware and an audio image as above, with a cell in and the XIAO on USB.
2. **The figures.** The `FIGURES` table holds the UIDs of the four figures of the first build. Put each of your figures down and read its UID in the console: an unknown tag is logged as `unknown tag E0 04 03 ... ignored`. Enter the UIDs, and the LED colour you want, and flash again. Fresh figures that have never been on a Toniebox answer a plain inventory; the first build needed no privacy password (`docs/electronics.md`, "Reader and Tonies").
3. **The servo.** At every start the servo is sent to its rest pulse before it gets power, so after the first start it stands at rest: that is when the horn is pushed on (building manual, section 6). Correct `SERVO_REST_US` and `SERVO_RELEASE_US` by eye, then test the latch with `open`. The firmware remembers the pulse it last left the servo at and ramps to a changed rest instead of jumping.
4. **The hall switch.** `hallled` lights the LED white whenever the switch sees a magnet: move each figure about the spot and check that it wakes the ball where it is put down. Every arrival is also logged with the hall level.

## Console

Over the XIAO's USB port at 115200 baud; `tools/serial_log.py` logs it and sends commands without the Arduino IDE.

| Command | Effect |
| --- | --- |
| `status` | figure on the spot, hall level, volume, openings, battery, time left before sleep |
| `play N` | play clip N |
| `open` | one opening: rest, release, one second, rest |
| `vol N` | volume 0 to 100, kept across restarts (default 100) |
| `batt`, `hall`, `audio` | battery reading, hall level, the clips in the audio partition |
| `hallled` | LED white while the hall switch sees a magnet, until the next restart |
| `sleep`, `sleep N` | sleep now; with N the first timer wake comes after N seconds, for a test |
| `boots`, `clearboots` | the boot record: one letter per start (`P` power-on, `B` brown-out, `U` USB, `H` hall wake, ...), `+` the 5 V switch-on was survived, `o` an opening was completed |

## Settings in the sketch

- Pins: at the top, as in the net list of `docs/electronics.md`. If a pad of the XIAO breaks, another free pad is one constant.
- `SERVO_REST_US`, `SERVO_RELEASE_US`: the latch positions; `SERVO_LIMIT_LO_US`, `SERVO_LIMIT_HI_US`: nothing outside them ever reaches the servo.
- `FIGURES`: UID, clip name, LED colour, and whether the figure opens the lid.
- `LIFT_MS` 2 s, `IDLE_SLEEP_MS` 30 s, `TIMER_WAKE_S` 30 min, `BLE_PERIOD_MS` 20 s, `OPEN_DELAY_MS` 100 ms; `SLEEP_ENABLED` false keeps the ball awake.
- `VBAT_SCALE`: the ratio of the battery divider; compare once with a meter and adjust if they differ.
