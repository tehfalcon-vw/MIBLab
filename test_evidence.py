"""Host-only regression tests for visual feedback, controls and evidence."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from manual_input import send
from review import render
from shims.gl.capture import Checkpoints, FM_CONTROLS, MENU_TILES, collect, encode


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_feedback_requires_menu_then_radio(self):
        gate = Checkpoints(self.root, self.root, 'nav')
        def update(i, tiles='', controls='', marker=b''):
            (self.root / f'frame-{i:05d}.rgba').write_bytes(bytes(800*480*4))
            with patch('shims.gl.capture.regions',
                       return_value=dict(menu_tiles=tiles, fm_controls=controls)):
                gate.update(marker)
        update(0, MENU_TILES['plus'], FM_CONTROLS)
        self.assertEqual(gate.phase, 0)
        update(1, MENU_TILES['nav'])
        self.assertTrue((self.root/'menu.ready').exists())
        update(2, controls=FM_CONTROLS)
        self.assertEqual(gate.phase, 1)
        update(3, controls=FM_CONTROLS, marker=b'RADIO-INPUT')
        self.assertTrue((self.root/'fm.ready').exists())

    def test_compact_png_and_truncated_readback(self):
        path = self.root/'frame-00001.rgba'
        path.write_bytes(b'incomplete')
        with self.assertRaises(ValueError):
            collect(self.root, compact=True)
        self.assertTrue(path.exists())
        for width,height in ((800,480),(1280,640)):
            data = b'\x11\x22\x33\xff'*(width*height)
            path.write_bytes(data)
            frame, = collect(self.root, compact=True)
            self.assertTrue(frame['uniform'])
            self.assertFalse(path.exists())
            self.assertEqual((self.root/frame['path']).read_bytes(), encode(data,width,height))

    def test_single_pending_button(self):
        active = self.root/'baseline'
        active.mkdir()
        with self.assertRaises(ValueError):
            send(self.root,'menu')
        (active/'live.ready').write_text(str(os.getpid()))
        self.assertEqual(send(self.root,'menu'), active)
        with self.assertRaises(ValueError):
            send(self.root,'radio')
        self.assertEqual((active/'key.txt').read_text(), '8\n')
        (active/'key.txt').unlink()
        with self.assertRaises(ValueError):
            send(self.root,'8\nquit')
        (active/'summary.json').write_text('{}')
        with self.assertRaises(ValueError):
            send(self.root,'radio')

    def test_report_rejects_incomplete_or_external_links(self):
        cycle = self.root/'cycle.json'
        cycle.write_text('{"runs":[]}')
        with self.assertRaises(ValueError):
            render(self.root)
        runs=[]
        for label in ('baseline','patched','reset'):
            path=self.root/label
            path.mkdir()
            (path/'summary.json').write_text(json.dumps(dict(events=[
                dict(frame='https://example.invalid/never.png'),
                dict(frame='../frame.png'),dict(frame='menu.png')])))
            (path/'menu.png').write_bytes(encode(bytes(4),1,1))
            runs.append(dict(stage=label, observed=['<script>']))
        cycle.write_text(json.dumps(dict(runs=runs, checks_passed=False)))
        html=render(self.root).read_text()
        self.assertIn('Checks failed',html)
        self.assertNotIn('<script>',html)
        self.assertNotIn('example.invalid',html)
        self.assertEqual(html.count('<img '),3)
