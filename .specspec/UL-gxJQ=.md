---
id: UL-gxJQ=
type: implementation
parents:
- kL30iyk=
sources:
- path: android/ball_battery/app/src/main/java/local/ball/battery/Ball.kt
- path: android/ball_battery/app/src/main/java/local/ball/battery/MainActivity.kt
- path: android/ball_battery/app/src/main/AndroidManifest.xml
- path: android/ball_battery/README.md
---
# Android app in android/ball_battery

Ball.kt holds the format of the broadcast and the background scan: a filter on company 0xFFFF and the prefix B B 1, handed to Android with a PendingIntent and registered again after the phone restarts. Each reading is stored once per sequence number, for 7 days. MainActivity.kt listens continuously while the app is open and shows the readings.

Bounds: background readings arrived on the owner's phone once its manufacturer's autostart and battery restrictions were lifted for the app. How promptly readings arrive in deep power saving depends on the phone.
