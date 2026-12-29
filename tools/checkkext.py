#!/usr/bin/env python3
"""Static checks of the built kext against this Mac's kernel collection and the EFI's Lilu and VirtualSMC.
Usage: checkkext.py [/Volumes/EFI/EFI]   (the EFI folder with the Lilu and VirtualSMC you use)
 1. every undefined symbol is exported by the kernel, IOPCIFamily, Lilu or VirtualSMC
 2. the running Lilu and VirtualSMC are the same builds as the ones checked here
 3. no class of that name exists already in the kernel collection"""
import os, re, subprocess, sys
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from kcextract import entries, entry_symbols
run = lambda *a: subprocess.run(a, capture_output=True, text=True, check=True).stdout
kext = HERE + '/../build/NUCFanBridge.kext/Contents/MacOS/NUCFanBridge'
efi = sys.argv[1] if len(sys.argv) > 1 else '/Volumes/EFI/EFI'
d = open('/System/Library/KernelCollections/BootKernelExtensions.kc', 'rb').read()
E = entries(d); src = {}
for k in ('com.apple.kernel', 'com.apple.iokit.IOPCIFamily'):
    src[k] = {n for n, t, s, de, v in entry_symbols(d, E[k][1]) if (t & 1) and (t & 0x0e) in (0x0e, 2) and not (t & 0x10)}
bad = False; loaded = run('kmutil', 'showloaded')
for name, ident in (('Lilu', 'as.vit9696.Lilu'), ('VirtualSMC', 'as.vit9696.VirtualSMC')):
    f = f'{efi}/OC/Kexts/{name}.kext/Contents/MacOS/{name}'
    src[ident] = {l.split()[-1] for l in run('nm', '-gU', f).splitlines() if l.strip()}
    uuid = re.search(r'UUID: (\S+)', run('dwarfdump', '--uuid', f)).group(1)
    live = re.search(re.escape(ident) + r' \(([^)]*)\) (\S+)', loaded); same = bool(live) and live.group(2) == uuid
    print(f'{name}: {"same build as the running one" if same else "DIFFERS from the running one"} ({live.group(1) if live else "not loaded"}, {uuid})'); bad |= not same
und = [l.split()[-1] for l in run('nm', '-u', kext).splitlines() if l.strip()]
count = {k: sum(u in s for u in und) for k, s in src.items()}
miss = [u for u in und if not any(u in s for s in src.values())]
hit = [k for k, (vm, fo) in E.items() if any('12NUCFanBridge' in n for n, *_ in entry_symbols(d, fo))]
print(f'undefined symbols: {len(und)}, unresolved: {miss or "none"}, from: {count}'); print('class name conflicts:', hit or 'none')
sys.exit(1 if bad or miss or hit or len(und) < 40 else 0)
