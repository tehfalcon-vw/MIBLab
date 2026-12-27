"""Private 64 KiB working copy per PQ session, committed under the desktop profile lock."""
from pathlib import Path
import os
import stat
import tempfile

SIZE = 65536


def record(payload):
    # M30 nonvolatile record format, CRC-32/MPEG-2 stored little endian.
    crc = 0xffffffff
    for byte in payload:
        crc ^= byte << 24
        for _ in range(8):
            crc = ((crc << 1) ^ (0x04c11db7 if crc >> 31 else 0)) & 0xffffffff
    return payload + crc.to_bytes(4, "little")


def fresh():
    image = bytearray([255]) * SIZE
    # P0478T namespace 80000008, keys 1, 500 and 300. Guest-observed defaults.
    for offsets, value in [((0xc4, 0x99c4, 0xf344), b"\x1a"), ((0x3bfa,), b"\x16"), ((0x44f8,), bytes(4))]:
        data = record(value)
        for offset in offsets:
            image[offset:offset + len(data)] = data
    return bytes(image)


def read(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as f:
        if stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            data = f.read(SIZE + 1)
            if len(data) == SIZE:
                return data
    raise ValueError(f"Invalid PQ EEPROM {path}, expected {SIZE} bytes")


HWINFO = (0x80, 0x9980, 0xf300)


def provision_hwinfo(image):
    """Supply a VW NAR board description only on entirely blank replicas."""
    if len(image) != SIZE:
        raise ValueError("Expected a 64 KiB PQ EEPROM")
    # M30 descriptor 5, namespace 0x80000001 key 4. DeviceInfoLogic
    # decodes bits 16..23 as brand and bits 24..31 as market.
    if any(image[a:a+8] != b'\xff' * 8 for a in HWINFO):
        return image
    result = bytearray(image)
    data = record(bytes((0, 0, 1, 2)))
    for offset in HWINFO:
        result[offset:offset+8] = data
    return bytes(result)


def prepare(directory, profile, *, hwinfo=False):
    try:
        image = read(profile) if profile else fresh()
    except FileNotFoundError:
        image = fresh()
    if hwinfo:
        image = provision_hwinfo(image)
    with (directory / 'eeprom').open('xb') as f:
        os.fchmod(f.fileno(), 0o600)
        f.write(image)


def save(directory, profile):
    data = read(directory / 'eeprom')
    with tempfile.NamedTemporaryFile(dir=profile.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            f.close()
            os.replace(tmp, profile)
        finally:
            tmp.unlink(missing_ok=True)


def nar_tuner(marker):
    """Keep the profile's original band plan even on a diagnostic boot."""
    if not marker.exists():
        return False
    if marker.read_bytes() != b'NAR\n':
        raise ValueError(f'Invalid PQ tuner marker {marker}')
    return True


def native_audio():
    """Return the host board mode selected by the launcher."""
    return os.environ.get('MIBLAB_PQ_NATIVE_AUDIO') == '1'


def edma_enabled():
    """Only deliver completion interrupts when the audio devices are present."""
    return native_audio() and os.environ.get('MIBLAB_PQ_EDMA_IRQ') == '1'
