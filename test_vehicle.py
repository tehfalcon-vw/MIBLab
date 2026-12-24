import os
from pathlib import Path
import pty
import select
import struct
import tempfile
import unittest
from unittest.mock import patch
from shims import canbus, removable, odis
from shims.audi_disk import SIZE


class Bench(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root/'live.ready').write_text(str(os.getpid()))
        (self.root/'live.png').touch()

    def test_lengths_and_id(self):
        self.assertEqual(canbus.frame('T18ABCDEF2Ab01'), ('18ABCDEF',b'\xab\x01'))
        self.assertEqual(canbus.frame('b0559'+'ff'*12), ('055',b'\xff'*12))
        for bad in ('t8000','t3211','T200000000','t0009'+'00'*12,'tBBA0','r3210','t0000a','t1111GG'):
            with self.assertRaises(ValueError): canbus.frame(bad)

    def test_switch(self):
        with patch('shims.canbus.discover',return_value=[]) as detect:
            canbus.poll(self.root)
            detect.assert_not_called()
            (self.root/'can.enabled').touch()
            canbus.poll(self.root)
            self.assertEqual((self.root/'can.status').read_text(),'No adapter')
            (self.root/'can.enabled').unlink()
            canbus.poll(self.root)
            self.assertIsNone(canbus.active)

    def test_ports(self):
        node={'IOCalloutDevice':'/dev/cu.usbmodem01'}
        equipment={'idVendor':0x16d0,'idProduct':0x117e,'IORegistryEntryChildren':[node]}
        self.assertEqual(canbus.ports([equipment]),[node['IOCalloutDevice']])
        self.assertEqual(canbus.ports([node,dict(equipment,idVendor=42)]),[])

    def test_adapter(self):
        master,slave = pty.openpty()
        os.set_blocking(slave,False)
        os.set_blocking(master,False)
        self.addCleanup(os.close,master)
        self.addCleanup(os.close,slave)
        b = canbus.Bridge()
        b.port='/dev/cu.usbmodem001'
        self.addCleanup(b.close)
        # Replace only the selected serial device with the test terminal.
        real = os.open
        with patch('os.open',side_effect=lambda path,*args: os.dup(slave) if path==b.port else real(path,*args)):
            b.connect()
            for t in range(4): b.tick(self.root,t)
        self.assertTrue(select.select([master],[],[],1)[0])
        self.assertEqual(os.read(master,100),b'C\rS6\rM1\rO\r')
        for t,chunk in enumerate([b't5C',b'1402000060\rt5C1402000060\r',b't5C1402000060\r',b't5C1400000060\rt5C1403000060\r']):
            os.write(master,chunk)
            self.assertTrue(select.select([slave],[],[],1)[0])
            b.tick(self.root,3.5+t*0.4)
            if t==1: (self.root/'key.txt').unlink()
        self.assertEqual((self.root/'key.txt').read_text(),'13\n')
        b.close()
        self.assertEqual(os.read(master,100),b'C\r')

    def test_negative_ack(self):
        b = canbus.Bridge()
        b.port='/dev/cu.usbmodem001'
        b.fd=44
        with patch('os.read',return_value=b'\x07'),patch('os.write') as tx:
            with self.assertRaises(OSError): b.tick(self.root,1)
            tx.assert_not_called()

    def test_ods(self):
        src=self.root/'a.xml'
        src.write_bytes(odis.serialize({0x280:b'fr_FR'+bytes(17)}))
        odis.configure(self.root,src,False)
        self.assertIn('absent',odis.preview(odis.memory))
        src.write_bytes(odis.serialize({0x3000:b'bytes'}))
        odis.configure(self.root,src,False)
        src.unlink()
        odis.configure(self.root,None,False)
        guest={n:b for n,b,_ in odis.guest()}
        self.assertEqual(guest['labmedia/odis/003000'],b'bytes')
        self.assertEqual(guest['labmedia/further'][:5],b'fr_FR')
        odis.configure(self.root,None,True)
        self.assertFalse(odis.memory)

    def test_invalid_ods(self):
        for raw in (b'<!DOCTYPE a><a/>',odis.serialize({0x280:b'bad'}),
                    odis.serialize({1:b'12',2:b'1'}),
                    odis.serialize({0x3000:b'd'}).replace(b'005F',b'0019')):
            with self.assertRaises(ValueError): odis.parse(raw)

    def test_portable(self):
        path = self.root/'copy'
        with path.open('wb') as f:
            f.truncate(removable.SIZE)
            f.seek(498)
            f.write(b'M\0\0\0'+struct.pack('<II',1,removable.SECTORS-1)+b'\x55\xaa')
        card=removable.Card('usb',self.root)
        self.addCleanup(card.close)
        with self.assertRaises(BlockingIOError): removable.Card('usb',self.root)
        card.commit(path)
        with self.assertRaises(ValueError): card.commit(path)
        card.close()
        card=removable.Card('usb',self.root)
        self.addCleanup(card.close)
        self.assertIn('nodinit',card.mount(0x70000000))
        path.write_bytes(b'broken')
        with self.assertRaises(ValueError): card.commit(path)
        removable.validate(card.path)

    def test_reject_symlink(self):
        (self.root/'MIBLab-sd1.qnx4').symlink_to(self.root/'live.png')
        with self.assertRaises(ValueError): removable.Card('sd1',self.root)

    def test_memory(self):
        for base in (0xd0000000,0xf6000000,0x70000000,0x48000000):
            end=base+SIZE
            for slot in ('sd1','sd2','usb'):
                card=removable.Card(slot,self.root)
                self.assertEqual(card.address(base),end)
                end+=removable.SIZE
                card.close()
            self.assertLessEqual(end,1<<32)
