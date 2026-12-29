#!/usr/bin/env python3
"""NUCFanBridge P3：像风扇软件那样写 SMC 键（F0Md、FS! 、F0Tg），看风扇会不会照做。

  python3 smctest.py --check      只读，看三个键在不在、格式对不对
  sudo python3 smctest.py         完整测试，约 2 分钟

写键的顺序和开源软件 Stats 在 Intel 机器上的做法相同。结束或按 Ctrl-C 时一定改回自动。
退出码：0 = 通过，1 = 未通过，2 = 条件不满足，没有写入
"""
import argparse, ctypes, os, signal, struct, sys, time
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import p0check as p0, fanctl as fc

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
KEYS = {'F0Md': ('ui8 ', 1), 'F0Tg': ('fpe2', 2), 'FS! ': ('ui16', 2)}
READ_WRITE, LOW, HIGH = 0xC0, 2570, 4500
rows = []


class Keys(p0.SMC):
    """在 p0check 的只读 SMC 之上加了键信息和写入（selector 2：9 = 键信息，5 = 读，6 = 写）。"""
    def request(self, key, command, size=0, data=b''):
        b = bytearray(80); struct.pack_into('<I', b, 0, int.from_bytes(key.encode(), 'big'))
        struct.pack_into('<I', b, 28, size); b[42] = command; b[48:48 + len(data)] = data
        out = ctypes.create_string_buffer(80); n = ctypes.c_size_t(80)
        rc = self.io.IOConnectCallStructMethod(self.conn, 2, bytes(b), ctypes.c_size_t(80), out, ctypes.byref(n)) & 0xFFFFFFFF
        return rc, out.raw[40], out.raw

    def info(self, key):
        rc, result, o = self.request(key, 9)
        if rc or result: return None
        size, kind = struct.unpack_from('<II', o, 28); return size, kind.to_bytes(4, 'big').decode('latin-1'), o[36]

    def get(self, key):
        i = self.info(key)
        if not i: return None
        rc, result, o = self.request(key, 5, i[0]); return None if rc or result else o[48:48 + i[0]]

    def put(self, key, data):
        rc, result, _ = self.request(key, 6, len(data), data)
        if rc or result: raise fc.Stop(f'写 {key} 失败：IOKit {rc:#x}，SMC {result:#x}')


def fpe2(rpm): return struct.pack('>H', rpm << 2)
def number(b): return int.from_bytes(b, 'big')
def value(k, key):
    b = k.get(key)
    if b is None or len(b) != KEYS[key][1]: raise fc.Stop(f'读 {key} 失败')
    return number(b)


def set_mode(k, manual):
    """Stats（Intel）的顺序：先写 F0Md，再按位更新 FS! 。"""
    k.put('F0Md', bytes([manual])); old = value(k, 'FS! '); new = old | 1 if manual else old & ~1
    if new != old: k.put('FS! ', struct.pack('>H', new))


def sample(k, note=''):
    n = fc.probe(); w = fc.window(n)
    rows.append((time.time(), p0.rpm(w), w[2], w[5], n['CtlState'], n.get('CtlBy'), n['CtlDuty'], value(k, 'F0Md'), value(k, 'F0Tg') >> 2, value(k, 'FS! '), note)); return n


def until(k, good, seconds, note):
    """每秒取样，直到条件成立。返回 (是否成立, 用时, 最后的属性)。"""
    t = time.time()
    while True:
        n = sample(k, note)
        if good(n): return True, time.time() - t, n
        if time.time() - t > seconds: return False, seconds, n
        time.sleep(1)


class Report:
    def __init__(self): self.ok = True
    def __call__(self, good, text): self.ok &= bool(good); fc.say(('  ✓ ' if good else '  ✗ ') + text); return bool(good)


def check_keys(k, r):
    for key, (kind, size) in KEYS.items():
        i = k.info(key)
        r(i == (size, kind, READ_WRITE), f'{key}：' + (f'{i[1]}，{i[0]} 字节，属性 {i[2]:02X}' if i else '不存在'))
    if not r.ok: return
    r(value(k, 'F0Md') == 0 and value(k, 'FS! ') == 0, '现在是自动模式')
    rpm = value(k, 'F0Tg') >> 2; r(LOW <= rpm <= HIGH, f'自动模式下 F0Tg 读到 {rpm} RPM')


def speed(k, r, rpm, duty):
    """设一个转速，确认占空比和实际转速都跟上。"""
    k.put('F0Tg', fpe2(rpm))
    ok, _, n = until(k, lambda n: n['CtlDuty'] == duty and n.get('CtlBy') == 'SMC keys', 5, f'设 {rpm}')
    if not r(ok, f'写入 {rpm} RPM，换算成 {n["CtlDuty"]}%（应为 {duty}%）' + ('' if ok else f'；{fc.why(n.get("SmcRefused", n["CtlOutcome"]))}')): return
    got = value(k, 'F0Tg') >> 2; r(got == rpm, f'F0Tg 读回 {got}')
    hot = []
    def near(n):
        w = fc.window(n); fc.is_hot(w) and hot.append((w[2], w[5])); return abs(p0.rpm(w) - rpm) <= 120 and not fc.is_hot(w)
    ok, took, n = until(k, near, 90, f'等 {rpm}')
    if not ok and hot: raise fc.Stop(f'到了过热阈值（CPU {hot[-1][0]} °C，内存 {hot[-1][1]} °C），EC 已拉满，看不出效果。等凉一点再做一次')
    r(ok, f'实际转速 {p0.rpm(fc.window(n))} RPM，用时 {took:.0f} 秒')


