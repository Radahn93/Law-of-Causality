#!/usr/bin/env python3
"""真正的 fanctl.py、smctest.py 驱动真正的控制代码（nfb_control.hpp、nfb_smc.hpp），EC 和时钟是模拟的。
其他 Python 测试用的是另写的假 kext，两边理解不一致时发现不了，所以另有这一份。不需要加载 kext。"""
import contextlib, ctypes, io, os, re, struct, subprocess, sys, tempfile, unittest
from unittest import mock
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, os.path.join(HERE, '../tools'))
import p0check as p0, fanctl as f, smctest as s

TMP = tempfile.TemporaryDirectory(prefix='nfb-test-')
def compiled():
    lib = os.path.join(TMP.name, 'model.dylib')
    subprocess.run(['xcrun', '-sdk', 'macosx', 'clang++', '-std=c++17', '-dynamiclib', '-Wall', '-Wextra', '-Werror', '-I', HERE, '-I', HERE + '/../NUCFanBridge', HERE + '/model.cpp', '-o', lib], check=True)
    c = ctypes.CDLL(lib)
    for n in ('setDuty', 'setDuty041', 'state', 'outcome'): getattr(c, n).restype = ctypes.c_char_p
    c.window.restype = ctypes.c_void_p; return c
C = compiled(); text = lambda b: b.decode()


class Driver:
    """NUCFanBridge.cpp 里 setProperties 和 publishControl 的对应物，加上每秒一次的定时器。"""
    entry, resets = 1, None
    def __init__(self, events=(), old=False):
        C.create(); self.now = 1000.0; self.last = 1000; self.events = sorted(events, key=lambda e: e[0]); self.old, self.refused, self.sent, self.sleeping = old, None, [], False
    def time(self): return self.now
    def sleep(self, sec):
        self.now += sec
        if self.now > 1000 + 3600: raise AssertionError('一小时了还没有结束')
        while self.last + 1 <= self.now:
            self.last += 1
            if not self.sleeping: C.second()
        while self.events and self.now - 1000 >= self.events[0][0]:
            e = self.events.pop(0)[1]
            if isinstance(e, type): raise e
            e(self)
    def send(self, d):
        self.sent.append(d)
        if d and self.sleeping: self.refused = 'system is going to sleep'; return f.NOT_READY
        why = (C.setDuty041 if self.old else C.setDuty)(d)
        if why: self.refused = text(why)
        return f.NOT_READY if why else 0
    def reset(self):
        if self.old: return self.send(0)
        self.sent.append('reset'); C.reset(); return 0
    def probe(self):
        self.sleep(0.05); by = 'BIOS' if text(C.state()) == 'idle' else 'SMC keys' if C.bySmc() else 'fanctl'
        n = dict(Version='0.4.1' if self.old else '0.4.2', Access='control', Status='ok', Window=ctypes.string_at(C.window(), 256), CtlState=text(C.state()), CtlBy=by, CtlDuty=C.duty(), CtlLease=C.lease(),
                 CtlOutcome=text(C.outcome()), CtlRestored=bool(C.restored()), CtlTripped=bool(C.tripped()), CtlSessions=C.sessions(), SmcKeys='registered', SmcManual=bool(C.manual()), SmcTarget=C.written())
        if not self.old: n['CtlResets'] = C.resets()
        if self.refused: n['CtlRefused'] = self.refused
        return n


class Keys:
    """AppleSMC 的三个键。lose_after：写了这么多次以后连接断开。"""
    ok = True
    def __init__(self, k, lose_after=None): self.k, self.left = k, lose_after
    def info(self, key): return s.KEYS[key][1], s.KEYS[key][0], 0xC0
    def get(self, key):
        if self.left == 0: return None
        return {'F0Md': bytes([C.manual()]), 'FS! ': bytes([0, C.manual()]), 'F0Tg': struct.pack('>H', C.keyTarget() << 2)}[key]
    def put(self, key, data):
        if self.left == 0: raise f.Stop(f'写 {key} 失败')
        self.k.sleep(0.01)
        if key == 'F0Tg': C.setTarget(int.from_bytes(data, 'big') >> 2)
        else: C.setManual(data[-1] & 1)
        if self.left: self.left -= 1


def app(rpm): return lambda k: (C.setManual(1), C.setTarget(rpm))
def auto(k): C.reset()


