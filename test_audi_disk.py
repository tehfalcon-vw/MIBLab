from pathlib import Path
import struct
import tempfile
import unittest

from shims.audi_disk import Disk, SECTORS, SIZE, payload, validate
from shims.audi_state import Profile


class AudiDiskTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.profile=Profile(self.root,'bench')
        self.addCleanup(self.profile.close)

    def test_corrupt_disk_is_never_formatted(self):
        path=self.root/'bench.qnx4'
        path.write_bytes(b'broken')
        with self.assertRaises(ValueError):
            Disk(self.profile,None)
        self.assertEqual(path.read_bytes(),b'broken')

    def test_reuse_requires_qnx_partition_and_nodinit(self):
        disk=Disk(self.profile,None)
        self.assertNotIn(b'nodinit',next(disk.scripts())[1])
        with disk.path.open('wb') as f:
            f.truncate(SIZE)
            f.seek(498)
            f.write(struct.pack('<B3xII2s',77,1,SECTORS-1,b'\x55\xaa'))
        disk=Disk(self.profile,None)
        self.assertIn(b'nodinit',next(disk.scripts())[1])
        self.assertEqual(len(disk.files),1)
        with disk.path.open('r+b') as f:
            f.seek(498)
            f.write(b'\0')
        with self.assertRaises(ValueError):
            validate(disk.path)

    def test_stage_executable_and_reject_links(self):
        src=self.root/'src'
        app=src/'apps'/'hello'
        app.parent.mkdir(parents=True)
        app.write_bytes(b'hello')
        app.chmod(0o755)
        staged=list(payload(src))
        self.assertEqual(staged[0][1],b'hello')
        self.assertIn(b'chmod 755 /mnt/persist/apps/hello',staged[-1][1])
        (app.parent/'linked').symlink_to(app)
        with self.assertRaises(ValueError):
            list(payload(src))

    def test_vw_memory_windows_and_hooks(self):
        # VW MMX has a larger stock image than Audi. Do not overwrite its tail.
        windows = [('harman',0xa0000000+2809792*512,1<<32),
                   ('delphi',0x6b000000,0x80000000),
                   ('technisat',0x40000000,0x50000000)]
        for platform,low,high in windows:
            disk=Disk(self.profile,None,platform)
            self.assertGreaterEqual(disk.address,low)
            self.assertLessEqual(disk.address+SIZE,high)
            cmd=[]
            disk.configure(cmd)
            self.assertIn('-qmp',cmd)
            entries={n:b for n,b,l in disk.files_vw()}
            self.assertIn(hex(disk.address).encode(),entries['labfs/mount.sh'])
            self.assertIn(b'LABFS-CLOSED',entries['labfs/close.sh'])
            self.assertNotIn(b'kill $pspid',entries['labfs/close.sh'])

    def test_reject_shell_metacharacters(self):
        src=self.root/'src'
        (src/'startup.d').mkdir(parents=True)
        (src/'startup.d'/'bad;name.sh').touch()
        with self.assertRaises(ValueError):
            list(payload(src))
