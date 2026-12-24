"""Session-local desktop media bus. The guest receives no host paths."""
import json
from pathlib import Path
import struct
import time

from shims import removable, swdl


def media_script(base):
    # Exit codes are fixed by labkey. Never interpolate host input in a shell.
    script = 'lab_result=ERROR\ncase "$lab_op" in\n40) cp /tmp/miblab.coords /tmp/labmedia.native && lab_result=OK ;;\n'
    for i, slot in enumerate(swdl.SLOTS):
        address = base + (4+i)*removable.SIZE
        script += f'''{30+i}|{33+i})
    lab_opts=
    if test "$lab_op" = {33+i}; then lab_opts=,nodinit; fi
    devb-ram blk cache=512k,delwri=0 ram capacity={removable.SECTORS},address={address:#x}$lab_opts disk name={slot}lab &
    lab_{slot}=$!
    sleep 1
    if waitfor /dev/{slot}lab0t77 12 && mount -t qnx4 /dev/{slot}lab0t77 /mnt/{slot}; then
        lab_result=OK
    else
        kill "$lab_{slot}"
        lab_{slot}=
    fi ;;
{36+i})
    kill "$lab_{slot}"
    lab_{slot}=
    sleep 1
    lab_result=OK ;;
'''
    return (script+'esac\necho LABMEDIA-$lab_result-$lab_op\n').encode()


def publish(path, obj):
    tmp = path.with_suffix('.part')
    tmp.write_text(json.dumps(obj))
    tmp.replace(path)


def drive(slot, path):
    source = swdl.external_partition(path) if path.is_dir() else path
    if not path.is_dir() and (not path.is_file() or path.suffix.lower() not in ('.img','.raw')):
        raise ValueError('Choose a raw image or external partition')
    return {'driver':'raw','node-name':'card'+slot,'read-only':True,
            'file':{'driver':'host_device' if path.is_dir() else 'file','filename':str(source)}}


