# Design

English | [简体中文](DESIGN.zh-CN.md)

Machine: NUC8i5BEK (i5-8259U), EC firmware 3.25, macOS 26.7.5. All measurements were taken on 2026-12-28 and are in
[`data/`](../data). Offsets are relative to `0xFE410000`; the EC sees the same memory at `0x0000`.

## 1. What the firmware does

```
BIOS setup ── FanPei, at power-on ──> 0xFE410570–57E ══ same memory ══ EC 0x0570–057E
                                                                          │ read every second
                                                      duty ──> PWM register 0x1803 ──> fan
```

The EC opens a 256-byte window at `0x500` to the host and does not write-protect it. The BIOS module `FanPei`
writes the fan table there with ordinary memory stores.

| Offset | Meaning | Balanced | Cool | Quiet |
|---|---|---|---|---|
| `500`, `501` | EC version, in binary: `03 19` is 3.25, `03 1A` is 3.26 | | | |
| `502`–`506` | temperatures: CPU, PCH, VR, memory, board | | | |
| `508`, `509` | fan speed, big-endian RPM | | | |
| `570` / `571` | primary / secondary sensor (1 = CPU, 2 = PCH, 8 = memory, 0x10 = board) | 1 / 8 | 1 / 8 | 1 / 8 |
| `572` | mode: 0 = stop, 1 = automatic, 2 = fixed | 1 | 1 | 1 |
| `573` | primary overheat limit, °C | 85 | 98 | 95 |
| `574` | primary minimum duty, % | 35 | 35 | 35 |
| `575` | primary start temperature, °C | 65 | 65 | 65 |
| `576` | primary slope, % per °C | 2 | 3 | 1 |
| `577` | primary: fan may stop below, °C | 40 | 40 | 40 |
| `578` | duty in fixed mode, % | 70 | 70 | 70 |
| `579` | secondary overheat limit, °C | 60 | 60 | 60 |
| `57A`–`57D` | secondary: minimum, start, slope, stop | 35/55/2/32 | 35/55/3/32 | 32/55/1/40 |
| `57E` | maximum duty, % | 75 | 100 | 65 |

The rule, from the EC code at `0xCC54`:

```
if primary >= [573] or secondary >= [579]:  duty = [57E], at once
else: each path = minimum                                   up to its start temperature
                  minimum + (temperature - start) * slope   above it, at most [57E]
      the duty moves towards the higher of the two paths, 1 % at a time
```

The analysed firmware is the one in BIOS BE0097, EC version 3.26. The test machine has 3.25: same layout, same
table, same limits, but 1 % per second instead of 1 % per two seconds.

## 2. How the fan is held

Fixed mode (`572` = 2) ignores temperatures: if macOS hung, the fan would stay slow. So the EC stays in automatic mode
and both curves are made flat:

- `574` = `57A` = wanted duty
- `576` = `57C` = 0

The overheat limits and the maximum keep their BIOS values, so the EC still goes to full speed by itself.

## 3. Control rules (`nfb_control.hpp`)

**Before the first write** the EC version must be 3.25, all 15 parameters must equal the Balanced table and the speed
must be plausible (1000–6000 RPM). A writable mapping exists only while a duty is held or a restore is under way.

**While a duty is held**, every second:

| Condition | Reaction |
|---|---|
| a parameter is not what was written | restore |
| speed outside 1000–6000 RPM for 5 s | restore and lock |
| over a limit for 20 s without reaching 4000 RPM | restore and lock |
| lease of 10 s not renewed | restore |

**Restoring.** Slope first, then duty: with the slope back, the fan is asked to run faster, never slower, until the duty
follows. A duty is taken back only after its own slope has been read back as the BIOS value. Otherwise a lost
write would leave a flat curve at 35 %. Only bytes that still hold the kext's own values are written. If the table is not
restored after ten attempts, the kext keeps trying once per second, for as long as the table contains nothing but BIOS
values and its own.

**Sleep, shutdown, unload.** The restore happens before the notification returns. The kext does not touch the EC
between going to sleep and the first power-on message.

## 4. Who is in control (`nfb_smc.hpp`)

| Key | Type | Meaning |
|---|---|---|
| `F0Md` | ui8 | 0 = automatic, 1 = manual |
| `F0Tg` | fpe2 | target speed; in manual mode 0 means "as slow as possible" |
| `FS! ` | ui16 | older interface, bit 0 = manual; in step with `F0Md` |

VirtualSMC may call key handlers with a spin lock held. They therefore only change one atomic word, the mailbox, and the
driver's one-second timer acts on it. Fan apps write each key once, so a request through the keys has no lease.

There is a second way in, called `fanctl` in the code: a root process sets IORegistry properties of the kext.

- `Duty` = 35 to 75 holds that duty for 10 s and has to be renewed; 0 ends this lease and nothing else.
- `Reset` gives everything back: keys to automatic, lease ended, protection unlocked. The counter `CtlResets` tells a
  process that is still renewing to stop.
- The keys win: while they are manual, a lease is refused.
- A request that cannot be carried out for 20 s sets the keys back to automatic, so that the app shows the truth.
- After wake the keys are automatic; the app has to ask again.

## 5. Measurements

| Duty | 35 | 40 | 45 | 50 | 55 | 60 | 65 | 70 | 75 |
|---|---|---|---|---|---|---|---|---|---|
| RPM, going up | 2552 | 2890 | 3161 | 3411 | 3652 | 3874 | 4086 | 4307 | 4502 |
| RPM, going down | 2592 | | 3144 | | 3637 | | 4077 | | |

The kext interpolates between these points, using the mean of both directions.

- **Same algorithm.** Replaying the EC's rule with the EC's own temperatures explains the measured speed with
  R² = 0.985 (`p0-*.csv`).
- **First write.** 35 → 50 % raised the speed from 2832 to 3506 RPM, and it went back afterwards (`p1-*`).
- **Overheating.** With 35 % held and all threads loaded, the CPU passed 85 °C. The fan reached 4000 RPM after 3 s and
  4500 RPM after 5 s, while the kext's setting stayed at 35 % (`p2-heat-*.csv`).
- **SMC keys.** 3410 RPM became 50 % and was held for 20 s without another write; 4080 became 65 %; 1500 became 35 %
  (`p3-*`).

## 6. Open points

- Sleep while FanBar held a speed worked (2026-12-31), but FanBar gave the fan back just before the kext was told to. The
  kext's own restore at sleep has not been seen on hardware.
- After wake the kext accepts requests from `kIOMessageSystemWillPowerOn` on, when most devices are not powered yet.
  In the recorded sleep FanBar's request came 4 s after `kIOMessageSystemHasPoweredOn`, so waiting for that message was not
  needed. An app that asks earlier has not been tested.
- Other EC versions and the Cool and Quiet tables are refused.

## 7. Repeating the firmware analysis

The firmware is not part of this repository. It came from `BE0097 Intel BIOS.zip` in
[mackonsti/nuc8i7beh](https://github.com/mackonsti/nuc8i7beh).

| File | SHA-256 |
|---|---|
| `BE0097.bio` | `8b5c86b067802c0d0320610734d2dd3836da2a88984caa5378b4fb7991335904` |
| EC firmware (FFS file `698cb219`, decompressed, first 4 bytes removed, 129024 bytes) | `f45840145de84792c48629eaeaaba6afc292524289018813eefd1e57d1b2a303` |

In [`tools/firmware/`](../tools/firmware): `efidec.c` (EFI decompressor) and `smclog.c` (logs speed and temperatures
through AppleSMC). Unpacking the firmware volumes and disassembling the EC's 8051 code needs other tools.
