"""An isolated firmware profile owns an entire virtual device, including its partition table."""
from shims import removable, pq_disk
import json
import os
from pathlib import Path
import re
import signal
import select
import struct
import time

# MMX RAM ends at 0xa0000000. K3345 app.img occupies 1466304 sectors after it.
ADDRESS = 0xd0000000
SECTORS = 131072
SIZE = SECTORS * 512


def validate(path):
    with path.open('rb') as f:
        mbr = f.read(512)
    if (path.stat().st_size != SIZE or mbr[510:] != b'\x55\xaa' or mbr[498] != 77
            or struct.unpack_from('<II', mbr, 502) != (1, SECTORS - 1)):
        raise ValueError(f'Invalid profile QNX4 disk {path}. Refusing to reformat.')


def payload(source, system=False):
    """Stage explicit files only. No host path is passed to the guest."""
    commands = [b'set -e']
    root_commands = [b'set -e']
    if source:
        root = Path(source)
        if root.is_symlink() or not root.is_dir():
            raise ValueError('Expected an installation directory')
        total = 0
        files = 0
        for p in sorted(root.rglob('*')):
            rel = p.relative_to(root)
            if (p.is_symlink() or (rel.parts[0] not in ('apps','startup.d','shutdown.d') and not (system and rel.parts[0]=='system'))
                    or not all(re.fullmatch('[A-Za-z0-9_][A-Za-z0-9_.+-]*', k) for k in rel.parts)):
                raise ValueError(f'Unsupported install path {rel}')
            target = commands
            dest = '/mnt/persist/' + str(rel)
            if system and rel.parts[0]=='system':
                if len(rel.parts) == 1 and p.is_dir():
                    continue
                if len(rel.parts) < 2 or rel.parts[1] not in ('tsd','usr','etc','opt','j9'):
                    raise ValueError(f'Unsupported system overlay path {rel}')
                if rel.parts[1:4] == ('tsd','etc','swap_keys'):
                    raise ValueError('The factory key partition is read-only')
                if rel.parts[1:3] == ('tsd','var'):
                    dest = '/' + '/'.join(rel.parts[1:])
                else:
                    target = root_commands
                    dest = '/mnt/pqroot/' + '/'.join(rel.parts[1:])
            if p.is_dir():
                target.append(f'mkdir -p {dest}'.encode())
                continue
            if not p.is_file():
                raise ValueError(f'Expected regular file {rel}')
            total += p.stat().st_size
            files += 1
            if total > SIZE or files > 1024:
                raise ValueError('Installation exceeds the profile disk or staging directory')
            stage = f'labfs/file{files}'
            yield stage, p.read_bytes(), ''
            mode = '755' if p.stat().st_mode & 0o111 else '644'
            target.extend([f'cp /{stage} {dest}'.encode(), f'chmod {mode} {dest}'.encode()])
        if not files:
            raise ValueError('Empty installation')
    if len(root_commands) > 1:
        yield 'labfs/system.sh', b'\n'.join(root_commands)+b'\n', ''
    yield 'labfs/install.sh', b'\n'.join(commands)+b'\n', ''


