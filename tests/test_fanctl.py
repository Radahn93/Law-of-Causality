#!/usr/bin/env python3
"""fanctl.py 的测试：假的时钟、EC 和 kext，走完整流程。不需要加载 kext。"""
import contextlib, glob, io, json, os, sys, tempfile, unittest
from unittest import mock
sys.dont_write_bytecode = True
sys.path[:0] = [os.path.join(os.path.dirname(os.path.abspath(__file__)), d) for d in ('../tools', '.')]
import p0check as p0, fanctl as f
from test_p0check import window

CURVE = [(35, 2590), (39, 2820), (52, 3510), (75, 4510)]          # P0、P1 实测
def curve(d):
    for (a, x), (b, y) in zip(CURVE, CURVE[1:]):
        if d <= b: return x + (y - x) * (d - a) / (b - a)
    return CURVE[-1][1]


class Fake:
    """时间推进时逐秒更新：EC 每秒 1%，转速滞后，租约到期就还原。"""
    entry, resets = 1, None
    def __init__(self, temp=lambda t: (62, 54), lease=10, lazy=False, deaf=False, stuck=False, no_restore=False, events=()):
        self.now = self.t0 = 1000.0; self.last = 1000; self.temp, self.lease_len, self.lazy, self.deaf, self.stuck, self.no_restore = temp, lease, lazy, deaf, stuck, no_restore
        self.events = sorted(events); self.w = bytearray(window(cpu=62, dimm=54)); self.w[:2] = bytes(f.EC); self.duty = 35.0; self.speed = [2590.0] * 4
        self.state, self.target, self.lease, self.outcome, self.restored, self.refused, self.sleeping, self.sent, self.log, self.reset_count = 'idle', 0, 0, 'never run', True, None, False, [], [], 0
    # 时钟
    def time(self): return self.now
    def sleep(self, s):
        self.now += s
        while self.last + 1 <= self.now: self.last += 1; self.second()
        while self.events and self.now - self.t0 >= self.events[0][0]:
            e = self.events.pop(0)[1]
            if isinstance(e, type): raise e
            getattr(self, e)()
    def second(self):
        self.w[2], self.w[5] = self.temp(self.now - self.t0)
        goal, direct = p0.targets(p0.params(self.w), self.w, True)
        self.duty = goal if direct else self.duty + max(-1, min(1, goal - self.duty))
        self.speed.append(curve(35 if self.stuck else self.duty)); r = int(self.speed[-4]) + (self.last % 3) * 4
        self.w[8:10] = r.to_bytes(2, 'big')
        if self.state == 'active':
            self.lease -= 1
            if self.w[0x74] != self.target: self.end('parameters changed by something else')
            elif self.lease <= 0 and not self.deaf: self.end('lease expired')
    # kext
    def put(self, d, s):
        self.w[0x74] = self.w[0x7A] = d; self.w[0x76] = self.w[0x7C] = s
    def end(self, why):
        self.state, self.target, self.lease, self.outcome = 'idle', 0, 0, why; self.restored = not self.no_restore
        if not self.no_restore: self.put(35, 2)
    def send(self, d):
        self.sent.append(d); self.sleep(0.01)
        if d == 0:
            if self.state == 'active': self.end('released by user')
            return 0
        if not 35 <= d <= 75: return 0xE00002C2
        if self.sleeping: self.refused = 'system is going to sleep'; return f.NOT_READY
        if self.state == 'idle' and (self.w[0x74], self.w[0x76]) != (35, 2): self.refused = 'fan parameters are not the BIOS Balanced table'; return f.NOT_READY
        self.refused = None; self.state, self.target, self.lease, self.outcome = 'active', d, self.lease_len, 'running'; self.put(d, 0); return 0
    def reset(self): self.reset_count += 1; return self.send(0)
    def read_probe(self):
        self.sleep(0.05); self.log.append((self.now - self.t0, self.state, self.target))
        n = dict(Window=bytes(self.w), Version='0.4.2', Access='control', CtlResets=self.reset_count, CtlState=self.state, CtlDuty=self.target, CtlLease=self.lease, CtlOutcome=self.outcome, CtlRestored=self.restored)
        if self.refused: n['CtlRefused'] = self.refused
        return n
    # 事件
    def go_to_sleep(self): self.sleeping = True; self.end('system went to sleep or shut down'); self.now += 3600; self.last = int(self.now)
    def wake(self): self.sleeping = False
    def bios_rewrites(self): self.put(35, 2)


