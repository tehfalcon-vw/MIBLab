import tempfile
import unittest
from pathlib import Path
from shims.audi_state import Profile,valid


class AudiStateTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)

    def test_reboot(self):
        p=Profile(self.root,'first')
        uart=b'noise AUDI-SAVE Bass -2!AUDI-SAVE Presets 1:95100,3:88300!AUDI-SAVE DoorLockingAutoLock 1'
        p.tick(uart)
        self.assertNotIn('DoorLockingAutoLock',p.values)
        p.tick(uart+b'!AUDI-SAVE Station 95100!AUDI-SAVE Bass 9999!')
        p.close()
        p=Profile(self.root,'first')
        self.addCleanup(p.close)
        self.assertEqual(p.values,dict(Bass='-2',Presets='1:95100,3:88300',DoorLockingAutoLock='1',Station='95100'))
        self.assertIn(b'Bass=-2\n',p.library()[1])
        clean=Profile(self.root)
        self.assertNotIn(b'Bass=',clean.library()[1])
        clean.tick(b'AUDI-SAVE Bass 1!')
        self.assertEqual(clean.values,{})

    def test_validation(self):
        for key,val in [('Presets','1:95100,1:88300'),('Presets','0:95100'),('ClockDate','20260229'),
                        ('Bass','10'),('Station','0'),('Other','1'),('ClockTime','86400')]:
            self.assertFalse(valid(key,val))
        self.assertTrue(valid('Presets',''))
        self.assertTrue(valid('ClockDate','20240229'))
        with self.assertRaises(ValueError):
            Profile(self.root,'../bad')

    def test_clock_offset_is_local_and_restored(self):
        p=Profile(self.root,'clock')
        p.tick(b'AUDI-SAVE ClockDate 20280229!AUDI-SAVE ClockTime 49500!')
        p.close()
        p=Profile(self.root,'clock')
        self.addCleanup(p.close)
        self.assertIn(b'ClockDate=20280229',p.library()[1])
        self.assertIn('ClockOffset',p.values)
        self.assertNotIn('ClockTime',p.values)

    def test_profile_lock(self):
        p=Profile(self.root,'same')
        self.addCleanup(p.close)
        with self.assertRaises(ValueError):
            Profile(self.root,'same')
