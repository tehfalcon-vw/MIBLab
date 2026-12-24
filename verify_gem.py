"""Check two completed MIBLab sessions and their unmodified live.png captures."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import zlib

# Hash the rendered page heading separately from the changing selection and value.
PAGES = {
    (800, 480): ('413a43ff15', 410, 120, '2c80122-6', 'Backgroundscan'),
    (1024, 480): ('def695fe40', 510, 180, 'b-b0026', 'MainUnit DelayOnOff'),
    (1280, 640): ('7aa60f6c61', 510, 210, 'b-b0026', 'MainUnit DelayOnOff'),
}


def checkbox(path):
    png = path.read_bytes()
    size = struct.unpack('>II', png[16:24])
    if size not in PAGES or png[37:41] != b'IDAT':
        raise ValueError(f'Expected an original MIBLab frame in {path}')
    heading, x, y, key, name = PAGES[size]
    stride = size[0]*4 + 1
    pixels = zlib.decompress(png[41:])
    if len(pixels) != stride*size[1] or any(pixels[::stride]):
        raise ValueError(f'Unexpected frame encoding in {path}')
    title = b''.join(pixels[i*stride+793:i*stride+2721] for i in range(17,44))
    if hashlib.sha256(title).hexdigest()[:10] != heading:
        raise ValueError(f'Expected the {name} page in {path}')
    green = [pixels[row*stride+4*col+2] for row in range(y-4,y+5) for col in range(x-4,x+5)]
    if min(green) <= 200 and max(green) >= 80:
        raise ValueError(f'Ambiguous checkbox in {path}')
    return size, key, name, min(green) > 200


def verify(first, second):
    stages = [p/'baseline' if (p/'baseline').is_dir() else p for p in (first,second)]
    disks = [json.loads((p/'summary.json').read_text())['filesystem'] for p in stages]
    logs = [(p/'console.txt').read_bytes() for p in stages]
    if (stages[0].samefile(stages[1]) or disks[0]['path'] != disks[1]['path']
            or not disks[1]['resumed'] or not all(d['saved'] for d in disks)
            or not all(b'LABFS-CLOSED' in log for log in logs)):
        raise ValueError('Expected two clean boots sharing a saved QNX4 profile')
    before, after, restored = stages[0]/'before.png', stages[0]/'after.png', stages[1]/'restored.png'
    if after.read_bytes() == restored.read_bytes():
        raise ValueError('Capture the changed checkbox with focus and reboot without selecting it')
    frames = [checkbox(p) for p in (before, after, restored)]
    size, key, name, value = frames[1]
    if frames[0] != (size,key,name,not value) or frames[1] != frames[2]:
        raise ValueError('Expected a visible change that survives the second boot')
    for log, event in zip(logs, ('WRITE','RESTORE')):
        if f'GEM-{event} {key}={int(value)}'.encode() not in log:
            raise ValueError(f'Missing {event} for {name}')
    if b'GEM-WRITE ' in logs[1]:
        raise ValueError('Readback session must not edit GEM preferences')
    return f'{name} = {int(value)} verified on {disks[1]["path"]}'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('edit', type=Path)
    parser.add_argument('reboot', type=Path)
    args = parser.parse_args()
    print(verify(args.edit, args.reboot))
