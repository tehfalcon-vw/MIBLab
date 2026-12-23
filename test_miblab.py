import contextlib
import io
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from catalog import closure, review
from miblab import check_network, inspect, csv

REPORTS = Path(__file__).parent/'reports'


class CatalogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        check_network()
        if (REPORTS/'dependencies.csv').is_file():
            with (REPORTS/'dependencies.csv').open() as f:
                cls.rows=list(csv.DictReader(f))

    @unittest.skipUnless((REPORTS/'dependencies.csv').is_file(), 'Requires local catalog reports')
    def test_totals(self):
        with (REPORTS/'summary.csv').open() as f:
            rows=list(csv.DictReader(f))
        self.assertEqual(len(rows),8)
        self.assertEqual(sum(int(r['arm']) for r in rows),5460)
        self.assertTrue(all(r['unparsed']=='0' for r in rows))

    @unittest.skipUnless((REPORTS/'dependencies.csv').is_file(), 'Requires local catalog reports')
    def test_profile_isolation(self):
        for profile in {r['profile'] for r in self.rows}:
            rows=[r for r in self.rows if r['profile']==profile]
            start='/bin/j9' if profile.startswith('TS') else '/ifs/jre/bin/j9'
            if profile.startswith('Delphi'):
                for p in ('/j9','/proc/boot/ksh','/proc/boot/on','/proc/boot/waitfor'):
                    paths,gaps=closure(rows,p)
                    self.assertIn('/proc/boot/libc.so.3',paths)
                    self.assertFalse(gaps)
                self.assertEqual(sum(r['consumer']=='/j9' and r['role']=='DT_NEEDED' for r in rows),6)
            else:
                self.assertEqual(closure(rows,start)[1],
                    ['/usr/lib/ldqnx.so.2','libc.so.3','libm.so.2','libsocket.so.3'])

    @unittest.skipUnless((REPORTS/'dependencies.csv').is_file(), 'Requires local catalog reports')
    def test_review_is_data_only(self):
        with TemporaryDirectory() as d:
            script=Path(d)/'edit.sh'
            marker=Path(d)/'marker'
            script.write_text(f'touch "{marker}"\nexport JAVA_HOME=/test\n')
            result=io.StringIO()
            with contextlib.redirect_stdout(result):
                review(REPORTS,'Delphi-0867-Nav','/extbin/apps.tmp/hmi/HMI/runHMI.sh',script,inspect)
            self.assertIn('+export JAVA_HOME=/test',result.getvalue())
            self.assertFalse(marker.exists())

    def test_reject_invalid_elf(self):
        for data in (b'\x7fELF\x01\x01',b'\x7fELF\x02\x01'):
            self.assertEqual(inspect('test','','foo',data,'')['type'],'unparsed')

    def test_cycles(self):
        rows=[dict(consumer=x,status='candidate',candidates=y) for x,y in [('a','b'),('b','a')]]
        self.assertEqual(closure(rows,'a'),(['a','b'],[]))


if __name__=='__main__':
    unittest.main()
