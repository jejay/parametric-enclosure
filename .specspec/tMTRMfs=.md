---
id: tMTRMfs=
type: requirement
parents:
- otMd0TA=
- fstOLa0=
---
# ESP32-S3 with Bluetooth LE and 16 MB of flash

A Seeed XIAO ESP32-S3 Plus runs the device. The recorded messages are MP3 files in the controller's flash and play without any phone once a figure on the grass has woken it. Its Bluetooth LE radio only broadcasts the battery level.

The flash is split into 3 MB for the firmware and a raw partition of 13.5 MB for the messages, about 9 minutes at 192 kbit/s. The messages are written over USB once and survive every firmware upload. The decoder that comes with the ESP32 core plays them, so audio needs neither an extra library nor PSRAM.

Between uses the controller sleeps. The hall switch wakes it for a figure, its own timer every 30 minutes for the battery broadcast.

Live audio from the phone is not possible with this chip.

Origin: agent conclusion (research/07_firmware_app_feasibility.md, docs/electronics.md), revised in December 2026 to what the first ball ran: messages written over USB into a raw partition instead of uploaded over Bluetooth into LittleFS, and Bluetooth reduced to the battery broadcast once the phone no longer controls the ball.
