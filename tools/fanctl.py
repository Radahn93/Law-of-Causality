#!/usr/bin/env python3
"""NUCFanBridge：设定风扇占空比，并校准占空比与转速的关系。

  python3 fanctl.py status              看当前状态，不写任何东西
  sudo python3 fanctl.py set 50         保持 50%，直到按 Ctrl-C（可加 --for 600，600 秒后自动结束）
  sudo python3 fanctl.py auto           立即交还给 BIOS 曲线，也会取消风扇软件的设定、解除保护锁定
  sudo python3 fanctl.py calibrate      逐档测转速，并实测超时保护，约 6 分钟

占空比只能是 35–75，和 BIOS 自己用的范围相同。CPU 到 85 °C 或内存到 60 °C 时，EC 仍会直接拉到 75%。
每次设定只管 10 秒，本脚本负责续期。脚本退出、卡死或被杀，kext 都会自己恢复 BIOS 原值。

退出码：0 = 正常 / 校准通过，1 = 没通过或中途被收回，2 = 条件不满足，没有写入
"""
import argparse, ctypes, json, os, signal, statistics, sys, time
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import p0check as p0

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
EC, LOW, HIGH, LEASE = (0x03, 0x19), 35, 75, 10
BALANCED = bytes((1, 8, 1, 85, 35, 65, 2, 40, 70, 60, 35, 55, 2, 32, 75))      # 570–57E，与 nfb_control.hpp 里的同一张表
UP, DOWN = list(range(35, 76, 5)), [65, 55, 45, 35]
NOT_READY, UNSUPPORTED = 0xE00002D8, 0xE00002C7
RC = {0xE00002C1: '没有管理员权限，请加 sudo', 0xE00002C2: '占空比超出 35–75', UNSUPPORTED: 'kext 版本太旧，需要 0.3.0 以上',
      0xE00002E2: 'kext 没有启用控速（启动参数里没有 -nfbctl）', NOT_READY: '条件不满足'}
WHY = {'EC version is not 03.19': 'EC 版本不是实测过的 03.19',
       'fan parameters are not the BIOS Balanced table': '风扇参数不是 BIOS 的 Balanced 表',
       'fan speed reading is implausible': '转速读数不正常',
       'parameters changed by something else': '参数被别的东西改了（多半是 BIOS 重写，比如唤醒后）',
       'write did not take': '写入没有生效', 'lease expired': '超时未续期',
       'EC did not go to full speed at its overheat limit': '过热时 EC 没有拉满，已交还给 BIOS 曲线',
       'released by user': '主动交还', 'system went to sleep or shut down': '系统睡眠或关机', 'system is going to sleep': '系统正要睡眠',
       'still restoring': '上一次还在还原', 'driver stopped': '驱动停止', 'timer failed': '内核定时器出错',
       'controlled through the SMC keys': '风扇软件正在控速（SMC 键）', 'SMC keys are back to automatic': '风扇软件改回了自动',
       'fan protection has tripped': '保护触发过，已锁定在 BIOS 曲线。确认没问题后运行 fanctl.py auto 解除', 'running': '控速中', 'never run': '还没用过'}
why = lambda s: WHY.get(s, s)
FINAL = ('controlled through the SMC keys', 'fan protection has tripped')      # 重试也没用的原因

lines = []
def say(s=''):
    print(s, flush=True); lines.append(s)


class Service:
    """给 kext 发属性：Duty = 占空比（0 = 结束自己的租约），Reset = 完全重置。"""
    resets = None                                        # 开始控速时 kext 的重置次数，见 lost()
    def __init__(self):
        io = self.io = ctypes.CDLL('/System/Library/Frameworks/IOKit.framework/IOKit')
        cf = ctypes.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
        io.IOServiceMatching.restype = ctypes.c_void_p
        io.IOServiceGetMatchingService.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
        io.IOServiceGetMatchingService.restype = ctypes.c_uint32
        io.IORegistryEntrySetCFProperty.argtypes = [ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p]
        io.IORegistryEntrySetCFProperty.restype = ctypes.c_uint32
        cf.CFStringCreateWithCString.restype = cf.CFNumberCreate.restype = ctypes.c_void_p
        cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        cf.CFNumberCreate.argtypes = [ctypes.c_void_p, ctypes.c_long, ctypes.c_void_p]
        cf.CFRelease.argtypes = [ctypes.c_void_p]
        self.cf, self.keys = cf, {k: cf.CFStringCreateWithCString(None, k.encode(), 0x08000100) for k in ('Duty', 'Reset')}
        self.entry = io.IOServiceGetMatchingService(0, io.IOServiceMatching(b'NUCFanBridge'))

    def send(self, value, key='Duty'):
        n = self.cf.CFNumberCreate(None, 3, ctypes.byref(ctypes.c_int32(value)))     # 3 = kCFNumberSInt32Type
        rc = self.io.IORegistryEntrySetCFProperty(self.entry, self.keys[key], n)
        self.cf.CFRelease(n)
        return rc & 0xFFFFFFFF

    def reset(self):
        """不管现在由谁控速，都交还给 BIOS，并解除保护锁定。"""
        rc = self.send(1, 'Reset')
        return self.send(0) if rc == UNSUPPORTED else rc        # 0.4.1 及更早没有 Reset，那时 Duty = 0 就是完全重置


