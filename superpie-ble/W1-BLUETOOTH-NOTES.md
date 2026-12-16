# Superpi W1 rollator wheelchair: Bluetooth notes

Everything worked out about the chair's Bluetooth connection, from four recorded sessions on 16 December 2026.

> **⚠️ Safety warning: read this before sending the chair anything.**
> Writing to the chair's `…5cba` channel can start the drive motors. The chair does **not** stop by itself when messages stop arriving, and the stuck command **survived turning the chair off and on**. Only removing the battery for 10–15 minutes cleared it. See [Incident](#incident-a-probe-message-started-the-motors). Never test writes with anyone in the chair or with the wheels on the ground.

---

## Device

| | |
|---|---|
| Product | Superpi W1 4-in-1 electric wheelchair (also sold as Paiseec W1) |
| Brand owner | Superpi Robot Co., Ltd. (Hangzhou) |
| Bluetooth name | `SUPERPI-W1` |
| Rated top speed | 3.7 mph (6.0 km/h) |
| Battery | Lithium-ion, 24 V nominal, 6 Ah / 144 Wh, model X195-2000-W1. A 24 V lithium-ion pack is 7 cells (about 29.4 V full, 21 V empty). |
| Battery maker | Suzhou Xinfeibo Electronic Technology Co., Ltd. |
| Official app | None found. No public documentation of the Bluetooth protocol was found either. |

## Bluetooth layout

Everything useful is in one service, `0000fff0-0000-1000-8000-00805f9b34fb`.

| Channel | Properties | What it does |
|---|---|---|
| `FFF4` `0000fff4-…` | write, notify | **Status message A**, about 10 a second (see below) |
| `…5cb8` `0783b03e-8535-b5a0-7140-a304d2495cb8` | read, notify | **Status message B**, about 10 a second, framed with a checksum. Sends the text `char1_ntf_data` once when notifications start. |
| `…5cba` `0783b03e-8535-b5a0-7140-a304d2495cba` | read, write | **Accepts commands that move the motors.** See the incident. |
| `FFF3` `0000fff3-…` | write | Not tested |
| `FFF5` `0000fff5-…` | read, write | Not tested |

The readable channels return placeholder text from the Bluetooth module's template firmware: `CHAR1_VALUE`, `CHAR2_VALUE` and `CHAR5_VALUE`.

The standard services `1800` and `1801` are present. There's no standard battery or device-information service.

Web Bluetooth note: the chair's advertised name may differ from its internal name, so list all devices (`acceptAllDevices: true`) and request `optionalServices: ["0000fff0-0000-1000-8000-00805f9b34fb"]`.

## Status message A (`FFF4`): 20 bytes, no checksum

Example at rest: `00 01 00 0b 0b 00 00 01 35 01 00 00 00 00 00 00 10 14 32 14`

| Byte(s) | Meaning | Confidence |
|---|---|---|
| 0 | Always `00` | – |
| 1–2 | **Motor effort**: signed 16-bit, little-endian. About −3 to 7 at rest, up to about 67 while moving. Units unknown. | Likely |
| 3–4 | **Battery voltage**: unsigned 16-bit, little-endian, in 0.01 V steps. `0b0b` = 28.27 V at rest; it dips to about 27.9 V under load. | Confirmed |
| 5 | **Motor running**: `0x30` while the motor runs, `00` when idle | Confirmed |
| 6 | Flickers 0–3 when the motor starts or stops. Possibly the brake. | Unknown |
| 7 | **Mode**, using the chair's numbering (see the mode table) | Confirmed |
| 8 | High 4 bits: **level button** 1–5. Low 4 bits: **joystick speed setting** 1–5. | Confirmed (what the level does is unclear) |
| 9 | Always `01` | – |
| 10–11 | **Joystick forward/back**: signed 16-bit, little-endian, from −1024 to +1024. Positive = forward. | Confirmed |
| 12–13 | **Joystick left/right**: signed 16-bit, little-endian, from −1024 to +1024. Positive = right. | Confirmed |
| 14–15 | Always `00 00` | – |
| 16–19 | Always `10 14 32 14`. Probably configuration. | Unknown |

## Status message B (`…5cb8`): 20 bytes, framed

Example: `3a ab 14 00 00 12 01 35 03 80 00 00 2b 00 00 00 00 00 00 2f`

