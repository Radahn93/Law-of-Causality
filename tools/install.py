#!/usr/bin/env python3
"""把 NUCFanBridge.kext 装进指定的 OpenCore EFI，或移除。
只动 kext 文件夹、config.plist 里的这一个条目，以及 boot-args 里的 -nfbctl（和旧的 -nfbp1）。

  install.py /Volumes/EFI/EFI                安装或更新，不动启动参数
  install.py /Volumes/EFI/EFI --control      同上，并在 boot-args 末尾加 -nfbctl（允许控速）
  install.py /Volumes/EFI/EFI --no-control   同上，并去掉 -nfbctl（回到只读）
  install.py /Volumes/EFI/EFI --remove       移除 kext、条目和 -nfbctl

改 config.plist 前先另存为 config.plist.pre-nfb（已有就不覆盖），改完会重新解析，
确认除了上面这些完全没有变化，才替换原文件。

新 kext 先完整放到旁边（.new），逐字节核对过才换上去；旧的留作 .old，全部成功后才删。
中间任何一步出错，都换回原来的 kext，config.plist 不变。
"""
import errno, os, plistlib, re, shutil, signal, sys

NAME = 'NUCFanBridge.kext'
SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'build', NAME)
ENTRY = dict(Arch='x86_64', BundlePath=NAME, Comment='NUC8 EC fan window, read-only unless -nfbctl (disable: -nfboff)', Enabled=True,
             ExecutablePath='Contents/MacOS/NUCFanBridge', MaxKernel='25.99.99', MinKernel='25.0.0', PlistPath='Contents/Info.plist')


def add_span(text):
    """config.plist 里 Kernel → Add 数组内容的起止位置。"""
    k = re.search(r'\n\t<key>Kernel</key>\s*<dict>\s*<key>Add</key>\s*<array>', text)
    if not k: sys.exit('config.plist 的格式和预期不同（没找到 Kernel → Add），未做任何修改。请用你平时的工具手动添加。')
    return k.end(), text.index('</array>', k.end())


def render(ind):
    out = [f'{ind}<dict>']
    for k, v in ENTRY.items():
        out.append(f'{ind}\t<key>{k}</key>')
        out.append(f'{ind}\t<true/>' if v is True else f'{ind}\t<string>{v}</string>')
    return '\n'.join(out + [f'{ind}</dict>'])


def edit(text, remove):
    a, b = add_span(text); body = text[a:b]
    blocks = [(m.start(), m.end(), m.group(1)) for m in re.finditer(r'\n(\t+)<dict>.*?</dict>', body, re.S)]
    mine = [x for x in blocks if f'<string>{NAME}</string>' in body[x[0]:x[1]]]
    for s, e, _ in reversed(mine): body = body[:s] + body[e:]
    if not remove:
        after = [m for m in re.finditer(r'\n(\t+)<dict>.*?</dict>', body, re.S) if '<string>SMCSuperIO.kext</string>' in m.group()]
        if len(after) != 1: sys.exit('没找到唯一的 SMCSuperIO.kext 条目，未做任何修改。')
        body = body[:after[0].end()] + '\n' + render(after[0].group(1)) + body[after[0].end():]
    return text[:a] + body + text[b:]


FLAG, OLD, NVRAM = '-nfbctl', '-nfbp1', '7C436110-AB2A-4BBB-A880-FE41995C9F82'

def flags(value, on):
    """boot-args 里加上或去掉 -nfbctl，顺便去掉 P1 用的 -nfbp1；其余部分一个字符都不动。on 为 None 时不改。"""
    if on is None: return value
    drop = [OLD] if on and FLAG in value.split() else [OLD, FLAG]
    for f in drop: value = re.sub(rf'(^|\s){f}(?=\s|$)', '', value).lstrip()
    return value if not on or FLAG in value.split() else (value + ' ' + FLAG).lstrip()


def edit_boot_args(text, on):
    old = plistlib.loads(text.encode('utf-8'))['NVRAM']['Add'][NVRAM]['boot-args']
    if flags(old, on) == old: return text
    m = re.findall(r'<key>boot-args</key>\s*<string>([^<]*)</string>', text)
    if len(m) != 1: sys.exit('没找到唯一的 boot-args，未做任何修改。')
    return re.sub(r'(<key>boot-args</key>\s*<string>)([^<]*)(</string>)', lambda x: x[1] + flags(x[2], on) + x[3], text)


def contents(root):
    r = {}
    for d, _, fs in os.walk(root):
        for f in fs:
            with open(os.path.join(d, f), 'rb') as x: r[os.path.relpath(os.path.join(d, f), root)] = x.read()
    return r