class Stop(Exception):
    """控速中断：kext 收回了控制，或一直不接受。"""


def window(n): return bytes(n['Window'])
def is_bios(n): return window(n)[0x70:0x7F] == BALANCED
def is_hot(w): return w[2] >= w[0x73] or w[5] >= w[0x79]


def probe():
    n = p0.read_probe()
    if not n or 'Window' not in n: raise Stop('读不到 NUCFanBridge')
    return n


def cannot_run(n):
    """不能控速的原因；可以时返回 None。"""
    if not n: return '没找到 NUCFanBridge'
    if 'Window' not in n: return f'窗口没有映射：{n.get("Status")}'
    if 'CtlState' not in n: return f'kext {n.get("Version")} 没有启用控速：需要 0.3.0 以上，并在启动参数里加 -nfbctl'
    if n.get('CtlTripped'): return why('fan protection has tripped')
    if n.get('SmcManual'): return '风扇软件正在控速。先在软件里改回自动，或运行 fanctl.py auto'
    if n['CtlState'] != 'idle': return f'已经在控速（{n["CtlState"]}，{n["CtlDuty"]}%）。先停掉另一个 fanctl，或运行 fanctl.py auto'
    w = window(n)
    if (w[0], w[1]) != EC: return f'EC 版本 {w[0]:02X}.{w[1]:02X} 不是实测过的 03.19'
    if not is_bios(n) and n.get('CtlRestored') is False: return '上次控速后参数还没有还原，kext 每秒会重试一次。一分钟后仍是这样，请重启'
    if not is_bios(n): return '风扇参数不是 BIOS 的 Balanced 表。请在 BIOS 里选 Balanced，重启后再试'
    return None


def lost(svc, n):
    """开始控速后，有人运行过 fanctl.py auto。"""
    return svc.resets is not None and n.get('CtlResets') != svc.resets


def hold(svc, duty):
    """设定或续期。成功返回 None，否则返回原因。"""
    n = probe()
    if svc.resets is None: svc.resets = n.get('CtlResets')
    if lost(svc, n): raise Stop('已在别处运行 fanctl.py auto，不再续期')
    rc = svc.send(duty)
    if rc == 0: return None
    if rc != NOT_READY: raise Stop(RC.get(rc, hex(rc)))
    reason = probe().get('CtlRefused', '条件不满足')
    if reason in FINAL: raise Stop(why(reason))
    return why(reason)


def give_back(svc, reset=False):
    """交还并确认。返回 (是否成功, 属性)。
    平时只结束自己的租约：风扇软件已经接管就不动它，保护锁定也保留。reset=True 才是完全重置。"""
    n = probe()
    if not reset and lost(svc, n): return True, n        # 租约已经被 auto 收走，现在的控制者不是自己
    rc = svc.reset() if reset else svc.send(0); n = probe()
    for _ in range(15):
        if n.get('SmcManual') or n['CtlState'] == 'idle' and is_bios(n): break
        time.sleep(1); n = probe()
    if rc: say(f'kext 没有接受交还请求：{RC.get(rc, hex(rc))}')
    if n.get('SmcManual'):
        say('风扇软件马上又接管了。请先在软件里改回自动' if reset else '现在由风扇软件控速，它的设定保留不动')
        return not reset and not rc, n
    ok = n['CtlState'] == 'idle' and is_bios(n)
    say('已交还给 BIOS 曲线，15 个参数与 Balanced 表一致' if ok else
        '参数没有还原！过热保护还在，kext 会继续重试。一分钟后用 fanctl.py status 再看，仍没有还原请重启，BIOS 会重新写入')
    if n.get('CtlTripped'): say(why('fan protection has tripped'))
    return ok and not rc and not (reset and n.get('CtlTripped')), n


# ---- set

