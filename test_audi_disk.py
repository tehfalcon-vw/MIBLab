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

    def test_paired_crash_does_not_replace_good_checkpoint(self):
        from unittest.mock import Mock
        from j5 import DesktopBoard
        disk = Disk(self.profile, None, 'technisat')
        disk.path.write_bytes(b'previous')
        folder = self.root/'board'
        folder.mkdir()
        (folder/'snapshot.raw').write_bytes(b'new')
        disk.command = Mock()
        disk.validate = Mock()
        board = DesktopBoard.__new__(DesktopBoard)
        board.directory, board.profile, board.error = folder, None, None
        board.close = Mock()
        board.events = bytearray(4096)
        struct.pack_into('<II', board.events, 48, 95, 95)
        board.events[104] = 1
        for name in ('console.txt', 'qemu.log'):
            (self.root/name).write_bytes(b'')
        (self.root/'j5.log').write_bytes(b'Shutdown[0,0] S/C/F=11/1/11\n')
        with self.assertRaisesRegex(RuntimeError, 'Retaining previous profile'):
            disk.checkpoint(None, folder, pause=board.stop_for_checkpoint)
        board.close.assert_called_once()
        disk.command.assert_called_once_with(None, 'stop', {})
        disk.validate.assert_not_called()
        self.assertEqual(disk.path.read_bytes(), b'previous')
        self.assertFalse(disk.saved)
        (self.root/'j5.log').write_bytes(b'C674x audio CH36_frames=9492 preconfig=0 total=0 final=1 GBLCTL=31\n')
        disk.checkpoint(None, folder, pause=board.stop_for_checkpoint)
        self.assertTrue(disk.saved)
        self.assertEqual(disk.path.read_bytes(), b'new')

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
            disk.configure(cmd,self.root)
            self.assertIn('-qmp',cmd)
            entries={n:b for n,b,l in disk.files_vw()}
            self.assertIn(b'/sbin/mount_root' if disk.system else hex(disk.address).encode(),entries['labfs/mount.sh'])
            self.assertIn(b'LABFS-CLOSED',entries['labfs/close.sh'])
            self.assertNotIn(b'kill $pspid',entries['labfs/close.sh'])

    def test_reject_shell_metacharacters(self):
        src=self.root/'src'
        (src/'startup.d').mkdir(parents=True)
        (src/'startup.d'/'bad;name.sh').touch()
        with self.assertRaises(ValueError):
            list(payload(src))


class TechnisatSystemTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.profile = Profile(self.root, 'bench')
        self.addCleanup(self.profile.close)

    def test_factory_mounts_required(self):
        from shims import pq_disk
        rows = [b'/dev/hd0t177 on / type qnx6',
                b'/dev/hd0t177.1 on /tsd/etc/swap_keys type qnx6',
                b'/dev/hd0t177.2 on /tsd/var type qnx6']
        self.assertTrue(pq_disk.mounted(b'\n'.join(reversed(rows))))
        for row in rows:
            self.assertFalse(pq_disk.mounted(b'\n'.join(r for r in rows if r != row)))

    def test_new_qnx6_root_and_resume(self):
        from shims import pq_disk
        disk = Disk(self.profile, None, 'technisat')
        self.assertEqual(disk.path.suffix, '.qnx6')
        mount = next(disk.scripts())[1]
        self.assertIn(b'mkqnx6fs -q /dev/$part', mount)
        self.assertIn(b'/sbin/mount_root', mount)
        self.assertNotIn(b'/dev/legacy', mount)
        cmd = []
        pq_disk.configure(disk, cmd, self.root)
        self.assertIn('sd-card,drive=pqemmc', cmd)
        image = self.root/'snapshot.raw'
        self.assertEqual(image.stat().st_size, 1 << 33)
        image.rename(disk.path)
        with self.assertRaises(ValueError):
            Disk(self.profile, None, 'technisat')
        with disk.path.open('r+b') as f:
            mbr = f.read(512)
            for i,(start, length) in enumerate(((32,7682016),(7682048,2048),(7684096,7520256))):
                self.assertEqual(struct.unpack_from('<B3xII',mbr,450+i*16),(177,start,length))
                for offset in (start*512+8192,(start+length)*512-4096):
                    f.seek(offset)
                    f.write(struct.pack('<I44xI', 0x68191122, 1024))
        resumed = Disk(self.profile, None, 'technisat')
        self.assertTrue(resumed.resume)
        self.assertNotIn(b'mkqnx6fs', next(resumed.scripts())[1])
        with disk.path.open('r+b') as f:
            f.seek(7682048*512+8192)
            f.write(bytes(4))
        with self.assertRaises(ValueError):
            Disk(self.profile, None, 'technisat')

    def test_radio_uses_a_stable_qnx6_generation(self):
        import stat
        from unittest.mock import patch
        from shims import pq_disk
        image = self.root/'radio.qnx6'
        start, size = 16384, 65536
        raw = bytearray(start + size)

        def block(n):
            return start + 12288 + n * 1024

        def generation(front, serial, value):
            first = 0 if front else 4
            sb = bytearray(512)
            struct.pack_into('<IIQ', sb, 0, 0x68191122, 0, serial)
            struct.pack_into('<II', sb, 48, 1024, 3)
            struct.pack_into('<QI', sb, 72, 384, first)
            crc = 0
            for byte in sb[8:]:
                crc ^= byte << 24
                for _ in range(8):
                    crc = ((crc << 1) ^ (0x04c11db7 if crc >> 31 else 0)) & 0xffffffff
            struct.pack_into('<I', sb, 4, crc)
            at = start + (8192 if front else size-4096)
            raw[at:at+512] = sb
            for i, name in enumerate((b'persistence', b'.persistence.vault', None)):
                node, body = block(first) + 128*i, block(first+1+i)
                struct.pack_into('<Q', raw, node, 32 if name else len(value))
                struct.pack_into('<H', raw, node+32, stat.S_IFDIR if name else stat.S_IFREG)
                struct.pack_into('<I', raw, node+36, first+1+i)
                if name:
                    struct.pack_into('<IB27s', raw, body, i+2, len(name), name)
                else:
                    raw[body:body+len(value)] = value

        with patch.object(pq_disk, 'PARTS', (None, None, (start//512, size//512))), \
                patch.object(pq_disk, 'radio_from_vault', side_effect=lambda data, *, nar: int(data)):
            generation(True, 7, b'88300')
            generation(False, 8, b'1170')
            image.write_bytes(raw)
            self.assertEqual(pq_disk.saved_radio(image), 1170)
            self.assertEqual(image.read_bytes(), raw)
            generation(True, 9, b'99700')
            image.write_bytes(raw)
            self.assertEqual(pq_disk.saved_radio(image), 99700)
            latest = pq_disk._latest_superblock
            def changed(f, a, b):
                current = latest(f, a, b)
                generation(False, 10, b'540')
                image.write_bytes(raw)
                return current
            with patch.object(pq_disk, '_latest_superblock', side_effect=changed):
                self.assertIsNone(pq_disk.saved_radio(image))
            raw[start + size - 4096 + 7] ^= 1
            image.write_bytes(raw)
            self.assertIsNone(pq_disk.saved_radio(image))

    def test_single_partition_import(self):
        from shims import pq_disk
        old = self.root/'bench.qnx6'
        with old.open('wb') as f:
            f.write(pq_disk.seed(((2048,SECTORS-2048),)))
            f.truncate(SIZE)
            for offset in (2048*512+8192,SIZE-4096):
                f.seek(offset)
                f.write(struct.pack('<I44xI',0x68191122,1024))
        disk = Disk(self.profile,None,'technisat')
        self.assertFalse(disk.resume)
        self.assertEqual(disk.legacy,old)
        self.assertIn(b'mount -t qnx6 -o ro /dev/legacy0t177',next(disk.scripts())[1])
        pq_disk.validate(old, old=True)

    def test_read_only_legacy_import(self):
        old = self.root/'bench.qnx4'
        with old.open('wb') as f:
            f.truncate(SIZE)
            f.seek(498)
            f.write(struct.pack('<B3xII2s',77,1,SECTORS-1,b'\x55\xaa'))
        disk = Disk(self.profile, None, 'technisat')
        mount = next(disk.scripts())[1]
        self.assertIn(b'mount -t qnx4 -o ro /dev/legacy0t77', mount)
        self.assertLess(mount.index(b'PQ-LEGACY-IMPORTED'), mount.index(b'/labfs/install.sh'))
        self.assertNotEqual(disk.path, old)
        validate(old)

    def test_system_payload_scoped_to_technisat(self):
        patch = self.root/'patch'
        target = patch/'system/tsd/etc/lab.conf'
        target.parent.mkdir(parents=True)
        target.write_bytes(b'lab')
        with self.assertRaises(ValueError):
            Disk(self.profile, patch, 'delphi')
        disk = Disk(self.profile, patch, 'technisat')
        self.assertIn(b'cp /labfs/file1 /mnt/pqroot/tsd/etc/lab.conf', disk.files[-2][1])
        self.assertNotIn(b'lab.conf', disk.files[-1][1])
        script = next(disk.scripts())[1]
        self.assertLess(script.index(b'/labfs/system.sh'), script.index(b'/sbin/mount_root'))
        (patch/'system/proc').mkdir()
        with self.assertRaises(ValueError):
            Disk(self.profile, patch, 'technisat')