class Disk:
    def __init__(self, profile, source, platform='audi'):
        self.profile=profile
        self.platform=platform
        self.address={'harman':0xf6000000,'delphi':0x70000000,'technisat':0x48000000}.get(platform,ADDRESS)
        self.system = platform == 'technisat'
        self.format = 'QNX6' if self.system else 'QNX4'
        self.path = profile.path.with_suffix('.'+self.format.lower())
        old = profile.path.with_suffix('.qnx4')
        self.legacy = old if self.system and not self.path.exists() and old.exists() else None
        if self.legacy:
            validate(old)
        self.validate = pq_disk.validate if self.system else validate
        self.resume = self.path.exists()
        if self.system and self.resume and self.path.stat().st_size == pq_disk.OLD_SIZE:
            pq_disk.validate(self.path, old=True)
            self.legacy = self.path
            self.resume = False
        if self.resume:
            self.validate(self.path)
        self.files = tuple(payload(source, self.system))
        self.system_patch = any(n == 'labfs/system.sh' for n, _, _ in self.files)
        self.saved = False
        self.cards = list(removable.slots.values())
        self.qmp_ready = False
        self.media_bus = None

    def configure(self, cmd, folder=None):
        cmd.extend(['-qmp','stdio'])
        from shims import host_tools
        if host_tools.bundled:
            from shims.hotplug import Bus
            self.media_bus = Bus(self, cmd)
        for card in self.cards:
            if card.before:
                path = str(card.path).replace(',',',,')
                cmd.extend(['-device', f'loader,file={path},addr={card.address(self.address):#x},force-raw=on'])
        if self.system:
            pq_disk.configure(self, cmd, folder)
        elif self.resume:
            path = str(self.path.resolve()).replace(',',',,')
            cmd.extend(['-device', f'loader,file={path},addr={self.address:#x},force-raw=on'])

    def monitor(self, interactive):
        self.closing = self.requested = False
        self.previous = None
        if interactive:
            def request(signum, frame):
                if self.closing:
                    raise KeyboardInterrupt
                self.closing = True
            self.previous = signal.signal(signal.SIGINT, request)

    def poll_close(self, directory, deadline):
        if self.requested or not (self.closing or time.monotonic() > deadline - 40):
            return
        if (directory/'live.ready').exists() and not (directory/'key.txt').exists():
            from manual_input import send
            try:
                send(directory, 'quit')
                self.requested = True
            except FileExistsError:
                pass

    def finish(self, proc):
        if self.previous is not None:
            signal.signal(signal.SIGINT, self.previous)
        proc.stdin.close()
        proc.stdout.close()
        self.profile.close()
        if not self.saved:
            print(self.format+' not saved. Inspect console.txt for disk and hook errors.', flush=True)

    def report(self):
        return dict(path=str(self.path),resumed=self.resume,saved=self.saved)

    def files_vw(self):
        for n,b,l in self.files:
            if self.platform=='delphi' and n=='labfs/install.sh':
                b=b'\n'.join(line for line in b.splitlines() if not line.startswith(b'chmod '))+b'\n'
            yield n,b,l
        for n,b,l in self.scripts():
            if self.platform=='delphi' and n=='labfs/mount.sh':
                b=b.replace(b'waitfor /dev/persist0t77 5',b'sleep 1\nwaitfor /dev/persist0t77 12')
            if n=='labfs/close.sh':
                b=b.replace(b'kill $pspid\nsleep 1\n',b'')
                if self.platform=='delphi':
                    b=b.split(b'sync ||')[0]+b'/labfs/labclose || { echo LABFS-FAILED; exit 1; }\necho LABFS-CLOSED\n'
            yield n,b,l

    def scripts(self):
        opts = ',nodinit' if self.resume else ''
        mount = pq_disk.mount(self) if self.system else f"""devb-ram blk cache=512k,delwri=0 ram capacity={SECTORS},address={self.address:#x}{opts} disk name=persist &
waitfor /dev/persist0t77 5 || exit 1
mount -t qnx4 /dev/persist0t77 /mnt/persist || exit 1
"""
        mount += f"""mkdir -p /mnt/persist/var/fw /mnt/persist/apps /mnt/persist/startup.d /mnt/persist/shutdown.d || exit 1
{''.join(card.mount(self.address) for card in self.cards)}/bin/ksh /labfs/install.sh || exit 1
echo LABFS-MOUNTED
"""
        mount = mount.encode()
        failed = b'|| { echo LABFS-FAILED; exit 1; }'
        from shims.hotplug import media_script
        yield 'labfs/mount.sh', mount.replace(b'|| exit 1',failed), ''
        yield 'labfs/media.sh', media_script(self.address), ''
        yield 'labfs/hooks.sh', b"""for file in /mnt/persist/$1.d/*.sh; do
    test -f "$file" || continue
    echo LABFS-HOOK:$file
    /bin/ksh "$file" || { echo LABFS-ERROR:$file; exit 1; }
done
""", ''
        unmounts = ''.join(f'if test -n "$lab_{slot}"; then umount /mnt/{slot} || {{ echo LABFS-FAILED; exit 1; }}; fi\n'
                           for slot in ('sd1','sd2','usb'))
        yield 'labfs/close.sh', f"""/bin/ksh /labfs/hooks.sh shutdown || exit 1
kill $pspid
sleep 1
sync || {{ echo LABFS-FAILED; exit 1; }}
{unmounts}umount /mnt/persist || {{ echo LABFS-FAILED; exit 1; }}
echo LABFS-CLOSED
""".encode(), ''

    def poll_media(self, proc, folder, result, serial):
        if self.media_bus:
            self.media_bus.poll(proc, Path(folder), result, serial)

    def command(self, proc, command, arguments):
        # QMP is a private pipe. No monitor port or shared host directory.
        deadline = time.monotonic()+20
        def receive():
            while select.select([proc.stdout],[],[],max(0,deadline-time.monotonic()))[0]:
                line = proc.stdout.readline()
                if not line:
                    break
                msg = json.loads(line)
                if 'error' in msg:
                    raise RuntimeError(msg['error'])
                if 'event' not in msg:
                    return msg
            raise RuntimeError('QMP closed or timed out before checkpoint')
        if not self.qmp_ready:
            if 'QMP' not in receive():
                raise RuntimeError('Missing QMP greeting')
            proc.stdin.write(b'{"execute":"qmp_capabilities"}\n')
            proc.stdin.flush()
            receive()
            self.qmp_ready = True
        proc.stdin.write(json.dumps(dict(execute=command,arguments=arguments)).encode()+b'\n')
        proc.stdin.flush()
        return receive()['return']

    def checkpoint(self, proc, folder, capture=False, *, pause=None):
        target = folder/'snapshot.raw'
        if pause is None:
            self.command(proc, 'stop', {})
        else:
            pause(lambda operation: self.command(proc, operation, {}))
        commands=[]
        if not self.system:
            commands.append(('pmemsave',dict(val=self.address,size=SIZE,filename=target.name)))
        for card in self.cards:
            commands.append(('pmemsave',dict(val=card.address(self.address),size=removable.SIZE,filename=card.slot+'.raw')))
        if capture:
            commands.append(('pmemsave',dict(val=0x61000000,size=0x1000000,filename='capture.raw')))
        for command, args in commands:
            self.command(proc,command,args)
        self.validate(target)
        target.chmod(0o600)
        with target.open('rb') as stream:
            os.fsync(stream.fileno())
        if self.legacy == self.path:
            previous = self.path.with_suffix('.legacy.qnx6')
            if not previous.exists():
                os.link(self.path, previous)
        os.replace(target,self.path)
        for card in self.cards:
            card.commit(folder/(card.slot+'.raw'))
        self.saved = True
        print('Saved '+self.format,self.path,flush=True)


def vw_disk(platform, variant, name, install):
    if not name:
        return None
    from boot import WORK
    from shims.audi_state import Profile
    profile=Profile(WORK.parent/platform/'profiles'/variant,name)
    disk=Disk(profile,install,platform)
    print(disk.format,disk.path,'resume',disk.resume,flush=True)
    return disk
