#!/usr/bin/env python3
"""p0check.py 的测试：判断、算法、以及与固件表的对照。不需要加载 kext。"""
import contextlib, io, os, sys, tempfile, unittest
from unittest import mock
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'tools'))
import p0check as c


def window(preset='Balanced', sens=1, sens2=8, cpu=70, dimm=50, rpm=3700, flags=0x04, **over):
    w = bytearray(256)
    w[0:2] = bytes(c.EC_VERSION); w[2:7] = bytes([cpu, 55, 60, dimm, 48]); w[8:10] = rpm.to_bytes(2, 'big'); w[0x91] = flags
    e = dict(c.expected(preset, sens, sens2), sens=sens, sens2=sens2); e.update(over)
    for k, v in e.items(): w[c.OFFSETS[k]] = v
    return bytes(w)


class Judge(unittest.TestCase):
    def test_every_bios_table_is_recognised(self):
        for name in c.PRESETS:
            for s in (1, 2):
                for s2 in (8, 16):
                    ok, got, _ = c.judge(window(name, s, s2), 3700)
                    self.assertTrue(ok); self.assertEqual(got, name)

    def test_one_wrong_byte_is_not_a_preset(self):
        for k in c.OFFSETS:
            if k in ('sens', 'sens2'): continue
            self.assertIsNone(c.match_preset(c.params(window(**{k: 77}))), k)

    def test_dead_ec(self):
        self.assertFalse(c.judge(b'\xff' * 256, 3700)[0]); self.assertFalse(c.judge(bytes(256), 3700)[0])
        self.assertFalse(c.judge(b'\x01\x02', 3700)[0])

    def test_rpm_must_agree_with_smc(self):
        self.assertTrue(c.judge(window(rpm=3700), 3850)[0]); self.assertFalse(c.judge(window(rpm=3700), 1200)[0])

    def test_shifted_layout_fails(self):
        w = window(); self.assertFalse(c.judge(w[1:] + w[:1], 3700)[0])

    def test_other_ec_version_only_warns(self):
        w = bytearray(window()); w[1] = 0x18
        ok, _, notes = c.judge(bytes(w), 3700)
        self.assertTrue(ok); self.assertEqual(notes[0][0], 'warn')

    def test_custom_without_thermal_limit_warns(self):
        ok, name, notes = c.judge(window(crit=0xFF, crit2=0xFF, slope=4), 3700)
        self.assertTrue(ok); self.assertEqual(name, 'Custom'); self.assertIn('Balanced', notes[-1][1])

    def test_fixed_warns(self):
        ok, name, notes = c.judge(window(mode=2, fixed=45), 3700)
        self.assertTrue(ok); self.assertEqual(name, 'Fixed'); self.assertEqual(notes[-1][0], 'warn')

    def test_fan_off_mode_fails(self):
        self.assertFalse(c.judge(window(mode=0), 3700)[0])


class Algorithm(unittest.TestCase):
    def t(self, **k):
        w = window(**k); return c.targets(c.params(w), w, bool(w[0x91] & 4))

    def test_curve(self):
        self.assertEqual(self.t(cpu=65), (35, False)); self.assertEqual(self.t(cpu=75), (55, False))
        self.assertEqual(self.t(cpu=84), (73, False)); self.assertEqual(self.t(cpu=85), (75, True))

    def test_secondary_sensor(self):
        self.assertEqual(self.t(cpu=50, dimm=58), (41, False)); self.assertEqual(self.t(cpu=50, dimm=60), (75, True))

    def test_stop_needs_both_sensors_cool_and_the_flag(self):
        self.assertEqual(self.t(cpu=39, dimm=31)[0], 0); self.assertEqual(self.t(cpu=39, dimm=33)[0], 35)
        self.assertEqual(self.t(cpu=39, dimm=31, flags=0)[0], 35)

    def test_eight_bit_overflow(self):
        self.assertEqual(self.t(cpu=73, slope=30)[0], 35)      # 8*30+35 = 275 -> 19%，低于内存那一路的 35%
        self.assertEqual(self.t(cpu=73, slope=30, dmin2=1)[0], 19)

    def test_flat_curve_keeps_ec_protection(self):             # 可行性分析第 4 节的锁转速办法
        flat = dict(dmin=50, dmin2=50, slope=0, slope2=0, toff=0, toff2=0)
        for cpu in (20, 65, 84): self.assertEqual(self.t(cpu=cpu, **flat), (50, False))
        self.assertEqual(self.t(cpu=85, **flat), (75, True)); self.assertEqual(self.t(cpu=50, dimm=60, **flat), (75, True))

    def test_ramp_is_one_percent_per_two_seconds(self):
        s = c.simulate([window(cpu=65)] * 3 + [window(cpu=75)] * 41)
        self.assertEqual(s[2], 35); self.assertEqual(s[-1], 55); self.assertEqual(s[2 + 20], 45)

    def test_faster_ramp_of_ec_0319(self):
        s = c.simulate([window(cpu=65)] * 3 + [window(cpu=75)] * 41, hold=1)
        self.assertEqual(s[2 + 10], 45); self.assertEqual(s[2 + 20], 55); self.assertEqual(s[-1], 55)

    def test_overheat_is_immediate_then_ramps_down(self):
        s = c.simulate([window(cpu=65)] * 2 + [window(cpu=90)] + [window(cpu=65)] * 10)
        self.assertEqual(s[2], 75); self.assertEqual(s[-1], 70)



class Watch(unittest.TestCase):
    """转速 = 截距 + 斜率 × 仿真占空比。"""
    def watch(self, slope, base):
        rows = [window(cpu=65 + min(t // 3, 18)) for t in range(70)]
        rows = [w[:8] + int(base + slope * d).to_bytes(2, 'big') + w[10:] for w, d in zip(rows, c.simulate(rows, 1))]
        it = iter(rows); clock = mock.Mock(time=lambda: 0, sleep=lambda _: None)
        with tempfile.TemporaryDirectory() as d, mock.patch.object(c, 'read_probe', lambda: dict(Window=next(it))), mock.patch.object(c, 'time', clock), contextlib.redirect_stdout(io.StringIO()) as out:
            clock.strftime = lambda _: os.path.join(d, 'x.csv'); return c.watch(len(rows), None), out.getvalue()
    def test_speed_must_rise_with_duty(self):
        ok, out = self.watch(47, 940); self.assertTrue(ok, out); self.assertIn('算法吻合', out)
        ok, out = self.watch(-45, 6000); self.assertFalse(ok, out)


if __name__ == '__main__':
    unittest.main()
