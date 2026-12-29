#!/usr/bin/env python3
"""NUCFanBridge P0：读取并判断 EC 参数窗口。只读，不需要 sudo。

  p0check.py                 检查一次，给出结论
  p0check.py --save 文件     检查并保存这次的 256 字节（睡眠前用）
  p0check.py --diff 文件     检查并和保存的那次比较（唤醒后用）
  p0check.py --watch 180     每秒记录一次，用 EC 自己的温度验证算法，另存 CSV

退出码：0 = P0 通过，1 = 未通过，2 = 读不到探针
"""
import argparse, ctypes, plistlib, struct, subprocess, sys, time

EC_VERSION = (0x03, 0x1A)          # BE0097 里的 EC 固件
KNOWN_EC = {EC_VERSION: '与分析过的 BE0097 相同', (0x03, 0x19): '本机 2026-12-28 实测过布局与算法的版本'}
SENSORS = {1: ('CPU', 0x02), 2: ('PCH', 0x03), 4: ('VR', 0x04), 8: ('内存', 0x05), 16: ('主板', 0x06)}
# FanPei 的三张表。每项两个值：主传感器 (CPU, PCH)，副传感器 (内存, 主板)
PRESETS = {
    'Balanced': dict(crit=(85, 85), dmin=(35, 35), tmin=(65, 65), slope=(2, 2), toff=(40, 40), crit2=(60, 72),
                     dmin2=(35, 32), tmin2=(55, 65), slope2=(2, 2), toff2=(32, 32), dmax=(75, 75)),
    'Cool':     dict(crit=(98, 85), dmin=(35, 35), tmin=(65, 65), slope=(3, 3), toff=(40, 40), crit2=(60, 72),
                     dmin2=(35, 35), tmin2=(55, 65), slope2=(3, 3), toff2=(32, 32), dmax=(100, 100)),
    'Quiet':    dict(crit=(95, 85), dmin=(35, 35), tmin=(65, 65), slope=(1, 1), toff=(40, 40), crit2=(60, 72),
                     dmin2=(32, 32), tmin2=(55, 65), slope2=(1, 1), toff2=(40, 40), dmax=(65, 65)),
}
OFFSETS = dict(sens=0x70, sens2=0x71, mode=0x72, crit=0x73, dmin=0x74, tmin=0x75, slope=0x76, toff=0x77, fixed=0x78,
               crit2=0x79, dmin2=0x7A, tmin2=0x7B, slope2=0x7C, toff2=0x7D, dmax=0x7E)
SECONDARY = {'crit2', 'dmin2', 'tmin2', 'slope2', 'toff2'}


def params(w):
    return {k: w[o] for k, o in OFFSETS.items()}


def rpm(w):
    return w[0x08] << 8 | w[0x09]


def expected(preset, sens, sens2):
    """这一档 BIOS 应写入的值；传感器编号不认识时返回 None。"""
    if sens not in (1, 2) or sens2 not in (8, 16):
        return None
    i, j = sens - 1, 0 if sens2 == 8 else 1
    e = {k: v[j if k in SECONDARY else i] for k, v in PRESETS[preset].items()}
    e.update(mode=1, fixed=70)
    return e


def match_preset(p):
    for name in PRESETS:
        e = expected(name, p['sens'], p['sens2'])
        if e and all(p[k] == v for k, v in e.items()):
            return name
    return None


def looks_custom(p):
    """BIOS 的 Custom 只写曲线，不写过热阈值，所以单独认。"""
    return (p['mode'] == 1 and p['sens'] in (1, 2) and p['sens2'] in (8, 16) and p['fixed'] == 70
            and all(1 <= p[k] <= 127 for k in ('tmin',)) and 0 <= p['tmin2'] <= 127
            and all(1 <= p[k] <= 100 for k in ('dmin', 'dmin2')) and 1 <= p['slope'] <= 30 and 1 <= p['slope2'] <= 7
            and 1 <= p['dmax'] <= 100)