def stage(new):
    """在 new 放好完整的一份新 kext，并核对。"""
    want = contents(SRC); exe = plistlib.loads(want[ENTRY['PlistPath']])['CFBundleExecutable']
    if 'Contents/MacOS/' + exe != ENTRY['ExecutablePath'] or not want.get(ENTRY['ExecutablePath']): raise OSError('编译出来的 kext 不完整，重新运行 build.sh')
    need = sum(map(len, want.values())) + 2 ** 20          # 多留 1 MB 给目录和 config.plist。FAT 写满时，没写完的文件连删都删不掉，所以先查
    if shutil.disk_usage(os.path.dirname(new)).free < need: raise OSError(errno.ENOSPC, f'ESP 剩余空间不足，至少要 {need // 1024} KB')
    for name in want:
        to = os.path.join(new, name); os.makedirs(os.path.dirname(to), exist_ok=True); shutil.copyfile(os.path.join(SRC, name), to)
        with open(to, 'rb+') as f: os.fsync(f.fileno())
    got = contents(new)                                  # 可能多出 macOS 自己放的 ._ 文件，不算错
    if any(got.get(k) != v for k, v in want.items()): raise OSError('复制后的内容和原文件不同')


def replace_config(cfg, new):
    if not os.path.exists(cfg + '.pre-nfb'): shutil.copyfile(cfg, cfg + '.pre-nfb')
    try:
        with open(cfg + '.new', 'wb') as f: f.write(new); f.flush(); os.fsync(f.fileno())
        with open(cfg + '.new', 'rb') as f:
            if f.read() != new: raise OSError('config.plist 写入后的内容不对')
        os.replace(cfg + '.new', cfg)
    finally:
        if os.path.exists(cfg + '.new'): os.remove(cfg + '.new')


def update(dst, cfg, new_cfg):
    """换上新 kext，再改配置（new_cfg 为 None 时不改）。出错就全部换回去，然后把错误抛出来。"""
    new, old = dst + '.new', dst + '.old'
    if os.path.isdir(old) and not os.path.isdir(dst): os.rename(old, dst)        # 上次正好断在两次改名之间
    for x in (new, old):
        if os.path.isdir(x): shutil.rmtree(x)
    saved = placed = False
    try:
        stage(new)
        signal.signal(signal.SIGINT, signal.SIG_IGN)     # 从这里起不接受 Ctrl-C，免得停在一半
        if os.path.isdir(dst): os.rename(dst, old); saved = True
        os.rename(new, dst); placed = True
        if new_cfg is not None: replace_config(cfg, new_cfg)
    except BaseException:
        if placed: shutil.rmtree(dst, ignore_errors=True)
        if saved: os.rename(old, dst)
        shutil.rmtree(new, ignore_errors=True); os.sync()
        if os.path.isdir(new): print(f'没能删掉 {new}。它不影响启动，下次安装会再删')
        raise
    os.sync(); shutil.rmtree(old, ignore_errors=True)


def main():
    opts = {x for x in sys.argv[1:] if x.startswith('--')}; args = [x for x in sys.argv[1:] if x not in opts]
    if len(args) != 1 or len(opts) > 1 or not opts <= {'--remove', '--control', '--no-control'}: sys.exit(__doc__)
    remove = '--remove' in opts; control = True if '--control' in opts else False if opts else None
    oc = os.path.join(args[0], 'OC'); cfg = os.path.join(oc, 'config.plist'); dst = os.path.join(oc, 'Kexts', NAME)
    if not os.path.isfile(cfg): sys.exit(f'{cfg} 不存在。ESP 挂载了吗？')
    if not remove and not os.path.isdir(SRC): sys.exit('还没有编译，先运行 build.sh')
    with open(cfg, 'rb') as f: raw = f.read()
    new = edit_boot_args(edit(raw.decode('utf-8'), remove), control).encode('utf-8')

    was, now = plistlib.loads(raw), plistlib.loads(new)
    others = lambda p: [k for k in p['Kernel']['Add'] if k['BundlePath'] != NAME]
    mine = [k for k in now['Kernel']['Add'] if k['BundlePath'] == NAME]
    keep = others(was); same = others(now) == keep and mine == ([] if remove else [ENTRY])
    was['Kernel']['Add'] = now['Kernel']['Add'] = []
    a, b = was['NVRAM']['Add'][NVRAM], now['NVRAM']['Add'][NVRAM]; boot = b.get('boot-args', '')
    a['boot-args'] = flags(a.get('boot-args', ''), control)
    if not same or was != now: sys.exit('校验没通过，未做任何修改。')
    order = [k['BundlePath'] for k in plistlib.loads(new)['Kernel']['Add'] if k['Enabled']]
    if not remove and any(x not in order[:order.index(NAME)] for x in ('Lilu.kext', 'VirtualSMC.kext')):
        sys.exit('Lilu.kext 和 VirtualSMC.kext 必须启用，并排在 NUCFanBridge.kext 前面。未做任何修改。')

    changed = new if new != raw else None
    try:
        if not remove: update(dst, cfg, changed)         # kext 先到位，再让配置引用它
        elif changed: replace_config(cfg, changed)
    except (OSError, KeyError, ValueError) as e:
        sys.exit(f'没有装成：{e}\n原来的 kext 和 config.plist 都还在，没有变。' if not remove else f'没有移除：{e}\nconfig.plist 没有变。')
    if remove:                                           # 配置先不再引用，再删文件
        for x in ('', '.new', '.old'): shutil.rmtree(dst + x, ignore_errors=True)
    os.sync()
    print(('已移除' if remove else '已安装') + f'，config.plist 共 {len(keep) + len(mine)} 个 kext 条目。原配置：config.plist.pre-nfb')
    print(f'boot-args：{boot}')


if __name__ == '__main__':
    main()
