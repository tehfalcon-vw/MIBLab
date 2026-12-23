import struct
import tempfile
import unittest
from pathlib import Path
from storage import resource_disk
from miblab import check_network

class VirtualStorageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        check_network()

    def test_fat16_chain(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'resource.raw'
            body=b'abc'*2855
            resource_disk(p,body)
            self.assertEqual(p.stat().st_size,128<<20)
            with p.open('rb') as stream:
                sector=stream.read(512)
                self.assertEqual(sector[510:],bytes.fromhex('55aa'))
                first=stream.read(128*512)
                self.assertEqual(first,stream.read(128*512))
                self.assertEqual(struct.unpack_from('<HHH',first,4),(3,4,65535))
                root=stream.read(512*32)
                self.assertEqual(root[:11],b'IMAGES  MCF')
                self.assertEqual(struct.unpack_from('<HI',root,26),(2,len(body)))
                self.assertEqual(stream.read(len(body)),body)

    def test_empty_asset_refused(self):
        with self.assertRaises(ValueError):
            resource_disk(None,b'')

if __name__=='__main__':
    unittest.main()