def judge(w, smc_rpm=None):
    """返回 (是否通过, 模式名, [(级别, 文字)])。级别：ok / warn / bad"""
    r = []
    if len(w) != 256:
        return False, None, [('bad', f'窗口长度是 {len(w)}，应为 256')]
    if len(set(w)) == 1:
        return False, None, [('bad', f'整块都是 {w[0]:02X}，EC 没有响应')]
    bad = False
    v = (w[0], w[1])
    if v in KNOWN_EC:
        r.append(('ok', f'EC 版本 {v[0]:02X}.{v[1]:02X}，{KNOWN_EC[v]}'))
    else:
        r.append(('warn', f'EC 版本 {v[0]:02X}.{v[1]:02X}，分析的是 {EC_VERSION[0]:02X}.{EC_VERSION[1]:02X}'))
    temps = {n: w[o] for n, o in SENSORS.values()}
    odd = [n for n in ('CPU', 'PCH', '内存') if not 15 <= temps[n] <= 105]
    text = '，'.join(f'{n} {t}' for n, t in temps.items())
    r.append(('bad', f'温度不合理：{text}') if odd else ('ok', f'温度 °C：{text}'))
    bad |= bool(odd)
    n = rpm(w)
    if smc_rpm is None:
        r.append(('warn', f'转速 {n} RPM（没读到 SMC 的 F0Ac，无法对比）'))
        bad |= not 0 < n < 8000
    elif abs(n - smc_rpm) <= 200:
        r.append(('ok', f'转速 {n} RPM，SMC 读数 {smc_rpm:.0f}'))
    else:
        r.append(('bad', f'转速 {n} RPM 与 SMC 读数 {smc_rpm:.0f} 对不上')); bad = True
    p = params(w)
    name = match_preset(p)
    if name:
        r.append(('ok', f'风扇参数 15 字节与 BIOS 的 {name} 表完全一致'))
    elif p['mode'] == 2 and 30 <= p['fixed'] <= 100:
        name = 'Fixed'; r.append(('ok', f'BIOS 设为 Fixed，占空比 {p["fixed"]}%'))
    elif looks_custom(p):
        name = 'Custom'; r.append(('ok', '风扇参数像 BIOS 的 Custom（请和 BIOS 里的数值核对）'))
    else:
        r.append(('bad', '风扇参数不符合任何已知的 BIOS 模式，偏移可能不同')); bad = True
    if name and name != 'Fixed' and (p['crit'] > 98 or p['crit2'] > 98):
        r.append(('warn', f'EC 过热阈值没有启用（573={p["crit"]}，579={p["crit2"]}），做 P1 前请把 BIOS 改成 Balanced'))
    if name == 'Fixed':
        r.append(('warn', '固定模式下 EC 不看温度，做 P1 前请把 BIOS 改成 Balanced'))
    return not bad, name, r


def targets(p, w, stop_ok):
    """EC 固件 0xCC54：返回 (目标占空比, 是否过热直达)。含 8 位溢出。"""
    t1 = w[SENSORS[p['sens']][1]] if p['sens'] in SENSORS else 0
    t2 = w[SENSORS[p['sens2']][1]] if p['sens2'] in SENSORS else 0
    if p['mode'] == 0: return 0, True
    if p['mode'] == 2: return p['fixed'], True
    if t1 >= p['crit'] or t2 >= p['crit2']: return p['dmax'], True
    def one(t, dmin, tmin, slope, toff):
        if t < toff and stop_ok: return 0
        if t <= tmin: return dmin
        return min(((t - tmin) * slope + dmin) & 0xFF, p['dmax'])
    return max(one(t1, p['dmin'], p['tmin'], p['slope'], p['toff']),
               one(t2, p['dmin2'], p['tmin2'], p['slope2'], p['toff2'])), False


def simulate(windows, hold=2):
    """按每秒一步重放 EC 的算法，自动模式每 hold 秒移动 1%（BE0097 固件是 2，本机 03.19 实测约 1）。"""
    out, cur, up, down = [], None, 0, 0
    for w in windows:
        tgt, direct = targets(params(w), w, bool(w[0x91] & 4))
        if direct or cur is None or tgt == cur:
            cur, up, down = tgt, 0, 0
        elif tgt < cur:
            down += 1
            if down >= hold: cur, down = cur - 1, 0
        else:
            up += 1
            if up >= hold: cur, up = cur + 1, 0
        out.append(cur)
    return out


def fit(x, y):
    n = len(x); mx, my = sum(x) / n, sum(y) / n
    sxx = sum((a - mx) ** 2 for a in x); syy = sum((b - my) ** 2 for b in y)
    if not sxx or not syy: return None
    sxy = sum((a - mx) * (b - my) for a, b in zip(x, y)); k = sxy / sxx
    return k, my - k * mx, sxy * sxy / (sxx * syy)


def read_probe():
    raw = subprocess.run(['/usr/sbin/ioreg', '-a', '-l', '-r', '-d', '1', '-c', 'NUCFanBridge'], capture_output=True).stdout
    nodes = plistlib.loads(raw) if raw.strip() else []
    return nodes[0] if nodes else None


class SMC:
    """只读 AppleSMC（selector 2：9 = 键信息，5 = 读）。打不开时 rpm() 返回 None。"""
    def __init__(self):
        self.io = ctypes.CDLL('/System/Library/Frameworks/IOKit.framework/IOKit')
        self.io.IOServiceMatching.restype = ctypes.c_void_p
        self.io.IOServiceGetMatchingService.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
        s = self.io.IOServiceGetMatchingService(0, self.io.IOServiceMatching(b'AppleSMC'))
        task = ctypes.c_uint32.in_dll(ctypes.CDLL('/usr/lib/libSystem.B.dylib'), 'mach_task_self_')
        self.conn = ctypes.c_uint32(0)
        self.ok = bool(s) and self.io.IOServiceOpen(s, task, 0, ctypes.byref(self.conn)) == 0

    def call(self, buf):
        out = ctypes.create_string_buffer(80); n = ctypes.c_size_t(80)
        rc = self.io.IOConnectCallStructMethod(self.conn, 2, bytes(buf), ctypes.c_size_t(80), out, ctypes.byref(n))
        return out.raw if rc == 0 and out.raw[40] == 0 else None

    def rpm(self):
        if not self.ok: return None
        b = bytearray(80); struct.pack_into('<I', b, 0, int.from_bytes(b'F0Ac', 'big')); b[42] = 9
        info = self.call(b)
        if not info or info[28:32] != struct.pack('<I', 2): return None
        b[28:32] = info[28:32]; b[42] = 5
        o = self.call(b)
        return int.from_bytes(o[48:50], 'big') / 4 if o else None


