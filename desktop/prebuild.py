"""Build ARM and J9 guest shims without loading or bundling any firmware."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from shims import gl, harman, prebuilt
import storage

BASE = ROOT / 'shims' / 'guest'


def pixmap(directory):
    # Link-only Screen imports. Match the boundary symbols exported when ld
    # sees the Delphi libscreen.so.1. Stripping the static symbol table then
    # gives the same ELF as linking and stripping with either stock variant.
    names = sorted(set(re.findall(r'\b(screen_[a-z_]+)\(', (BASE / 'pixmap.c').read_text())))
    stub = ''.join('int ' + n + '(void){return 0;}\n' for n in names)
    boundaries = '_end _edata __bss_end__ _bss_end__ __end__ __bss_start __data_start __bss_start__'
    stub += 'asm(".data");\n'
    for symbol in boundaries.split():
        stub += f'asm(".global {symbol}; {symbol}:");\n'
    lib = directory / 'libscreen.so.1'
    subprocess.run(['arm-none-eabi-gcc', '-march=armv7-a', '-marm', '-nostdlib',
                    '-shared', '-fPIC', '-Wl,-soname,libscreen.so.1', '-o', lib, '-xc', '-'],
                   input=stub.encode(), check=True)
    storage.guest_client(directory, BASE, 'pixmap', lib)
    client = directory / 'pixmap'
    subprocess.run(['arm-none-eabi-strip', '-s', client], check=True)
    return client.read_bytes()


def artifacts(directory):
    for name, data in prebuilt.java(*prebuilt.JAVA).items():
        yield 'java/' + name + '.class', data
    for name in ('labkey', 'labwait', 'labclose'):
        yield 'arm/' + name, storage.guest_client(directory, BASE, name)
    from shims.technisat import vault_clock
    yield 'arm/pqclock.so', vault_clock()
    yield 'arm/pixmap', pixmap(directory)
    yield 'arm/screen-sw.so', storage.screen_probe(directory, BASE)
    for platform in ('delphi', 'technisat', 'harman', 'audi'):
        for name, data, _ in gl.libraries(directory, platform):
            yield platform + '/' + Path(name).name, data
        if platform in ('harman', 'audi'):
            name, data, _ = harman.window_library(directory, platform == 'audi')
            yield platform + '/' + Path(name).name, data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path)
    root = parser.parse_args().destination.resolve()
    os.environ.pop('MIBLAB_PREBUILT', None)
    with tempfile.TemporaryDirectory() as tmp:
        files = dict(artifacts(Path(tmp)))
    index = {}
    for key, body in files.items():
        if not key.startswith('java/') and (body[:6] != b'\x7fELF\x01\x01' or body[18:20] != b'\x28\x00'):
            raise ValueError('Expected ARM ELF ' + key)
        index[key] = hashlib.sha256(body).hexdigest()
        path = root / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
    (root / 'guest.json').write_text(json.dumps(index, indent=2, sort_keys=True) + '\n')
    os.environ['MIBLAB_PREBUILT'] = str(root)
    for key in files:
        prebuilt.read(key)
    print('Verified', len(index), 'guest artifacts in', root)


if __name__ == '__main__':
    main()