class Base(unittest.TestCase):
    def go(self, fake, *argv, uid=0):
        self.dir = tempfile.TemporaryDirectory(); self.addCleanup(self.dir.cleanup); d = self.dir.name
        with mock.patch.multiple(f, ROOT=d, Service=lambda: fake, lines=[]), mock.patch.object(f.time, 'time', fake.time), mock.patch.object(f.time, 'sleep', fake.sleep), \
             mock.patch.object(f.signal, 'signal'), mock.patch.object(p0, 'read_probe', fake.read_probe), mock.patch.object(f.os, 'geteuid', lambda: uid), \
             mock.patch.dict(os.environ), mock.patch.object(sys, 'argv', ['fanctl.py', *argv]), contextlib.redirect_stdout(io.StringIO()) as out:
            os.environ.pop('SUDO_UID', None); return f.main(), out.getvalue()
    def result(self):
        with open(glob.glob(self.dir.name + '/p2-*.json')[0]) as x: return json.load(x)


class Calibrate(Base):
    def test_pass(self):
        k = Fake(); rc, out = self.go(k, 'calibrate'); self.assertEqual(rc, 0, out); r = self.result()
        for s in r['up'] + r['down']: self.assertLess(abs(s['rpm'] - curve(s['duty'])), 40, s)
        self.assertEqual(r['lease']['outcome'], 'lease expired'); self.assertEqual(k.state, 'idle'); self.assertLess(k.now - k.t0, 480)

    def test_overheat_samples_are_not_used(self):
        k = Fake(temp=lambda t: (62, 60 if 40 < t < 75 else 54)); rc, out = self.go(k, 'calibrate'); self.assertEqual(rc, 0, out); self.assertIn('过热阈值', out)
        for s in self.result()['up']: self.assertLess(abs(s['rpm'] - curve(s['duty'])), 40, s)

    def test_always_too_hot_writes_nothing(self):
        k = Fake(temp=lambda t: (62, 61)); rc, out = self.go(k, 'calibrate'); self.assertEqual((rc, k.sent), (2, []), out)

    def test_ec_ignores_the_value(self):
        rc, out = self.go(Fake(stuck=True), 'calibrate'); self.assertEqual(rc, 1); self.assertIn('✗ 每升', out)

    def test_broken_lease_fails_and_is_still_given_back(self):
        k = Fake(deaf=True); rc, out = self.go(k, 'calibrate'); self.assertEqual(rc, 1, out); self.assertIn('✗ 停止续期', out); self.assertEqual(k.state, 'idle'); self.assertEqual(k.sent[-1], 0)

    def test_ctrl_c(self):
        k = Fake(events=[(50, KeyboardInterrupt)]); rc, out = self.go(k, 'calibrate'); self.assertEqual(rc, 1); self.assertEqual((k.sent[-1], k.state), (0, 'idle')); self.assertIn('按了 Ctrl-C', out)

    def test_sleep_stops_it(self):
        k = Fake(events=[(50, 'go_to_sleep')]); rc, out = self.go(k, 'calibrate'); self.assertEqual(rc, 1); self.assertIn('睡眠', out); self.assertEqual(k.state, 'idle')

    def test_failed_restore_is_loud(self):
        rc, out = self.go(Fake(no_restore=True), 'calibrate'); self.assertEqual(rc, 1); self.assertIn('请重启', out)


