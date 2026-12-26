"""Assemble MIBLab's offline macOS tools in a new or empty Runtime directory."""
import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import sysconfig
import tempfile


SYSTEM = ('/usr/lib/', '/System/Library/')


def run(*args, **options):
    result = subprocess.run(args, text=True, capture_output=True, **options)
    if result.returncode:
        raise RuntimeError(f"{args[0]} failed for {args[-1]}\n{result.stderr}{result.stdout}")
    return result.stdout


def load_commands(binary):
    for block in run('/usr/bin/otool', '-l', binary).split('Load command ')[1:]:
        cmd = re.search(r'\bcmd (LC_\w+)', block)
        value = re.search(r'^\s+(?:name|path) (.+) \(offset \d+\)', block, re.M)
        if cmd and value:
            yield cmd[1], value[1]


def sevenzip_binary():
    # Homebrew's bin/7zz can be a shell wrapper with an absolute Cellar path.
    # Resolve the bin symlink first so libexec belongs to the same keg.
    source = Path(shutil.which('7zz') or '7zz').resolve(strict=True)
    with source.open('rb') as stream:
        if stream.read(2) == b'#!':
            source = (source.parent.parent / 'libexec/7zz').resolve(strict=True)
    run('/usr/bin/lipo', '-verify_arch', 'arm64', source)
    return source


class Bundle:
    def __init__(self, root):
        self.root = root
        self.files = {}
        self.sources = {}
        for folder in ('bin', 'lib'):
            (root / folder).mkdir()

    def add(self, source, dest=None):
        source = source.resolve(strict=True)
        if source in self.files:
            return self.files[source]
        dest = dest or self.root / 'lib' / source.name
        if dest in self.sources:
            raise ValueError(f"Library collision at {dest}: {source} and {self.sources[dest]}")
        self.files[source] = dest
        self.sources[dest] = source
        shutil.copyfile(source, dest)
        dest.chmod(0o755)
        commands = list(load_commands(source))
        changes = []
        for cmd, name in commands:
            if cmd == 'LC_ID_DYLIB':
                changes.extend(['-id', '@rpath/' + dest.name])
            elif cmd == 'LC_RPATH':
                if not name.startswith(SYSTEM):
                    changes.extend(['-delete_rpath', name])
            elif cmd.endswith('_DYLIB') and not name.startswith(SYSTEM):
                path = name.replace('@loader_path/', str(source.parent) + '/')
                if path.startswith('@rpath/'):
                    candidates = [Path(r.replace('@loader_path', str(source.parent))) / path[7:]
                                  for c, r in commands if c == 'LC_RPATH']
                    path = next((str(p) for p in candidates if p.is_file()), path)
                if not os.path.isabs(path):
                    raise ValueError(f"Unresolved library {name} in {source}")
                target = self.add(Path(path))
                relative = os.path.relpath(target, dest.parent)
                changes.extend(['-change', name, '@loader_path/' + relative])
        if changes:
            run('/usr/bin/install_name_tool', *changes, dest)
        run('/usr/bin/codesign', '--force', '--sign', '-', '--timestamp=none', dest)
        run('/usr/bin/codesign', '--verify', '--strict', dest)
        return dest

    def python(self):
        stdlib = Path(sysconfig.get_path('stdlib')).resolve()
        local = self.root / 'lib' / stdlib.name
        # The framework's bin/python3 is a launcher expecting Python.app.
        # Copy the actual interpreter so getpath can find ../lib/pythonX.Y.
        binary = stdlib.parent.parent / 'Resources/Python.app/Contents/MacOS/Python'
        self.add(binary if binary.exists() else Path(sys.executable), self.root / 'bin/python3')
        shutil.copytree(stdlib, local, ignore=shutil.ignore_patterns(
            '__pycache__', '*.pyc', 'site-packages', 'config-*-darwin', '*.so'))
        for ext in (stdlib / 'lib-dynload').glob('*.so'):
            self.add(ext, local / 'lib-dynload' / ext.name)

    def verify(self):
        env = {'PATH': '/usr/bin:/bin', 'HOME': '/var/empty'}
        for binary, flag in [('qemu-system-arm', '--version'), ('7zz', 'i')]:
            run(self.root / 'bin' / binary, flag, env=env, cwd='/')
        run(self.root / 'bin/python3', '-B', '-E', '-S', '-c', """
import ctypes, hashlib, lzma, sqlite3, ssl, sys, zlib
from pathlib import Path
root = Path(sys.executable).resolve().parents[1]
assert Path(sys.prefix).resolve() == root, sys.path
assert all(not p or Path(p).resolve().is_relative_to(root) for p in sys.path), sys.path
assert ctypes.CDLL(str(root / 'lib/liblzo2.dylib')).lzo_version() > 0
""", env=env, cwd='/')


def build(dest):
    dest = dest.absolute()
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        raise FileExistsError(f'Choose a new or empty runtime folder: {dest}')
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix='.runtime-') as temp:
        bundle = Bundle(Path(temp))
        qemu = Path(shutil.which('qemu-system-arm') or 'qemu-system-arm').absolute()
        bundle.add(qemu.parent.parent / 'lib/liblzo2.dylib', bundle.root / 'lib/liblzo2.dylib')
        bundle.add(qemu, bundle.root / 'bin/qemu-system-arm')
        bundle.add(sevenzip_binary(), bundle.root / 'bin/7zz')
        from j5 import build_plugins
        with tempfile.TemporaryDirectory() as build_dir:
            build_plugins(build_dir)
            for name in ('board.dylib','imx.dylib'):
                bundle.add(Path(build_dir)/name)
            shutil.copyfile(Path(build_dir)/'monitor', bundle.root/'monitor')
        bundle.python()
        bundle.verify()
        bundle.root.chmod(0o755)
        bundle.root.rename(dest)
        print(f'Verified {len(bundle.files)} signed Mach-O files in {dest}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path)
    build(parser.parse_args().destination)