class Bus:
    def __init__(self, disk, cmd):
        self.disk = disk
        self.seq = 0
        self.pending = None
        self.initial = True
        self.ts = disk.platform == 'technisat'
        self.base = 0x10000000 if self.ts else 0x40000000
        self.ram = 'imxram' if self.ts else 'media.ram'
        if not self.ts:
            size = cmd[cmd.index('-m')+1]
            cmd[cmd.index('-M')+1] += ',memory-backend=hotram'
            cmd.extend(['-object', f'memory-backend-file,id=hotram,size={size}M,mem-path={self.ram},share=on',
                        '-device','qemu-xhci,id=hotusb'])
        for slot,path in swdl.blocks.items():
            args = self.reader(slot)
            cmd.extend(['-blockdev',json.dumps(drive(slot,path)), '-device',
                        args['driver']+','+','.join(k+'='+v for k,v in args.items() if k!='driver')])

    def reader(self, slot):
        i = swdl.SLOTS.index(slot)
        return dict(driver='usb-storage',id='reader'+slot,drive='card'+slot,
                    bus='usb-bus.'+str(i) if self.ts else 'hotusb.0')

    def unplug(self, slot):
        self.qmp('device_del', {'id':'reader'+slot})
        for _ in range(30):
            try:
                self.qmp('blockdev-del',{'node-name':'card'+slot})
                return
            except RuntimeError:
                time.sleep(.05)
        raise RuntimeError('Reader is still in use')

    def plug(self, slot, path):
        self.qmp('blockdev-add',drive(slot,path))
        try:
            self.qmp('device_add',self.reader(slot))
        except Exception:
            self.qmp('blockdev-del',{'node-name':'card'+slot})
            raise

    def change(self, request, folder, result):
        slot = request['slot']
        index = swdl.SLOTS.index(slot)
        mode = request['mode']
        if mode not in ('eject','package','device','write'):
            raise ValueError('Invalid media type')
        path = None if mode=='eject' else Path(request['path']).resolve(strict=True)
        old = removable.slots.get(slot)
        if slot in swdl.blocks and mode!='eject':
            raise ValueError('Eject the existing device first')
        if old or mode=='write':
            if old and mode!='eject' or mode=='write' and slot in swdl.media:
                raise ValueError('Eject this slot first')
            card = old or removable.Card(slot,path)
            try:
                offset = card.address(self.disk.address)-self.base
                if not old:
                    image = bytes(removable.SIZE)
                    if card.before:
                        with card.path.open('rb') as source:
                            image = source.read(removable.SIZE+1)
                        if len(image) != removable.SIZE or card.identity() != card.before:
                            raise ValueError('Removable disk changed while loading')
                    with (folder/self.ram).open('r+b') as ram:
                        ram.seek(offset)
                        ram.write(image)
                    yield bytes([(33 if card.before else 30)+index])
                    self.disk.cards.append(card)
                    removable.slots[slot] = card
                else:
                    yield bytes([36+index])
                    snapshot = result/(slot+'.recovery.qnx4')
                    with (folder/self.ram).open('rb') as ram:
                        ram.seek(offset)
                        snapshot.write_bytes(ram.read(removable.SIZE))
                    self.disk.cards.remove(card)
                    del removable.slots[slot]
                    try:
                        card.commit(snapshot)
                        snapshot.unlink()
                    except Exception as exc:
                        raise ValueError(f'Unmounted. Save failed. Recovery file {snapshot} ({exc})') from exc
            finally:
                if slot not in removable.slots:
                    card.close()
            return
        proposed = swdl.media.copy()
        proposed.pop(slot,None)
        if path:
            entry = swdl.inspect(path,request['variant'],device=mode=='device')
            if entry:
                proposed[slot] = entry
        native = swdl.inventory(proposed)
        if len(native)>65527:
            raise ValueError('Inventory exceeds live media buffer')
        if mode=='device':
            self.plug(slot,path)
        try:
            version = struct.pack('>I',self.seq)
            yield bytes([40])+version+native+version
        except BaseException:
            if mode=='device':
                self.unplug(slot)
            raise
        if slot in swdl.blocks:
            self.unplug(slot)
            del swdl.blocks[slot]
        if mode=='device':
            swdl.blocks[slot]=path
        swdl.media.clear()
        swdl.media.update(proposed)
        publish(result/'swdl.json',{k:v[1] for k,v in proposed.items()})
        publish(result/'swdl-blocks.json',{k:self.reader(k) for k in swdl.blocks})

    def poll(self, proc, folder, result, serial):
        if self.initial:
            self.initial = False
            publish(result/'swdl-blocks.json',{k:self.reader(k) for k in swdl.blocks})
            publish(result/'media-bus.json',dict(
                shim='labkey, /labfs/media.sh, SwdlPreview and QMP',
                reason='Provide live media events and QNX4 eject without the physical removable controllers',
                ram=self.ram, readers='USB storage, read-only', board=self.disk.platform))
        path = result/'media-request.json'
        packet = folder/'media.packet'
        if self.pending is None and not path.is_file():
            return
        self.qmp = lambda name,args: self.disk.command(proc,name,args)
        try:
            if self.pending is None:
                self.seq += 1
                self.req = {}
                try:
                    request = json.loads(path.read_text())
                    if not isinstance(request, dict):
                        raise ValueError('Expected media request')
                    self.req = request
                finally:
                    path.unlink(missing_ok=True)
                self.pending = self.change(self.req,folder,result)
                data = next(self.pending)
                self.start = len(serial)
                self.deadline = time.monotonic()+45
                self.op = data[0]
                tmp = folder/'media.part'
                tmp.write_bytes(data)
                tmp.replace(packet)
                return
            delta = serial[self.start:]
            if b'LABMEDIA-ERROR-' in delta:
                raise RuntimeError('QNX refused the media change. Check open files and the guest log.')
            if b'LABMEDIA-OK-'+str(self.op).encode() not in delta:
                if time.monotonic()<self.deadline:
                    return
                raise RuntimeError('No QNX media acknowledgement. Inspect the session log.')
            next(self.pending)
        except StopIteration:
            error = ''
        except Exception as exc:
            packet.unlink(missing_ok=True)
            if self.pending:
                self.pending.close()
            error = str(exc) or 'Media change failed'
        self.pending = None
        publish(result/'media-reply.json',dict(id=self.req.get('id',''),error=error,
                                               removed=error.startswith('Unmounted.')))
        print('Live media', self.seq, self.req.get('slot'), self.req.get('mode'),error or 'OK',flush=True)