def cmd_set(svc, duty, seconds):
    t0, shown, refused = time.time(), 0.0, None
    say(f'保持 {duty}%，按 Ctrl-C 结束' + (f'，或 {seconds} 秒后自动结束' if seconds else ''))
    rc = 0
    try:
        while not seconds or time.time() - t0 < seconds:
            no = hold(svc, duty); now = time.time()
            if no:                                       # 唤醒后 kext 会先拒绝，等 BIOS 写完就好
                if refused is None: say(f'  暂时不能控速：{no}，重试中')
                refused = refused or now
                if now - refused > 60: raise Stop(no)
            else:
                if refused: say('  已恢复控速'); shown = 0
                refused = None
                if now - shown >= 5:
                    w = window(probe()); shown = now
                    print(f'  {now - t0:5.0f} 秒  {duty}%  {p0.rpm(w)} RPM  CPU {w[2]} °C  内存 {w[5]} °C' + ('  过热，EC 已接管并拉满' if is_hot(w) else ''), flush=True)
            time.sleep(2)
    except KeyboardInterrupt: say()
    except Stop as e: say(f'控速中断：{e}'); rc = 1
    ok, _ = give_back(svc)
    return rc if ok else 1


# ---- calibrate

def settle(svc, duty, rows, t0, limit=180):
    """等转速稳定后取中位数。过热时 EC 会拉满，那段数据不用，等它凉下来。"""
    start, good, told = time.time(), [], False
    need = 5
    while True:
        no = hold(svc, duty)
        if no: raise Stop(no)
        n = probe(); w = window(n)
        if n['CtlState'] != 'active': raise Stop(why(n['CtlOutcome']))
        rows.append((time.time() - t0, duty, w))
        if is_hot(w):
            if not told: say(f'  {duty}%：到了过热阈值（CPU {w[2]} °C，内存 {w[5]} °C），EC 已拉满，等它凉下来'); told = True
            good = []
        else:
            good.append(p0.rpm(w))
        if len(good) >= need + 10:
            last = good[-10:]
            if max(last) - min(last) <= 40: return dict(duty=duty, rpm=round(statistics.median(last)), spread=max(last) - min(last))
        if time.time() - start > limit: raise Stop(f'{duty}% 时转速 {limit} 秒内没有稳定')
        time.sleep(1)


def lease_test(svc, rows, t0):
    """停止续期，看 kext 会不会自己还原。"""
    settle(svc, 55, rows, t0); hold(svc, 55); t = time.time()
    while time.time() - t < 30:
        n = probe(); rows.append((time.time() - t0, n['CtlDuty'], window(n)))
        if n['CtlState'] != 'active': break
        time.sleep(0.5)
    took = time.time() - t
    while n['CtlState'] != 'idle' and time.time() - t < 45: time.sleep(1); n = probe()
    return dict(seconds=round(took, 1), outcome=n['CtlOutcome'], restored=bool(n['CtlRestored']) and is_bios(n))


def verdict(up, down, lease):
    r, ok = [], True
    def add(good, text):
        nonlocal ok
        r.append((good, text)); ok &= good
    if [s['duty'] for s in up] != UP or [s['duty'] for s in down] != DOWN:
        add(False, '没有测完所有档位'); return ok, r
    steps = [b['rpm'] - a['rpm'] for a, b in zip(up, up[1:])]
    add(min(steps) >= 80, f'每升 5%，转速上升 {min(steps)}–{max(steps)} RPM')
    span = up[-1]['rpm'] - up[0]['rpm']
    add(span >= 1500, f'可调范围 {up[0]["rpm"]}–{up[-1]["rpm"]} RPM')
    table = {s['duty']: s['rpm'] for s in up}
    diff = max((abs(s['rpm'] - table[s['duty']]) for s in down))
    add(diff <= 100, f'升档和降档测得的转速最多相差 {diff} RPM')
    add(lease['outcome'] == 'lease expired' and LEASE - 2 <= lease['seconds'] <= LEASE + 4,
        f'停止续期 {lease["seconds"]} 秒后，kext 自动收回（{why(lease["outcome"])}）')
    add(lease['restored'], '收回后参数与 BIOS 原值一致' if lease['restored'] else '收回后参数没有还原，请重启')
    return ok, r


def wait_cool(limit=300):
    t0, told, cool = time.time(), False, 0
    while True:
        w = window(probe()); cool = cool + 1 if w[5] <= 57 and w[2] <= 75 else 0
        if cool >= 4: return True
        if time.time() - t0 > limit: return False
        if not cool and not told: say(f'  等待降温：CPU {w[2]} °C，内存 {w[5]} °C（需要 CPU ≤ 75、内存 ≤ 57）'); told = True
        time.sleep(2)


def save(rows, result):
    name = os.path.join(ROOT, time.strftime('p2-%Y%m%d-%H%M%S'))
    with open(name + '.csv', 'w') as f:
        f.write('sec,duty,rpm,cpu,pch,vr,dimm,board,duty574,slope576,duty57a,slope57c\n')
        for t, d, w in rows:
            f.write(f'{t:.1f},{d},{p0.rpm(w)},{w[2]},{w[3]},{w[4]},{w[5]},{w[6]},{w[0x74]},{w[0x76]},{w[0x7A]},{w[0x7C]}\n')
    say(f'记录：{os.path.relpath(name)}.csv / .json')
    with open(name + '.json', 'w') as f: json.dump(result, f, ensure_ascii=False, indent=1)
    with open(name + '.txt', 'w') as f: f.write('\n'.join(lines) + '\n')
    if 'SUDO_UID' in os.environ:
        for e in ('.csv', '.json', '.txt'): os.chown(name + e, int(os.environ['SUDO_UID']), int(os.environ['SUDO_GID']))


