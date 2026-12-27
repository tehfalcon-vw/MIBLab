"""Offline boot and reversible binary-safe, fixed-size guest overlay tests."""
import argparse
import os
import json
from pathlib import Path
import re
import struct
import tempfile

import boot
from miblab import check_network
from shims.profile import LAUNCHER,RUNTIME

ROOT=Path(__file__).resolve().parent
CORE=('EasyLinkMgr','ECD','SystemManager','procman','screen-cda','SysServices','PersistenceManager','PersistenceServices',
      'DisplayManagement','CarServices','InfotainmentRecorder','AudioManager',
      'PictureServices','ImageLoader','TunerManager','TunerManager_SDARS','MediaHandler','MediaServer','j9')

def write(path,obj):
    path.write_text(json.dumps(obj,indent=2)+'\n')

def load_patch(name):
    if not re.fullmatch('[a-zA-Z0-9_-]+',name):
        raise ValueError('Use a patch name, not a path')
    path=ROOT/'patches'/(name+'.json')
    if path.is_symlink():
        raise ValueError('No symbolic patch links')
    spec=json.loads(path.read_text())
    if set(spec)!={'target','before','after','observe','baseline','patched'} or not all(
            isinstance(v,str) and v and not any(c in v for c in '\0\r\n') for v in spec.values()):
        raise ValueError('Invalid patch manifest')
    if not spec['target'].startswith(('/extbin/apps/hmi/','/extbin/apps/cfg/')) or '..' in spec['target'].split('/'):
        raise ValueError('Target must be an application resource')
    if (len(spec['before'].encode())!=len(spec['after'].encode()) or spec['before']==spec['after']
            or spec['baseline']==spec['patched']):
        raise ValueError('Use distinct equal-length edits and distinct observations')
    return spec

def extent(image,name):
    start=struct.unpack_from('<I',image,32)[0]
    total,end,pos=struct.unpack_from('<III',image,start+8)
    if image[start:start+7]!=b'imagefs' or not 0<pos<end<=total<=len(image)-start:
        raise ValueError('Not a lab IFS')
    found=[]
    while pos+4<=end:
        entry=start+pos
        size=struct.unpack_from('<H',image,entry)[0]
        if not size: break
        if size<24 or pos+size>end: raise ValueError('Invalid entry')
        mode=struct.unpack_from('<I',image,entry+8)[0]
        if mode&0o170000==0o100000 and image[entry+32:entry+size].split(b'\0')[0]==name.encode():
            off,length=struct.unpack_from('<II',image,entry+24)
            if off<end or off+length>total: raise ValueError('Invalid data extent')
            found.append((start+off,start+off+length))
        pos+=size
    if len(found)!=1: raise ValueError('Expected one regular file: '+name)
    return found[0]

def apply(image,spec,directory,enabled):
    name=spec['target'][1:]
    if name==LAUNCHER: name=RUNTIME
    first,last=extent(image,name)
    body=bytes(image[first:last])
    old,new=(spec[k].encode() for k in ('before','after'))
    if body.count(old)!=1 or len(old)!=len(new): raise ValueError('Ambiguous or missing preimage')
    at=first+body.index(old)
    if enabled: image[at:at+len(old)]=new
    write(directory/'overlay.json',dict(enabled=enabled,manifest=spec,effective_target='/'+name,
          before_sha256=boot.digest(body),after_sha256=boot.digest(image[first:last]),offset=at-first))

def processes(text):
    rows={}
    for pid,path in re.findall(r'^\s*(\d+)\s+([^\s]+)',text,re.M):
        name=path.rsplit('/',1)[-1]
        if name in CORE: rows[name]=pid
    return rows

