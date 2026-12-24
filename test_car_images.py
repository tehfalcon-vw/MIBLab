"""Synthetic skin records, independent of local firmware packages."""
import struct
import unittest

from shims import car_images as cars


def skin(key, payload):
    entry = cars.checked(b'IMG '+cars.u32(1)+bytes(16))+cars.checked(payload)
    toc = cars.checked(cars.u32(1)+struct.pack('<4sIII', b'IMG ', 1, 72, len(entry)))
    header = cars.checked(b'TOC '+struct.pack('<5I', 0, 4, 16, 16, 0))
    return {cars.MAP: cars.encode(bytes(24), {key: 1}),
            cars.MCF: b'\x89MCF\r\n\x1a\n'+bytes(12)+header+toc+entry}


class VehicleArtTest(unittest.TestCase):
    key = cars.DEFAULT+'Bordcomputer/Car.png'

    def test_merge(self):
        base = skin('Compass.png', b'original')
        donor = skin(self.key, b'vehicle!')
        out = cars.merge(base, donor)
        data = out[cars.MCF]
        self.assertEqual(cars.index(out[cars.MAP]), {'Compass.png': 1, self.key: 2})
        self.assertEqual(data[32:40], cars.u32(32)*2)
        self.assertEqual(data[20:48], cars.checked(data[20:44]))
        (a, size), (b, _) = cars.table(data)
        self.assertEqual(data[a:a+size], base[cars.MCF][72:])
        self.assertEqual(data[b+28:], donor[cars.MCF][100:])
        self.assertEqual(data[b:b+28], cars.checked(data[b:b+24]))
        self.assertEqual(cars.merge(out, donor), out)

    def test_bad_table(self):
        bad = skin(self.key, b'bad data')
        bad[cars.MCF] = bad[cars.MCF][:58]+b'!'+bad[cars.MCF][59:]
        with self.assertRaises(ValueError):
            cars.merge(skin('Compass.png', b'original'), bad)