| Byte(s) | Meaning | Confidence |
|---|---|---|
| 0 | `3a`: start marker | Confirmed |
| 1 | `ab`: message type (status report) | Confirmed |
| 2 | `14`: total length (20) | Confirmed |
| 3 | **Speed in 0.1 km/h steps**: 60 = 6.0 km/h = 3.7 mph, the rated top speed | Confirmed |
| 4 | Always `00` | – |
| 5 | Flickers between `11` and `12` | Unknown |
| 6 | **Mode** (same as message A, byte 7) | Confirmed |
| 7 | **Level / speed setting** (same as message A, byte 8) | Confirmed |
| 8 | Status bits (`03`, `12`, `13`, `43` seen) | Unknown |
| 9 | `80`; becomes `82` for 1–3 seconds after any button press | Likely |
| 12 | Always `2b` (43). **Not** battery %: it read 43 on a nearly full battery. | Unknown |
| 19 | **Checksum** (see below) | Confirmed |

### Checksum

CRC-8 with polynomial `0x9B`, starting value `0x00`, no bit reflection and no final XOR (also known as CRC-8/LTE). It's calculated over bytes 0–18, and it checks out on all 344 distinct message-B frames recorded.

```js
function crc8(bytes) {
  let c = 0;
  for (const d of bytes) {
    c ^= d;
    for (let i = 0; i < 8; i++) c = c & 0x80 ? ((c << 1) ^ 0x9b) & 0xff : (c << 1) & 0xff;
  }
  return c;
}
```

## Modes

The MODE button cycles chair modes 0 → 1 → 3 → 2 → 0.

| Owner's mode | Name | Chair's number |
|---|---|---|
| 1 | Wheelchair (joystick drive) | 0 |
| 2 | Walker | 1 |
| 3 | Rehab (walker + wheelchair) | 3 |
| 4 | Push assist | 2 |

## Observed speeds

| Situation | Highest speed reading |
|---|---|
| Wheelchair mode, speed setting 5, wheels off the ground | 59–60 (6.0 km/h, 3.7 mph) |
| Wheelchair mode, speed setting 1 | about 20 (2.0 km/h, 1.2 mph) |
| Walker mode, level 1, pushed by hand | about 15–16 |
| Walker mode, level 5, pushed by hand | about 24–26 |

## Battery estimate from voltage

Only trust the voltage while the motor is idle (byte 5 of message A is `00` and motor effort is low). Average over a few seconds.

| Resting voltage | About |
|---|---|
| 29.4 V | 100% |
| 28.7 V | 95% |
| 28.0 V | 85% |
| 27.3 V | 73% |
| 26.6 V | 60% |
| 25.9 V | 45% |
| 25.2 V | 30% |
| 24.5 V | 18% |
| 23.8 V | 9% |
| 22.4 V | 3% |
| 21.0 V | 0% |

These are typical figures for a 7-cell lithium-ion pack, not calibrated against this chair. The chair read 28.25 V at rest when its owner described it as "near 100%".

## Incident: a probe message started the motors

On 16 December 2026, a test page sent empty framed messages (`3a <type> 04 <crc>`) to the `…5cba` channel, counting the type up from `00`. The chair was in wheelchair mode at speed setting 1, with the wheels off the ground and nobody in it.

| Sent | Result |
|---|---|
| `3a 00 04 75` | Within about 60 ms, the chair's reported joystick jumped to forward 117, right 1024, and the motor started. **The chair spun on the spot (one wheel forwards, one backwards).** |
| `3a 01 04 63` | Reported forward value changed to 99 |
| `3a 02 04 59` | Reported forward value changed to 89 |

What was learned:
- `…5cba` acts as a **virtual joystick input**, and it overrides the physical joystick. Moving the real joystick only took over briefly.
- **There's no automatic stop.** The command stayed active after sending stopped.
- **It survived a power cycle.** It stayed stuck after the chair was switched off and on.
- **Removing the battery for 10–15 minutes cleared it.**
- The message-type byte didn't select a command the way you'd expect. A message with no joystick data still produced a full turn, so the layout of command messages is **not understood**.

Because of this, the test page was withdrawn. Anyone continuing should treat any write to this chair as able to start the motors and keep them running.

## Files

All in the `superpie-ble/` folder on the branch `claude/focused-pasteur-esdbrd` of `champion-plan`:

- `index.html`: **W1 Bluetooth Explorer**. Lists every channel and records everything the chair sends. Read-only.
- `app.html`: **W1 Dashboard**. Live speed, battery, voltage, mode, speed setting, level, motor and joystick. Read-only.
- `W1-BLUETOOTH-NOTES.md`: this file.
