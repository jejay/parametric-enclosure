---
id: Am-bVwc=
type: implementation
parents:
- tMTRMfs=
- iUrnS1k=
- 8lU2s9w=
sources:
- path: docs/electronics.md
---
# Wiring and behaviour in docs/electronics.md

The document opens with the block diagram and the schematic of the whole circuit, with tables of the loose parts and of the pads that stay empty. It fixes the power rails, the pull-downs that keep the 5 V rail and the amplifier off and why they are 4.7 kOhm, the net list with the pin of every signal, the twelve wires and two plugs of the harness to the grass tongue, the reader protocol, the magnets that the hall switch is laid out for, and the behaviour of the firmware: sleep, wake, the timer wake, playback, opening and the battery broadcast, including the wake rule for a figure that stays on the spot, each with its reference into the research notes.

Bounds: the first ball was built with this wiring, with two exceptions on that ball: two pads of the controller broke, so its servo sat on another pad, and the capacitor C3 across the servo was left out because the boost converter failed to start with it. Nothing else has been measured beyond what README.md reports.
