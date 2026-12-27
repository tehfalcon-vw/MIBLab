#!/usr/bin/env python3
"""Check a trusted local MIBLab distribution inside the network-denied sandbox."""
import argparse
import hashlib
import os
from pathlib import Path
import plistlib
import re
import runpy
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from catalog import ARCHIVES
from miblab import check_network

runtime = runpy.run_path(str(ROOT/'desktop/runtime.py'))
SYSTEM = runtime['SYSTEM']
load_commands = runtime['load_commands']
run = runtime['run']


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').digest()


def require(condition, detail):
    if not condition:
        raise RuntimeError(detail)


def hosts(contents):
    for path in sorted(contents.rglob('*')):
        require(not path.is_symlink(), f'Unexpected link {path}')
        if not path.is_file():
            continue
        with path.open('rb') as stream:
            magic = stream.read(4).hex()
        if magic in {'cffaedfe', 'cefaedfe', 'cafebabe', 'cafebabf', 'feedfacf', 'feedface',
                     'bebafeca', 'bfbafeca'} and 'Mach-O' in run('/usr/bin/file', '-b', path):
            yield path


def host_code(path, contents, team):
    run('/usr/bin/lipo', '-verify_arch', 'arm64', path)
    run('/usr/bin/codesign', '--verify', '--strict', path)
    for cmd, name in load_commands(path):
        if cmd == 'LC_ID_DYLIB' or name.startswith(SYSTEM):
            continue
        if cmd.endswith('_DYLIB') or cmd == 'LC_RPATH':
            if name.startswith('@loader_path/'):
                target = (path.parent/name.removeprefix('@loader_path/')).resolve(strict=True)
                require(target.is_relative_to(contents), f'External dependency {target}')
            else:
                require(name.startswith(('@rpath/', '@executable_path/')) and '..' not in Path(name).parts,
                        f'Unexpected {cmd} in {path}: {name}')
    if not team:
        return
    desc = subprocess.run(['/usr/bin/codesign', '-dvvv', path], check=True,
                          stderr=subprocess.PIPE, text=True).stderr.splitlines()
    require(f'TeamIdentifier={team}' in desc and any('(runtime)' in line for line in desc)
            and any(line.startswith('Authority=Developer ID Application:') for line in desc)
            and any(line.startswith('Timestamp=') for line in desc), f'Unexpected signature {path}')
    data = subprocess.check_output(['/usr/bin/codesign', '-d', '--entitlements', '-', '--xml', path],
                                   stderr=subprocess.DEVNULL)
    expected = {'com.apple.security.cs.allow-jit': True} if path.name == 'qemu-system-arm' else {}
    require((plistlib.loads(data) if data else {}) == expected, f'Unexpected entitlements {path}')


def verify(app, original, adhoc):
    contents = app.resolve(strict=True)/'Contents'
    res = contents/'Resources'
    run('/usr/bin/codesign', '--verify', '--strict', '--deep', contents.parent)
    meta = plistlib.loads((contents/'Info.plist').read_bytes())
    release = plistlib.loads((ROOT/'desktop/Info.plist').read_bytes())
    for key in ('CFBundleIdentifier', 'CFBundleShortVersionString', 'CFBundleVersion'):
        require(meta[key] == release[key], f'Mismatch for {key}')
    team = None
    if not adhoc:
        desc = subprocess.run(['/usr/bin/codesign', '-dv', contents.parent], check=True,
                              stderr=subprocess.PIPE, text=True).stderr
        match = re.search(r'^TeamIdentifier=([A-Z0-9]{10})$', desc, re.M)
        require(match, 'Expected a Developer ID release')
        team = match[1]
    binaries = set(hosts(contents))
    tools = res/'Runtime/bin'
    required = {contents/'MacOS/MIBLab', tools/'7zz', tools/'python3', tools/'qemu-system-arm',
                res/'Runtime/lib/board.dylib', res/'Plugins/ts.dylib'}
    require(required <= binaries, f'Missing native code {required - binaries}')
    for path in sorted(binaries):
        host_code(path, contents, team)
    print(meta['CFBundleShortVersionString'], len(binaries), 'arm64 binaries verified', flush=True)
    clean = dict(PATH='/usr/bin:/bin:/usr/sbin:/sbin', HOME='/var/empty')
    run(tools/'qemu-system-arm', '--version', env=clean, cwd='/')
    run(tools/'python3', '-B', '-E', '-S', '-c',
        'from miblab import check_network; check_network(); import desktop; '
        'assert set(desktop.SYSTEMS) == {"ts-plus","ts-nav","delphi-plus","delphi-nav","vw","audi"}', env=clean, cwd=res/'Backend')
    folder = res/'Firmware'
    require({item.name for item in folder.iterdir()} == set(ARCHIVES), 'Wrong firmware set')
    for name in ARCHIVES:
        path = folder/name
        require(not (path.stat().st_mode & 0o222), f'Writable archive {name}')
        require(not os.path.samefile(path, original/name), f'Expected an independent copy of {name}')
        require(digest(path) == digest(original/name), f'Firmware differs from input {name}')
        run(tools/'7zz', 'l', '-ba', '--', path, env=clean, cwd='/')
        print('Matched and listed', name, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('app', type=Path)
    parser.add_argument('archives', type=Path)
    parser.add_argument('--adhoc', action='store_true', help='Allow a local build before distribution signing')
    args = parser.parse_args()
    check_network()
    verify(args.app, args.archives, args.adhoc)
