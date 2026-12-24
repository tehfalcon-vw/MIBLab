"""Offline, synthetic SWDL package tests. No vendor payloads required."""
from pathlib import Path
import plistlib
import tempfile
import unittest
from unittest.mock import patch

from shims import swdl


class MediaTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.addCleanup(swdl.media.clear)

    def fixture(self, folder, release='demo'):
        path = self.root/folder
        payload = path/'CPU'/'app'/'1'/'default'/'app.bin'
        payload.parent.mkdir(parents=True)
        payload.write_bytes(b'abc')
        (path/'METAINFO2.TXT').write_text(
            '[common]\nRelease="'+release+'"\nMUVersion="1234"\n'
            r'[CPU\app\1\default\Application\filter:whiteVersion=demo]' +
            '\nFileName="APP.bin"\nFileSize="3"\nVersion="2"\n')
        return payload

    def test_filter_and_file_size(self):
        file = self.fixture('sample')
        def status():
            return swdl.inspect(self.root,'plus')[1]['files'][0]['status']
        self.assertEqual(status(),'ok')
        file.write_bytes(b'x')
        self.assertEqual(status(),'size mismatch')
        file.unlink()
        self.assertEqual(status(),'missing')

    def test_variant(self):
        for v in ['Nav','Plus']:
            self.fixture('STD2'+v+'_NAR_VW',v)
        for v in ['Nav','Plus']:
            self.assertEqual(swdl.inspect(self.root,v.lower())[1]['release'],v)
        with self.assertRaises(ValueError):
            swdl.inspect(self.root,'mmx')

    def test_unsafe_paths(self):
        for name in ('../app','/etc/file',r'C:\test',r'app\..\file'):
            with self.assertRaises(ValueError):
                swdl.safe_path(name)

    def test_projection(self):
        self.fixture('one','test" script#')
        swdl.media['sd1'] = swdl.inspect(self.root,'nav')
        for high,key in [(False,b'0x01c100e7 503'),(True,b'30 1966081')]:
            esd,rows = swdl.page(high)
            self.assertIn(key,esd)
            self.assertNotIn(b'test"',esd)
            self.assertEqual(esd.count(b'No media'),2)
            self.assertIn(b'1 files / 0 issues',rows)
            self.assertNotIn(b'button',esd)
            self.assertNotIn(b'\nscript',esd)

    def test_native_inventory(self):
        def inventory():
            key,data,_ = next(swdl.guest('GEM'))
            self.assertEqual(key, 'labmedia/native')
            return data
        self.assertEqual(inventory(), bytes([0]))
        expected = bytearray([3])
        for slot,code in [('usb',3),('sd1',4),('sd2',5)]:
            self.fixture(slot,slot)
            swdl.media[slot] = swdl.inspect(self.root/slot,'nav')
            # DataInputStream.readUTF length prefix, one component per release.
            expected.extend(bytes([code,0,3])+slot.encode()+bytes([0,1,0,3])+b'CPU')
        self.assertEqual(inventory(), expected)

    def test_protected_block_devices(self):
        f = self.root/'card,1.img'
        f.write_bytes(bytes(512))
        args = swdl.block_args('sd1',f,True)
        self.assertIn('snapshot=on',args[1])
        self.assertIn('card,,1',args[1])
        self.assertIn('sd-card',args[-1])
        self.assertIn('readonly=on',swdl.block_args('usb',f,False)[1])
        f.write_bytes(bytes(1536))
        self.assertIn('readonly=on',swdl.block_args('sd1',f,True)[1])

    @patch('shims.swdl.subprocess.check_output')
    def test_partition_only(self, run):
        volume = Path('/Volumes/TEST')
        info = dict(Internal=False,WholeDisk=False,BusProtocol='USB',DeviceNode='/dev/disk9s1',MountPoint=str(volume))
        run.return_value = plistlib.dumps(info)
        self.assertEqual(swdl.external_partition(volume),Path('/dev/disk9s1'))
        for key,value in [('Internal',True),('WholeDisk',True),('DeviceNode','/dev/disk9'),('MountPoint','/'),('BusProtocol','PCI')]:
            run.return_value = plistlib.dumps({**info,key:value})
            with self.assertRaises(ValueError):
                swdl.external_partition(volume)