def verify(text,spec,enabled):
    start,_,end=text.partition('FINAL-PROCESSES')
    a=processes(start.partition('SNAPSHOT')[2])
    b=processes(end.partition('FINAL-END')[0])
    failed=[n for n in CORE if not a.get(n) or a[n]!=b.get(n)]
    faults=[s for s in ('HMI Not Responding','EV_APP_TERMINATED','Memory fault','ldd:FATAL',
                        'Unable to access "/ffs/etc/rc"','cannot create /media/','Kernel Panic','SIGBUS','SIGSEGV','Bus error','AUDIO-EXIT:',
                        'Unable to properly identify any flash devices') if s in text]
    after_key=text.partition('MENU-INPUT')[2].partition('RADIO-INPUT')[0].partition('LIVE-INPUT')[0].partition('FINAL-PROCESSES')[0]
    key_events=re.findall(r'AslTargetSystemKeyPanelHandling\] HK Received: KBD\[13\] KEY\[78\] KST\[([01])\]',after_key)
    status=dict(menu_events=key_events,menu_received=key_events==['1','0'],first=a,last=b,missing_or_changed=failed,boot_faults=faults,
                menu_command_returned_zero='MENU-EXIT:0' in text,
                persistence_mounted='/dev/hd2t77 on /persistence type qnx4' in text)
    if spec:
        want=spec['patched' if enabled else 'baseline']
        values=re.findall('^'+re.escape(spec['observe'])+'([^\n]+)$',text,re.M)
        status.update(expected=want,observed=values,verified=values==[want])
    return status

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=['boot','cycle','technisat','technisat-hmi','harman','technisat-cycle','harman-cycle'])
    parser.add_argument('variant',choices=['plus','nav','rcc','mmx','audi'])
    parser.add_argument('--patch')
    parser.add_argument('--gl', action='store_true', help='Capture HMI GLES swaps with local ANGLE SwiftShader')
    parser.add_argument('--live',action='store_true',help='Interactive GL boot with local key and touch input')
    parser.add_argument('--window',action='store_true',help='Show the live HMI with mouse and key controls in AppKit')
    parser.add_argument('--check-services',action='store_true',help='Check Audi settings and presets in a disposable guest')
    profiles=parser.add_mutually_exclusive_group()
    profiles.add_argument('--profile',help='Named VW filesystem profile, separate per firmware and variant')
    profiles.add_argument('--audi-profile',help='Named local K3345 settings profile (default for interactive boots: default)')
    profiles.add_argument('--fresh',action='store_true',help='Run without reading or saving a profile')
    parser.add_argument('--install',type=Path,help='Install apps/ and hooks into the profile, plus system/ on Technisat QNX6')
    import subprocess as swdl_process
    from shims import swdl
    for slot in swdl.SLOTS:
        parser.add_argument('--'+slot,type=Path,help='Read-only SWDL volume, image or package archive')
    parser.add_argument('--attach-media',action='append',choices=swdl.SLOTS,default=[],
                        help='Also expose this entire volume or image to QEMU with source writes disabled')
    args=parser.parse_args()
    if args.attach_media or any(getattr(args,k) for k in swdl.SLOTS):
        if not (args.live or args.window) or args.check_services:
            parser.error('SWDL media requires --window or --live')
        check_network()
        try:
            swdl.configure(args)
        except (OSError,ValueError,swdl_process.SubprocessError) as e:
            parser.error(str(e))
    supported=(args.action=='harman' and args.variant in ('audi','mmx') or args.action in ('boot','technisat-hmi'))
    if (args.install or args.profile is not None or args.fresh or args.audi_profile is not None) and (not supported or args.check_services):
        parser.error('Profiles require an HMI boot without --check-services')
    if args.audi_profile is not None and args.variant!='audi':
        parser.error('Use --profile for VW')
    if args.audi_profile=='' or args.profile=='':
        parser.error('Empty profile name')
    profile_name=args.audi_profile or args.profile
    if profile_name:
        args.gl=True
    if supported and not args.fresh and not args.check_services and not args.patch and (args.live or args.window):
        profile_name=profile_name or 'default'
    if args.install and not profile_name:
        parser.error('--install requires a named profile or interactive boot')
    if args.check_services:
        if (args.action,args.variant)!=('harman','audi') or args.window or args.live:
            parser.error('Use harman audi --check-services without manual input')
        args.live=True
    if args.variant=='audi' and args.action!='harman':
        parser.error('Use harman audi for the Audi MMI')
    if args.window:
        args.live=True
        os.environ['MIBLAB_WINDOW']='1'
    if args.live:
        if args.action=='technisat-hmi':
            os.environ.update(MIBLAB_TS_GL='1',MIBLAB_PLATFORM='TechniSat · VW P0478T · '+args.variant.title())
        elif args.action=='harman' and args.variant in ('mmx','audi'):
            os.environ.update(MIBLAB_MMX_GL='1',MIBLAB_PLATFORM='Harman · Audi K3345 · MMX' if args.variant=='audi' else 'Harman · VW P3659_2 · MMX')
        elif args.action!='boot':
            parser.error('--live requires boot plus/nav, technisat-hmi plus/nav or harman mmx/audi')
        else:
            os.environ['MIBLAB_PLATFORM']='Delphi · VW P0867D · '+args.variant.title()
        args.gl=True
        os.environ['MIBLAB_LIVE']='1'
    if args.gl:
        if args.action in ('technisat-hmi','technisat-cycle'): os.environ['MIBLAB_TS_GL']='1'
        elif args.action in ('harman','harman-cycle') and args.variant in ('mmx','audi'): os.environ['MIBLAB_MMX_GL']='1'
        elif args.action not in ('boot','cycle'):
            parser.error('--gl requires an HMI boot or Delphi cycle')
        else:
            os.environ.update(MIBLAB_GL='1',MIBLAB_DELPHI_UI='1')
    if args.action in ('technisat-cycle','harman-cycle'):
        platform=args.action.split('-')[0]
        if args.variant not in (('mmx',) if platform=='harman' else ('plus','nav')):
            parser.error('Use technisat-cycle plus/nav or harman-cycle mmx')
        check_network()
        from platform_cycle import run
        return run(platform,args.variant,args.patch)
    if args.action=='harman':
        if args.variant not in ('rcc','mmx','audi') or args.patch: parser.error('Use harman rcc, harman mmx or harman audi')
        from harman import probe
        return probe(args.variant,check_services=args.check_services, profile_name=profile_name,install=args.install)
    if args.variant not in ('plus','nav'): parser.error('Use plus or nav')
    if args.action in ('technisat','technisat-hmi'):
        if args.patch: parser.error('Technisat probe does not support overlays')
        from technisat import probe
        if args.action=='technisat-hmi': return probe(args.variant,hmi_mode=True,profile_name=profile_name,install=args.install)
        return probe(args.variant)
    check_network()
    cycle=args.action=='cycle'
    name=args.patch or ('jdsi-pool' if cycle else None)
    spec=load_patch(name) if name else None
    boot.WORK.mkdir(parents=True,exist_ok=True)
    folder=Path(tempfile.mkdtemp(dir=boot.WORK,prefix=args.variant+'-'+args.action+'-'))
    print('Evidence',folder,flush=True)
    prepared={} if cycle else None
    runs=[]
    for stage in (['baseline','patched','reset'] if cycle else ['patched' if spec else 'baseline']):
        directory=folder/stage
        directory.mkdir()
        enabled=stage=='patched'
        def overlay(image,result):
            apply(image,spec,result,enabled)
        viewer=None
        if args.window:
            from shims.gl import live
            viewer=live.viewer(directory,'Delphi')
        try:
            rc=boot.boot(args.variant,'hmi',display=True,overlay=overlay if spec else None,
                         result=directory,prepared=prepared,profile_name=profile_name,install=args.install)
        finally:
            if viewer is not None: live.stop(viewer)

        summary=json.loads((directory/'summary.json').read_text())
        status=verify((directory/'console.txt').read_text(),spec,enabled)
        services=summary['services']
        status.update(ready=services['ready'],timed_out=services['timed_out'],
                      power_states=services['power_states'],stages=services['stages'],
                      first_screen_timeout=services['first_screen_timeout'],
                      pending_queues=services['pending_queues'],
                      services_checked={'ROOT','EARLY_APPS','AUDIO','TUNER','MEDIA'}.issubset(services['ready']) and
                          {'DSIAMFMTUNER','DSISDARSTUNER'}.issubset(services['connected']) and
                          'POWERSTATE_ON' in services['power_states'])
        status.update(stage=stage,boot_checks=rc==0,stock=summary['original_sha256'],
                      image=summary['guest_sha256'],shims=boot.digest((directory/'shims.json').read_bytes()),
                      ui_verified=summary['display']['hmi_rendering_verified'])
        status['visual']=summary.get('visual',{})
        runs.append(status)
        write(folder/'cycle.json',dict(runs=runs,complete=False))
    passed=all(r['boot_checks'] and not r['missing_or_changed'] and not r['boot_faults']
               and r['persistence_mounted'] and r['services_checked'] and r['menu_received'] and r['menu_command_returned_zero'] and r.get('verified',True) for r in runs)
    if cycle:
        passed &= (runs[0]['image']==runs[2]['image']!=runs[1]['image'] and
                   len({r['stock'] for r in runs})==len({r['shims'] for r in runs})==1)
    interactive=all(r['visual'].get('interaction_verified',False) for r in runs)
    automated=args.gl and not args.live
    if automated:
        passed &= interactive and all(r['visual']['round_trip'] and r['visual']['fm_presets']
                                       and not r['visual']['unsupported'] for r in runs)
    scope='boot, patch logs and menu to FM to menu' if automated else 'boot and application logs'
    write(folder/'cycle.json',dict(runs=runs,complete=True,checks_passed=passed,scope=scope,
        ui_verified=all(r["ui_verified"] for r in runs),interaction_verified=interactive))
    if cycle:
        from review import render
        print('Review',render(folder))
    print(scope,passed,'Evidence',folder,flush=True)
    return int(not passed)

if __name__=='__main__':
    raise SystemExit(main())
