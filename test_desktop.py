"""App-only state tests. No firmware or VM process."""
import fcntl
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from desktop import settings, SYSTEMS
from shims import host_tools, swdl


class DesktopTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def test_private_profiles(self):
        self.assertEqual(len(SYSTEMS),6)
        self.assertEqual(len({(m,v) for _,_,m,v in SYSTEMS.values()}),6)

    def test_restore_without_erasing_apps(self):
        disk = self.folder/'desktop.qnx4'
        disk.write_bytes(b'test')
        raw = bytes(range(25))
        self.assertEqual(settings(self.folder,False,raw.hex()),{"coding":raw})
        self.assertEqual(settings(self.folder,False,None),{"coding":raw})
        with patch.object(swdl,'records',dict(coding=raw)):
            files = {k:v for k,v,_ in swdl.guest('gem')}
            self.assertEqual(files['labmedia/coding'],raw)
        self.assertFalse(settings(self.folder,False,'stock'))
        self.assertEqual(disk.read_bytes(),b'test')

    def test_bad_coding_leaves_previous(self):
        settings(self.folder,False,'aa'*25)
        for invalid in ['','zz'*25,'a'*49,'00'*26,'xx/../']:
            with self.assertRaises(ValueError):
                settings(self.folder,False,invalid)
        self.assertEqual(settings(self.folder,False,None),dict(coding=bytes([170]*25)))

    def test_reset_only_selected_app_disk(self):
        for k in ('desktop.qnx4','desktop.json','desktop.coding','default.qnx4','stock.bin'):
            (self.folder/k).write_bytes(b'unchanged')
        with (self.folder/'desktop.lock').open('a') as handle:
            fcntl.flock(handle,fcntl.LOCK_EX)
            with self.assertRaises(BlockingIOError):
                settings(self.folder,True,None)
            self.assertTrue((self.folder/'desktop.qnx4').exists())
        self.assertFalse(settings(self.folder,True,None))
        self.assertEqual({p.name for p in self.folder.iterdir()},
                         {'default.qnx4','stock.bin','desktop.lock'})

    def test_unlimited_active_session(self):
        with patch.object(host_tools,'bundled',True):
            for k in ('live.ready','live.png'):
                (self.folder/k).touch()
            self.assertFalse(host_tools.session_expired(self.folder,-7200))

    def test_shutdown_after_long_session(self):
        import os
        with patch.object(host_tools,'bundled',True):
            (self.folder/'live.png').touch()
            stop = self.folder/'closing'
            stop.touch()
            # QEMU consumes quit and unlinks live.ready before the disk flush.
            self.assertFalse(host_tools.session_expired(self.folder,-7200))
            os.utime(stop,(1,1))
            self.assertTrue(host_tools.session_expired(self.folder,-7200))

    def test_incomplete_boot_still_expires(self):
        with patch.object(host_tools,'bundled',True):
            self.assertTrue(host_tools.session_expired(self.folder,-7200))

    def test_independent_adaptations(self):
        for audi in (False, True):
            coding = '0f'*25
            data = 'aa'*(52 if audi else 50)
            menu = '01'*60
            expected = dict(coding=bytes.fromhex(coding),adaptation=bytes.fromhex(data),menu=bytes.fromhex(menu))
            self.assertEqual(settings(self.folder,True,coding,data,menu,audi=audi),expected)
            self.assertEqual(settings(self.folder,False,None,audi=audi),expected)
            with self.assertRaises(ValueError):
                settings(self.folder,False,'00'*25,data[:-2],menu,audi=audi)
            with patch.object(swdl,'records',expected):
                guest={k:v for k,v,_ in swdl.guest('gem')}
                for key,value in expected.items():
                    self.assertEqual(guest['labmedia/'+key],value)
            del expected['menu']
            self.assertEqual(settings(self.folder,False,None,menu='stock',audi=audi),expected)
            self.assertFalse(settings(self.folder,True,None,audi=audi))

    def test_channel_layout(self):
        import json
        for system in ('ts','delphi','vw','audi'):
            catalog=json.loads((Path(__file__).parent/'desktop'/(system+'.json')).read_text())
            for name, length in [('coding',25),('adaptation',52 if system=='audi' else 50),('menu',60)]:
                with self.subTest(system=system,page=name):
                    data=bytes.fromhex(catalog['defaults'][name])
                    self.assertEqual(len(data),length)
                    masks=[0]*length
                    for item in catalog[name]:
                        i,offset,width=[item[x] for x in ('byte','bit','width')]
                        self.assertTrue(item['name'].strip())
                        self.assertTrue(0<=i<length and 0<=offset<8 and 1<=width<=8-offset)
                        bits=((1<<width)-1)<<offset
                        self.assertFalse(masks[i]&bits,item)
                        masks[i]|=bits
                        for value in item.get('values',{}):
                            self.assertTrue(0<=int(value)<(1<<width),item)
                        for n in (0,(1<<width)-1):
                            changed=(data[i]&~bits)|(n<<offset)
                            self.assertEqual((changed^data[i])&~bits,0)
                            self.assertEqual((changed&bits)>>offset,n)
