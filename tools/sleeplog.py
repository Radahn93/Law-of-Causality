#!/usr/bin/env python3
"""只读记录睡眠前后的风扇状态，不需要 sudo。每秒一行，唤醒 3 分钟后自动结束；清醒满 45 分钟仍没有睡眠也会结束。

  python3 sleeplog.py        结果存为上一级目录的 p3-sleep-<时间>.csv
"""
import csv, os, sys, time
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import p0check as p0

COLS = 'CtlState CtlBy CtlDuty SmcTarget CtlOutcome CtlSessions CtlRestored CtlTripped SmcRefused'.split()
out = os.path.join(HERE, '..', time.strftime('p3-sleep-%Y%m%d-%H%M%S.csv'))
gap = lambda: time.time() - time.monotonic()            # 单调时钟在睡眠时停走，差值变大就是睡过
start, before, woke, slept = time.monotonic(), gap(), None, 0
with open(out, 'w') as f:
    c = csv.writer(f); c.writerow('clock awake slept rpm cpu dimm d574 s576'.split() + COLS)
    while time.monotonic() - start < 2700 and (woke is None or time.monotonic() - woke < 180):
        now = gap()
        if now - before > 5:
            slept += now - before; woke = time.monotonic(); print(time.strftime('%H:%M:%S'), f'睡了 {now - before:.0f} 秒后唤醒', flush=True)
        before = now; n = p0.read_probe()
        if n and 'Window' in n:
            w = bytes(n['Window'])
            c.writerow([time.strftime('%H:%M:%S'), round(time.monotonic() - start, 1), round(slept), p0.rpm(w), w[2], w[5], w[0x74], w[0x76]] + [n.get(k, '') for k in COLS]); f.flush()
        time.sleep(1)
print('已保存', os.path.normpath(out), '' if woke else '（没有遇到睡眠）')
