// The ball: every figure plays its own recording, with the button LED in the
// figure's colour for as long as the recording plays. Pikachu also opens the
// lid: 100 ms after its recording has ended, the latch servo moves to release,
// stays there for one second and comes back. Between uses the ball sleeps.
//
// Figures. A figure is recognised by the UID of its tag (fresh figures answer
// a plain ISO 15693 inventory, no password). Its recording plays once, all the
// way through; nothing interrupts it, and the reader is off meanwhile. It plays
// again only after the figure has been away from the spot for LIFT_MS (2 s)
// and is put back, so a reader that misses a few polls does not replay it.
// Another figure plays at once.
//
// Recordings. MP3 files in the flash partition `audio` (partitions.csv),
// written with esptool from an image made by tools/make_audio_image.py. They
// are decoded with the Helix MP3 decoder that comes with the ESP32 core and
// played at their own sample rate (44.1 or 48 kHz).
//
// Sleep. Without USB to a computer the ball goes to deep sleep IDLE_SLEEP_MS
// after the last thing that happened. It wakes:
//   - when the hall switch on D0 changes: a magnet arrives (figure put down:
//     full start, read, play) or leaves (figure lifted: note the time, sleep
//     again). The wake is armed for the opposite of the level at sleep time,
//     so a figure left standing does not keep waking the ball;
//   - every TIMER_WAKE_S (30 min) by its own timer: it measures the battery,
//     broadcasts it for TIMER_BURST_MS and sleeps again, without switching on
//     the 5 V rail, the reader or the servo.
// With USB to a computer it stays awake (for flashing and the serial log);
// the console command "sleep" sends it to sleep anyway.
//
// Battery broadcast. Only while awake: every BLE_PERIOD_MS (20 s) the battery
// is measured between two polls and broadcast for BLE_BURST_MS, as a
// non-connectable Bluetooth LE advertisement without a name: manufacturer
// data, company id 0xFFFF (reserved for tests), payload
//   'B' 'B' version flags mV(lo hi) percent seq(lo hi)
// flags: bit 0 reading plausible, bit 1 taken on a timer wake (at rest),
// bit 2 USB connected. seq counts readings; the phone app drops repeats.
//
// Servo: pulses start at rest before the servo gets power, moves are ramped
// (20 us per 20 ms frame), nothing outside SERVO_LIMIT_LO_US..SERVO_LIMIT_HI_US
// ever reaches it, every move is time-limited, and it is never left holding.
// Reader field, audio and servo never run together (docs/electronics.md).
//
// Pins as in docs/electronics.md: hall switch D0 (GPIO1), battery divider D1
// (GPIO2), reader BUSY 4, RST 5, NSS 6, SCK 7, MISO 8, MOSI 9; I2S DIN 38,
// BCLK 39, LRC 40, amplifier SD 13; 5 V enable 12; LED data 41; servo D15
// (GPIO42). Another pad for a signal is one constant below.
//
// Console (optional, over USB): status | play N | open | vol N | batt | hall |
// hallled | audio | sleep [N] | boots | clearboots. "hallled" lights the LED
// white while the hall switch sees a magnet, to find where a figure triggers it. "sleep 60" makes the first timer wake
// come after 60 s instead of 30 min, for a test; later ones are 30 min again.
//
// Library: tueddy/PN5180-Library, tag 2.3.7 (see README.md in this folder).
// Everything else comes with the ESP32 core 3.3.x (BLE runs on NimBLE).

#include <Arduino.h>
#include <Preferences.h>
#include <esp_system.h>
#include <esp_sleep.h>
#include <esp_partition.h>
#include <driver/gpio.h>
#include <driver/rtc_io.h>
#include <sys/time.h>
#include <SPI.h>
#include <ESP_I2S.h>
#include <PN5180.h>
#include <PN5180ISO15693.h>
#include <BLEDevice.h>
#include <BLEAdvertising.h>
#include "mp3dec.h"

// ------------------------------------------------------------------- pins --
const int PIN_HALL = 1;                      // D0: hall switch, low while a magnet is over it
const int PIN_VBAT = 2;                      // D1: battery divider R1 2 MOhm / R2 1 MOhm, C1 100 nF
const int PIN_BUSY = 4, PIN_RST = 5, PIN_NSS = 6, PIN_SCK = 7, PIN_MISO = 8, PIN_MOSI = 9;
const int PIN_DIN = 38, PIN_BCLK = 39, PIN_LRC = 40, PIN_AMP_SD = 13;
const int PIN_BOOST_EN = 12, PIN_LED = 41;
const int PIN_SERVO = 42;                    // D15

