"""Read-only SWDL media projection for isolated live guests."""
from shims import host_tools, odis
from pathlib import Path, PurePosixPath
import json
import re
import subprocess

SLOTS = ('sd1', 'sd2', 'usb')
LIMIT = 4 << 20
records = {}
media = {}
blocks = {}
LEDGER = ('Project the startup inventory. The desktop media bus refreshes native SWDL over labkey, mounts devb-ram cards and manages read-only QMP readers at runtime. The SWDL DSI and removable '
          'controllers are absent. Add a read-only GEM source browser and the stock '
          'manual preference. No install action. Optional block devices are logged in swdl-blocks.json.')


NATIVE = ('SwdlPreview.class supplies missing DSISwdlSelection, DSISwdlDeviceInfo, '
          'DSISwdlProgress and DSISwdlLogging through isolated proxies. Only the initial and live '
          'media, releases and component names are returned. No installation delegate.')
VW = NATIVE + (' Bind AslTargetCarWorkshopDownload and publish SWDL domain 1698 '
               'after registration via TouchBridge service entry.')
STD = VW + (' With media, limit StartDomainsOperation domainTimeout to 5000 ms '
            'before MIBMain because missing car domains delay the workshop target.')
AUDI = NATIVE + (' AudiStartup starts HMISWDL, SMSWDL and AppSWDL on Engineering '
                 'entry, registers SwdlDSIManager and initializes unknown idle model 392 '
                 'because the missing controller leaves Update unavailable.')


def safe_path(name):
    p = PurePosixPath(name.replace('\\', '/'))
    if not p.parts or p.is_absolute() or '..' in p.parts or ':' in name:
        raise ValueError('Unsafe package path')
    return p


def index(source):
    """Return case-insensitive file sizes and original metainfo2 files."""
    sizes, manifests = {}, {}
    def add(name, size, read):
        key = str(safe_path(name)).casefold()
        if key in sizes:
            raise ValueError('Duplicate media entry ' + key)
        if len(sizes) >= 100000:
            raise ValueError('Too many entries. Select the package folder.')
        sizes[key] = size
        if key.split('/')[-1] == 'metainfo2.txt':
            if not 0 < size <= LIMIT or len(manifests) >= 32:
                raise ValueError('Invalid manifest size or count')
            data = read()
            if len(data) != size:
                raise ValueError('Manifest length mismatch')
            manifests[key] = data

    if source.is_dir():
        if source.resolve() in (Path('/'), Path.home(), Path('/Volumes')):
            raise ValueError('Select a single volume or package directory')
        for path in source.rglob('*'):
            if not path.is_symlink() and path.is_file():
                add(path.relative_to(source).as_posix(), path.stat().st_size, path.read_bytes)
    elif source.is_file():
        exe = host_tools.seven
        def run(*args):
            return subprocess.check_output([exe,*args],stdin=subprocess.DEVNULL,timeout=180)
        listing = run('l','-slt','-ba','--',source).decode()
        for block in listing.split('\n\n'):
            info = dict(line.split(' = ',1) for line in block.splitlines() if ' = ' in line)
            if not info.get('Size') or info.get('Folder') == '+' or info.get('Attributes','').startswith('D'):
                continue
            name = info['Path']
            add(name,int(info['Size']),lambda:run('x','-so','-spd','--',source,name))
    else:
        raise ValueError('Use a mounted volume, directory, archive or filesystem image')
    return sizes, manifests


def parse(data):
    sections = {}
    current = None
    for line in data.decode('utf-8-sig',errors='replace').splitlines():
        line = line.strip()
        if line.startswith('[') and line.endswith(']'):
            current = line[1:-1]
            sections[current] = {}
        elif current and '=' in line and not line.startswith(('#',';')):
            k,v = line.split('=',1)
            sections[current][k.strip().lower()] = v.strip().strip('"')
    return sections


def manifest_file(directory, name):
    """Resolve relative references in the package index, never on the host."""
    base = list(safe_path('/'.join(directory)).parts)
    ref = PurePosixPath(name.replace('\\', '/'))
    if ref.is_absolute() or ':' in name or not ref.parts or ref.name == '..':
        raise ValueError('Invalid manifest file reference')
    for segment in ref.parts:
        if segment == '..':
            if not base:
                raise ValueError('Manifest reference leaves the package')
            base.pop()
        else:
            base.append(segment)
    return PurePosixPath(*base)


