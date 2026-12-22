# Ball Battery

An Android app that shows the ball's battery from its Bluetooth broadcast (`firmware/ball`). No connection, no pairing, no network: the app only listens.

## What it shows

- The newest reading, large: percent and voltage, and how old it is.
- **Newest readings:** the three newest, with their time.
- **About an hour ago:** the reading closest to one hour ago, among those at least half an hour old, if there is one.
- Tags: **at rest** for a reading taken on the ball's half-hourly timer wake, with nothing else running; **USB** if a computer was connected.

## How it listens

- **App open:** a continuous scan (low latency) for the ball's packets.
- **App closed or phone locked:** a scan handed to Android with a filter (`ScanFilter` on manufacturer data 0xFFFF, prefix `B B 1`). The phone's Bluetooth chip watches for the packets and wakes the app's `ScanReceiver` for each. This is registered every time the app is opened and again after the phone restarts.
- Every reading is stored once (by its sequence number) in the app's private storage, for 7 days.

Phones that stop background apps hard need the app exempted. On Xiaomi phones, for example, background readings need two settings for the app (button **App settings**): Battery saver "No restrictions", and Autostart on. Force-stopping or swiping the app away can end the background scan until the app is opened again. In deep power saving, Android may deliver background readings late or in batches; the time shown is when the phone received it.

The permission asked for is "Nearby devices" (`BLUETOOTH_SCAN`, declared `neverForLocation`).

## Build and install

Kotlin and Jetpack Compose, Android Gradle Plugin 9.2.1, Gradle 9.4.1, `minSdk` 33, built with the JDK that comes with Android Studio. `local.properties` holds `sdk.dir`.

```powershell
$env:JAVA_HOME = "C:\Program Files\Android\Android Studio\jbr"
cd android\ball_battery
.\gradlew.bat assembleDebug
& "$env:LOCALAPPDATA\Android\Sdk\platform-tools\adb.exe" install -r app\build\outputs\apk\debug\app-debug.apk
```

On a Xiaomi phone, `adb install` needs **Install via USB** in the developer options, and the prompt on the phone confirmed.
