"""Drive an isolated K3345 session through the same input file as AppKit."""
from hashlib import sha256
from pathlib import Path
import time
from manual_input import send, touch
from .capture import encode

# Reviewed crops of the 1024x480 pbuffer. Avoid the changing status bar.
REGIONS = {
    'b9': (730, 180, 230, 149, 'ae8fae21b4049a24a326df41047bfb16a52ad9573492870efd8bcf5ef0830dde'),
    'drawer': (130, 80, 165, 45, '9d746f60e820e8480d282452c859824ddb0e543f685eb63b9f8bdf8a90ba5164'),
    'vehicle': (75, 92, 265, 140, 'aebbbc4c75f037e01dfba437bf2e1cb345ecf7fcacd96c18e957b05d4e5c6dc8'),
    'date': (75, 94, 160, 81, '387d6b62e0a444171d8d59c11185ece9ea4f86559fae87b6dc52d09605816013'),
    'lock': (75, 192, 615, 42, '7500db6c143e428a2a1c3e556f21f486049a41b4b7d4da158c9d55910d81da8a'),
    'checked': (75, 192, 615, 42, '2536b97668f0000f499186d18fc6f4794c0bfc7c2304691376845e841cb39fa6'),
    'sound': (75, 90, 525, 192, '40fb85e4e45283b47235c9e67c5a59953ae3d126e7416c312fac171a91afa849'),
    'bass0': (485, 130, 95, 62, '4af129f37dac87aeb810e771d74ef4c73ffebf51d018588db532e322d0cf84be'),
    'bass1': (485, 130, 95, 62, '01139c7b24e371e7edbfee120b35e790438c403eda3007c8196771ba3d67c0bf'),
    'fm': (73, 139, 141, 95, '2371f344c2163b94c4cf04044885419ba71081fcad96955e2500d1e394b451b5'),
    'selected': (70, 139, 268, 50, '3ada697196d1a692400d5bd5345e33397a5a9ff1d37a80fc1d19cbdede0032cb'),
    'presets': (75, 194, 262, 42, '491bf35c34c122462a5aeff5ea4201e43e93226ffeac8b65f8490fa5664b1bd4'),
}

REGIONS['vehicle_back'] = REGIONS['vehicle']

# Each command must produce its own fresh frame and its guest log event.
STEPS = [
    ('car', 'vehicle', b'AUDI-KEY 6'),
    ((150, 112), 'date', b'AUDI-KEY 16'),
    ('return', 'vehicle_back', b'AUDI-KEY 13'),
    ((190, 213), 'lock', b'AUDI-KEY 16'),
    ((672, 213), 'checked', b'AUDI-REQUEST setDoorLockingAutoLock'),
    ('sound', 'sound', b'AUDI-KEY 86'),
    ((166, 164), 'bass0', b'AUDI-KEY 16'),
    ('right', 'bass1', b'AUDI-SOUND Bass 1'),
    ('radio', 'fm', b'AUDI-KEY 15'),
    ((32, 236), 'drawer', b'AUDI-KEY 98'),
    ((180, 105), 'presets', b'AUDI-KEY 16'),
    ((182, 165), 'selected', b'AUDI-TUNED 95100 kHz'),
    ('menu', 'return', b'AUDI-KEY 78'),
]


def crop(data, name):
    x,y,w,h,expected = REGIONS[name]
    pixels = b''.join(data[(j*1024+x)*4:(j*1024+x+w)*4] for j in range(y,y+h))
    return sha256(pixels).hexdigest()


class Replay:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.index = -1
        self.since = time.monotonic()
        self.stamp = None
        self.offset = 0
        self.done = False
        self.evidence = {}

    def tick(self, uart):
        if self.done:
            return
        now = time.monotonic()
        if now-self.since > (140 if self.index < 0 else 25):
            print('Timed out waiting for', 'menu' if self.index<0 else STEPS[self.index][1], flush=True)
            self.done = True
            if (self.folder/'live.ready').exists() and not (self.folder/'key.txt').exists():
                send(self.folder, 'quit')
            return
        if self.index < 0:
            if not (self.folder/'menu.png').exists():
                return
        else:
            command, name, marker = STEPS[self.index]
            if marker not in uart[self.offset:]:
                return
            frame = max(self.folder.glob('frame-*.rgba'))
            if frame.stat().st_mtime_ns == self.stamp:
                return
            rgba = frame.read_bytes()
            if len(rgba)!=1024*480*4:
                return
            if name=='fm' and not (self.folder/'radio.png').exists():
                return
            if name=='return':
                if not (self.folder/'return.png').exists():
                    return
            elif crop(rgba,name)!=REGIONS[name][-1]:
                return
            if name == 'vehicle' and crop(rgba, 'b9') != REGIONS['b9'][-1]:
                return
            path = self.folder/('test-'+name+'.png')
            path.write_bytes(encode(rgba,1024,480))
            self.evidence[name] = dict(path=path.name, command=command, sha256=sha256(rgba).hexdigest())
            print('Verified',name,flush=True)
        time.sleep(.65)
        self.index += 1
        self.since = now
        self.offset = len(uart)
        self.stamp = max(self.folder.glob('frame-*.rgba')).stat().st_mtime_ns
        if self.index == len(STEPS):
            self.done = True
            send(self.folder, 'quit')
            return
        action = STEPS[self.index][0]
        if isinstance(action, str):
            send(self.folder,action)
        else:
            touch(self.folder,*action)
