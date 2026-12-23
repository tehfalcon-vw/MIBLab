import tempfile
import unittest
from pathlib import Path

from display import HEADER, SIZE, extract


class CaptureTests(unittest.TestCase):
    def test_capture(self):
        bmp = HEADER + bytes(138-len(HEADER)+SIZE)
        block = bmp + bytes(-len(bmp)%512)
        changed = bytearray(block)
        changed[138] = 255
        raw = bytes(512) + block + changed + block
        with tempfile.TemporaryDirectory() as d:
            target = Path(d)
            for bad in [raw[1:],raw[:-512],raw.replace(HEADER,b'bad',1)]:
                self.assertEqual(extract(bad,target), [])
            self.assertEqual(list(target.iterdir()), [])
            frames = extract(raw,target)
            self.assertEqual([f['uniform'] for f in frames], [True,False,True])
            self.assertEqual((target/'root-2.bmp').read_bytes(),changed[:len(bmp)])