// ------------------------------------------------------------------ servo --
// The values of the first build. The horn is pushed onto the shaft while the
// servo holds the rest pulse (building manual, section 6, step 1); both values
// are then corrected by eye, about 11 us per degree, release about 41 degrees
// (450 us) beyond rest. Change both together, and never beyond the pawl.
const int SERVO_REST_US = 1586;              // lid latched: the arm stands clear of the pawl
const int SERVO_RELEASE_US = 2036;           // pawl turned out of the hook's way
const int SERVO_LIMIT_LO_US = 1200, SERVO_LIMIT_HI_US = 2200;   // nothing outside ever reaches the servo
const int SERVO_STEP_US = 20;                // ramp: this much per 20 ms frame, about 1.8 degrees
const uint32_t SERVO_FRAME_MS = 20;
const uint32_t SERVO_PREPULSE_MS = 60;       // rest pulses before the servo gets power
const uint32_t SERVO_SETTLE_MS = 300;        // rest pulses after the start and after an opening
const uint32_t SERVO_OPEN_MS = 1000;         // time at release
const uint32_t OPEN_DELAY_MS = 100;          // from the end of Pikachu's recording to the opening
static_assert(SERVO_REST_US >= SERVO_LIMIT_LO_US && SERVO_RELEASE_US <= SERVO_LIMIT_HI_US &&
              SERVO_REST_US < SERVO_RELEASE_US, "servo pulse widths outside the limits, or rest not below release");

// --------------------------------------------------------------- behaviour --
const uint32_t LIFT_MS = 2000;               // a figure away this long counts as lifted; put back, it plays again
const uint32_t POLL_PAUSE_MS = 100;
const uint32_t SPI_HZ = 1000000;
const uint16_t CMD_TIMEOUT_MS = 200;
const bool SLEEP_ENABLED = true;
const uint32_t IDLE_SLEEP_MS = 30000;        // awake this long after the last event, then sleep (not on USB)
const uint64_t TIMER_WAKE_S = 30 * 60;       // battery broadcast from sleep
const uint32_t TIMER_BURST_MS = 6000;        // broadcast length on a timer wake: longer than a phone's scan cycle
const uint32_t BLE_PERIOD_MS = 20000;        // awake: one battery broadcast every 20 s ...
const uint32_t BLE_BURST_MS = 1500;          // ... lasting this long, one advertisement every 100 ms
const uint32_t SUMMARY_MS = 10000;
const uint32_t START_DELAY_MS = 4000;        // on a cold start with USB: lets a serial logger reopen the port
const float VBAT_SCALE = 3.0f;               // (R1 + R2) / R2
const uint8_t LED_BRIGHT = 60;               // of 255
const int DEFAULT_VOLUME = 100;              // 0..100, changed with "vol N" and kept in NVS

struct Figure { const char* uid; const char* clip; uint8_t r, g, b; bool opens; };
const Figure FIGURES[] = {                   // the figures of the first build: put in the UIDs of yours
  {"E0 04 03 50 29 18 9E E8", "Pikachu",  255, 170,   0, true },   // yellow; opens the lid
  {"E0 04 03 50 29 5B 0F C3", "Glumanda", 255,  50,   0, false},   // orange
  {"E0 04 03 50 29 0A C3 30", "Bisasam",    0, 255,  40, false},   // green
  {"E0 04 03 50 29 55 32 18", "Schiggy",    0,  90, 255, false},   // blue
};
const int N_FIGURES = sizeof(FIGURES) / sizeof(FIGURES[0]);

struct ClipEntry { char name[16]; uint32_t offset, length, rate, samples; };
struct Battery { int adcMv; int mv; int percent; bool plausible; };

// --------------------------------------------------- kept across deep sleep --
RTC_DATA_ATTR uint32_t rtcMagic = 0;
RTC_DATA_ATTR uint16_t rtcSeq = 0;           // battery reading counter
RTC_DATA_ATTR char rtcUid[24] = "";          // figure on the spot when the ball went to sleep
RTC_DATA_ATTR int64_t rtcLiftUs = 0;         // when the hall switch saw it leave, 0 = not since
const uint32_t RTC_MAGIC = 0xBA11C0DE;

PN5180ISO15693 nfc(PIN_NSS, PIN_BUSY, PIN_RST);
I2SClass i2s;
int volume = DEFAULT_VOLUME;

int64_t nowUs() { struct timeval tv; gettimeofday(&tv, nullptr); return (int64_t)tv.tv_sec * 1000000 + tv.tv_usec; }
void stamp() { Serial.printf("[%7.1f s] ", millis() / 1000.0f); }
bool usbHost() { return HWCDC::isPlugged(); }

// ------------------------------------------------------------ boot record --
// One letter per full start, the last 60 characters, oldest first: P power-on
// (also: the cell's protection came back), B brown-out, U USB reset, S software,
// W watchdog, X crash, E reset pin, H hall wake, ? other. After a letter:
// + the 5 V switch-on was survived, o an opening was completed. Timer wakes and
// lift wakes are not recorded: they happen every half hour.
String bootHistory;
uint32_t bootCount = 0;

