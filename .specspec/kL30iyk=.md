---
id: kL30iyk=
type: requirement
parents:
- otMd0TA=
- 8JHAWVE=
---
# The battery level is broadcast, without pairing

While awake, the ball measures its battery between two reader polls every 20 s and broadcasts it for 1.5 s as a non-connectable Bluetooth LE advertisement without a name: manufacturer data under the test company id 0xFFFF with the voltage, a charge estimate from a resting Li-ion curve and a sequence number. From sleep it wakes every 30 minutes, measures with nothing else running and broadcasts for 6 s, longer than the background scan cycle of a phone.

The phone app listens with a filtered scan that Android keeps running while the app is closed and the phone locked. It stores each reading once and shows the three newest and the one closest to an hour ago.

Why a broadcast: a Wi-Fi access point, tried first on the bench, keeps its radio on and costs about 100 mA for as long as it runs. An advertisement every 20 s costs a small fraction of that, needs no pairing, and leaves the phone on its own networks. Nothing in it names the device.

Bounds: the percentage is estimated from the voltage, so it reads high while the cell charges and low under load. A sleeping ball broadcasts only on its timer wakes.

Origin: owner request of December 2026 (the battery on the phone, broadcast only while awake and every 20 s, and a self-wake every half hour); agent conclusion for the format.
