#!/usr/bin/env python3
"""smctest.py 的测试：假的 kext、EC 和 SMC 键，走完整流程。不需要加载 kext。"""
import contextlib, glob, io, os, struct, sys, tempfile, unittest
from unittest import mock
sys.dont_write_bytecode = True
sys.path[:0] = [os.path.join(os.path.dirname(os.path.abspath(__file__)), d) for d in ('../tools', '.')]
import p0check as p0, fanctl as f, smctest as s
from test_fanctl import Fake, curve

TABLE = [(35, 2570), (40, 2890), (45, 3150), (50, 3410), (55, 3645), (60, 3875), (65, 4080), (70, 4305), (75, 4500)]
def duty_for(rpm): return min(range(35, 76), key=lambda d: abs(curve(d) - rpm)) if rpm not in dict((r, d) for d, r in TABLE) else dict((r, d) for d, r in TABLE)[rpm]


class FakeSmc(Fake):
    """加上 SMC 键的行为：每秒看一次信箱，手动时自己续期。"""
    def __init__(self, missing=(), readonly=False, ignores=False, slow_lease=False, **k):
        super().__init__(**k); self.manual, self.rpm, self.missing, self.readonly, self.ignores, self.slow = False, 0, missing, readonly, ignores, slow_lease; self.by = 'BIOS'; self.puts = []; self.port = Port(self); self.zero_is_min = True; self.version = '0.4.2'
    def second(self):
        if self.manual and not self.ignores:
            d = duty_for(self.rpm or 2570)
            if not (self.slow and self.state == 'active' and self.target == d): self.state, self.target, self.lease, self.outcome = 'active', d, self.lease_len, 'running'; self.put(d, 0)
            self.by = 'SMC keys'
        elif self.by == 'SMC keys': self.end('SMC keys are back to automatic'); self.by = 'BIOS'
        super().second()
    def send(self, d):
        if d == 0 and self.by == 'SMC keys': return 0           # 只结束 fanctl 的租约
        return super().send(d)
    def reset(self): self.manual, self.rpm, self.by = False, 0, 'BIOS'; return super().reset()
    def read_probe(self): return dict(super().read_probe(), Version=self.version, SmcKeys='registered', CtlBy=self.by if self.state != 'idle' else 'BIOS', SmcManual=self.manual, SmcTarget=self.rpm)


class Port:
    """代替 smctest.Keys。"""
    ok = True
    def __init__(self, k): self.k = k
    def info(self, key): return None if key in self.k.missing else (s.KEYS[key][1], s.KEYS[key][0], 0x80 if self.k.readonly else 0xC0)
    def get(self, key):
        k = self.k
        return None if key in k.missing else {'F0Md': bytes([k.manual]), 'FS! ': bytes([0, k.manual]), 'F0Tg': struct.pack('>H', (k.rpm or 2570) << 2)}[key]
    def put(self, key, data):
        k = self.k; k.puts.append((key, data)); k.sleep(0.01); assert len(data) == s.KEYS[key][1]
        if key == 'F0Tg': v = int.from_bytes(data, 'big') >> 2; k.rpm = max(2570, min(4500, v)) if v or (k.manual and k.zero_is_min) else 0; return
        k.manual = data[0] == 1 if key == 'F0Md' else bool(data[1] & 1)
        if not k.manual: k.rpm = 0


