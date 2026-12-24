"""Encode host glReadPixels output losslessly and report capture quality."""
import hashlib
from pathlib import Path
import struct
import zlib

WIDTH, HEIGHT = 800, 480
LIMIT = 128

def chunk(tag, data):
    return struct.pack('>I', len(data)) + tag + data + struct.pack('>I', zlib.crc32(tag+data))

def encode(data, width=WIDTH, height=HEIGHT):
    stride = width * 4
    if len(data) != stride * height:
        raise ValueError('incomplete pbuffer readback')
    rows = b''.join(b'\0' + data[i:i+stride] for i in range(0, len(data), stride))
    return (b'\x89PNG\r\n\x1a\n' +
            chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 6, 0, 0, 0)) +
            chunk(b'IDAT', zlib.compress(rows, 2)) + chunk(b'IEND', b''))

def collect(folder, *, compact=False):
    frames = []
    for path in sorted(Path(folder).glob('frame-*.rgba')):
        data = path.read_bytes()
        dest = path.with_suffix('.png')
        size = (1280,640) if len(data)==1280*640*4 else (1024,480) if len(data)==1024*480*4 else (WIDTH,HEIGHT)
        png=encode(data,*size)
        dest.write_bytes(png)
        if compact:
            # The transient scanout can be removed only if the saved PNG
            # decodes to its exact RGBA rows. Our encoder uses filter zero.
            saved=dest.read_bytes()
            stride=size[0]*4
            expected=b''.join(b'\0'+data[j:j+stride] for j in range(0,len(data),stride))
            if saved!=png or zlib.decompress(saved[41:-16])!=expected:
                raise ValueError('Failed to round-trip '+dest.name)
            path.unlink()
        frames.append(dict(**(regions(data) if size==(WIDTH,HEIGHT) else {}),width=size[0],height=size[1],path=dest.name, sha256=hashlib.sha256(data).hexdigest(),
                           uniform=data == data[:4]*(size[0]*size[1])))
    return frames


def publish(folder, previous):
    from shims import canbus
    canbus.poll(folder)
    newest = max(folder.glob('frame-*.rgba'), default=None)
    if newest is None:
        return previous
    stamp = (newest.name, newest.stat().st_mtime_ns)
    if stamp != previous:
        data = newest.read_bytes()
        size = (1280,640) if len(data)==1280*640*4 else (1024,480) if len(data)==1024*480*4 else (WIDTH,HEIGHT)
        if len(data) != size[0] * size[1] * 4:
            return previous
        temp = folder / '.live.tmp'
        temp.write_bytes(encode(data,*size))
        temp.replace(folder / 'live.png')
    return stamp


# SHA-256 of complete top-down RGBA captures inspected on Delphi P0867D.
# These are test expectations only. The renderer receives no reference pixels.
IMAGES_MENU = '8ced12c40fa595d6983570ec0667b876791df544879eefdfa682813b3e2c8d72'
NAV_MENU = '70826062a34aa87e48e7b197f818cd5f9e1fc27e50d3039678ef7deb1d2efcc5'
PLUS_PHONE_MENU = '502b3c637c34af40acd329384b9f11e65a1af06418479e42902712c27cc69f62'
FM_PRESETS = '4cfc375cf9790713a14c84ad13bc139416a0b81155bd873b7902fc59807cf7ad'
RADIO_START = '47c3e41c4de946dcff093baf25c21123204a4905b27bd8c7a0348fbca6a83804'


MENU_TILES={'plus':'1d39f188db49b6bc90258511dd2ae622acf364918ecb27b23e37abdc6a43cdb9',
           'nav':'88f1b0b8a75580a645453fc1ab70c39f097ee944ad47eed69d3157ddd116a788'}
FM_CONTROLS='693df6b676f3038a3f6360d8ddf920a48302370412392661851696163ca29872'


def verify(frames, calls, uart, variant='plus'):
    """Correlate guest UART byte offsets at swaps with key sends and ASL receipts."""
    import re
    offsets = {}
    for index, pos in re.findall(r'^frame \d+ capture (\d+) uart (\d+)$',calls,re.M):
        offsets[f'frame-{min(int(index),LIMIT):05d}.png'] = int(pos)
    # Use reviewed regions for variants with animated transitions. A one-unit
    # rounding difference in a single pixel changed a complete menu hash.
    def find(digest, low, high, region='', expected=''):
        return [f['path'] for f in frames if (f['sha256'] in (digest if isinstance(digest,tuple) else (digest,)) or (region and f.get(region)==expected))
                and low <= offsets.get(f['path'],-1) < high]
    radio = uart.find(b'RADIO-INPUT')
    back = uart.find(b'RETURN-INPUT')
    end = len(uart)+1
    menu = NAV_MENU if variant=='nav' else (IMAGES_MENU, PLUS_PHONE_MENU)
    initial = find(menu,0,radio if radio>=0 else end,'menu_tiles',MENU_TILES[variant])
    changed = find(RADIO_START,radio,back if back>=0 else end) if radio>=0 else []
    presets = find(FM_PRESETS,radio,back if back>=0 else end,'fm_controls',FM_CONTROLS) if radio>=0 else []
    changed = presets or changed
    restored = find(menu,back,end,'menu_tiles',MENU_TILES[variant]) if back>=0 else []
    def received(section, key):
        pattern = rb'AslTargetSystemKeyPanelHandling\] HK Received: KBD\[13\] KEY\['+key+rb'\] KST\[([01])\]'
        return re.findall(pattern,section)==[b'1',b'0']
    mid = uart[radio:back if back>=0 else end] if radio>=0 else b''
    tail = uart[back:] if back>=0 else b''
    pressed = b'RADIO-EXIT:0' in mid and received(mid,b'15')
    returned = b'RETURN-EXIT:0' in tail and received(tail,b'78')
    return dict(menu=initial, radio=changed, fm_presets=presets, restored=restored,
                radio_received=pressed, return_received=returned,
                menu_verified=bool(initial or restored),
                interaction_verified=bool(changed and ((initial and pressed) or
                                           (restored and returned and back>radio))),
                round_trip=bool(initial and changed and restored and pressed and returned),
                unsupported=sorted(set(re.findall(r'^unsupported (\w+)',calls,re.M))))


def regions(data):
    def digest(bands):
        return hashlib.sha256(b''.join(data[y*3200+x*4:y*3200+end*4]
                                      for x,end,first,last in bands
                                      for y in range(first,last))).hexdigest()
    # Animated highlights and status clocks are deliberately outside these bands.
    return dict(menu_tiles=digest([(20,780,190,252),(300,500,316,360)]),
                fm_controls=digest([(20,780,56,103),(8,792,429,476)]))


class Checkpoints:
    """Feed observed swaps back to labwait without deciding the final test."""
    def __init__(self, folder, temp, variant):
        self.folder, self.temp, self.variant = folder, temp, variant
        self.index = self.phase = 0

    def update(self, uart):
        if self.phase == 2:
            return
        while self.index <= LIMIT:
            path = self.folder / f'frame-{self.index:05d}.rgba'
            if not path.exists():
                return
            self.index += 1
            data = path.read_bytes()
            if len(data) != WIDTH * HEIGHT * 4:
                continue
            evidence = regions(data)
            if not self.phase and evidence['menu_tiles'] == MENU_TILES[self.variant]:
                (self.temp/'menu.ready').touch()
                self.phase = 1
            elif self.phase == 1 and b'RADIO-INPUT' in uart and evidence['fm_controls'] == FM_CONTROLS:
                (self.temp/'fm.ready').touch()
                self.phase = 2
                return
