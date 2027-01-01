# Changelog — Law of Causality

English | [简体中文](CHANGELOG.zh-CN.md)

Version numbers are those of the NUCFanBridge kext. 0.4.2 is the first version published here; the earlier ones were test
builds for the development machine.

## 1.0.0 — 2026-12-31

The control code is that of 0.4.2, which has since been tested on hardware, including sleep and wake while a fan app
holds a speed; see [Status](README.md#status).

### Changed
- The EC version is given the way Intel does, in the documentation and in the kext's message: 3.25 instead of 03.19. It is
  the same firmware.

### Removed
- The Python command-line tools and their tests. Installation is by hand, checks go through `ioreg`, control through a fan app.

## 0.4.2 — 2026-12-28

Fixes findings of an independent review of 0.4.1. The Python tools named below came with this version.

### Fixed
- A lost slope write during a restore could leave the fan at a flat 35 %, and the kext then gave up. A duty is now taken
  back only after its slope has been read back, and a failed restore is repeated every second.
- An implausibly high speed reading counted as a healthy fan while a duty was held. The range is now 1000–6000 RPM.
- `fanctl.py set` unlocked a tripped protection and cancelled a fan app's setting when it ended. It now ends only its own lease.
- A `fanctl.py set` that was still running took the fan back after `fanctl.py auto`.
- `smctest.py` left the fan in manual mode when the SMC connection broke.
- `install.py` deleted the old kext before the new one was in place. It now checks the free space, verifies the copy, swaps, and
  rolls back on any error.
- `fanctl.py` accepted other sensor combinations that the kext refuses, and ignored a refused release.
- `p0check.py --watch` accepted a speed that falls while the duty rises.

### Changed
- The kext no longer reads the EC while the system is going to sleep.
- New property `Reset`; `Duty` = 0 only ends the lease.

## 0.4.1 — 2026-12-28
- Target 0 in manual mode means 35 % instead of "keep the present speed", as FanBar expects.

## 0.4.0 — 2026-12-28
- SMC keys `F0Md`, `F0Tg` and `FS! ` through VirtualSMC. The protection stays locked after it has tripped.

## 0.3.0 — 2026-12-28
- Any duty from 35 to 75 % with a 10-second lease, and calibration.

## 0.2.0 — 2026-12-28
- First write: one fixed experiment, 35 to 50 % for 30 seconds.

## 0.1.0 — 2026-12-28
- Read-only probe of the EC window.
