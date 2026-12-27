"""P0478T partition geometry recovered from the supplied 478 eMMC image."""
import struct
import subprocess
from pathlib import Path

PARTS = ((32, 7682016), (7682048, 2048), (7684096, 7520256))
SIZE = 1 << 33  # QEMU SD requires a power of two. Tail is unpartitioned.
LEGACY = 0x44000000
OLD_SIZE = 64 << 20
DEVICE = '/dev/hd0t177'
MOUNTS = ('/', '/tsd/etc/swap_keys', '/tsd/var')


def mounted(console):
    for index, path in enumerate(MOUNTS):
        device = DEVICE + (f'.{index}' if index else '')
        if f'{device} on {path} type qnx6'.encode() not in console:
            return False
    return True


def seed(parts=PARTS):
    mbr = bytearray(512)
    for i, (start, count) in enumerate(parts):
        mbr[450 + 16*i] = 177
        struct.pack_into('<II', mbr, 454 + 16*i, start, count)
    mbr[510:] = b'\x55\xaa'
    return bytes(mbr)


def validate(path, old=False):
    parts = ((2048, OLD_SIZE//512 - 2048),) if old else PARTS
    with path.open('rb') as f:
        if path.stat().st_size != (OLD_SIZE if old else SIZE) or f.read(512)[446:] != seed(parts)[446:]:
            raise ValueError(f'Invalid QNX6 partition table {path}. Refusing to reformat.')
        for start, sectors in parts:
            for offset in (start*512 + 8192, (start+sectors)*512 - 4096):
                f.seek(offset)
                sb = f.read(512)
                if sb[:4] != b'\x22\x11\x19\x68' or int.from_bytes(sb[48:52], 'little') not in (512,1024,2048,4096):
                    raise ValueError(f'Invalid QNX6 superblock at {offset} in {path}')


def _latest_superblock(stream, start, length):
    """Select the highest serial only when both COW headers are complete."""
    snapshots = []
    for offset in (8192, length - 4096):
        stream.seek(start + offset)
        sb = stream.read(512)
        if len(sb) != 512 or sb[:4] != b'\x22\x11\x19\x68':
            raise ValueError('Missing QNX6 data superblock')
        # QNX6 uses the MSB-first CRC over bytes 8..511 with a zero seed.
        crc = 0
        for byte in sb[8:]:
            crc ^= byte << 24
            for _ in range(8):
                crc = ((crc << 1) ^ (0x04c11db7 if crc >> 31 else 0)) & 0xffffffff
        if crc != int.from_bytes(sb[4:8], 'little'):
            raise ValueError('Unstable QNX6 data superblock')
        snapshots.append((int.from_bytes(sb[8:16], 'little'), offset, sb))
    return max(snapshots)


def _declaration(payload, size):
    """One length-prefixed ASL v1 structure with an intact gzip footer."""
    import zlib
    if not payload or not payload.startswith(b'\x0b\x16\x21\x2c'):
        return None
    stream = zlib.decompressobj(31)
    try:
        record = stream.decompress(payload[4:], size + 1)
    except zlib.error:
        return None
    if (not stream.eof or stream.unused_data or len(record) != size
            or struct.unpack_from('>IH', record) != (size - 4, 1)):
        return None
    return record


def radio_from_vault(data, *, nar=False):
    """Read one P0478T ASL profile's active AM/FM frequency in kHz."""
    import re
    # The outer file contains length-delimited records. Binary values can
    # themselves contain newlines or copies of other namespace/key pairs.
    header = re.compile(rb'(\d{1,10}) (\d{1,20}) (\d{1,9}) ')
    p = 0
    group = layout = None
    while p < len(data):
        match = header.match(data, p)
        if not match:
            return None
        ns, key, size = map(int, match.groups())
        p = match.end() + size
        if data[p:p+1] != b'\n':
            return None
        if (ns, key) == (0x80000064, 6402):
            if group is not None:
                return None
            group = data[match.end():p]
        elif (ns, key) == (5052, 0):
            if layout is not None:
                return None
            layout = data[match.end():p]
        p += 1
    # On the first save, the 6402 group can reach disk earlier than
    # AmFm's schema. J9 then reports "Invalid data for NS=5052, key=0"
    # on restart and discards the whole module, including the frequency.
    if (not layout or int.from_bytes(layout[:4], 'little') != len(layout) - 4
            or _declaration(layout[4:], 1110) is None):
        return None
    if not group or len(group) < 4:
        return None
    count = int.from_bytes(group[:4], 'little')
    p, payload, common = 4, None, None
    for _ in range(count):
        if p + 16 > len(group):
            return None
        ns, key, size = struct.unpack_from('<IQI', group, p)
        p += 16
        if (ns, key) == (5052, 0x101000000):
            if payload is not None:
                return None
            payload = group[p:p+size]
        elif (ns, key) == (5052, 0x1ff000000):
            if common is not None:
                return None
            common = group[p:p+size]
        p += size
    # The common record holds the band plan. Do not impose NAR ranges
    # on legacy profiles or on vehicles with explicit user coding.
    if p != len(group) or not common or len(common) != 32 or common[:4] != b'7BMX':
        return None
    if nar and struct.unpack_from('>II', common, 16) != (1, 1):
        return None
    record = _declaration(payload, 284)  # RadioAmFmSettingsSerializer
    if record is None:
        return None
    band = struct.unpack_from('>I', record, 18)[0]
    if band not in (0, 1):
        return None
    khz = struct.unpack_from('>I', record, 60 if band else 165)[0]
    low, high = (76000, 108000) if band else (530, 1710)
    return khz if low <= khz <= high else None


def saved_radio(path, *, nar=False):
    """Observe one stable QNX6 generation on the VM copy. Never mount or write it."""
    from formats import qnx6
    start, length = (n * 512 for n in PARTS[2])
    try:
        with path.open('rb', buffering=0) as stream:
            current = _latest_superblock(stream, start, length)
            files = list(qnx6(path, offset=start, length=length, superblock=current[1],
                               member='/persistence/.persistence.vault'))
            if len(files) != 1 or current != _latest_superblock(stream, start, length):
                return None
            return radio_from_vault(files[0][1], nar=nar)
    except (OSError, ValueError, IndexError, struct.error):
        return None


def configure(disk, cmd, folder):
    target = Path(folder)/'snapshot.raw'
    if disk.resume:
        # Clone into the private run directory, never attach the checkpoint.
        subprocess.run(['/bin/cp', '-c', disk.path, target], check=True)
    else:
        with target.open('xb') as f:
            f.write(seed())
            f.truncate(SIZE)
    target.chmod(0o600)
    cmd.extend(['-drive','if=none,id=pqemmc,format=raw,cache=writethrough,file=snapshot.raw',
                '-device','sd-card,drive=pqemmc'])
    if disk.legacy:
        source = str(disk.legacy.resolve()).replace(',', ',,')
        cmd.extend(['-device', f'loader,file={source},addr={LEGACY:#x},force-raw=on'])


def mount(disk):
    # The first QEMU SD card on sabrelite is wired to USDHC4.
    script = """/sbin/devb-sdmmc-mx6q_mibstd2 sdio addr=0x0219c000,irq=57,verbose=3,slog=1 blk cache=4M,auto=partition,noatime cam pnp,retries=3 sdmmc busno=0,bkops=on &
waitfor /dev/hd0t177.2 12 || exit 1
"""
    if not disk.resume:
        script += """for part in hd0t177 hd0t177.1 hd0t177.2; do
    /sbin/mkqnx6fs -q /dev/$part || exit 1
done
"""
    if disk.legacy:
        old = disk.legacy.suffix == '.qnx6'
        script += f"""devb-ram blk cache=512k ram capacity=131072,address={LEGACY:#x},nodinit disk name=legacy &
waitfor /dev/legacy0t{177 if old else 77} 10 || exit 1
mount -t {'qnx6' if old else 'qnx4'} -o ro /dev/legacy0t{177 if old else 77} /mnt/legacy || exit 1
"""
    if not disk.resume or disk.system_patch:
        script += """mount -t qnx6 -o creat,rw,sync=optional /dev/hd0t177 /mnt/pqroot || exit 1
"""
        if not disk.resume:
            script += """mkdir -p /mnt/pqroot/mnt /mnt/pqroot/tsd/etc/swap_keys /mnt/pqroot/tsd/var || exit 1
ln -s /tsd/var/miblab /mnt/pqroot/mnt/persist || exit 1
"""
            if disk.legacy and disk.legacy.suffix == '.qnx6':
                script += """for dir in tsd usr etc opt j9; do
    if test -d /mnt/legacy/$dir; then
        cp -Rp /mnt/legacy/$dir /mnt/pqroot/ || exit 1
    fi
done
"""
        if disk.system_patch:
            script += '/bin/ksh /labfs/system.sh || exit 1\n'
        script += 'umount /mnt/pqroot || exit 1\n'
    script += """/sbin/mount_root || exit 1
mount
test -L /mnt/persist || exit 1
mkdir -p /tsd/var/miblab /tsd/var/persistence /tsd/var/radio || exit 1
"""
    if disk.legacy:
        root = '/mnt/legacy' + ('/mnt/persist' if disk.legacy.suffix == '.qnx6' else '')
        script += f"""cp -Rp {root}/. /tsd/var/miblab/ || exit 1
for dir in persistence radio; do
    if test -d {root}/var/$dir; then
        cp -Rp {root}/var/$dir/. /tsd/var/$dir/ || exit 1
    fi
done
umount /mnt/legacy || exit 1
echo PQ-LEGACY-IMPORTED
"""
    return script