char resetLetter() {
  if (esp_sleep_get_wakeup_cause() == ESP_SLEEP_WAKEUP_EXT0) return 'H';
  switch (esp_reset_reason()) {
    case ESP_RST_POWERON: return 'P';
    case ESP_RST_BROWNOUT: return 'B';
    case ESP_RST_USB: return 'U';
    case ESP_RST_SW: return 'S';
    case ESP_RST_INT_WDT: case ESP_RST_TASK_WDT: case ESP_RST_WDT: return 'W';
    case ESP_RST_PANIC: return 'X';
    case ESP_RST_EXT: return 'E';
    default: return '?';
  }
}

void recordBoot() {
  Preferences p;
  p.begin("boots", false);
  bootCount = p.getUInt("n", 0) + 1;
  bootHistory = p.getString("h", "") + resetLetter();
  if (bootHistory.length() > 60) bootHistory = bootHistory.substring(bootHistory.length() - 60);
  p.putUInt("n", bootCount);
  p.putString("h", bootHistory);
  p.end();
}

void markBoot(char c) {
  bootHistory += c;
  Preferences p;
  p.begin("boots", false);
  p.putString("h", bootHistory);
  p.end();
}

void printBoots() {
  Serial.printf("boot %lu; starts, oldest first: %s\n", (unsigned long)bootCount, bootHistory.c_str());
}

// ----------------------------------------------------------------- battery --
const int SOC_MV[] =  {3270, 3610, 3690, 3710, 3730, 3750, 3770, 3790, 3800, 3820, 3840,
                       3850, 3870, 3910, 3950, 3980, 4020, 4080, 4110, 4150, 4200};
const int SOC_PCT[] = {   0,    5,   10,   15,   20,   25,   30,   35,   40,   45,   50,
                         55,   60,   65,   70,   75,   80,   85,   90,   95,  100};

int percentFor(int mv) {
  const int n = sizeof(SOC_MV) / sizeof(SOC_MV[0]);
  if (mv <= SOC_MV[0]) return 0;
  if (mv >= SOC_MV[n - 1]) return 100;
  for (int i = 1; i < n; i++)
    if (mv < SOC_MV[i])
      return SOC_PCT[i - 1] + (SOC_PCT[i] - SOC_PCT[i - 1]) * (mv - SOC_MV[i - 1]) / (SOC_MV[i] - SOC_MV[i - 1]);
  return 100;
}

Battery readBattery() {
  uint32_t sum = 0;
  for (int i = 0; i < 32; i++) sum += analogReadMilliVolts(PIN_VBAT);
  Battery b;
  b.adcMv = sum / 32;
  b.mv = (int)(b.adcMv * VBAT_SCALE + 0.5f);
  b.plausible = b.mv >= 2500 && b.mv <= 4500;
  b.percent = b.plausible ? percentFor(b.mv) : -1;
  return b;
}

// --------------------------------------------------------------------- BLE --
const uint8_t BLE_FLAG_PLAUSIBLE = 1, BLE_FLAG_TIMER = 2, BLE_FLAG_USB = 4;
BLEAdvertising* adv = nullptr;
bool bleOn = false;
uint32_t bleOffAt = 0, lastBroadcast = 0;
Battery lastBattery = {0, 0, -1, false};

void bleInit() {
  if (adv) return;
  BLEDevice::init("");
  adv = BLEDevice::getAdvertising();
  adv->setAdvertisementType(BLE_GAP_CONN_MODE_NON);
  adv->setScanResponse(false);
  adv->setMinInterval(160);                  // x 0.625 ms = 100 ms
  adv->setMaxInterval(160);
}

void bleStop() {
  if (adv && bleOn) adv->stop();
  bleOn = false;
}

// New reading -> advertisement data -> a burst of `ms` milliseconds.
void broadcast(const Battery& b, uint8_t flags, uint32_t ms) {
  bleInit();
  bleStop();
  rtcSeq++;
  if (b.plausible) flags |= BLE_FLAG_PLAUSIBLE;
  if (usbHost()) flags |= BLE_FLAG_USB;
  const uint16_t mv = b.mv < 0 ? 0 : b.mv;
  const uint8_t pct = b.percent < 0 ? 255 : b.percent;
  uint8_t ad[] = {
    0x02, 0x01, 0x04,                        // flags: no BR/EDR, not discoverable
    0x0C, 0xFF, 0xFF, 0xFF,                  // manufacturer data, company 0xFFFF
    'B', 'B', 1, flags, (uint8_t)(mv & 0xFF), (uint8_t)(mv >> 8), pct,
    (uint8_t)(rtcSeq & 0xFF), (uint8_t)(rtcSeq >> 8),
  };
  BLEAdvertisementData data;
  data.addData((char*)ad, sizeof(ad));
  adv->setAdvertisementData(data);
  bleOn = adv->start();
  bleOffAt = millis() + ms;
  lastBroadcast = millis();
}

// ends a burst on time; called from every loop that waits
void serviceBle() {
  if (bleOn && (int32_t)(millis() - bleOffAt) >= 0) bleStop();
}

void waitServiced(uint32_t ms) {
  uint32_t t0 = millis();
  while (millis() - t0 < ms) { serviceBle(); delay(5); }
}

