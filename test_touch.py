"""Host input checks. No firmware or running guest required."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from manual_input import send, touch
from shims.gl.capture import encode


class TouchTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root/'live.ready').write_text(str(os.getpid()))

    def frame(self, w, h):
        (self.root/'live.png').write_bytes(encode(bytes(w*h*4), w, h))

    def test_audi_replay_requires_new_event_and_matching_pixels(self):
        from shims.gl.audi_check import Replay, STEPS
        replay = Replay(self.root)
        replay.index = next(i for i, step in enumerate(STEPS) if step[1] == 'selected')
        event = b'AUDI-TUNED 95100 kHz'
        replay.offset = len(event)
        replay.tick(event)
        self.assertFalse(replay.evidence)
        (self.root/'frame-00001.rgba').write_bytes(bytes(1024*480*4))
        replay.tick(event + event)
        self.assertFalse(replay.evidence)
        self.assertFalse((self.root/'key.txt').exists())

    def test_engineering_controls(self):
        self.frame(800, 480)
        queue = self.root/'key.txt'
        for key, record in [('service', '21'), ('gem', '22')]:
            send(self.root, key)
            self.assertEqual(queue.read_text(), record + '\n')
            queue.unlink()
        with self.assertRaises(ValueError):
            touch(self.root, 400, 240, 401, 240, hold=True)
        touch(self.root, 400, 240, hold=True)
        self.assertEqual(queue.read_text(), 'H0400024004000240\n')

    def test_touch_queue(self):
        self.frame(800, 480)
        touch(self.root, 711, 225)
        with self.assertRaises(ValueError):
            send(self.root, 'menu')
        self.assertEqual((self.root/'key.txt').read_text(), 'T0711022507110225\n')
        (self.root/'key.txt').unlink()
        touch(self.root, 799, 479, 0, 0)
        self.assertEqual((self.root/'key.txt').read_text(), 'T0799047900000000\n')

    def test_audi_bounds(self):
        self.frame(1024,480)
        with self.assertRaises(ValueError):
            touch(self.root,1024,240)
        touch(self.root,547,131)
        self.assertEqual((self.root/'key.txt').read_text(), 'T0547013105470131\n')

    def test_mmi_controller(self):
        source=self.root/'focus.c'
        source.write_text("""
#include <stdio.h>
#include <stdlib.h>
#include <assert.h>
#define calls stderr
#include "audi_input.h"
static unsigned char frame[480][1024][4];
int main(void) {
    for(int x=657;x<=752;x++) {
        frame[479-177][x][0]=255;
        frame[479-219][x][0]=255;
    }
    audi_focus(frame);
    unsigned sound[]={547,131,547,131}, drag[]={600,200,300,200};
    audi_tap(sound);
    assert(sound[2]==32768+31 && sound[3]==16);
    audi_tap(drag);
    assert(drag[2]==300 && drag[3]==200);
    for(int x=73;x<=700;x++) {
        frame[479-91][x][0]=255;
        frame[479-183][x][0]=255;
    }
    audi_focus(frame);
    unsigned same[]={110,165,110,165}, next[]={190,213,190,213};
    audi_tap(same);
    audi_tap(next);
    assert(same[2]==32768+32 && next[2]==32768+33);
    return 0;
}
""")
        exe=self.root/'focus'
        subprocess.run(['cc','-I',Path(__file__).parent/'shims/gl',source,'-o',exe],check=True)
        subprocess.run([exe],check=True,capture_output=True)

    def test_frame_bounds(self):
        self.frame(800, 480)
        for args in ((-1, 3), (True, 2), (0, 0, 799, 480), (800, 0), (10, 4, 5), (0, 640)):
            with self.assertRaises(ValueError):
                touch(self.root, *args)
        self.assertFalse((self.root/'key.txt').exists())
        self.frame(1280, 640)
        touch(self.root, 1279, 639)
        self.assertEqual((self.root/'key.txt').read_text(), 'T1279063912790639\n')

    @unittest.skipUnless(sys.platform == 'darwin', 'AppKit requires macOS')
    def test_appkit_mapping(self):
        source = Path(__file__).parent/'scripts/Viewer.swift'
        swift = self.root/'main.swift'
        swift.write_text(source.read_text()+'''
// A 2x AppKit bitmap must still send native guest coordinates.
let _ = NSApplication.shared
for (w,h) in [(800,480),(1024,480),(1280,640)] {
    let size = NSSize(width:w,height:h)
    let rect = NSRect(origin:.zero,size:size)
    let window = NSWindow(contentRect:rect,styleMask:.borderless,backing:.buffered,defer:false)
    let view = TouchView(frame:rect)
    window.contentView = view
    let bitmap = NSBitmapImageRep(bitmapDataPlanes:nil,pixelsWide:w*2,pixelsHigh:h*2,
        bitsPerSample:8,samplesPerPixel:4,hasAlpha:true,isPlanar:false,
        colorSpaceName:.deviceRGB,bytesPerRow:0,bitsPerPixel:0)!
    let image = NSImage(size:size)
    image.addRepresentation(bitmap)
    view.image = image
    view.guestSize = size
    var command = ""
    view.sendGesture = { command = $0 }
    for kind in [NSEvent.EventType.leftMouseDown,.leftMouseUp] {
        let event = NSEvent.mouseEvent(with:kind,location:NSPoint(x:w-30,y:40),
            modifierFlags:[],timestamp:1,windowNumber:window.windowNumber,context:nil,
            eventNumber:0,clickCount:1,pressure:1)!
        if kind == .leftMouseDown { view.mouseDown(with:event) } else { view.mouseUp(with:event) }
    }
    precondition(command == String(format:"T%04d%04d%04d%04d",w-30,h-40,w-30,h-40))
}
let rect = NSRect(x: 0, y: 0, width: 800, height: 480)
func mmx(_ x: CGFloat, _ y: CGFloat, clamp: Bool = false) -> NSPoint? {
    TouchView.pixel(NSPoint(x:x, y:y), bounds:rect, width:1280, height:640, clamp:clamp)
}
precondition(TouchView.pixel(NSPoint(x:428,y:325),bounds:rect,
                             width:1024,height:480) == NSPoint(x:547,y:131))
precondition(mmx(760,70) == NSPoint(x:1216,y:592))
precondition(mmx(0,440) == .zero)
precondition(mmx(100,460) == nil && mmx(10,20) == nil)
precondition(mmx(800,240) == nil && mmx(-2,240) == nil)
precondition(mmx(810,-8,clamp:true) == NSPoint(x:1279,y:639))
precondition(TouchView.pixel(NSPoint(x:115,y:380), bounds:rect,
                             width:800, height:480) == NSPoint(x:115,y:100))
''')
        subprocess.run(['/usr/bin/swift', '-D', 'TOUCH_TEST', swift], check=True)
