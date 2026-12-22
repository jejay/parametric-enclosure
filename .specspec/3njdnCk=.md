---
id: 3njdnCk=
type: implementation
parents:
- tMTRMfs=
- kL30iyk=
- iUrnS1k=
- UFzolZM=
- emDfkm8=
sources:
- path: firmware/ball/ball.ino
- path: firmware/ball/partitions.csv
- path: firmware/ball/README.md
---
# Firmware in firmware/ball

ball.ino is the firmware the first ball ran, with the planned pins. At every start the servo receives its rest pulses before the 5 V rail comes on. A figure on the spot is read with a plain inventory. Its MP3 plays from the partition audio to the end with the LED in the figure's colour, and for the Pikachu figure the servo is ramped to release, held there one second and ramped back, 100 ms after the message. A figure plays again after 2 s off the spot; unknown tags are ignored. After 30 s without an event, and without a computer on USB, it sleeps with the off levels held, armed to wake on the opposite hall level and by a 30-minute timer. The battery broadcast follows the format in its README. partitions.csv splits the flash.

Bounds: playback, colours, the opening by Pikachu, sleep, the hall wake, the timer wake and the broadcast were tested on the first ball, whose servo sat on another pad. The sleep current was not measured. The hall switch caught Pikachu's magnet as the figure was put down, not reliably while it stood. No privacy unlock is implemented: a figure that a Toniebox has locked is not read.
