"""Read Screen's top-down BMP exports from the fresh linear capture disk."""
import struct
import hashlib

SIZE = 800 * 480 * 4
HEADER = struct.pack('<2sIIIIiiHHII', b'BM', SIZE+138, 0, 138, 124,
                     800, -480, 1, 32, 3, SIZE)


def extract(raw, directory):
    """Accept only three intact, sector-aligned, consecutive Delphi buffers."""
    step = (SIZE+138+511) & ~511
    start = raw.find(HEADER)
    if start < 0 or start % 512 or start + step*2 + SIZE+138 > len(raw):
        return []
    offsets = [start+i*step for i in range(3)]
    if not all(raw.startswith(HEADER, i) for i in offsets):
        return []
    frames = []
    for index, offset in enumerate(offsets, 1):
        bmp = raw[offset:offset+138+SIZE]
        pixels = bmp[138:]
        name = f'root-{index}.bmp'
        (directory/name).write_bytes(bmp)
        frames.append(dict(file=name, sha256=hashlib.sha256(bmp).hexdigest(),
                           uniform=pixels == pixels[:4]*(SIZE//4),
                           all_zero=not any(pixels)))
    return frames


def startup(text):
    """Keep early 'waiting' messages distinct from unresolved dependencies."""
    import re
    connected = set(re.findall(r'DSICpp instance (DSI[A-Z0-9_]+) connected\.', text))
    ready = set(re.findall(r'DomainManager\.startDomain ([A-Z_]+), FULLY_OPERABLE', text))
    # A domain may already be running when the launcher subscribes.
    ready.update(re.findall(r'DomainManager\.setNotification ([A-Z_]+): FULLY_OPERABLE', text))
    waits = re.findall(r'DomainManager ([A-Z_]+) is still waiting for interface: (DSI[A-Z0-9_]+)', text)
    return dict(ready=sorted(ready), connected=sorted(connected),
                power_states=re.findall(r'Update Power State: (POWERSTATE_[A-Z_]+?)(?=JDSI|[^A-Z_]|$)',text),
                stages=re.findall(r'<cp = ScreenAreaStage> <content = ([^>]+)>',text),
                pending_queues=sorted(set(re.findall(r'Queue (\w+) not found, added to pending list',text))),
                startup_errors=text.count('A startup error occurs!'),
                outstanding=sorted({n for domain,n in waits if domain not in ready and n not in connected}),
                timed_out=sorted(set(re.findall(r'DOMAINID_STARTUP_DOMAIN_([A-Z_]+)\]',text))),
                adapter_warning='Could not retrieve DSI adaptor factory' in text,
                image_spi_loaded='libImageSPI.so' in text,
                image_loader_failed='SAL_Connect(28, 0) failed' in text,
                first_screen_timeout='First Screen was not shown in time' in text,
                graphics_libraries=sorted(set(re.findall(r'lib(?:jsr231\w*|EGL|GLES\w*)\.so',text))))