class Set(Base):
    def test_holds_renews_and_gives_back(self):
        k = Fake(); rc, out = self.go(k, 'set', '60', '--for', '120'); self.assertEqual(rc, 0, out); self.assertEqual((k.state, k.w[0x74], k.w[0x76]), ('idle', 35, 2))
        self.assertTrue(all(s == 'active' for t, s, _ in k.log if 3 < t < 118)); self.assertIn(' RPM', out)

    def test_ctrl_c_gives_back(self):
        k = Fake(events=[(30, KeyboardInterrupt)]); rc, out = self.go(k, 'set', '60'); self.assertEqual((rc, k.sent[-1], k.state), (0, 0, 'idle'), out)

    def test_sleep_and_wake_resumes(self):
        k = Fake(events=[(20, 'go_to_sleep'), (3630, 'wake'), (3700, KeyboardInterrupt)]); rc, out = self.go(k, 'set', '60')
        self.assertEqual(rc, 0, out); self.assertIn('暂时不能控速', out); self.assertIn('已恢复控速', out); self.assertEqual(k.state, 'idle')

    def test_bios_rewrite_is_picked_up_again(self):
        k = Fake(events=[(20, 'bios_rewrites'), (60, KeyboardInterrupt)]); rc, out = self.go(k, 'set', '60'); self.assertEqual(rc, 0, out); self.assertEqual(k.log[-10][1], 'active')

    def test_gives_up_when_refused_for_long(self):
        k = Fake(events=[(20, 'go_to_sleep')]); rc, out = self.go(k, 'set', '60'); self.assertEqual(rc, 1, out); self.assertIn('控速中断', out)

    def test_says_when_the_ec_takes_over(self):
        k = Fake(temp=lambda t: (90, 54)); rc, out = self.go(k, 'set', '40', '--for', '30'); self.assertIn('EC 已接管', out)


class Refusals(Base):
    def test_nothing_is_sent(self):
        old = Fake(); old.read_probe = lambda: dict(Window=bytes(old.w), Version='0.2.0', Access='P1 armed')
        ver = Fake(); ver.w[1] = 0x1A
        cool = Fake(); cool.w[0x73] = 98
        busy = Fake(); busy.state, busy.target = 'active', 50; busy.w[0x74] = 50; busy.lease = 10**6
        gone = Fake(); gone.read_probe = lambda: None
        for name, k in dict(old=old, ver=ver, cool=cool, busy=busy, gone=gone).items():
            for argv in (('set', '50'), ('calibrate',)):
                rc, out = self.go(k, *argv); self.assertEqual((rc, k.sent), (2, []), (name, out))

    def test_range_and_root(self):
        for d in ('34', '76', '0', '-5'):
            k = Fake(); rc, _ = self.go(k, 'set', d); self.assertEqual((rc, k.sent), (2, []))
        for argv in (('set', '50'), ('calibrate',), ('auto',)):
            k = Fake(); rc, out = self.go(k, *argv, uid=501); self.assertEqual((rc, k.sent), (2, [])); self.assertIn('sudo', out)

    def test_status_never_writes(self):
        k = Fake(); rc, out = self.go(k, 'status', uid=501); self.assertEqual((rc, k.sent), (0, [])); self.assertIn('可以控速', out)

    def test_auto_releases_another_session(self):
        k = Fake(); k.send(50); rc, out = self.go(k, 'auto'); self.assertEqual((rc, k.state), (0, 'idle'), out)


class Reset(unittest.TestCase):
    def test_falls_back_only_for_a_kext_that_does_not_know_it(self):
        for rc, want, calls in ((0, 0, [(1, 'Reset')]), (0xE00002E2, 0xE00002E2, [(1, 'Reset')]), (f.UNSUPPORTED, 0, [(1, 'Reset'), (0, 'Duty')])):
            x = f.Service.__new__(f.Service); got = []
            x.send = lambda v, key='Duty': (got.append((v, key)), rc if key == 'Reset' else 0)[1]
            self.assertEqual((x.reset(), got), (want, calls))


if __name__ == '__main__':
    unittest.main()