// --------------------------------------------------------------------- LED --
uint8_t ledNow[3] = {0, 0, 0};

void ledSet(uint8_t r, uint8_t g, uint8_t b) {
  ledNow[0] = r; ledNow[1] = g; ledNow[2] = b;
  rgbLedWrite(PIN_LED, r * LED_BRIGHT / 255, g * LED_BRIGHT / 255, b * LED_BRIGHT / 255);
}

void ledFadeTo(uint8_t r, uint8_t g, uint8_t b, uint32_t ms) {
  const uint8_t from[3] = {ledNow[0], ledNow[1], ledNow[2]};
  const uint8_t to[3] = {r, g, b};
  const int steps = max(1, (int)(ms / 10));
  for (int i = 1; i <= steps; i++) {
    uint8_t c[3];
    for (int k = 0; k < 3; k++) c[k] = from[k] + (to[k] - from[k]) * i / steps;
    ledSet(c[0], c[1], c[2]);
    delay(10);
  }
}

// ------------------------------------------------------------------- audio --
const esp_partition_t* audioPart = nullptr;
ClipEntry clips[8];
int nClips = 0;
HMP3Decoder mp3 = nullptr;
uint8_t mp3In[4096];
int16_t mp3Out[MAX_NCHAN * MAX_NGRAN * MAX_NSAMP];
int16_t frames[MAX_NGRAN * MAX_NSAMP * 2];

bool loadAudioTable() {
  audioPart = esp_partition_find_first(ESP_PARTITION_TYPE_DATA, (esp_partition_subtype_t)0x40, "audio");
  if (!audioPart) { Serial.println("audio: no partition 'audio' (partitions.csv not used?)"); return false; }
  uint8_t head[8];
  if (esp_partition_read(audioPart, 0, head, 8) != ESP_OK || memcmp(head, "AUD1", 4)) {
    Serial.println("audio: partition holds no audio image (write it with esptool, see README.md)");
    return false;
  }
  uint32_t n;
  memcpy(&n, head + 4, 4);
  nClips = min((int)n, (int)(sizeof(clips) / sizeof(clips[0])));
  esp_partition_read(audioPart, 8, clips, nClips * sizeof(ClipEntry));
  for (int i = 0; i < nClips; i++) clips[i].name[15] = 0;
  return true;
}

void printAudio() {
  if (!nClips) { Serial.println("audio: no clips"); return; }
  for (int i = 0; i < nClips; i++)
    Serial.printf("audio %d: %-10s %6.1f s, %lu Hz, %lu bytes\n", i + 1, clips[i].name,
                  (float)clips[i].samples / clips[i].rate, (unsigned long)clips[i].rate, (unsigned long)clips[i].length);
}

int clipIndex(const char* name) {
  for (int i = 0; i < nClips; i++) if (!strcmp(clips[i].name, name)) return i;
  return -1;
}

void silence(uint32_t ms, uint32_t rate) {
  memset(frames, 0, sizeof(frames));
  const uint32_t n = MAX_NGRAN * MAX_NSAMP;     // frames per write
  for (uint32_t t = 0; t < ms * rate / 1000; t += n) i2s.write((const uint8_t*)frames, n * 4);
}

// Decodes and plays one clip, all the way through. The reader must be off.
// Clocks first, then SD high; SD low again before the clocks stop.
bool playClip(int c) {
  if (c < 0 || c >= nClips) return false;
  const ClipEntry& e = clips[c];
  if (!mp3) mp3 = MP3InitDecoder();
  if (!mp3) { Serial.println("audio: no memory for the MP3 decoder"); return false; }
  digitalWrite(PIN_AMP_SD, LOW);
  i2s.setPins(PIN_BCLK, PIN_LRC, PIN_DIN);
  if (!i2s.begin(I2S_MODE_STD, e.rate, I2S_DATA_BIT_WIDTH_16BIT, I2S_SLOT_MODE_STEREO)) {
    Serial.println("audio: I2S start failed");
    return false;
  }
  silence(30, e.rate);
  digitalWrite(PIN_AMP_SD, HIGH);
  silence(30, e.rate);

  const int32_t g = volume * 256 / 100;
  uint32_t pos = 0, outSamples = 0, errors = 0;
  int left = 0;
  uint8_t* rp = mp3In;
  const uint32_t t0 = millis(), limitMs = (uint32_t)((uint64_t)e.samples * 1000 / e.rate) + 5000;
  while (millis() - t0 < limitMs) {
    if (left < MAINBUF_SIZE && pos < e.length) {           // refill
      memmove(mp3In, rp, left);
      rp = mp3In;
      uint32_t n = min((uint32_t)(sizeof(mp3In) - left), e.length - pos);
      if (esp_partition_read(audioPart, e.offset + pos, mp3In + left, n) != ESP_OK) break;
      left += n;
      pos += n;
    }
    if (left <= 0) break;
    int off = MP3FindSyncWord(rp, left);
    if (off < 0) { left = 0; if (pos >= e.length) break; continue; }
    rp += off;
    left -= off;
    const int before = left;
    int err = MP3Decode(mp3, &rp, &left, mp3Out, 0);
    if (err == ERR_MP3_INDATA_UNDERFLOW) { if (pos >= e.length) break; continue; }
    if (err == ERR_MP3_MAINDATA_UNDERFLOW) continue;        // bit reservoir not filled yet
    if (err) {
      errors++;
      if (left == before && left > 0) { rp++; left--; }
      continue;
    }
    MP3FrameInfo fi;
    MP3GetLastFrameInfo(mp3, &fi);
    const int ch = fi.nChans > 0 ? fi.nChans : 1;
    const int n = fi.outputSamps / ch;
    for (int k = 0; k < n; k++) {
      int32_t s = ch == 2 ? ((int32_t)mp3Out[2 * k] + mp3Out[2 * k + 1]) / 2 : mp3Out[k];
      int16_t v = (int16_t)((s * g) >> 8);
      frames[2 * k] = v;
      frames[2 * k + 1] = v;
    }
    i2s.write((const uint8_t*)frames, n * 4);
    outSamples += n;
    serviceBle();
  }
  silence(30, e.rate);
  digitalWrite(PIN_AMP_SD, LOW);
  i2s.end();
  stamp();
  Serial.printf("played %s: %.1f s of %.1f s, %lu decode errors\n", e.name, (float)outSamples / e.rate,
                (float)e.samples / e.rate, (unsigned long)errors);
  return true;
}