class Together(unittest.TestCase):
    def go(self, module, k, *argv, keys=None):
        with tempfile.TemporaryDirectory() as d, mock.patch.multiple(f, ROOT=d, Service=lambda: k, lines=[]), mock.patch.multiple(s, ROOT=d, Keys=lambda: keys, rows=[]), \
             mock.patch.object(f.time, 'time', k.time), mock.patch.object(f.time, 'sleep', k.sleep), mock.patch.object(p0, 'read_probe', k.probe), mock.patch.object(f.signal, 'signal'), \
             mock.patch.object(f.os, 'geteuid', lambda: 0), mock.patch.dict(os.environ), mock.patch.object(sys, 'argv', ['x', *argv]), contextlib.redirect_stdout(io.StringIO()) as out:
            os.environ.pop('SUDO_UID', None); self.out = out; return module.main(), out.getvalue()
    def idle(self): self.assertEqual((text(C.state()), C.isBios(), C.restored(), C.manual()), ('idle', 1, 1, 0))

    def test_same_table_on_both_sides(self):
        with open(HERE + '/../NUCFanBridge/nfb_control.hpp') as h: t = re.search(r'Balanced\[\]\s*=\s*\{([^}]*)\}', h.read())[1]
        self.assertEqual(bytes(map(int, t.split(','))), f.BALANCED); C.create(); self.assertEqual(ctypes.string_at(C.window(), 256)[0x70:0x7F], f.BALANCED)

    def test_set_and_calibrate(self):
        k = Driver(); rc, out = self.go(f, k, 'set', '60', '--for', '60'); self.assertEqual(rc, 0, out); self.idle(); self.assertEqual(C.sessions(), 1)
        k = Driver(); rc, out = self.go(f, k, 'calibrate'); self.assertEqual(rc, 0, out); self.idle()

    def test_protection_stays_locked_until_auto(self):
        k = Driver([(10, lambda k: C.stickRpm(0))]); rc, out = self.go(f, k, 'set', '50'); self.assertEqual(rc, 1, out); self.assertIn('已锁定', out); self.assertEqual(C.tripped(), 1); self.idle()
        k.events = []; C.stickRpm(-1); k.sent = []
        rc, out = self.go(f, k, 'set', '50'); self.assertEqual((rc, k.sent), (2, []), out)
        rc, out = self.go(f, k, 'auto'); self.assertEqual((rc, C.tripped()), (0, 0), out); self.idle()

    def test_fan_app_keeps_control_when_fanctl_ends(self):
        for events in ([(11, app(4080))], [(11, app(4080)), (11.5, KeyboardInterrupt)], [(11, app(4080)), (13, KeyboardInterrupt)]):
            for cmd in (('set', '50'), ('calibrate',)):
                k = Driver(events); rc, out = self.go(f, k, *cmd); self.assertIn('风扇软件', out); k.events = []; k.sleep(30)
                self.assertEqual((C.duty(), C.bySmc(), C.keyTarget()), (65, 1, 4080), out)

    def test_auto_ends_a_running_set(self):
        for cmd in (('set', '50'), ('calibrate',)):
            k = Driver([(10.5, auto)]); rc, out = self.go(f, k, *cmd); self.assertEqual(rc, 1, out); self.assertIn('fanctl.py auto', out); self.idle(); self.assertEqual(C.sessions(), 1); self.assertLess(k.now, 1015)

    def test_auto_counts_even_while_set_is_waiting(self):              # 睡眠中没有租约可结束，也要记住
        def sleep(k): C.sleepNow(); k.sleeping = True
        def wake(k): k.sleeping = False
        k = Driver([(10, sleep), (14, auto), (20, wake)]); rc, out = self.go(f, k, 'set', '50'); self.assertEqual(rc, 1, out); k.events = []; k.sleeping = False; k.sleep(10); self.idle(); self.assertEqual(C.sessions(), 1)
        k = Driver([(10, sleep), (20, wake), (60, KeyboardInterrupt)]); rc, out = self.go(f, k, 'set', '50'); self.assertEqual((rc, C.sessions()), (0, 2), out); self.assertIn('已恢复控速', out); self.idle()

    def test_the_next_holder_is_left_alone(self):                      # auto 之后别人又开始控速，旧的 set 退出时不能动它
        k = Driver([(10.5, lambda k: (C.reset(), C.setDuty(70)))]); rc, out = self.go(f, k, 'set', '50'); self.assertEqual((rc, C.duty()), (1, 70), out)

    def test_auto_takes_over_from_a_fan_app(self):
        k = Driver(); app(4080)(k); k.sleep(3); self.assertEqual(C.duty(), 65); rc, out = self.go(f, k, 'auto'); self.assertEqual(rc, 0, out); self.idle()

    def test_auto_with_the_kext_before_042(self):
        k = Driver(old=True); app(4080)(k); k.sleep(3); rc, out = self.go(f, k, 'auto'); self.assertEqual((rc, k.sent), (0, [0]), out); self.idle()

    def test_refused_request_is_reported(self):
        k = Driver([(10, lambda k: C.stickRpm(0))]); self.go(f, k, 'set', '50'); k.events = []; k.reset = lambda: 0xE00002E2
        rc, out = self.go(f, k, 'auto'); self.assertEqual(rc, 1, out); self.assertIn('没有接受', out); self.assertIn('已锁定', out)

    def test_other_sensors_are_refused_before_writing(self):
        k = Driver(); C.poke(0x70, 2); rc, out = self.go(f, k, 'set', '50'); self.assertEqual((rc, k.sent), (2, []), out)

    def test_smctest(self):
        k = Driver(); rc, out = self.go(s, k, keys=Keys(k)); self.assertEqual(rc, 0, out); self.assertIn('✓ fanctl 结束自己的租约', out); self.idle(); self.assertNotIn('reset', k.sent)

    def test_smctest_connection_lost(self):
        for n in range(1, 10):                                         # 测试流程一共写 9 次键
            k = Driver(); rc, out = self.go(s, k, keys=Keys(k, n)); self.assertEqual(rc, 1, (n, out)); self.assertIn('失败', out); self.idle(); k.sleep(30); self.idle()

    def test_smctest_unexpected_error_still_restores(self):
        k = Driver([(20, lambda k: 1 / 0)])
        with self.assertRaises(ZeroDivisionError): self.go(s, k, keys=Keys(k))
        self.assertIn('已交还给 BIOS 曲线', self.out.getvalue()); self.idle()

    def test_smctest_does_not_unlock_the_protection(self):
        k = Driver([(20, lambda k: C.stickRpm(0))]); rc, out = self.go(s, k, keys=Keys(k)); self.assertEqual((rc, C.tripped()), (1, 1), out); k.sleep(5); self.idle()


if __name__ == '__main__':
    unittest.main()
