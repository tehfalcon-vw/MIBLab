"""Add missing P0478T car artwork to the disposable guest skin only."""
import struct
import zlib

ROOT = 'tsd/hmi/Resources/skin0/'
MAP = ROOT + 'imageidmap.res'
MCF = ROOT + 'images.mcf'
DEFAULT = '0200000000/CarImages/Car/'


def index(data):
    count, = struct.unpack_from('<I', data, 24)
    cursor = 28
    keys = []
    for _ in range(count):
        tag, size = struct.unpack_from('<II', data, cursor)
        if tag or not 0 < size <= 1024:
            raise ValueError('Unknown skin key')
        cursor += 8
        keys.append(data[cursor:cursor+2*size].decode('utf-16le'))
        cursor += 2*size
    if keys != sorted(set(keys)) or struct.unpack_from('<II', data, cursor) != (5, count):
        raise ValueError('Unexpected skin index')
    return dict(zip(keys, struct.unpack('<%dI' % count, data[cursor+8:])))


def encode(header, entries):
    keys = sorted(entries)
    buf = bytearray(header)
    buf.extend(struct.pack('<I', len(keys)))
    for key in keys:
        raw = key.encode('utf-16le')
        buf.extend(struct.pack('<II', 0, len(raw)//2))
        buf.extend(raw)
    buf.extend(struct.pack('<II', 5, len(keys)))
    buf.extend(struct.pack('<%dI' % len(keys), *(entries[key] for key in keys)))
    return bytes(buf)


def u32(n):
    return struct.pack('<I', n)


def checked(data):
    return data + u32(zlib.crc32(data))


def table(data):
    count, = struct.unpack_from('<I', data, 48)
    end = 52 + count*16
    if (data[:8] != b'\x89MCF\r\n\x1a\n' or data[20:24] != b'TOC ' or
            data[32:40] != u32(count*16)*2 or checked(data[20:44]) != data[20:48] or
            checked(data[48:end]) != data[48:end+4]):
        raise ValueError('Invalid skin table')
    cursor = end + 4
    for i in range(count):
        kind, key, start, size = struct.unpack_from('<4sIII', data, 52+16*i)
        if (kind != b'IMG ' or key != i+1 or start != cursor or size < 40 or
                start+size > len(data) or data[start:start+8] != kind+u32(key)):
            raise ValueError('Unexpected image record')
        yield start, size
        cursor += size
    if cursor != len(data):
        raise ValueError('Unexpected trailing image data')


def merge(local, donor):
    if local[MAP][:24] != donor[MAP][:24]:
        raise ValueError('Incompatible VW image maps')
    entries = index(local[MAP])
    other = index(donor[MAP])
    source = donor[MCF]
    offsets = list(table(source))
    stock = local[MCF]
    images = list(table(stock))
    extra = bytearray()
    added = {}
    for key, old in other.items():
        if key in entries or not key.startswith(DEFAULT) or not key.endswith('.png'):
            continue
        if not 1 <= old <= len(offsets):
            raise ValueError('Missing donor image')
        if old not in added:
            start, size = offsets[old-1]
            record = source[start:start+size]
            new = len(images) + 1
            added[old] = new
            # Remap only the container ID. Retain the compressed pixels and their CRC.
            extra.extend(checked(b'IMG '+u32(new)+record[8:24]))
            extra.extend(record[28:])
            images.append((0, size))
        entries[key] = added[old]
    if DEFAULT+'Bordcomputer/Car.png' not in entries:
        raise ValueError('Missing VW vehicle computer artwork')
    toc = bytearray(u32(len(images)))
    cursor = 56 + len(images)*16
    for i, (_, size) in enumerate(images, 1):
        toc.extend(struct.pack('<4sIII', b'IMG ', i, cursor, size))
        cursor += size
    length = u32(len(images)*16)
    header = checked(stock[20:32] + length*2 + stock[40:44])
    return {MAP: encode(local[MAP][:24], entries),
            MCF: stock[:20]+header+checked(toc)+stock[images[0][0]:]+extra}


def overlay(variant, hmi):
    from miblab import members
    from storage import container
    def resources(path, prefix):
        return {ROOT+n[len(prefix):]: b for n,b,_ in members(path)
                if n in (prefix+'images.mcf', prefix+'imageidmap.res')}
    donor = container(variant, optional=True)
    if donor is None:
        print('Vehicle artwork unavailable. Add the local P0867D package for the VW car images.')
        return {}
    return merge(resources(hmi, '/tsd/tmp/hmi/Resources/skin0/'),
                 resources(donor, '/extbin/apps.tmp/hmi/Resources/skin0/'))