// ------------------------------------------------------------------ reader --
String hexUid(const uint8_t* u) {   // LSB comes first from the tag; print E0 first
  String s;
  for (int i = 7; i >= 0; i--) { char t[4]; snprintf(t, sizeof(t), i < 7 ? " %02X" : "%02X", u[i]); s += t; }
  return s;
}

uint32_t nPolls = 0, nErrors = 0;

bool pollTag(String& uid) {
  nfc.reset();
  bool ok = false;
  if (nfc.setupRF()) {
    uint8_t u[8];
    ok = nfc.getInventory(u) == ISO15693_EC_OK;
    if (ok) uid = hexUid(u);
  } else {
    nErrors++;
  }
  nfc.setRF_off();
  nPolls++;
  return ok;
}

int figureFor(const String& uid) {
  for (int f = 0; f < N_FIGURES; f++) if (uid == FIGURES[f].uid) return f;
  return -1;
}

// ------------------------------------------------------------------- servo --
bool servoReady = false;
int servoUs = 0;                 // pulse width being sent, 0 = no pulses
uint32_t nOpenings = 0;

void servoWrite(int us) {
  if (!servoReady) return;
  servoUs = constrain(us, SERVO_LIMIT_LO_US, SERVO_LIMIT_HI_US);
  ledcWrite(PIN_SERVO, ((uint32_t)servoUs * 16384u + 10000u) / 20000u);   // 14 bit over 20 ms
}

void servoPulsesOff() {          // the running pulse still ends at its full width
  if (!servoReady) return;
  ledcWrite(PIN_SERVO, 0);
  servoUs = 0;
  delay(2 * SERVO_FRAME_MS);
}

void servoRampTo(int us) {
  if (!servoReady) return;
  us = constrain(us, SERVO_LIMIT_LO_US, SERVO_LIMIT_HI_US);
  if (!servoUs) { servoWrite(SERVO_REST_US); delay(5 * SERVO_FRAME_MS); }
  while (servoUs != us) {
    servoWrite(servoUs + constrain(us - servoUs, -SERVO_STEP_US, SERVO_STEP_US));
    delay(SERVO_FRAME_MS);
    serviceBle();
  }
}

int storedRestUs() {             // where the servo was last left (NVS), so a changed rest is ramped to
  Preferences p;
  p.begin("servo", true);
  int us = p.getInt("rest", SERVO_REST_US);
  p.end();
  return constrain(us, SERVO_LIMIT_LO_US, SERVO_LIMIT_HI_US);
}

void storeRestUs(int us) {
  Preferences p;
  p.begin("servo", false);
  p.putInt("rest", us);
  p.end();
}

// 5 V on with the servo already receiving rest pulses and the reader in hard
// power-down; then no pulses. Nothing else is asked of the servo at start.
void railOnServoRest() {
  digitalWrite(PIN_RST, LOW);
  servoReady = ledcAttach(PIN_SERVO, 50, 14);   // duty 0 until the first servoWrite: line stays low
  if (!servoReady) Serial.println("servo: LEDC channel not available, the servo will not be moved");
  const int from = storedRestUs();
  servoWrite(from);
  delay(SERVO_PREPULSE_MS);
  digitalWrite(PIN_BOOST_EN, HIGH);
  delay(SERVO_SETTLE_MS);
  if (from != SERVO_REST_US) {
    Serial.printf("servo: rest has changed, ramping %d us -> %d us\n", from, SERVO_REST_US);
    servoRampTo(SERVO_REST_US);
    delay(SERVO_SETTLE_MS);
    storeRestUs(SERVO_REST_US);
  }
  servoPulsesOff();
  digitalWrite(PIN_RST, HIGH);
  markBoot('+');
}

