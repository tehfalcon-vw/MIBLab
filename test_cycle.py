import json
from pathlib import Path
import struct
import tempfile
import unittest
from cycle import CORE, apply, extent, load_patch, verify
from shims.profile import RUNTIME
from storage import volume
from technisat import decode


class CycleTests(unittest.TestCase):
    def setUp(self):
        self.spec=load_patch('jdsi-pool')

    @staticmethod
    def image(body):
        raw=bytearray(8192)
        struct.pack_into('<I',raw,32,512)
        raw[512:519]=b'imagefs'
        struct.pack_into('<III',raw,520,7680,96,92)
        return volume(raw,[(RUNTIME,body,'')],4096)

    def test_fixed_size_overlay(self):
        base=self.image(self.spec['before'].encode())
        image=bytearray(base)
        with tempfile.TemporaryDirectory() as d:
            apply(image,self.spec,Path(d),False)
            self.assertEqual(image,base)
            apply(image,self.spec,Path(d),True)
            self.assertTrue(json.loads(Path(d,'overlay.json').read_text())['enabled'])
            self.assertEqual(len(image),len(base))
            self.assertEqual(sum(x!=y for x,y in zip(image,base)),1)
            self.assertIn(self.spec['after'].encode(),image)
            self.assertRaises(ValueError,apply,image,self.spec,Path(d),True)

    def test_ambiguous_and_invalid(self):
        self.assertRaises(ValueError,load_patch,'../secret')
        self.assertRaises(ValueError,extent,self.image(b'abc'),'other')
        for count in (0,2):
            image=self.image(self.spec['before'].encode()*count)
            self.assertRaises(ValueError,apply,image,self.spec,None,True)

    def test_restarts_and_watchdog(self):
        rows=''.join(f'{i+1} /bin/{name}\n' for i,name in enumerate(CORE))
        log='SNAPSHOT\n'+rows+'FINAL-PROCESSES\n'+rows+'FINAL-END\n'
        self.assertFalse(verify(log,None,False)['missing_or_changed'])
        bad=log.replace('/bin/j9','/bin/other',1)+'HMI Not Responding'
        state=verify(bad,None,False)
        self.assertEqual(state['missing_or_changed'],['j9'])
        self.assertTrue(state['boot_faults'])

    def test_observation_requires_one_application_line(self):
        line='JDSI PoolThreadCount: 4\n'
        for text in ('',self.spec['after'],line*2,'argv '+line):
            self.assertFalse(verify(text,self.spec,True)['verified'])
        self.assertTrue(verify(line,self.spec,True)['verified'])
        self.assertFalse(verify(line,self.spec,False)['verified'])

    def test_decode_guards(self):
        self.assertRaises(ValueError,decode,b'not a boot image')
        self.assertRaises(ValueError,decode,bytes(264)+b'HSB$'+bytes(16))


class SwapTests(unittest.TestCase):
    def test_frame_and_input_order(self):
        from shims.gl.capture import verify, IMAGES_MENU, RADIO_START
        frames = [dict(path=f'frame-{i:05d}.png',sha256=digest) for i,digest in
                  enumerate([IMAGES_MENU,RADIO_START,IMAGES_MENU])]
        calls = 'frame 0 capture 0 uart 0\nframe 2 capture 1 uart 20\nframe 4 capture 2 uart 190\n'
        def key(n):
            return ''.join(f'AslTargetSystemKeyPanelHandling] HK Received: KBD[13] KEY[{n}] KST[{k}]\n' for k in [1,0])
        uart = ('GUI ready\nRADIO-INPUT\nRADIO-EXIT:0\n'+key(15)+'RETURN-INPUT\nRETURN-EXIT:0\n'+key(78)).encode()
        self.assertTrue(verify(frames,calls,uart)['round_trip'])
        self.assertFalse(verify(frames,calls,uart.replace(b'KST[1]',b'KST[0]'))['interaction_verified'])
        self.assertFalse(verify(frames,calls.replace('uart 20','uart 1'),uart)['interaction_verified'])
        self.assertFalse(verify(frames[1:2],calls,uart)['menu_verified'])
        self.assertFalse(verify(frames,'',uart)['interaction_verified'])
