#!/usr/bin/env python3
"""install.py 的测试：在临时目录里装到合成的 EFI，包括各种中途失败。不碰真正的 EFI。"""
import contextlib, errno, io, os, plistlib, shutil, sys, tempfile, unittest
from unittest import mock
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '../tools'))
import install as i

EXE = i.ENTRY['ExecutablePath']


class Install(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(prefix='nfb-install-'); self.addCleanup(t.cleanup); self.efi = os.path.join(t.name, 'EFI'); self.src = os.path.join(t.name, 'build', i.NAME)
        self.kexts = os.path.join(self.efi, 'OC/Kexts'); self.dst = os.path.join(self.kexts, i.NAME); self.cfg = os.path.join(self.efi, 'OC/config.plist'); os.makedirs(self.kexts)
        self.kext(self.src, b'new' * 1000)
        for p in (mock.patch.object(i, 'SRC', self.src), mock.patch.object(i.signal, 'signal'), mock.patch.object(i.os, 'sync')): p.start(); self.addCleanup(p.stop)
    def kext(self, at, code):
        os.makedirs(os.path.join(at, 'Contents/MacOS'))
        with open(os.path.join(at, EXE), 'wb') as f: f.write(code)
        with open(os.path.join(at, 'Contents/Info.plist'), 'wb') as f: plistlib.dump(dict(CFBundleExecutable='NUCFanBridge', Tag=code[:3].decode()), f)
    def config(self, installed, args='-v'):
        add = [dict(BundlePath=k + '.kext', Enabled=True) for k in ('Lilu', 'VirtualSMC', 'SMCSuperIO')] + ([i.ENTRY] if installed else []) + [dict(BundlePath='Last.kext', Enabled=True)]
        with open(self.cfg, 'wb') as f: plistlib.dump(dict(Kernel=dict(Add=add), NVRAM=dict(Add={i.NVRAM: {'boot-args': args}})), f, sort_keys=False)
        with open(self.cfg, 'rb') as f: self.raw = f.read()
    def old(self): self.config(True, '-v -nfbctl'); self.kext(self.dst, b'old' * 900)
    def run_(self, *opts):
        with mock.patch.object(sys, 'argv', ['install.py', self.efi, *opts]), contextlib.redirect_stdout(io.StringIO()) as out:
            try: i.main(); return 0, out.getvalue()
            except SystemExit as e: return e.code, out.getvalue()
    def code(self):
        try:
            with open(os.path.join(self.dst, EXE), 'rb') as f: return f.read()[:3]
        except FileNotFoundError: return None
    def now(self):
        with open(self.cfg, 'rb') as f: return f.read()
    def enabled(self): return [k['BundlePath'] for k in plistlib.loads(self.now())['Kernel']['Add']].count(i.NAME)
    def tidy(self, *want): self.assertEqual(sorted(os.listdir(self.kexts)), sorted(want)); self.assertFalse(os.path.exists(self.cfg + '.new'))
    def untouched(self): self.assertEqual((self.code(), self.now()), (b'old', self.raw)); self.assertEqual(i.contents(self.dst)['Contents/Info.plist'].count(b'old'), 1); self.tidy(i.NAME)

    def test_first_install(self):
        self.config(False); rc, out = self.run_('--control'); self.assertEqual(rc, 0, out); self.assertEqual((self.code(), self.enabled()), (b'new', 1)); self.tidy(i.NAME)
        self.assertEqual(plistlib.loads(self.now())['NVRAM']['Add'][i.NVRAM]['boot-args'], '-v -nfbctl')
        with open(self.cfg + '.pre-nfb', 'rb') as f: self.assertEqual(f.read(), self.raw)

    def test_update_leaves_the_config_alone(self):
        self.old(); rc, out = self.run_('--control'); self.assertEqual(rc, 0, out); self.assertEqual((self.code(), self.now()), (b'new', self.raw)); self.tidy(i.NAME); self.assertEqual(i.contents(self.dst), i.contents(self.src))

    def test_remove(self):
        self.old(); self.kext(self.dst + '.old', b'old'); rc, out = self.run_('--remove'); self.assertEqual((rc, self.enabled(), self.code()), (0, 0, None), out); self.tidy()

    def test_every_failing_copy(self):                                 # 磁盘写满，断在任意一个文件
        real = shutil.copyfile
        for installed in (True, False):
            for name in ('Info.plist', 'NUCFanBridge'):
                def copy(a, b, **k):
                    if os.path.basename(a) == name: raise OSError(errno.ENOSPC, '空间不足')
                    return real(a, b, **k)
                shutil.rmtree(self.dst, ignore_errors=True); self.old() if installed else self.config(False)
                with mock.patch.object(i.shutil, 'copyfile', copy): rc, _ = self.run_('--control')
                self.assertIn('没有装成', rc)
                if installed: self.untouched()
                else: self.assertEqual((self.code(), self.now()), (None, self.raw)); self.tidy()

    def test_no_space_writes_nothing(self):
        self.old(); before = os.stat(self.kexts).st_mtime_ns
        with mock.patch.object(i.shutil, 'disk_usage', lambda p: mock.Mock(free=500_000)): rc, _ = self.run_()
        self.assertIn('空间不足', rc); self.untouched(); self.assertEqual(os.stat(self.kexts).st_mtime_ns, before)

    def test_copy_with_wrong_content(self):
        self.old(); real = shutil.copyfile
        def copy(a, b, **k):
            real(a, b, **k)
            if a.endswith('NUCFanBridge'):
                with open(b, 'rb+') as f: f.truncate(100)
        with mock.patch.object(i.shutil, 'copyfile', copy): rc, _ = self.run_()
        self.assertIn('和原文件不同', rc); self.untouched()

    def test_failing_renames(self):
        real = os.rename
        for bad in ('.new', ''):                                       # 换上新的那一步，和挪开旧的那一步
            shutil.rmtree(self.dst, ignore_errors=True); self.old()
            def rename(a, b):
                if a == self.dst + bad: raise OSError(errno.EIO, '写入出错')
                return real(a, b)
            with mock.patch.object(i.os, 'rename', rename): rc, _ = self.run_()
            self.assertIn('没有装成', rc); self.untouched()

    def test_failing_config(self):
        for installed in (True, False):
            shutil.rmtree(self.dst, ignore_errors=True); self.config(False)
            if installed: self.config(True, '-v'); self.kext(self.dst, b'old' * 900)
            with mock.patch.object(i.os, 'replace', side_effect=OSError(errno.EIO, '写入出错')): rc, _ = self.run_('--control')
            self.assertIn('没有装成', rc)
            if installed: self.untouched()
            else: self.assertEqual((self.code(), self.now()), (None, self.raw)); self.tidy()

    def test_leftovers_of_an_interrupted_run(self):
        self.old(); os.rename(self.dst, self.dst + '.old'); self.kext(self.dst + '.new', b'bad')      # 断在两次改名之间，这次又装不成：旧的要回来
        with mock.patch.object(i.shutil, 'copyfile', side_effect=OSError(errno.ENOSPC, '空间不足')): rc, _ = self.run_()
        self.assertIn('没有装成', rc); self.untouched()
        self.kext(self.dst + '.old', b'bad'); self.kext(self.dst + '.new', b'bad'); rc, out = self.run_(); self.assertEqual((rc, self.code()), (0, b'new'), out); self.tidy(i.NAME)

    def test_incomplete_build(self):
        self.old(); os.remove(os.path.join(self.src, EXE)); rc, _ = self.run_(); self.assertIn('不完整', rc); self.untouched()

    def test_extra_files_from_macos_are_no_error(self):
        self.old(); real = shutil.copyfile
        def copy(a, b, **k):
            real(a, b, **k)
            with open(os.path.join(os.path.dirname(b), '._' + os.path.basename(b)), 'wb') as f: f.write(b'x')
        with mock.patch.object(i.shutil, 'copyfile', copy): rc, out = self.run_()
        self.assertEqual((rc, self.code()), (0, b'new'), out)


if __name__ == '__main__':
    unittest.main()
