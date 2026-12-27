import unittest

from j5 import validate_endurance


class WatchdogEndurance(unittest.TestCase):
    def setUp(self):
        self.log = 'J5e.Police.ready\nJ5 AES register transfer complete\n'
        for n in range(1, 101):
            self.log += (f'M3-1 slice {3000*n} pc 01234567\n'
                         f'Native watchdog accepted sequence={n} response={100+n}\n')

    def test_desktop_watchdog_gaps(self):
        import runpy
        from pathlib import Path
        verify = runpy.run_path(str(Path(__file__).parent/'scripts/check-pq-desktop.py'))['watchdog_errors']
        self.assertEqual(verify(self.log, 100, 100), [])
        self.assertTrue(verify(self.log, 101, 100))
        self.assertTrue(verify(self.log.replace('sequence=11 ', 'sequence=12 '), 100, 100))

    def test_imx_clock(self):
        import runpy
        from pathlib import Path
        check = runpy.run_path(str(Path(__file__).parent / 'scripts/check-pq-desktop.py'))['timer_errors']
        log = ('PQ iMX watchdog set count=1 tick=11001 responses=1 accepted=0 host_ms=0\n'
               'PQ iMX watchdog set count=2 tick=14000 responses=2 accepted=1 host_ms=4900\n')
        self.assertFalse(check(log, 2))
        self.assertFalse(check('legacy', 99))
        self.assertTrue(check('missing', 2, required=True))
        self.assertTrue(check(log.replace('accepted=1', 'accepted=0'), 2))
        self.assertTrue(check(log.replace('accepted=1', 'accepted=3'), 2))
        self.assertFalse(check(log.replace('accepted=1', 'accepted=2'), 2))
        self.assertTrue(check(log, 3))
        self.assertTrue(check(log + 'PQ iMX watchdog expired', 2))
        self.assertTrue(check(log.replace('14000', '11001'), 2))
        self.assertTrue(check(log.replace('responses=2', 'responses=3'), 2))
        self.assertTrue(check(log.replace('count=2', 'count=3'), 2))

    def test_continuous(self):
        self.assertEqual(validate_endurance(self.log, 300000), [])

    def test_stale(self):
        self.assertIn('no recent native watchdog response', validate_endurance(self.log, 321000))

    def test_short_or_missing(self):
        self.assertTrue(validate_endurance(self.log, 299900))
        for missing in ('J5e.Police.ready', 'J5 AES register transfer complete', 'sequence=50 '):
            self.assertTrue(validate_endurance(self.log.replace(missing, ''), 300000))

    def test_fault(self):
        for error in ('Watchdog overrun', 'CommunicationClient watchdog', 'J5 AES unsupported'):
            self.assertTrue(validate_endurance(self.log + error, 300000))


class SerialEvidence(unittest.TestCase):
    def test_interleaved_identity(self):
        import runpy
        from pathlib import Path
        identity = runpy.run_path(str(Path(__file__).parent/'scripts/check-pq-desktop.py'))['serial_identity']
        log = '17470191409   INFO [0x4, 0x2, 0xff] message'
        row = '  123 /j9/bin/j9 -Xmx126m de.vw.mib.MIBMain'
        split = row.replace('126m', log+'\n126m')
        for first, expected in [(split, True), (log+row, True),
                                (row.replace('126m', '12'+log+'\n6m'), False),
                                (split.replace('123 ', '456 '), False),
                                (split.replace('6m', '7m'), False),
                                ('+ '+split, False), ('', False), (row+'\n'+split, False)]:
            with self.subTest(first=first):
                text = f'SNAPSHOT\n{first}\nFINAL-PROCESSES\n{row}\nFINAL-END\n'
                self.assertEqual(identity(text, 'mibmain'), expected)

    def test_chunk_boundary(self):
        import runpy
        from pathlib import Path
        identity = runpy.run_path(str(Path(__file__).parent/'scripts/check-pq-desktop.py'))['serial_identity']
        log = '18297501484   INFO [0x40000, 0x2, 0xbbad0b83] event'
        row = '  442382 /j9/bin/j9 ' + 'a'*1100 + ' de.vw.mib.MIBMain'
        for gap, expected in [(log, True), ('random text', False), (log+'\nother PID', False)]:
            first = log + row[:1024] + '\n' + gap + '\n' + row[1024:]
            text = f'SNAPSHOT\n{first}\nFINAL-PROCESSES\n{row}\nFINAL-END\n'
            self.assertEqual(identity(text, 'mibmain'), expected)
