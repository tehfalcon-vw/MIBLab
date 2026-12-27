"""Private profile and launch boundary for the native macOS application."""
import argparse
import fcntl
import os
from pathlib import Path
import re
import sys

from miblab import check_network

SYSTEMS = {
    'ts-plus': ('technisat-hmi','plus','technisat','plus'),
    'ts-nav': ('technisat-hmi','nav','technisat','nav'),
    'delphi-plus': ('boot','plus','delphi','plus'),
    'delphi-nav': ('boot','nav','delphi','nav'),
    'vw': ('harman','mmx','harman','P3659_2'),
    'audi': ('harman','audi','harman','K3345-50'),
}

def settings(folder, reset, coding, adaptation=None, menu=None, *, audi=False, pq=False):
    changes = dict(coding=coding, adaptation=adaptation, menu=menu)
    sizes = dict(coding=25, adaptation=52 if audi else 50, menu=60)
    for key,value in changes.items():
        if value not in (None,'stock') and (
                len(value)!=2*sizes[key] or not re.fullmatch('[0-9a-fA-F]+',value)):
            raise ValueError(f'{key} requires exactly {sizes[key]} bytes')
    # Hold the same lock as the disk adapter, even when a broken profile
    # needs to be reset. Never remove the lock inode.
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (folder/'desktop.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if reset:
            for ext in ('qnx4','qnx6','json','eeprom','tuner',*changes):
                (folder/('desktop.'+ext)).unlink(missing_ok=True)
        results = {}
        for key,value in changes.items():
            path = folder/('desktop.'+key)
            if value == 'stock':
                path.unlink(missing_ok=True)
            elif value is not None:
                tmp = folder/('desktop.'+key+'.new')
                tmp.write_bytes(bytes.fromhex(value))
                tmp.replace(path)
            if path.exists():
                data = path.read_bytes()
                if len(data) != sizes[key]:
                    raise ValueError(f'Invalid {key} file. Restore defaults.')
                results[key] = data
        if pq:
            from shims import pq_nv
            marker = folder/'desktop.tuner'
            # A change from the old EU scale to NAR makes ASL discard
            # the saved station. Mark new profiles under the same lock as
            # the disk, separately from user-supplied long coding.
            if pq_nv.edma_enabled() and not marker.exists() and not any(
                    marker.with_suffix(ext).exists()
                    for ext in ('.qnx6', '.qnx4', '.json', '.eeprom')):
                tmp = marker.with_suffix('.tuner.new')
                tmp.write_bytes(b'NAR\n')
                tmp.replace(marker)
            if not pq_nv.nar_tuner(marker):
                print('PQ legacy tuner', flush=True)
        return results

def configure_pq_audio(system):
    """Default to native audio in the two P0478T desktop sessions only."""
    if system in ('ts-nav', 'ts-plus'):
        os.environ.setdefault('MIBLAB_PQ_NATIVE_AUDIO', '1')
        os.environ.setdefault('MIBLAB_PQ_EDMA_IRQ', '1')


def main():
    check_network()
    os.umask(0o077)
    from boot import WORK
    from shims import swdl, removable, canbus, odis
    import cycle
    p=argparse.ArgumentParser()
    p.add_argument('system',choices=SYSTEMS)
    dataset=p.add_mutually_exclusive_group()
    dataset.add_argument('--odis',type=Path)
    dataset.add_argument('--clear-odis',action='store_true')
    p.add_argument('--coding')
    p.add_argument('--adaptation')
    p.add_argument('--menu')
    p.add_argument('--attach-media', action='append',choices=swdl.SLOTS,default=[])
    p.add_argument('--writable',action='append',choices=swdl.SLOTS,default=[])
    p.add_argument('--reset',action='store_true')
    for opt in (*swdl.SLOTS,'install'):
        p.add_argument('--'+opt,type=Path)
    args=p.parse_args()
    configure_pq_audio(args.system)
    action,variant,make,model=SYSTEMS[args.system]
    root=WORK.parent
    WORK.mkdir(parents=True,exist_ok=True)
    with (root/'desktop.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        swdl.records = settings(root/make/'profiles'/model,args.reset,args.coding,
                                args.adaptation,args.menu,audi=args.system=='audi',pq=make=='technisat')
        odis.configure(root/make/'profiles'/model,args.odis,args.reset or args.clear_odis)
        for key,data in swdl.records.items():
            print('Record',key,data.hex().upper(),flush=True)
        sys.argv=['cycle.py',action,variant,'--live','--profile','desktop']
        for opt in (*swdl.SLOTS,'install'):
            path=getattr(args,opt)
            if opt in args.writable: continue
            if path: sys.argv.extend(['--'+opt,str(path)])
        for slot in args.attach_media:
            sys.argv.extend(['--attach-media',slot])
        try:
            for slot in args.writable:
                if slot in args.attach_media or slot in removable.slots or not getattr(args,slot):
                    p.error('Select one writable folder per slot')
                removable.slots[slot] = removable.Card(slot,getattr(args,slot))
            return cycle.main()
        finally:
            if canbus.active:
                canbus.active.close()
                canbus.active = None
            for card in removable.slots.values():
                card.close()
            removable.slots.clear()

if __name__=='__main__':
    raise SystemExit(main())