def inspect(source, variant, *, device=False):
    try:
        sizes, manifests = index(source)
    except subprocess.CalledProcessError:
        # An unrecognized filesystem is still a valid raw QEMU device.
        if device and source.is_file():
            return None
        raise
    if device and not manifests:
        return None
    choices = []
    for path,data in manifests.items():
        sections = parse(data)
        common = sections.get('common',{})
        if not common.get('release'):
            continue
        if 'std2nav_nar_vw/' in path and variant == 'plus': continue
        if 'std2plus_nar_vw/' in path and variant == 'nav': continue
        choices.append((path,data,sections,common))
    if len(choices) != 1:
        raise ValueError('Select one package with a release in metainfo2.txt')
    path,data,sections,common = choices[0]
    files = []
    for section,fields in sections.items():
        name = fields.get('filename') or fields.get('source')
        if not name or 'filesize' not in fields: continue
        parts = section.split(chr(92))
        if parts[-1].lower().startswith("filter:"): parts.pop()
        if len(parts)<2: continue
        file = manifest_file(parts[:-1], name)
        entry = PurePosixPath(path).parent/file
        actual = sizes.get(str(entry).casefold())
        expected = int(fields['filesize'])
        files.append(dict(component=parts[0],file=str(file),version=fields.get('version',''),
                          expected=expected, actual=actual,
                          status='missing' if actual is None else 'ok' if actual==expected else 'size mismatch'))
    if not files:
        raise ValueError('No file records in manifest')
    return data, dict(manifest=path,release=common['release'],mu=common.get('muversion',''),
                      vendor=common.get('vendor',''),files=files)


def configure(args):
    media.clear()
    blocks.clear()
    for slot in args.attach_media:
        if not getattr(args,slot):
            raise ValueError('Specify the corresponding media path for '+slot)
        blocks[slot] = getattr(args,slot).resolve()
    for slot in SLOTS:
        path = getattr(args,slot)
        if path:
            entry = inspect(path.resolve(),args.variant,device=slot in blocks and host_tools.bundled)
            if entry:
                media[slot] = entry


def label(text):
    clean = re.sub('[^a-zA-Z0-9 ._()+:/-]', '_', text)[:58]
    return f'keyValue\nvalue String sys 0 0\nlabel "{clean}"\npoll 0\n\n'


def page(high):
    rows = []
    key = '30 1966081' if high else '0x01c100e7 503'
    text = ('screen swdl_lab Main\n\nchoice\nvalue per '+key+
            '\nlabel "User defined SWDL"\npoll 1000\n\n')
    text += label('MIBLab: read only - select media')
    for slot in SLOTS:
        text += f'screen {slot} swdl_lab\n\n'
        if slot not in media:
            text += label('No media')
            continue
        report = media[slot][1]
        files = report['files']
        good = sum(f['status']=='ok' for f in files)
        text += label(report['release'])+label(report['vendor']+' MU '+report['mu'])
        text += label(f'{good} of {len(files)} file sizes match')
        text += label('No installation - see swdl.json for file details')
        for component in sorted(set(f['component'] for f in files)):
            group = [f for f in files if f['component']==component]
            bad = sum(f['status']!='ok' for f in group)
            if len(rows) >= 512: raise ValueError('Too many media components')
            rows.append(f'{len(group)} files / {bad} issues')
            title = re.sub('[^a-zA-Z0-9._-]', '_', component)[:26]
            text += f'keyValue\nvalue String per 0x4c4142 {len(rows)}\nlabel "{title}"\npoll 1000\n\n'
    def utf(line):
        return len(line).to_bytes(2,'big') + line.encode('ascii')
    data = utf('1e-1e0001' if high else '1c100e7-1f7')
    data += len(rows).to_bytes(2,'big') + b''.join(map(utf,rows))
    return text.encode('ascii'),data


def inventory(media):
    def string(s):
        data=re.sub('[^a-zA-Z0-9 ._()+:/-]', '_',s)[:80].encode('ascii')
        return len(data).to_bytes(2,'big')+data
    native = bytearray([len(media)])
    for slot,(_,r) in media.items():
        native.append({'usb':3,'sd1':4,'sd2':5}[slot])
        native.extend(string(r['release']))
        devices=sorted(set(f['component'] for f in r['files']))
        native.extend(len(devices).to_bytes(2,'big'))
        for dev in devices: native.extend(string(dev))
    return bytes(native)


def guest(folder,high=False):
    yield 'labmedia/native',inventory(media),''
    yield from odis.guest()
    for key, value in records.items():
        yield 'labmedia/'+key,value,''
    esd,rows = page(high)
    yield folder+'/MIBLab_SWDL.esd',esd,''
    yield 'labmedia/rows',rows,''
    for slot,(raw,report) in media.items():
        yield 'labmedia/'+slot+'/metainfo2.txt',raw,''


