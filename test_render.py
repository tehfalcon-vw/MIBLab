import subprocess
import tempfile
import unittest
from pathlib import Path

from display import startup


class RenderingTests(unittest.TestCase):
    def test_domain_evidence(self):
        state = startup("""DomainManager ROOT is still waiting for interface: DSIPERSISTENCE
DSICpp instance DSIPERSISTENCE connected.
DomainManager.startDomain ROOT, FULLY_OPERABLE
DomainManager AUDIO is still waiting for interface: DSISOUND
PerformanceCounter.HMI.startDomain AUDIO : FULLY_OPERABLE
java.lang.Exception: First Screen was not shown in time""")
        self.assertEqual(state['ready'], ['ROOT'])
        self.assertEqual(state['outstanding'], ['DSISOUND'])
        self.assertTrue(state['first_screen_timeout'])

    def test_blitter(self):
        # Host-native compilation of only our own source, using synthetic buffers.
        source = r"""
#include "screen_probe.c"
#include <assert.h>
int main(void) {
    U a[16]={0},b[16]={0};
    Surface s={.width=3,.height=4,.format=9,.bytes=64,.stride=16,.pixels=a};
    Surface d=s;
    d.pixels=b;
    assert(selftest(a));
    int rect[]={0,0,3,4};
    assert(!fill(a,&s,rect,0xff123456,255));
    assert(a[14]==0xff123456 && a[15]==0);
    Request r={.src={0,1,2,2},.dst={1,2,2,2},.alpha=255};
    assert(!blit(a,&s,&d,&r));
    assert(b[9]==a[4] && b[14]==a[9] && !b[8] && !b[15]);
    assert(blit(a,&s,&s,&r));
    r.rotation=90;
    assert(blit(a,&s,&d,&r));
    r.rotation=0;
    r.dst.x=2;
    assert(blit(a,&s,&d,&r));
    rect[0]=-1;
    assert(fill(a,&s,rect,0,255));
    s.bytes=63;
    assert(!wrap(a,&s));
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp)/'blit'
            subprocess.run(['cc','-std=c11','-I',str(Path(__file__).parent/'shims'/'guest'),
                            '-x','c','-','-o',exe],input=source,text=True,check=True)
            subprocess.run([exe],check=True)

class DomainStatusTests(unittest.TestCase):
    def test_late_registration(self):
        from display import startup
        log = ('DomainManager.setNotification EARLY_APPS: FULLY_OPERABLE\n'
               'DomainManager.setNotification ROOT: LIMITED\n'
               'DomainManager TUNER is still waiting for interface: DSITUNER')
        self.assertEqual(startup(log)['ready'], ['EARLY_APPS'])

    def test_interleaved_jdsi(self):
        from display import startup
        self.assertEqual(startup('Update Power State: POWERSTATE_ONJDSI INFO x')['power_states'], ['POWERSTATE_ON'])
