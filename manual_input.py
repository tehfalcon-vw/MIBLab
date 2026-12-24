"""Send a key or framebuffer gesture to a local MIBLab --live guest."""
import argparse
import os
from pathlib import Path
import tempfile

# OEM keysim's normal press-and-release codes. Exclude rotary and power.
KEYS = {
    'radio': '1', 'media': '2', 'phone': '3', 'voice': '4',
    'nav': '5', 'traffic': '6', 'car': '7', 'menu': '8',
    'ok': '9', 'nw': '9', 'sw': '10', 'ne': '11', 'se': '12',
    'left': '13', 'right': '14', 'return': '15', 'setup': '16',
    'mute': '19', 'sound': '20', 'service': '21', 'gem': '22', 'quit': 'quit',
}


def send(directory, key):
    """Atomically publish one key without overwriting an unconsumed request."""
    key = key.lower()
    code = KEYS.get(key, key)
    if code not in KEYS.values():
        raise ValueError('Unknown key. Choose ' + ', '.join(KEYS))
    return publish(directory, code)


def touch(directory, x, y, end_x=None, end_y=None, *, hold=False):
    if end_x is None and end_y is None:
        end_x, end_y = x, y
    coords = (x, y, end_x, end_y)
    if any(type(v) is not int or not 0 <= v < bound
           for v, bound in zip(coords, (1280, 640, 1280, 640))):
        raise ValueError('Invalid gesture coordinates')
    if hold and (x,y) != (end_x,end_y):
        raise ValueError('A hold must be stationary')
    return publish(directory, ('H' if hold else 'T') + ''.join(f'{v:04d}' for v in coords))


def publish(directory, code):
    folders = [directory, directory/'baseline', directory/'patched']
    ready = [p for p in folders if (p/'live.ready').is_file()]
    if len(ready) != 1:
        raise ValueError('Expected one active stage. Wait for live.ready in the --live evidence directory.')
    folder = ready[0]
    pid = int((folder/'live.ready').read_text(encoding='ascii'))
    if pid <= 1 or (folder/'summary.json').exists():
        raise ValueError('Live session has ended.')
    if code.startswith(('T','H')):
        import struct
        with (folder/'live.png').open('rb') as frame:
            header = frame.read(24)
        width, height = struct.unpack('>II', header[16:24])
        if any(int(code[i:i+4]) >= size for i, size in zip((1,5,9,13), (width,height)*2)):
            raise ValueError('Gesture outside framebuffer')
    os.kill(pid, 0)  # Check that QEMU is still alive without sending a signal.
    with tempfile.NamedTemporaryFile(dir=folder, prefix='.key-', mode='w') as tmp:
        tmp.write(code + '\n')
        tmp.flush()
        try:
            os.link(tmp.name, folder/'key.txt')
        except FileExistsError:
            raise ValueError('A key is pending. Wait for the guest to consume it.') from None
    return folder


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('evidence', type=Path, help='Directory printed by scripts/lab boot plus --live')
    parser.add_argument('key', help=', '.join(KEYS))
    parser.add_argument('coordinates', type=int, nargs='*', help='tap X Y, hold X Y or drag X Y END_X END_Y')
    args = parser.parse_args()
    try:
        if args.key in ('tap', 'hold', 'drag'):
            if len(args.coordinates) != (4 if args.key == 'drag' else 2):
                parser.error('Expected tap X Y, hold X Y or drag X Y END_X END_Y')
            folder = touch(args.evidence, *args.coordinates, hold=args.key=='hold')
        else:
            if args.coordinates:
                parser.error('Unexpected coordinates')
            folder = send(args.evidence, args.key)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(f'Queued {args.key} in {folder}')


if __name__ == '__main__':
    main()