def automatic(k, r, how):
    ok, took, n = until(k, lambda n: n['CtlState'] == 'idle' and fc.is_bios(n), 6, how)
    r(ok and value(k, 'F0Md') == 0 and value(k, 'FS! ') == 0, f'{how}后 {took:.0f} 秒内回到 BIOS 曲线，15 个参数一致')


def run(k, r, svc):
    version = tuple(map(int, fc.probe()['Version'].split('.')))
    set_mode(k, 1)
    r(value(k, 'F0Md') == 1 and value(k, 'FS! ') == 1, 'F0Md 和 FS! 都读回手动')
    speed(k, r, 3410, 50)
    end = time.time() + 20; steady = True
    while time.time() < end: steady &= sample(k, '不再写键')['CtlDuty'] == 50; time.sleep(1)
    r(steady, '之后 20 秒不写任何键，仍保持 50%')
    speed(k, r, 4080, 65)
    if version >= (0, 4, 2):                              # fanctl set 退出时发的就是这个，不能影响风扇软件
        rc = svc.send(0); time.sleep(3); n = sample(k, 'fanctl 退出')
        r(rc == 0 and n['CtlDuty'] == 65 and n.get('CtlBy') == 'SMC keys', f'fanctl 结束自己的租约，风扇软件的设定不变（{n["CtlDuty"]}%，应为 65%）')
    if version >= (0, 4, 1):                              # FanBar 曲线的低温段：手动模式下写 0
        k.put('F0Tg', fpe2(0)); ok, _, n = until(k, lambda n: n['CtlDuty'] == 35, 5, '设 0')
        r(ok, f'写入 0（FanBar 用它表示降到最低），按 {n["CtlDuty"]}% 执行（应为 35%）')
    k.put('F0Tg', fpe2(1500)); ok, _, n = until(k, lambda n: n['CtlDuty'] == 35, 5, '设 1500')
    got = value(k, 'F0Tg') >> 2; r(ok and got == LOW, f'写入 1500（低于下限），按 35% 执行，F0Tg 读回 {got}')
    set_mode(k, 0); automatic(k, r, 'F0Md 改回自动')
    k.put('FS! ', b'\x00\x01'); k.put('F0Tg', fpe2(3645))
    ok, _, n = until(k, lambda n: n['CtlDuty'] == 55, 5, '只用 FS! '); r(ok and value(k, 'F0Md') == 1, f'只写 FS! （旧接口）也能进入手动，占空比 {n["CtlDuty"]}%')
    k.put('FS! ', b'\x00\x00'); automatic(k, r, 'FS! 改回自动')


def save():
    name = os.path.join(ROOT, time.strftime('p3-%Y%m%d-%H%M%S'))
    with open(name + '.csv', 'w') as f:
        f.write('sec,rpm,cpu,dimm,state,by,duty,F0Md,F0Tg,FS,note\n')
        for x in rows: f.write(f'{x[0] - rows[0][0]:.1f},' + ','.join(map(str, x[1:])) + '\n')
    fc.say(f'记录：{os.path.relpath(name)}.csv')
    with open(name + '.txt', 'w') as f: f.write('\n'.join(fc.lines) + '\n')
    if 'SUDO_UID' in os.environ:
        for e in ('.csv', '.txt'): os.chown(name + e, int(os.environ['SUDO_UID']), int(os.environ['SUDO_GID']))


def restore(k, svc):
    """改回自动并核对。先写键；键写不进去就改走 fanctl 的通道，两条路互不依赖。"""
    try: set_mode(k, 0)
    except fc.Stop as e:
        fc.say(f'用 SMC 键改回自动时出错：{e}'); time.sleep(1.5); n = fc.probe()      # 属性每秒更新一次，等它是新的
        return fc.give_back(svc, reset=bool(n.get('SmcManual')) and not n.get('CtlTripped'))[0]
    return fc.give_back(svc)[0]


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument('--check', action='store_true'); a = a.parse_args()
    n = p0.read_probe(); no = fc.cannot_run(n)
    if not no and n.get('SmcKeys') != 'registered': no = f'SMC 键没有注册（{n.get("SmcKeys", "kext 版本低于 0.4.0")}）'
    if no: fc.say(f'不能测试，没有写入：{no}'); return 2
    fc.say(f'NUCFanBridge {n["Version"]}，SMC 键已注册')
    k, r = Keys(), Report()
    if not k.ok: fc.say('打不开 AppleSMC'); return 2
    try: check_keys(k, r)
    except fc.Stop as e: r(False, str(e))
    if a.check or not r.ok: fc.say('键' + ('正常' if r.ok else '不正常')); return 0 if r.ok else 1
    if os.geteuid(): fc.say('需要管理员权限：sudo python3 tools/smctest.py'); return 2
    svc = fc.Service()
    if not svc.entry: fc.say('找不到 kext 服务，没有写入'); return 2
    if not fc.wait_cool(): fc.say('等了 5 分钟仍然太热，没有写入'); return 2
    def quit_(*_): raise KeyboardInterrupt
    for g in (signal.SIGTERM, signal.SIGHUP): signal.signal(g, quit_)
    fc.say('开始测试，约 2 分钟。期间别跑重活，也别让机器睡眠。按 Ctrl-C 随时停止'); stopped, back = None, False
    try: run(k, r, svc)
    except KeyboardInterrupt: stopped = '按了 Ctrl-C'
    except fc.Stop as e: stopped = str(e)
    finally:                                              # 没料到的异常也先还原，再照常报出来
        try: back = restore(k, svc)
        except fc.Stop as e: fc.say(f'没能确认已经还原：{e}。请运行 sudo python3 tools/fanctl.py auto')
    if stopped: fc.say(f'测试中断：{stopped}')
    ok = r.ok and back and not stopped
    fc.say('结论：P3 ' + ('通过，风扇软件可以控速' if ok else '未通过'))
    save(); return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
