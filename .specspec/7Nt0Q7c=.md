---
id: 7Nt0Q7c=
type: implementation
parents:
- tMTRMfs=
- UFzolZM=
sources:
- path: tools/make_demo_clips.py
- path: tools/make_audio_image.py
- path: tools/aup3_export.py
- path: tools/serial_log.py
---
# Tools for the messages and the console

make_demo_clips.py synthesises four short jingles that stand in for recordings, free of any rights. make_audio_image.py prepares recordings for the 40 mm speaker (high-pass at 200 Hz, fades, one loudness for all clips, a look-ahead limiter) and packs them as MP3 into the image for the partition audio. aup3_export.py exports Tenacity or Audacity projects without opening them. serial_log.py reads the console of the ball without the Arduino IDE.

Bounds: the image format is the one ball.ino reads. The loudness and the bitrate were chosen by ear on the first ball.
