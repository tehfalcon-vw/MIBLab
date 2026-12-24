"""Synthetic launcher and probe evidence tests. No firmware required."""
from pathlib import Path
import json
import shutil
import tempfile
import unittest
from unittest.mock import patch

import platform_cycle as pc


class LauncherCycleTests(unittest.TestCase):
    def setUp(self):
        self.spec = pc.load_patch('ts-banner', pc.TS)
        self.separator = b'echo "' + self.spec['before'].encode() + b'"\n'
        self.body = self.separator + b'$J9VM  $VMOPTIONS x\n' + self.separator

    def test_only_opening_echo_changes(self):
        edited, pos = pc.edit(self.body, self.spec, True)
        self.assertEqual(pos, len(b'echo "'))
        self.assertEqual(len(edited), len(self.body))
        self.assertEqual(edited, self.body.replace(self.spec['before'].encode(),
                                                  self.spec['after'].encode(), 1))
        self.assertEqual(pc.edit(self.body, self.spec, False)[0], self.body)
        for body in (self.body * 2, self.separator, edited):
            with self.assertRaises(ValueError):
                pc.edit(body, self.spec, True)

    def test_harman_normal_ipl(self):
        spec = pc.load_patch('mmx-banner', pc.MMX)
        body = ('else \n      echo "' + spec['before'] +
                '"\n      export BASE_DIR=$MOUNT_DIR/eso/hmi\nfi\n').encode()
        edited, _ = pc.edit(body, spec, True)
        self.assertEqual(edited, body.replace(spec['before'].encode(), spec['after'].encode()))

    def test_manifest_guards(self):
        for name, target in (('../ts-banner', pc.TS), ('ts-banner', pc.MMX)):
            with self.assertRaises(ValueError):
                pc.load_patch(name, target)
        with tempfile.TemporaryDirectory() as d, patch.object(pc, 'PATCHES', Path(d)):
            spec = self.spec
            for after in ('', spec['before'], 'short', '$(cmd)', '\n', '"', '`x`', '\\'):
                if after and after != 'short':
                    after = after.ljust(len(spec['before']), '-')
                (Path(d)/'x.json').write_text(json.dumps(dict(spec, after=after)))
                with self.assertRaises(ValueError):
                    pc.load_patch('x', pc.TS)
            (Path(d)/'link.json').symlink_to('x.json')
            with self.assertRaises(ValueError):
                pc.load_patch('link', pc.TS)

    def test_exactly_one_observation(self):
        before, after = self.spec['before'], self.spec['after']
        for value in ('echo "' + after + '"', 'log ' + after, before,
                      after + '\n' + after, after + '\n' + before, ''):
            self.assertFalse(pc.observe(value, self.spec, True)['verified'])
        self.assertTrue(pc.observe('start\r\n'+after+'\r\n', self.spec, True)['verified'])

    @unittest.skipUnless(shutil.which('arm-none-eabi-gcc'), 'ARM linker unavailable')
    def test_repeatable_graphics_build(self):
        # Unstripped GCC temporary object filenames previously changed the
        # IFS digest on every reset even when the launchers were identical.
        from shims.gl import external
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            first = external(Path(a), 'technisat')
            self.assertTrue(first)
            self.assertEqual(first, external(Path(b), 'technisat'))

    def test_round_trip(self):
        def fake_probe(*, result, overlay):
            body = overlay(pc.TS, self.body)
            (result/'console.txt').write_bytes(body.splitlines()[0][6:-1]+b'\r\n')
            pc.write(result/'summary.json', dict(guest=pc.digest(body), original='stock',
                     network='denied', checks={'managed': True}))
            return 0

        with tempfile.TemporaryDirectory() as d, patch.object(pc, 'check_network') as check:
            stages = {s: pc.stage(Path(d)/s, s, self.spec, fake_probe) for s in pc.STAGES}
            self.assertEqual(check.call_count, 3)
            self.assertTrue(pc.evaluate(stages)['passed'])
            for stage, key, value in (('reset', 'guest', 'drift'),
                                      ('patched', 'guest', stages['baseline']['guest']),
                                      ('reset', 'original', 'different'),
                                      ('baseline', 'verified', False),
                                      ('patched', 'probe_ok', False)):
                bad = {s: dict(val) for s, val in stages.items()}
                bad[stage][key] = value
                self.assertFalse(pc.evaluate(bad)['passed'])


if __name__ == '__main__':
    unittest.main()