def vehicle_ledger(prefix, audi=False):
    from shims import removable
    ledger = {}
    if audi:
        ledger[prefix+'AudiStartup.class / DSICarTimeUnitsLanguage'] = (
            'Supply missing regional clock defaults from coding byte 3 and ClockConfig daylight mode from ANP byte 14.')
    else:
        ledger[prefix+'DelphiVehicle.class / ASLSystemPropertyManager'] = (
            'Missing unit master, clock and WLAN equipment. Apply regional presets and date, time, DST, WLAN and SD availability.')
        ledger[prefix+'VwComfort.class / DSICarComfort'] = (
            'Supply absent mirror and wiper view options at targets 0x124f8d and 0x124f8f. Persist five local DSI setters.')
    for slot in removable.slots:
        ledger['devb-ram /dev/'+slot+'lab0t77'] = (
            'No physical card controller. Mount /mnt/'+slot+' as a separate 16 MiB writable QNX4 disk. Save by QMP after unmount.')
    if odis.memory:
        ledger['/labmedia/odis and namespace 52166966'] = (
            'Preserve local 5F parameter records across restarts. Supply visible and default languages on keys 201 and 202 because RCC parameter memory is absent.')
    ledger['shims.canbus / labkey'] = 'Optional USB CANable 2 input maps recognized steering-wheel commands to the missing key panel when can.enabled is present.'
    return ledger


def save(folder):
    odis.save(folder)
    if records:
        (folder/'diagnostic-overrides.json').write_text(json.dumps([
            dict(target='/labmedia/'+key, requested=data.hex().upper(),
                 reason='Supply a missing 5F record at guest startup. OEM interpretation applies.')
            for key,data in records.items()],indent=2))
    (folder/'swdl.json').write_text(json.dumps({k:v[1] for k,v in media.items()}, indent=2))


def external_partition(volume):
    """Only the exact mounted external data partition, never its whole parent."""
    import plistlib
    info = plistlib.loads(subprocess.check_output(
        ['/usr/sbin/diskutil','info','-plist',volume], timeout=10))
    node = info.get('DeviceNode','')
    if (info.get('Internal') is not False or info.get('WholeDisk') is not False
            or info.get('MountPoint') != str(volume) or not re.fullmatch('/dev/disk[0-9]+s[0-9]+',node)
            or info.get('BusProtocol') not in ('USB','Secure Digital','SD','SD Card')
            or volume.parent != Path('/Volumes')):
        raise ValueError('Select an external USB or SD partition mounted directly under /Volumes')
    return Path(node)


def block_args(slot, source, sabrelite):
    # QEMU SD cards require a writable, power-of-two device. Use a disposable
    # overlay for images only. Present physical cards as read-only USB readers.
    physical = source.is_dir()
    if physical:
        source = external_partition(source)
    elif source.suffix.lower() not in ('.img','.raw') or not source.is_file():
        raise ValueError('Block attachment requires a raw image or mounted external volume')
    size = 0 if physical else source.stat().st_size
    sd = slot != 'usb' and size > 0 and not size & (size-1)
    device = 'sd-card' if sd else 'usb-storage'
    drive = 'lab'+slot
    options = 'snapshot=on' if sd else 'readonly=on'
    args = ['-drive',f'if=none,id={drive},format=raw,{options},file='+str(source).replace(',',',,')]
    if not sabrelite:
        args += ['-device',('sdhci-pci' if sd else 'qemu-xhci')+',id='+drive+'bus']
    args += ['-device',device+',drive='+drive]
    return args


def attach(cmd, result, sabrelite=False):
    if host_tools.bundled and '-qmp' in cmd:
        return  # Desktop USB readers are managed by the live media bus.
    audit = {}
    for slot,source in blocks.items():
        args = block_args(slot,source,sabrelite)
        audit[slot] = dict(device=args[-1], protection='temporary overlay' if 'snapshot=on' in args[1] else 'read only')
        cmd.extend(args)
    if audit:
        (result/'swdl-blocks.json').write_text(json.dumps(audit,indent=2))


def preview(system, slot, source, device=False):
    from desktop import SYSTEMS
    variant = SYSTEMS[system][1]
    if device:
        block_args(slot, source, system.startswith('ts-'))
    entry = inspect(source, variant, device=device)
    if entry is None:
        return 'Read-only device. No SWDL package was detected. File access depends on the guest drivers.'
    _, report = entry
    files = report['files']
    components = sorted(set(f['component'] for f in files))
    matches = sum(f['status'] == 'ok' for f in files)
    return (f"{report['release']}\n" + ', '.join(components[:12]) +
            f"\n{matches} of {len(files)} listed file sizes match. "
            "This check does not verify compatibility or signatures.")


if __name__ == '__main__':
    import sys
    from miblab import check_network
    check_network()
    system, slot, path, mode = sys.argv[1:]
    try:
        print(preview(system, slot, Path(path).resolve(), mode == 'device'))
    except (ValueError, OSError, subprocess.SubprocessError, KeyError) as exc:
        print(str(exc)[:300])
        sys.exit(1)
