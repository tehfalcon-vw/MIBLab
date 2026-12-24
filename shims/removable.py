"""Portable guest filesystems. Never open the mounted host partition for writing."""
import fcntl
import os
from pathlib import Path
import shutil
import struct
import tempfile

slots = {}
SIZE = 16 << 20
SECTORS = SIZE // 512


def validate(path):
    with path.open('rb') as f:
        m = f.read(512)
    if (path.stat().st_size != SIZE or m[510:] != b'\x55\xaa' or
            m[498] != 77 or struct.unpack_from('<II', m, 502) != (1, SECTORS-1)):
        raise ValueError('Invalid removable QNX4 image. Refusing to overwrite ' + str(path))


class Card:
    def __init__(self, slot, folder):
        self.slot = slot
        self.index = ('sd1','sd2','usb').index(slot)
        self.root = folder.resolve(strict=True)
        if not self.root.is_dir():
            raise ValueError('Choose a directory for the portable disk')
        self.path = self.root / ('MIBLab-' + slot + '.qnx4')
        self.lock = os.open(str(self.path)+'.lock', os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX|fcntl.LOCK_NB)
            self.before = self.identity()
            if self.before:
                validate(self.path)
        except BaseException:
            self.close()
            raise

    def identity(self):
        if not os.path.samestat(os.fstat(self.lock),Path(str(self.path)+'.lock').lstat()):
            raise ValueError('Removable volume changed')
        if self.path.is_symlink():
            raise ValueError('Refusing linked disk')
        if self.path.exists():
            s = self.path.stat()
            if s.st_nlink != 1 or not self.path.is_file():
                raise ValueError('Expected a private disk file')
            return s.st_dev,s.st_ino,s.st_mtime_ns,s.st_size

    def close(self):
        if self.lock is not None:
            os.close(self.lock)
            self.lock = None

    def address(self, base):
        return base + (4+self.index)*SIZE

    def mount(self, base):
        s = self.slot
        opts = ',nodinit' if self.before else ''
        return f"""devb-ram blk cache=512k,delwri=0 ram capacity={SECTORS},address={self.address(base):#x}{opts} disk name={s}lab &
lab_{s}=$!
waitfor /dev/{s}lab0t77 12 || exit 1
mount -t qnx4 /dev/{s}lab0t77 /mnt/{s} || exit 1
echo LAB-RW-{s}-MOUNTED
"""

    def commit(self, snapshot):
        validate(snapshot)
        if self.identity() != self.before:
            raise ValueError('Removable disk changed during session')
        with tempfile.NamedTemporaryFile(dir=self.root,delete=False) as f:
            tmp = Path(f.name)
            try:
                with snapshot.open('rb') as src:
                    shutil.copyfileobj(src,f)
                f.flush()
                os.fsync(f.fileno())
                if self.identity() != self.before:
                    raise ValueError('Removable disk changed during copy')
                os.replace(tmp,self.path)
            finally:
                tmp.unlink(missing_ok=True)
        print('Saved removable',self.path,flush=True)