// One opening: rest, ramp to release, SERVO_OPEN_MS there, ramp back, pulses off.
void openOnce() {
  if (!servoReady) { Serial.println("servo not available: no opening"); return; }
  uint32_t t0 = millis();
  digitalWrite(PIN_AMP_SD, LOW);
  digitalWrite(PIN_RST, LOW);
  servoRampTo(SERVO_RELEASE_US);
  waitServiced(SERVO_OPEN_MS);
  servoRampTo(SERVO_REST_US);
  waitServiced(SERVO_SETTLE_MS);
  servoPulsesOff();
  digitalWrite(PIN_RST, HIGH);
  nOpenings++;
  markBoot('o');
  stamp();
  Serial.printf("opening %lu done: %d -> %d -> %d us, %lu ms in all\n", (unsigned long)nOpenings, SERVO_REST_US,
                SERVO_RELEASE_US, SERVO_REST_US, (unsigned long)(millis() - t0));
}

// ------------------------------------------------------------------- sleep --
String current;                  // UID of the figure on the spot, "" = none
uint32_t lastSeen = 0;           // millis() of the last poll that saw it
uint32_t lastEvent = 0;          // millis() of the last thing that happened (for the idle sleep)
int64_t wakeUs = 0;              // when this start began
bool stayAwake = false;
bool hallLed = false;            // console "hallled": LED white while the hall switch sees a magnet

bool hallMagnet() { return digitalRead(PIN_HALL) == LOW; }

void releaseHolds() {
  gpio_hold_dis((gpio_num_t)PIN_RST);
  gpio_hold_dis((gpio_num_t)PIN_BOOST_EN);
  gpio_hold_dis((gpio_num_t)PIN_AMP_SD);
  gpio_deep_sleep_hold_dis();
  rtc_gpio_deinit((gpio_num_t)PIN_HALL);
}

// Everything off, the off levels held, wake armed for the other hall level and
// for the timer. Does not return.
void goToSleep(const char* why, uint64_t timerS = TIMER_WAKE_S) {
  bleStop();
  if (servoReady) { servoPulsesOff(); ledcDetach(PIN_SERVO); servoReady = false; }
  pinMode(PIN_SERVO, OUTPUT); digitalWrite(PIN_SERVO, LOW);
  ledSet(0, 0, 0);
  digitalWrite(PIN_AMP_SD, LOW);
  digitalWrite(PIN_BOOST_EN, LOW);
  digitalWrite(PIN_RST, LOW);
  const bool magnet = hallMagnet();
  stamp();
  Serial.printf("sleep (%s): wake on hall %s or in %llu min; figure on the spot: %s\n", why,
                magnet ? "going high (magnet leaves)" : "going low (magnet arrives)",
                (unsigned long long)(timerS / 60), rtcUid[0] ? rtcUid : "none");
  Serial.flush();
  gpio_hold_en((gpio_num_t)PIN_RST);
  gpio_hold_en((gpio_num_t)PIN_BOOST_EN);
  gpio_hold_en((gpio_num_t)PIN_AMP_SD);
  gpio_deep_sleep_hold_en();
  rtc_gpio_init((gpio_num_t)PIN_HALL);
  rtc_gpio_set_direction((gpio_num_t)PIN_HALL, RTC_GPIO_MODE_INPUT_ONLY);
  rtc_gpio_pullup_en((gpio_num_t)PIN_HALL);
  rtc_gpio_pulldown_dis((gpio_num_t)PIN_HALL);
  esp_sleep_enable_ext0_wakeup((gpio_num_t)PIN_HALL, magnet ? 1 : 0);
  esp_sleep_enable_timer_wakeup(timerS * 1000000ULL);
  esp_deep_sleep_start();
}

// Before sleeping from the awake state: the figure on the spot, if any, is
// remembered, so that lifting it and putting it back within LIFT_MS while the
// ball sleeps does not replay it.
void rememberSpot() {
  strlcpy(rtcUid, current.c_str(), sizeof(rtcUid));
  rtcLiftUs = 0;
}

// Timer wake: measure at rest, broadcast, sleep again. Returns only if a
// figure arrives meanwhile, or a computer is connected: then the full start follows.
void timerWake() {
  Battery b = readBattery();
  lastBattery = b;
  broadcast(b, BLE_FLAG_TIMER, TIMER_BURST_MS);
  bool magnet = hallMagnet();
  const uint32_t t0 = millis();
  while (millis() - t0 < TIMER_BURST_MS) {
    if (hallMagnet() != magnet) {
      magnet = !magnet;
      if (magnet) { bleStop(); wakeUs = nowUs(); return; }   // figure put down: full start
      rtcLiftUs = nowUs();                        // figure lifted
    }
    if (usbHost() && millis() - t0 > 1500) { bleStop(); return; }
    serviceBle();
    delay(20);
  }
  bleStop();
  goToSleep("after the timer broadcast");
}

