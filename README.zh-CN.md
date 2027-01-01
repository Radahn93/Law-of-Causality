# Law of Causality（因果律）

[English](README.md) | 简体中文

[![License: BSD-3-Clause](https://img.shields.io/badge/license-BSD--3--Clause-blue.svg)](LICENSE)
![macOS 26，x86_64](https://img.shields.io/badge/macOS-26%20x86__64-lightgrey.svg)
![VirtualSMC plugin](https://img.shields.io/badge/VirtualSMC-plugin-orange.svg)
![Status: experimental](https://img.shields.io/badge/status-experimental-yellow.svg)

**Law of Causality（因果律）** 是 **NUCFanBridge** 的家。NUCFanBridge 是一个 kext，让 macOS 上的风扇软件能控制
Intel NUC8（Bean Canyon）的风扇。它给 VirtualSMC 加上苹果的风扇控制键，再把这些键转译成 NUC 的嵌入式控制器（EC）每秒读取一次的参数。

> [!WARNING]
> 实验性的内核扩展，只在**一台机器**上开发和测试过（NUC8i5BEK，EC 固件 3.25）。它会写 EC 的内存。试用前请先把能用的 EFI 备份到 U 盘。

## 目录

- [名字的由来](#名字的由来)
- [原理](#原理)
- [当前状态](#当前状态)
- [安全](#安全)
- [要求与限制](#要求与限制)
- [安装](#安装)
- [使用](#使用)
- [从源码编译](#从源码编译)
- [目录结构](#目录结构)
- [致谢](#致谢)
- [许可](#许可)

固件分析、控速规则和实测数据见 [docs/DESIGN.zh-CN.md](docs/DESIGN.zh-CN.md)。

## 名字的由来

*Law of Causality*（因果律）是《艾尔登法环》（Elden Ring）里的一个祷告。在游戏的设定里，因果把万物彼此联系在一起。这个祷告本身是一种反击：承受若干次攻击之后，予以还击。

| 祷告 | 这个 kext |
|---|---|
| 有因才有果 | 不碰风扇的 PWM，因为 EC 一秒内就会覆盖它。只改“因”，也就是 EC 读取的 4 个参数，“果”自然跟着变 |
| 承受若干次攻击后反击 | 连续 5 次读到不合理的转速，或过热 20 秒仍没有拉满，就把风扇交还给 BIOS 曲线，并锁定自己 |

只有项目叫 Law of Causality。kext、启动参数、IORegistry 条目和 OpenCore 条目仍用技术名称 `NUCFanBridge`。同一台机器的姊妹项目：
[The Lands Between](https://github.com/Radahn93/The-Lands-Between)（雷电）和 [Law of Regression](https://github.com/Radahn93/Regression)（睡眠唤醒）。

## 原理

```mermaid
flowchart LR
    APP["风扇软件"] -->|"F0Md、F0Tg、FS!"| VSMC["VirtualSMC"]
    ROOT["root 进程"] -->|"IORegistry 属性，<br/>10 秒租约"| KEXT
    VSMC --> KEXT["NUCFanBridge<br/>每秒一次"]
    KEXT -->|"4 个字节：两路最低占空比、<br/>两路斜率"| WIN["EC 内存窗口<br/>0xFE410500"]
    BIOS["BIOS 设置"] -->|开机时写入| WIN
    WIN -->|每秒读取| EC["EC 固件"]
    EC -->|PWM| FAN["风扇"]
```

EC 根据一块内存窗口里的 15 个字节算出风扇占空比。这块窗口主机可以写，BIOS 就是这样设置风扇曲线的。kext 让 EC 留在自动模式，只把它的两路曲线压平：最低占空比设为目标值，斜率设为 0。EC 自己的过热规则（CPU 到 85 °C 或内存到 60 °C，直接拉到 75%）没有动，所以就算 macOS 死机，它也照样有效。

## 当前状态

机器：NUC8i5BEK（i5-8259U），EC 固件 3.25，BIOS 风扇模式 *Balanced*，macOS 26.7.5（25G450），Lilu 1.7.2，VirtualSMC 1.3.8。

| 实机测试 | kext | 结果 |
|---|---|---|
| 固定在 35%–75% | 0.3.0 | 2570–4500 RPM，升档和降档相差不超过 40 RPM |
| 停止续期 | 0.3.0 | 9.5 秒后恢复 BIOS 原值 |
| 固定 35% 时满载 | 0.3.0 | 越过 85 °C 后，EC 自己在 5 秒内拉到 4500 RPM |
| 按 Stats 的顺序写苹果的 SMC 键 | 0.4.0、0.4.2 | 全部通过 |
| [FanBar](https://github.com/helson-lin/FanBar) 0.16.0 | 0.4.0 至 0.4.2 | 固定转速和曲线都正常 |
| 自动模式下睡眠唤醒 | 0.4.2 | 两天里睡了十几次，每次 40 秒到 4 分钟，唤醒都正常 |
| FanBar 定在 3400 RPM 时睡眠唤醒 | 0.4.2 | 睡前已恢复 BIOS 原值；唤醒 7 秒后 FanBar 重新控速，再过约 15 秒回到 3400 RPM |

1.0.0 的控速代码与 0.4.2 相同，只有版本号和一条提示文字不同。

**还没有验证的：** 软件在睡眠前没有主动交还风扇的情况。FanBar 会先交还；如果软件不交还，就由 kext 自己恢复 BIOS 原值，这条路径目前只有离线测试。

## 安全

- **只写 4 个字节，范围很窄。** 能写的只有两路最低占空比（35–75%，和 BIOS 自己用的范围相同）和两路斜率（0，或 BIOS 原值 2）。代码里没有写风扇模式或过热阈值的路径。
- **默认只读。** 启动参数里没有 `-nfbctl` 就不能写；有了也只有 root 能写。
- **只在实测过的条件下工作。** EC 版本必须是 3.25，15 个参数必须与 BIOS 的 *Balanced* 表完全一致，否则拒绝。
- **一定会还原。** 睡眠、关机、卸载时，以及 root 进程的租约到期时，都会恢复 BIOS 原值。没还原成功就每秒重试。
- **一直盯着风扇。** 转速不合理，或过热时没有拉满，就交还给 BIOS 曲线，并保持锁定，直到重启。

风扇软件崩溃后，会保持它最后设定的转速，真 Mac 也是这样。重新打开软件改回自动，或者重启，就能结束。

## 要求与限制

- NUC8 *Bean Canyon*，**EC 固件 3.25**，对应 BIOS 0083 和 0085（BECFL357）。其他版本会拒绝控速：BIOS 0087 及以后是 3.26，0051 到 0081 是 3.20。kext 仍会加载，并在 `ioreg` 里显示窗口内容。
- BIOS 里风扇模式选 **Balanced**，副传感器为内存（默认）。*Custom* 模式下，BIOS 不会给 EC 设过热阈值。
- macOS 26（Darwin 25）x86_64，Lilu 和 VirtualSMC。风扇软件看到的转速由 SMCSuperIO 提供。
- 低于 2570 RPM 按 35% 执行，高于 4500 RPM 按 75% 执行。EC 每秒约调整 1%。
- 内存到 60 °C 时 EC 会拉满，不管软件怎么设。在测试机上，35% 在负载下压不住内存温度。

## 安装

1. 把能用的 EFI 备份到 U 盘。
2. 从 [Releases](../../releases) 下载 `NUCFanBridge-<版本>.zip`，或者[自己编译](#从源码编译)。
3. 挂载 ESP，把 `NUCFanBridge.kext` 复制到 `EFI/OC/Kexts`。
4. 在 `config.plist` 的 *Kernel → Add* 里加上 [examples/Kernel-Add-snippet.plist](examples/Kernel-Add-snippet.plist) 中的条目，
   排在 `Lilu.kext`、`VirtualSMC.kext` 和 `SMCSuperIO.kext` 之后。
5. 重启。没加启动参数时 kext 只读。用 `ioreg -lw0 -r -c NUCFanBridge` 检查：`Status` 应为 `ok`，`Window` 应以 `0319` 开头。它就是 EC 3.25：版本号按十六进制存放。
6. 要允许控速，在启动参数里加 `-nfbctl` 再重启。这时 `Access` 为 `control`，`SmcKeys` 为 `registered`。

| 启动参数 | 含义 |
|---|---|
| `-nfbctl` | 允许控速 |
| `-nfboff` | 完全不加载 |

更新时直接替换 kext。移除时删掉条目、kext 和启动参数。

## 使用

会写 `F0Md` / `F0Tg` 或 `FS! ` 的软件应该都能用，实测过的是 FanBar。`ioreg -lw0 -r -c NUCFanBridge` 可以看到 kext 在做什么：

| 属性 | 含义 |
|---|---|
| `CtlBy` | 由谁控速：`BIOS` 或 `SMC keys` |
| `CtlDuty` | 正在保持的占空比（%） |
| `SmcTarget` | 软件要求的转速 |
| `SmcRefused` | 请求没有执行的原因 |
| `CtlTripped` | `Yes` 表示保护已触发，锁定到重启为止 |

## 从源码编译

需要 Xcode 或命令行工具，以及 git。

```bash
./build.sh           # 第一次运行时把 MacKernelSDK、Lilu 1.7.2、VirtualSMC 1.3.8 下载到 ./deps
./tests/run.sh       # 全部测试，在用户态运行，不加载 kext
```

测试让真正的控速代码面对一个会出故障的模拟 EC。它们能证明 kext 会怎么判断，不能证明硬件会怎么反应。

## 目录结构

```
NUCFanBridge/       kext 源码
  nfb_control.hpp     控速规则：范围、租约、还原、保护
  nfb_smc.hpp         SMC 键换算成占空比，以及由谁控速
  nfb_keys.cpp        VirtualSMC 的三个键
  NUCFanBridge.cpp    IOKit 驱动和 EC 窗口
tools/firmware/     分析固件时用的两个 C 小工具
tests/              用户态测试
data/               测试机上的实测数据
docs/               设计文档，中英文
examples/           OpenCore 条目
```

## 致谢

- 由 [Radahn93](https://github.com/Radahn93) 与 Anthropic 的 AI 模型 Claude 共同完成：Radahn93 定方向并在真机上测试，Claude 做固件分析、写代码和文档。0.4.2 修复的问题来自 OpenAI Codex 的一次独立审查。
- acidanthera 的 [VirtualSMC](https://github.com/acidanthera/VirtualSMC)、[Lilu](https://github.com/acidanthera/Lilu) 和 [MacKernelSDK](https://github.com/acidanthera/MacKernelSDK)。
- [amd989/nuc-led](https://github.com/amd989/nuc-led)，它证明了同一块 EC 窗口在 NUC8i5BEK 上可写（没有复制代码）。

## 许可

BSD 3-Clause，见 [LICENSE](LICENSE)。`build.sh` 下载的依赖各有自己的许可证。

本项目与 Apple、Intel 无关，也未获其认可，风险自负。项目名是向《艾尔登法环》致敬。本项目与 FromSoftware、Bandai Namco 无关，也未获其认可；Elden Ring 是其权利人的商标。