def dump(w):
    for i in range(0, 256, 16):
        print(f'  5{i:02X}: ' + ' '.join(f'{b:02X}' for b in w[i:i + 16]))


def show(p):
    s = lambda k: SENSORS.get(p[k], (f'未知{p[k]}',))[0]
    print(f'  主（{s("sens")}）：{p["tmin"]} °C 起，{p["dmin"]}% + {p["slope"]}%/°C，过热 {p["crit"]} °C')
    print(f'  副（{s("sens2")}）：{p["tmin2"]} °C 起，{p["dmin2"]}% + {p["slope2"]}%/°C，过热 {p["crit2"]} °C')
    print(f'  模式 {p["mode"]}，上限 {p["dmax"]}%，固定值 {p["fixed"]}%')


def watch(sec, smc):
    rows, name = [], time.strftime('p0-%Y%m%d-%H%M%S.csv')
    print(f'记录 {sec} 秒。中途跑点负载、再停下来，结果更可靠。')
    start = time.time()
    for i in range(sec):
        time.sleep(max(0, start + i - time.time()))
        n = read_probe()
        if not n or 'Window' not in n: print('探针没有响应，停止记录'); break
        rows.append(bytes(n['Window']))
    if len(rows) < 30: print('样本太少'); return False
    skip = 15                       # 开头不知道 EC 当前的占空比
    # 风扇有惯性，转速比占空比晚几秒；升降速的快慢随 EC 版本不同
    runs = {h: simulate(rows, h) for h in (1, 2)}
    best = max(((fit(d[skip:len(d) - lag], [rpm(w) for w in rows[skip + lag:]]), lag, h) for h, d in runs.items() for lag in range(6)),
               key=lambda z: z[0][2] if z[0] and z[0][0] > 0 else -1)          # 占空比升、转速也升，才算数
    duty = runs[best[2]]
    with open(name, 'w') as f:
        f.write('sec,rpm,cpu,pch,vr,dimm,board,sim_duty\n')
        for i, (w, d) in enumerate(zip(rows, duty)):
            f.write(f'{i},{rpm(w)},{w[2]},{w[3]},{w[4]},{w[5]},{w[6]},{d}\n')
    print(f'已保存 {name}')
    if not best[0]: print('这段时间转速没有变化，无法验证算法，请加负载重来'); return False
    (k, b, r2), lag, hold = best
    if k <= 0: print('仿真占空比上升时转速反而下降，算法对不上，先不要做 P1'); return False
    print(f'仿真占空比 {min(duty)}–{max(duty)}%，与实际转速 R²={r2:.3f}，约 {k:.0f} RPM/%，滞后 {lag} 秒，每 {hold} 秒移动 1%')
    print('算法吻合' if r2 >= 0.9 else '算法吻合度不够，先不要做 P1')
    return r2 >= 0.9


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument('--save'); a.add_argument('--diff'); a.add_argument('--watch', type=int, metavar='秒')
    a = a.parse_args()
    n = read_probe()
    if not n:
        print('没找到 NUCFanBridge。检查 config.plist 里的条目，以及是否加了 -nfboff。'); return 2
    print(f'NUCFanBridge {n.get("Version")}（{n.get("Access")}），状态：{n.get("Status")}，LGMR=0x{n.get("LGMR", 0) & 0xFFFFFFFF:08X}')
    if 'Window' not in n:
        print('窗口没有映射，P0 未通过。'); return 1
    w = bytes(n['Window']); smc = SMC()
    dump(w)
    if n.get('CtlState') not in (None, 'idle'):
        print(f'fanctl 正在控速（{n["CtlDuty"]}%），参数当然和 BIOS 的表不同。先停掉 fanctl 再检查。'); return 1
    ok, name, notes = judge(w, smc.rpm())
    for lv, t in notes: print({'ok': '  ✓ ', 'warn': '  ! ', 'bad': '  ✗ '}[lv] + t)
    show(params(w))
    if a.save:
        open(a.save, 'wb').write(w); print(f'已保存到 {a.save}')
    if a.diff:
        old = open(a.diff, 'rb').read()
        d = [i for i in range(0x70, 0x7F) if old[i] != w[i]] + ([0x91] if old[0x91] != w[0x91] else [])
        print('风扇参数与保存的那次相同' if not d else '风扇参数有变化：' + '，'.join(f'5{i:02X} {old[i]}→{w[i]}' for i in d))
    if a.watch and ok:
        ok = watch(a.watch, smc)
    print('结论：P0 ' + (f'通过（{name}）' if ok else '未通过'))
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
