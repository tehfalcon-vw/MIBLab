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

    def test_release_includes_native_7zz_from_the_same_homebrew_keg(self):
        # A copied Homebrew wrapper tries to exec the build Mac's Cellar
        # path on first launch. Never run the wrapper to locate its target.
        import runpy
        runtime = runpy.run_path(str(Path(__file__).parent/'desktop/runtime.py'))
        resolve = runtime['sevenzip_binary']
        keg = self.folder/'Cellar/sevenzip/1.0'
        wrapper = keg/'bin/7zz'
        native = keg/'libexec/7zz'
        link = self.folder/'bin/7zz'
        for file in (wrapper, native, link):
            file.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(wrapper)
        wrapper.write_text('#!/bin/sh\nexit 126\n')
        native.write_bytes(b'fake native binary')
        with patch('shutil.which', return_value=str(link)), patch('subprocess.run') as run:
            run.return_value.returncode = 0
            self.assertEqual(resolve(), native.resolve())
            self.assertEqual(tuple(run.call_args.args[0]),
                             ('/usr/bin/lipo', '-verify_arch', 'arm64', native.resolve()))
            native.unlink()
            with self.assertRaises(FileNotFoundError):
                resolve()
            wrapper.write_bytes(b'plain binary')
            self.assertEqual(resolve(), wrapper.resolve())
            self.assertEqual(run.call_args.args[0][-1], wrapper.resolve())
            run.return_value.returncode = 1
            with self.assertRaises(RuntimeError):
                resolve()

    def test_pq_desktop_audio_defaults(self):
        from desktop import configure_pq_audio
        from shims import pq_nv
        for system in SYSTEMS:
            with self.subTest(system=system), patch.dict('os.environ', {}, clear=True):
                self.assertFalse(pq_nv.native_audio())  # Standalone probes.
                configure_pq_audio(system)
                expected = system in ('ts-nav', 'ts-plus')
                self.assertEqual(pq_nv.native_audio(), expected)
                self.assertEqual(pq_nv.edma_enabled(), expected)
        for system in ('ts-nav', 'ts-plus'):
            with patch.dict('os.environ', {'MIBLAB_PQ_NATIVE_AUDIO':'0'}, clear=True):
                configure_pq_audio(system)
                self.assertFalse(pq_nv.native_audio())
                self.assertFalse(pq_nv.edma_enabled())
            with patch.dict('os.environ', {'MIBLAB_PQ_EDMA_IRQ':'0'}, clear=True):
                configure_pq_audio(system)
                self.assertTrue(pq_nv.native_audio())
                self.assertFalse(pq_nv.edma_enabled())

    def test_tuner_marker_preserves_old_profiles_and_explicit_coding(self):
        from shims import pq_nv
        import json
        labels = json.loads((Path(__file__).parent/'desktop/ts.json').read_text())
        legacy = bytes.fromhex(labels['legacyCoding'])
        fresh = bytes.fromhex(labels['defaults']['coding'])
        self.assertEqual(legacy, fresh[:9] + bytes([0x11]) + fresh[10:])
        with patch.dict('os.environ', MIBLAB_PQ_NATIVE_AUDIO='1', MIBLAB_PQ_EDMA_IRQ='1'):
            for ext in ('qnx4', 'qnx6', 'json', 'eeprom'):
                folder = self.folder/ext
                folder.mkdir()
                old = folder/('desktop.'+ext)
                old.write_bytes(b'profile')
                marker = folder/'desktop.tuner'
                self.assertFalse(settings(folder, False, None, pq=True))
                self.assertFalse(pq_nv.nar_tuner(marker))
                self.assertEqual(old.read_bytes(), b'profile')
                self.assertFalse(settings(folder, True, None, pq=True))
                self.assertFalse(old.exists())
                self.assertTrue(pq_nv.nar_tuner(marker))
            self.assertFalse(settings(self.folder, False, None, pq=True))
            marker = self.folder/'desktop.tuner'
            self.assertTrue(pq_nv.nar_tuner(marker))
            disk = self.folder/'desktop.qnx6'
            disk.write_bytes(b'new')
            self.assertEqual(settings(self.folder, False, legacy.hex(), pq=True), {'coding':legacy})
            self.assertEqual(settings(self.folder, False, None, pq=True), {'coding':legacy})
            self.assertFalse(settings(self.folder, False, 'stock', pq=True))
            self.assertEqual(disk.read_bytes(), b'new')
            with patch.dict('os.environ', MIBLAB_PQ_EDMA_IRQ='0'):
                self.assertFalse(settings(self.folder, False, None, pq=True))
                self.assertTrue(pq_nv.nar_tuner(marker))
                self.assertFalse(settings(self.folder, True, None, pq=True))
                self.assertFalse(pq_nv.nar_tuner(marker))
            marker.write_bytes(b'damaged')
            with self.assertRaisesRegex(ValueError, 'Invalid PQ tuner marker'):
                settings(self.folder, False, None, pq=True)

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
        for k in ('desktop.qnx4','desktop.qnx6','desktop.json','desktop.coding','default.qnx4','stock.bin'):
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

    def test_bound_radio_quit_grace(self):
        import os
        stop = self.folder/'closing'
        stop.touch()
        os.utime(stop, (20, 20))
        with patch.object(host_tools, 'bundled', True), patch('time.time', return_value=120), \
                patch('builtins.print') as note:
            self.assertTrue(host_tools.session_expired(self.folder, 0))
            (self.folder/'pq-radio-saving').touch()
            (self.folder/'live.ready').touch()
            self.assertFalse(host_tools.session_expired(self.folder, 0))
            with patch('time.time', return_value=201):
                self.assertTrue(host_tools.session_expired(self.folder, 0))
                self.assertIn('Native radio save timed out', note.call_args.args[0])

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