// ------------------------------------------------------------------ figure --
void figureArrived(const String& uid) {
  const int f = figureFor(uid);
  if (f < 0) {                     // a misread or a foreign tag: ignored, the figure on the spot stays
    static String lastUnknown;
    if (uid != lastUnknown) { stamp(); Serial.printf("unknown tag %s ignored\n", uid.c_str()); }
    lastUnknown = uid;
    return;
  }
  stamp();
  // Put back within LIFT_MS of being lifted while the ball slept: not a new arrival.
  if (rtcLiftUs && uid == rtcUid && wakeUs - rtcLiftUs < (int64_t)LIFT_MS * 1000) {
    Serial.printf("%s put back after %lld ms: no replay\n", FIGURES[f].clip, (long long)((wakeUs - rtcLiftUs) / 1000));
    rtcLiftUs = 0;
    current = uid; lastSeen = lastEvent = millis();
    return;
  }
  rtcLiftUs = 0;
  current = uid; lastSeen = lastEvent = millis();
  Serial.printf("figure %s -> %s, hall %s\n", uid.c_str(), FIGURES[f].clip,
                hallMagnet() ? "low (magnet seen)" : "HIGH: its magnet is not seen, the ball cannot wake for it");
  const int c = clipIndex(FIGURES[f].clip);
  ledFadeTo(FIGURES[f].r, FIGURES[f].g, FIGURES[f].b, 150);
  if (c >= 0) playClip(c);
  else Serial.printf("no clip '%s' in the audio partition\n", FIGURES[f].clip);
  ledSet(0, 0, 0);
  if (FIGURES[f].opens) {
    waitServiced(OPEN_DELAY_MS);
    openOnce();
  }
  lastSeen = millis();             // the figure was not polled while it played
  lastEvent = millis();
}

// -------------------------------------------------------------- console --
void saveVolume() {
  Preferences p;
  p.begin("ball", false);
  p.putInt("vol", volume);
  p.end();
}

void printStatus() {
  Battery b = readBattery();
  Serial.printf("on the spot: %s; hall %s; volume %d; openings %lu; polls %lu, reader errors %lu\n",
                current.length() ? current.c_str() : "nothing", hallMagnet() ? "low (magnet)" : "high",
                volume, (unsigned long)nOpenings, (unsigned long)nPolls, (unsigned long)nErrors);
  Serial.printf("battery %d mV (%d mV at D1), %d %%; broadcast #%u; USB %s; sleep in %ld s\n", b.mv, b.adcMv,
                b.percent, rtcSeq, usbHost() ? "connected (stays awake)" : "not connected",
                (long)((int32_t)(IDLE_SLEEP_MS - (millis() - lastEvent)) / 1000));
}

void command(String line) {
  line.trim();
  lastEvent = millis();
  if (line == "status") printStatus();
  else if (line == "open") { stamp(); Serial.println("console: one opening"); openOnce(); }
  else if (line == "batt") { Battery b = readBattery(); Serial.printf("battery %d mV, %d %%\n", b.mv, b.percent); }
  else if (line == "hall") Serial.printf("hall %s\n", hallMagnet() ? "low (magnet)" : "high (no magnet)");
  else if (line == "hallled") { hallLed = !hallLed; ledSet(0, 0, 0); Serial.printf("hall LED %s\n", hallLed ? "on" : "off"); }
  else if (line == "audio") printAudio();
  else if (line.startsWith("sleep")) {      // "sleep" or "sleep N": first timer wake after N s (test)
    int s = line.substring(5).toInt();
    rememberSpot();
    goToSleep("console", s > 0 ? s : TIMER_WAKE_S);
  }
  else if (line == "boots") printBoots();
  else if (line == "clearboots") { Preferences p; p.begin("boots", false); p.clear(); p.end(); bootHistory = ""; Serial.println("cleared"); }
  else if (line.startsWith("vol")) {
    int v = line.substring(3).toInt();
    if (v >= 0 && v <= 100) { volume = v; saveVolume(); Serial.printf("volume %d (kept)\n", volume); }
  } else if (line.startsWith("play")) {
    int n = line.substring(4).toInt();
    if (n >= 1 && n <= nClips) playClip(n - 1);
  } else if (line.length()) Serial.println("status | play N | open | vol N | batt | hall | hallled | audio | sleep [N] | boots | clearboots");
}

void readCommand() {
  static String line;
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n' || c == '\r') { command(line); line = ""; }
    else if (line.length() < 40) line += c;
  }
}