class Flow(unittest.TestCase):
    def go(self, k, *argv, uid=0):
        self.dir = tempfile.TemporaryDirectory(); self.addCleanup(self.dir.cleanup); d = self.dir.name
        with mock.patch.multiple(s, ROOT=d, Keys=lambda: k.port, rows=[]), mock.patch.multiple(f, Service=lambda: k, lines=[]), mock.patch.object(s.time, 'time', k.time), mock.patch.object(s.time, 'sleep', k.sleep), \
             mock.patch.object(s.signal, 'signal'), mock.patch.object(p0, 'read_probe', k.read_probe), mock.patch.object(s.os, 'geteuid', lambda: uid), mock.patch.dict(os.environ), \
             mock.patch.object(sys, 'argv', ['smctest.py', *argv]), contextlib.redirect_stdout(io.StringIO()) as out:
            os.environ.pop('SUDO_UID', None); return s.main(), out.getvalue()
    def back(self, k): self.assertEqual((k.state, k.manual, k.w[0x74], k.w[0x76]), ('idle', False, 35, 2))

    def test_pass(self):
        k = FakeSmc(); rc, out = self.go(k); self.assertEqual(rc, 0, out); self.back(k); self.assertLess(k.now - k.t0, 240); self.assertEqual(len(glob.glob(self.dir.name + '/p3-*')), 2)
        self.assertEqual([x[0] for x in k.puts[:3]], ['F0Md', 'F0Tg', 'F0Tg'])                 # FS! 已经是 1，不重复写，和 Stats 一样

    def test_zero_target(self):
        k = FakeSmc(); rc, out = self.go(k); self.assertIn('✓ 写入 0', out)
        k = FakeSmc(); k.zero_is_min = False; k.w[2] = 62; rc, out = self.go(k); self.assertIn('写入 0', out)
        k = FakeSmc(); k.version = '0.4.0'; rc, out = self.go(k); self.assertEqual(rc, 0, out); self.assertNotIn('写入 0', out)

    def test_check_and_plain_user_never_write(self):
        for argv, uid, want in ((('--check',), 501, 0), (('--check',), 0, 0), ((), 501, 2)):
            k = FakeSmc(); rc, out = self.go(k, *argv, uid=uid); self.assertEqual((rc, k.puts, k.sent), (want, [], []), out)

    def test_missing_or_wrong_keys(self):
        for k in (FakeSmc(missing=('F0Md',)), FakeSmc(readonly=True)):
            rc, out = self.go(k); self.assertEqual((rc, k.puts), (1, []), out)

    def test_old_kext(self):
        k = Fake(); k.port = None; rc, out = self.go(k); self.assertEqual(rc, 2); self.assertIn('0.4.0', out)

    def test_kext_does_not_act(self):
        k = FakeSmc(ignores=True); rc, out = self.go(k); self.assertEqual(rc, 1, out); self.assertIn('✗ 写入 3410', out); self.back(k)

    def test_ec_does_not_follow(self):
        k = FakeSmc(stuck=True); rc, out = self.go(k); self.assertEqual(rc, 1, out); self.assertIn('✗ 实际转速', out); self.back(k)

    def test_keys_that_need_renewal_fail(self):
        k = FakeSmc(slow_lease=True); rc, out = self.go(k); self.assertEqual(rc, 1, out); self.assertIn('✗ 之后 20 秒', out); self.back(k)

    def test_overheating_is_not_reported_as_a_defect(self):
        k = FakeSmc(temp=lambda t: (62, 61 if t > 12 else 54)); rc, out = self.go(k); self.assertEqual(rc, 1, out); self.assertIn('再做一次', out); self.back(k)

    def test_ctrl_c(self):
        k = FakeSmc(events=[(30, KeyboardInterrupt)]); rc, out = self.go(k); self.assertEqual(rc, 1, out); self.assertIn('Ctrl-C', out); self.back(k)

    def test_not_while_something_else_controls(self):
        k = FakeSmc(); k.manual = True; k.sleep(2); rc, out = self.go(k); self.assertEqual((rc, k.puts), (2, []), out); self.assertIn('风扇软件正在控速', out)


class FanctlStates(unittest.TestCase):
    def status(self, **x):
        k = FakeSmc(); n = dict(k.read_probe(), **x)
        with mock.patch.object(f, 'lines', []), contextlib.redirect_stdout(io.StringIO()) as o: f.cmd_status(n)
        return o.getvalue()
    def test_status(self):
        self.assertIn('已注册', self.status()); self.assertIn('可以控速', self.status())
        self.assertIn('由风扇软件设定（3410 RPM）', self.status(CtlState='active', CtlDuty=50, CtlBy='SMC keys', SmcTarget=3410, SmcManual=True))
        self.assertIn('由 fanctl 设定', self.status(CtlState='active', CtlDuty=50, CtlBy='fanctl'))
        self.assertIn('已锁定', self.status(CtlTripped=True))


if __name__ == '__main__':
    unittest.main()