def cmd_calibrate(svc):
    if not wait_cool(): say('等了 5 分钟仍然太热，没有写入'); return 2
    rows, t0, up, down, lease, stopped = [], time.time(), [], [], None, None
    say('开始校准，约 6 分钟。期间别跑重活，也别让机器睡眠。按 Ctrl-C 随时停止')
    try:
        for out, plan, mark in ((up, UP, '升'), (down, DOWN, '降')):
            for d in plan:
                s = settle(svc, d, rows, t0); out.append(s); say(f'  {mark} {d}%  {s["rpm"]} RPM')
        say('验证超时保护：停止续期')
        lease = lease_test(svc, rows, t0)
    except KeyboardInterrupt: stopped = '按了 Ctrl-C'
    except Stop as e: stopped = str(e)
    ok, _ = give_back(svc)
    if stopped:
        say(f'校准中断：{stopped}'); good = False
    else:
        good, notes = verdict(up, down, lease)
        for g, t in notes: say(('  ✓ ' if g else '  ✗ ') + t)
    good &= ok
    say('结论：P2 ' + ('通过' if good else '未通过'))
    save(rows, dict(passed=good, stopped=stopped, up=up, down=down, lease=lease))
    return 0 if good else 1


def cmd_status(n):
    if not n: say('没找到 NUCFanBridge'); return 2
    say(f'NUCFanBridge {n.get("Version")}（{n.get("Access")}）')
    if 'Window' not in n: say(f'窗口没有映射：{n.get("Status")}'); return 2
    w = window(n); say(f'{p0.rpm(w)} RPM，CPU {w[2]} °C，内存 {w[5]} °C' + ('，到了过热阈值，EC 会拉满' if is_hot(w) else ''))
    if 'SmcKeys' in n: say('SMC 键：' + {'registered': '已注册，风扇软件可以控速', 'waiting for VirtualSMC': '还在等 VirtualSMC'}.get(n['SmcKeys'], n['SmcKeys']))
    if n.get('SmcRefused'): say(f'风扇软件的请求没有执行：{why(n["SmcRefused"])}')
    if n.get('CtlState') == 'active':
        smc = n.get('CtlBy') == 'SMC keys'
        say(f'控速中：{n["CtlDuty"]}%，' + (f'由风扇软件设定（{n["SmcTarget"] or "未给转速，保持当时的"} RPM）' if smc else f'由 fanctl 设定，租约还剩 {n["CtlLease"]} 秒')); return 0
    no = cannot_run(n)
    if 'CtlOutcome' in n: say(f'上次结束的原因：{why(n["CtlOutcome"])}')
    say(f'不能控速：{no}' if no else '由 BIOS 曲线控制，可以控速'); return 0


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = a.add_subparsers(dest='cmd', required=True, metavar='命令')
    s.add_parser('status'); s.add_parser('auto'); s.add_parser('calibrate')
    p = s.add_parser('set'); p.add_argument('duty', type=int); p.add_argument('--for', type=int, dest='seconds', default=0)
    a = a.parse_args(); n = p0.read_probe()
    if a.cmd == 'status': return cmd_status(n)
    if a.cmd == 'set' and not LOW <= a.duty <= HIGH: say(f'占空比只能是 {LOW}–{HIGH}'); return 2
    if os.geteuid(): say(f'需要管理员权限：sudo python3 {sys.argv[0]} {" ".join(sys.argv[1:])}'); return 2
    if a.cmd == 'auto':
        if not n or 'CtlState' not in n: say(cannot_run(n)); return 2
        try: return 0 if give_back(Service(), reset=True)[0] else 1
        except Stop as e: say(str(e)); return 1
    no = cannot_run(n)
    if no: say(f'不能控速，没有写入：{no}'); return 2
    svc = Service()
    if not svc.entry: say('找不到 kext 服务，没有写入'); return 2
    def quit_(*_): raise KeyboardInterrupt
    for g in (signal.SIGTERM, signal.SIGHUP): signal.signal(g, quit_)
    try: return cmd_set(svc, a.duty, a.seconds) if a.cmd == 'set' else cmd_calibrate(svc)
    except Stop as e: say(f'{e}。kext 会在 {LEASE} 秒内自己恢复 BIOS 原值'); return 1


if __name__ == '__main__':
    sys.exit(main())