// ------------------------------------------------------------------- main --
void setup() {
  wakeUs = nowUs();
  const esp_sleep_wakeup_cause_t cause = esp_sleep_get_wakeup_cause();
  releaseHolds();
  pinMode(PIN_AMP_SD, OUTPUT);   digitalWrite(PIN_AMP_SD, LOW);
  pinMode(PIN_BOOST_EN, OUTPUT); digitalWrite(PIN_BOOST_EN, LOW);
  pinMode(PIN_RST, OUTPUT);      digitalWrite(PIN_RST, LOW);
  pinMode(PIN_LED, OUTPUT);      digitalWrite(PIN_LED, LOW);
  pinMode(PIN_SERVO, OUTPUT);    digitalWrite(PIN_SERVO, LOW);
  pinMode(PIN_HALL, INPUT_PULLUP);
  analogSetPinAttenuation(PIN_VBAT, ADC_11db);
  if (rtcMagic != RTC_MAGIC) {   // power-on: RTC memory is blank
    rtcMagic = RTC_MAGIC;
    rtcSeq = esp_random() & 0xFFFF;
    rtcUid[0] = 0;
    rtcLiftUs = 0;
  }
  Serial.begin(115200);
  Serial.setTxTimeoutMs(20);

  if (cause == ESP_SLEEP_WAKEUP_TIMER) timerWake();              // sleeps again unless a figure arrives
  if (cause == ESP_SLEEP_WAKEUP_EXT0 && !hallMagnet()) {        // magnet left: figure lifted
    rtcLiftUs = nowUs();
    goToSleep("figure lifted");
  }
  const bool cold = cause == ESP_SLEEP_WAKEUP_UNDEFINED;
  if (cold) {
    uint32_t t0 = millis();
    while (!usbHost() && millis() - t0 < 300) delay(10);
    if (usbHost()) delay(START_DELAY_MS);
  }
  recordBoot();
  {
    Preferences p;
    p.begin("ball", true);
    volume = constrain(p.getInt("vol", DEFAULT_VOLUME), 0, 100);
    p.end();
  }
  nfc.begin(PIN_SCK, PIN_MISO, PIN_MOSI, PIN_NSS);
  nfc.setSPISettingsFrecuency(SPI_HZ);
  nfc.commandTimeout = CMD_TIMEOUT_MS;
  Serial.printf("ball: start (%s), volume %d, servo %d..%d us\n",
                cold ? "power-on or reset" : cause == ESP_SLEEP_WAKEUP_EXT0 ? "hall wake: figure put down" : "timer wake, figure or USB",
                volume, SERVO_REST_US, SERVO_RELEASE_US);
  printBoots();
  loadAudioTable();
  printAudio();
  railOnServoRest();
  ledSet(0, 0, 0);
  if (cold) { ledFadeTo(255, 255, 255, 300); ledFadeTo(0, 0, 0, 500); }
  // After a power-on or reset (also every flash), a figure that already stands on the
  // spot is taken as known and not played: it has to be put down to play.
  if (cold) {
    String uid;
    if (pollTag(uid) && figureFor(uid) >= 0) {
      current = uid;
      lastSeen = millis();
      stamp(); Serial.printf("%s already on the spot at start: not played\n", FIGURES[figureFor(uid)].clip);
    }
  }
  bleInit();
  lastBattery = readBattery();
  broadcast(lastBattery, 0, BLE_BURST_MS);
  lastEvent = millis();
  stamp(); Serial.printf("ready; battery %d mV, %d %%; hall %s\n", lastBattery.mv, lastBattery.percent,
                         hallMagnet() ? "low (magnet)" : "high");
}

uint32_t lastSummary = 0;

void loop() {
  readCommand();
  serviceBle();
  static int hallWas = -1;
  const int hallNow = hallMagnet();
  if (hallNow != hallWas) {
    if (hallWas >= 0) { stamp(); Serial.printf("hall: %s\n", hallNow ? "LOW, magnet arrived" : "high, magnet gone"); }
    hallWas = hallNow;
    if (hallLed) { if (hallNow) ledSet(255, 255, 255); else ledSet(0, 0, 0); }
  }
  String uid;
  if (pollTag(uid)) {
    if (uid == current) lastSeen = millis();
    else figureArrived(uid);
  } else if (current.length() && millis() - lastSeen >= LIFT_MS) {
    stamp(); Serial.printf("figure lifted: %s\n", current.c_str());
    current = "";
    lastEvent = millis();
  }
  if (millis() - lastBroadcast >= BLE_PERIOD_MS) {   // between polls: field and audio are off
    lastBattery = readBattery();
    broadcast(lastBattery, 0, BLE_BURST_MS);
  }
  if (millis() - lastSummary >= SUMMARY_MS) {
    lastSummary = millis();
    stamp();
    Serial.printf("polls %lu, reader errors %lu, on the spot: %s, hall %s, battery %d mV %d %%\n",
                  (unsigned long)nPolls, (unsigned long)nErrors, current.length() ? current.c_str() : "nothing",
                  hallMagnet() ? "low" : "high", lastBattery.mv, lastBattery.percent);
  }
  if (SLEEP_ENABLED && !stayAwake && !usbHost() && millis() - lastEvent >= IDLE_SLEEP_MS) {
    rememberSpot();
    goToSleep("idle");
  }
  waitServiced(POLL_PAUSE_MS);
}
