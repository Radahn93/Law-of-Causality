# Law of Causality

English | [简体中文](README.zh-CN.md)

[![License: BSD-3-Clause](https://img.shields.io/badge/license-BSD--3--Clause-blue.svg)](LICENSE)
![macOS 26, x86_64](https://img.shields.io/badge/macOS-26%20x86__64-lightgrey.svg)
![VirtualSMC plugin](https://img.shields.io/badge/VirtualSMC-plugin-orange.svg)
![Status: experimental](https://img.shields.io/badge/status-experimental-yellow.svg)

**Law of Causality** is the home of **NUCFanBridge**, a kext that lets macOS fan apps control the fan of an
Intel NUC8 (Bean Canyon). It adds Apple's fan control keys to VirtualSMC and translates them into the
parameters that the NUC's embedded controller (EC) reads once per second.

> [!WARNING]
> Experimental kernel extension, developed and tested on **one machine** (NUC8i5BEK, EC firmware 03.19). It writes to
> the memory of the embedded controller. Keep a known-good EFI on a USB stick before you try it.

## Contents

- [Why the name](#why-the-name)
- [How it works](#how-it-works)
- [Status](#status)
- [Safety](#safety)
- [Requirements and limits](#requirements-and-limits)
- [Install](#install)
- [Use](#use)
- [Build from source](#build-from-source)
- [Repository layout](#repository-layout)
- [Credits](#credits)
- [License](#license)

The firmware analysis, the control rules and the measurements are in [docs/DESIGN.md](docs/DESIGN.md).

## Why the name

*Law of Causality* is an incantation in *Elden Ring*. In the game's lore, causality is what connects all things to one
another. The incantation itself is a counter: after the caster has taken a number of blows, it strikes back.

| The incantation | This kext |
|---|---|
| Every effect hangs on a cause | It never touches the fan's PWM, which the EC would overwrite within a second. It changes the cause, the four parameters the EC reads, and the effect follows |
| Strikes back after a number of blows | After five implausible speed readings in a row, or 20 s of overheating without full speed, it gives the fan back to the BIOS curve and locks itself |

Only the project is called Law of Causality. The kext, its boot arguments, the IORegistry entry and the OpenCore entry
keep the technical name `NUCFanBridge`. Sibling projects for the same machine:
[The Lands Between](https://github.com/Radahn93/The-Lands-Between) (Thunderbolt) and
[Law of Regression](https://github.com/Radahn93/Regression) (sleep and wake).

## How it works

```mermaid
flowchart LR
    APP["Fan app"] -->|"F0Md, F0Tg, FS!"| VSMC["VirtualSMC"]
    CLI["fanctl.py"] -->|"IORegistry property,<br/>10 s lease"| KEXT
    VSMC --> KEXT["NUCFanBridge<br/>once per second"]
    KEXT -->|"4 bytes: two minimum duties,<br/>two slopes"| WIN["EC memory window<br/>0xFE410500"]
    BIOS["BIOS setup"] -->|at power-on| WIN
    WIN -->|read every second| EC["EC firmware"]
    EC -->|PWM| FAN["Fan"]
```

The EC computes the fan's duty from 15 bytes in a memory window that the host can write; that is how the BIOS sets the
fan curve. The kext leaves the EC in automatic mode and makes both of its curves flat: minimum duty = the wanted
duty, slope = 0. The EC's own overheat rule (CPU at 85 °C or memory at 60 °C: straight to 75 %) is not touched, so it
keeps working even if macOS hangs.

## Status

Machine: NUC8i5BEK (i5-8259U), EC firmware 03.19, BIOS fan mode *Balanced*, macOS 26.7.5 (25G450), Lilu 1.7.2, VirtualSMC 1.3.8.

| Test on hardware | Kext | Result |
|---|---|---|
| Hold 35 % to 75 % | 0.3.0 | 2570 to 4500 RPM, up and down within 40 RPM |
| Stop renewing the lease | 0.3.0 | BIOS values back after 9.5 s |
| 35 % held under full load | 0.3.0 | above 85 °C the EC went to 4500 RPM by itself within 5 s |
| Apple's SMC keys, written the way Stats does | 0.4.0 | all steps passed |
| [FanBar](https://github.com/helson-lin/FanBar) 0.16.0 | 0.4.0, 0.4.1 | fixed speeds and curves work |

**Not verified yet:** 0.4.2 has passed its offline tests but has not been run on hardware. Sleep and wake while a speed
is held has not been tested with any version.

## Safety

- **Four bytes, narrow ranges.** The only stores are the two minimum duties (35–75 %, the range the BIOS itself uses)
  and the two slopes (0, or the BIOS value 2). There is no code path that writes the fan mode or the overheat limits.
- **Read-only by default.** Nothing can be written without the boot-arg `-nfbctl`, and then only by root.
- **Only what was measured.** It refuses to start unless the EC version is 03.19 and all 15 parameters equal the BIOS
  *Balanced* table.
- **Everything goes back.** The BIOS values are restored on sleep, shutdown and unload, and when a `fanctl.py` lease
  runs out. A restore that did not work is repeated every second.
- **It watches the fan.** Implausible speeds or a missing reaction to overheating return the fan to the BIOS curve.
  The kext then stays locked until `fanctl.py auto` or a reboot.

A fan app that crashes leaves its last speed in effect, as on a real Mac. `sudo python3 tools/fanctl.py auto` ends it.

## Requirements and limits

- NUC8 *Bean Canyon* with **EC firmware 03.19**. Another version is refused, because its layout has not been
  checked. The kext still loads and shows the window, so `tools/p0check.py` can compare it.
- BIOS setup: fan mode **Balanced**, secondary sensor *memory* (the default). In *Custom* mode the BIOS leaves the EC
  without overheat limits.
- macOS 26 (Darwin 25) on x86_64, Lilu and VirtualSMC. SMCSuperIO provides the speed reading for fan apps.
- Speeds below 2570 RPM become 35 %, above 4500 RPM 75 %. The EC changes the duty by about 1 % per second.
- Memory at 60 °C makes the EC go to full speed, whatever the app asks for. On the test machine 35 % was too slow
  to prevent that under load.

## Install

1. Back up your working EFI to a USB stick. Download or clone this repository for the tools. For the kext, either
   [build it](#build-from-source), or take `NUCFanBridge-<version>.zip` from [Releases](../../releases) and put
   `NUCFanBridge.kext` into a folder `build/` next to `tools/`.
2. With the ESP mounted:

   ```bash
   python3 tools/install.py /Volumes/EFI/EFI             # read-only
   python3 tools/install.py /Volumes/EFI/EFI --control   # also adds -nfbctl to the boot-args
   ```

   The script copies the kext next to the old one, verifies it and then swaps them. If anything fails, the old kext and
   `config.plist` stay. It needs an entry for `SMCSuperIO.kext`, and Lilu and VirtualSMC before it. You can also do it
   by hand with [examples/Kernel-Add-snippet.plist](examples/Kernel-Add-snippet.plist).
3. Reboot and check, first without writing anything:

   ```bash
   python3 tools/p0check.py            # EC version, temperatures, speed, the 15 parameters
   python3 tools/smctest.py --check    # are the three keys there?
   sudo python3 tools/smctest.py       # the full test, about 2 minutes
   ```

| Boot-arg | Meaning |
|---|---|
| `-nfbctl` | allow control |
| `-nfboff` | do not attach at all |

`install.py /Volumes/EFI/EFI --remove` takes everything out again.

## Use

Any app that writes `F0Md` / `F0Tg` or `FS! ` should work; tested with FanBar. Or from the terminal:

| Command | Effect |
|---|---|
| `python3 tools/fanctl.py status` | who controls the fan; writes nothing |
| `sudo python3 tools/fanctl.py set 50` | hold 50 % until Ctrl-C |
| `sudo python3 tools/fanctl.py auto` | back to the BIOS curve whoever is in control; unlocks the protection |
| `sudo python3 tools/fanctl.py calibrate` | measure duty against speed, about 6 minutes |

The tools print Chinese only. `ioreg -lw0 -r -c NUCFanBridge` shows the raw state.

## Build from source

Needs Xcode or the Command Line Tools, and git.

```bash
./build.sh           # fetches MacKernelSDK, Lilu 1.7.2 and VirtualSMC 1.3.8 into ./deps on the first run
./tests/run.sh       # all tests, in user space; no kext is loaded
python3 tools/checkkext.py /Volumes/EFI/EFI   # symbols against this Mac's kernel, Lilu and VirtualSMC
```

The tests run the real control code against a simulated EC with injected faults. `test_together.py` also drives it with
the real command-line tools. They show what the kext decides, not how the hardware reacts.

## Repository layout

```
NUCFanBridge/       kext sources
  nfb_control.hpp     control rules: limits, lease, restore, protection
  nfb_smc.hpp         SMC keys to duty, and who is in control
  nfb_keys.cpp        the three VirtualSMC keys
  NUCFanBridge.cpp    IOKit driver, the EC window
tools/              command-line tools (Chinese output)
  firmware/           scripts used for the firmware analysis
tests/              user-space tests
data/               measurements from the test machine
docs/               DESIGN, English and Chinese
examples/           OpenCore entry
```

## Credits

- Built by [Radahn93](https://github.com/Radahn93) together with Claude, Anthropic's AI model: Radahn93 set the direction
  and tests on real hardware; Claude did the firmware analysis and wrote the code and the documentation. Version 0.4.2
  fixes findings of an independent review by OpenAI's Codex.
- [VirtualSMC](https://github.com/acidanthera/VirtualSMC), [Lilu](https://github.com/acidanthera/Lilu) and
  [MacKernelSDK](https://github.com/acidanthera/MacKernelSDK) by acidanthera.
- [amd989/nuc-led](https://github.com/amd989/nuc-led), which showed that the same EC window is writable on a NUC8i5BEK (no code copied).

## License

BSD 3-Clause, see [LICENSE](LICENSE). The dependencies that `build.sh` fetches have their own licenses.

Not affiliated with or endorsed by Apple or Intel. Use at your own risk. The project name is a tribute to *Elden Ring*.
This project is not affiliated with or endorsed by FromSoftware or Bandai Namco; Elden Ring is a trademark of its
respective owners.
