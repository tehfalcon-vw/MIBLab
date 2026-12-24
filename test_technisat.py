"""Offline evidence checks using synthetic process snapshots and bitmaps."""
from pathlib import Path
import struct
import tempfile
import unittest
import zlib

import technisat


class TechnisatTest(unittest.TestCase):
    def test_mibmain_identity(self):
        command=' 123 /j9/bin/j9 -Xmx126m de.vw.mib.MIBMain'
        for first,last,expected in [(command,command,True),('',command,False),
                                    (command,command.replace('123','456'),False),
                                    ('+ '+command,'+ '+command,False)]:
            checks={}
            text=f'boot\nSNAPSHOT\n{first}\nFINAL-PROCESSES\n{last}\nFINAL-END\n'
            technisat.hmi_status(text,checks)
            self.assertEqual(checks['mibmain'],expected)

    def test_bmp_capture(self):
        header=bytearray(54)
        header[:2]=b'BM'
        struct.pack_into('<IIiiHH',header,10,54,40,2,-1,1,32)

        def uart(number,pixels):
            payload=zlib.compress(header+pixels).hex()
            return (f'BMP-BEGIN /dev/screen/0/win-0/win-0-{number}.bmp\n'
                    f'BMP {payload}\nBMP-END\n')

        text='boot\n'+uart(1,bytes(8))+uart(2,b'abcdef12')+uart(3,bytes(7))
        with tempfile.TemporaryDirectory() as folder:
            frames=technisat.extract_frames(Path(folder),text)
            self.assertEqual(set(frames),{'win-0-1.bmp','win-0-2.bmp'})
            self.assertTrue(frames['win-0-1.bmp']['uniform'])
            self.assertFalse(frames['win-0-2.bmp']['uniform'])
            self.assertEqual((Path(folder)/'win-0-2.bmp').read_bytes(),header+b'abcdef12')

    def test_keyboard_and_swap_evidence(self):
        # Simulate log interleaving and animation. Matching images outside the
        # expected key interval must not pass.
        uart = b''
        calls = []
        frames = []
        for i, (key,context) in enumerate((('MENU','Menu'),('RADIO','Tuner'),('RETURN','Menu'))):
            uart += f'TS-{key}-INPUT\r\nContextChangeEvent - context: {context}\r\n'.encode()
            calls.append(f'frame {i} capture {i} uart {len(uart)}')
            frames.append(dict(path=f'frame-{i:05d}.png',uniform=False,
                               menu_tiles=technisat.MENU_TILES['plus'] if i!=1 else '',
                               fm_controls=technisat.FM_CONTROLS if i==1 else ''))
        def check():
            return technisat.visual_status('plus',frames,'\n'.join(calls),uart)['round_trip']
        self.assertTrue(check())
        frames[2]['uniform']=True
        self.assertFalse(check())
        frames[2]['uniform']=False
        calls[1]=calls[1].split('uart')[0]+'uart 0'
        self.assertFalse(check())
        calls[1]=calls[1].split('uart')[0]+f"uart {uart.index(b'TS-RETURN')}"
        self.assertTrue(check())
        uart=uart.replace(b'context: Tuner',b'context: Media')
        self.assertFalse(check())

    def test_unknown_entry_fails_closed(self):
        for body in (b'echo no-entry', b' de.vw.mib.MIBMain de.vw.mib.MIBMain'):
            with self.assertRaises(ValueError):
                technisat.dsi_launcher(body)
        body=b'j9 de.vw.mib.MIBMain'
        self.assertEqual(technisat.dsi_launcher(body),b'j9 -classpath /j9 TechnisatDsi de.vw.mib.MIBMain')
