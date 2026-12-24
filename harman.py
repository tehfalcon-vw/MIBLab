"""Isolated P3659_2 RCC and MMX2 runtime probes."""
from shims import host_tools
from pathlib import Path
import hashlib
import os
import re
import signal
import struct
import time
import subprocess as sp
import tempfile
from boot import QEMU,WORK,HERE,compile_plugin,digest
from miblab import check_network
from cycle import write
from shims import harman as profile

PARTS={
    'audi':('MMX2/mifs-stage1/50/default/mifs-stage1.img','4144e0a79b1712fa22a338344a990f93c151a1380dc2161ac736ef2930a3b51d'),
    'rcc':('RCC/ifs-root/21/default/ifs-root.ifs','196cd38d47b427efe27a6afcc7f2fe40f825509f0f4ea7f415630a302a3b6f95'),
    'mmx':('MMX2/mifs-stage1/50/default/mifs-stage1.img','a4a04498036f326734a82e1ca419f3f3651b242bccd506be3a90f2664b0a8aa4')
}


MMX_PARTS={
    'stage':('MMX2/mifs-stage2/50/default/mifs-stage2.img','c03d6b285a9366f9628e2f4ed69b3905361cebb28d7f87e8ac4c05511eba94bc'),
    'app':('MMX2/app/50/default/app.img','d7649e2efdc32b14da3ed960936bc77fa1a0d04a06e01c53e0f558ecbe4ef805'),
    'efs':('MMX2/efs-sys/50/default/efs-system.img','80112576b71654718a5258b2455d7c4b362fbce8785269af360eaf8807779f54')
}


AUDI_RELEASE='(A4-A5-Q5-Q7) MHI2_US_AUG22_K3347_MU1439'
AUDI_PARTS={
    'stage':(MMX_PARTS['stage'][0],'60f85cdd8e6bd6c49ead2d1bf992c45f954f9f439f6842ad52aaedd009ff9764'),
    'app':(MMX_PARTS['app'][0],'30707245e4c66e5aa4b475b1cee4345661a0df6a887bb431aae33724b0d71fa2'),
    'efs':(MMX_PARTS['efs'][0],'c8cab60552c80fe119ea10a18fc736e4d97d3079db4f58a7acbeb530d643086e'),
}


def runtime(cache,src,release):
    audi=release==AUDI_RELEASE
    parts={}
    for key,(member,expected) in (AUDI_PARTS if audi else MMX_PARTS).items():
        legacy=cache.parent/('audi' if audi else 'MHI2_US_VWG1')/Path(member).name
        path=legacy if legacy.is_file() else cache/expected
        parts[key]=path
    if not src.is_file() and not all(path.is_file() for path in parts.values()):
        return {}
    for key,path in parts.items():
        member,expected=(AUDI_PARTS if audi else MMX_PARTS)[key]
        if not path.is_file():
            with tempfile.TemporaryDirectory(dir=cache) as tmp:
                output=Path(tmp)/'stock'
                with output.open('wb') as f:
                    sp.run([host_tools.seven,'x','-so',src,release+'/'+member],stdout=f,check=True)
                with output.open('rb') as f:
                    if hashlib.file_digest(f,'sha256').hexdigest()!=expected:
                        raise ValueError('Unexpected Harman '+member)
                output.replace(path)
        else:
            with path.open('rb') as f:
                if hashlib.file_digest(f,'sha256').hexdigest()!=expected:
                    raise ValueError('Changed cache for '+member)
    return parts


# Reviewed stable regions from the rendered P3659_2 menu and FM presets.
# The host compares pixels after guest swaps. No reference images enter QEMU.
MENU='c6959ed8dd9fb7f73e80af371d4aae67568502c9ab19f6db14c6ae9c0ad3c068'
RADIO='a4096298daa1fc72802d995d2014de3c8d2280b71ac7bed4fdb88e2beb4130c0'


# Reviewed G22 Radio carousel and FM artwork, excluding the moving clock.
AUDI_REGIONS={
    'menu':(89,88,661,194,'9bca57afc43f4987baae1c4dd1634deea7fb85746bff20bc5750e3cdcdfeb1b3'),
    'radio':(785,148,183,185,'b3be0002570fa9c62b3fb38e3442d753678649d5d3b4db6c2f3f9bfd7f4381a0'),
}


# Same stable rectangles inspected in the live fr_CA interfaces.
VW_MENU_METAL='00e26f7a8eb3d40156776c81cac6322482ff4268cfd6f3f7caa88c585852fa09'
VW_MENU_FR='22d48060f704a493137caee58091b19ec7b28d942d059366d6603e10860efe45'
# Same G22 menu region verified visually on Apple's Metal renderer.
AUDI_MENU_METAL='ba2c3a0c6a776a4f7880cce1cb775075fbb328a2fbbdd7debce2b70104fb88c3'
AUDI_MENU_FR='cb186cb0c835ef2db59e1b314a176961fffc06db204700b09b3899543021ad2d'


def visual_sample(result, uart, previous, proof, audi=False):
    from shims.gl.capture import encode
    frame=max(result.glob('frame-*.rgba'),default=None)
    if frame is None:
        return previous
    stamp=(frame.name,frame.stat().st_mtime_ns)
    if stamp==previous:
        return previous
    data=frame.read_bytes()
    width,height=(1024,480) if audi else (1280,640)
    if len(data)!=width*height*4:
        return previous
    if audi:
        key=re.findall(rb'AUDI-KEY (\d{1,3}?)(?=\d{2}:\d{2}:|\D|$)',uart)
        if key[-1:]==[b'78']:
            name='return' if 'radio' in proof else 'menu'
        elif key[-1:] in ([b'15'],[b'16']) and 'menu' in proof:
            name='radio'
        else:
            return stamp
        x,y,w,h,expected=AUDI_REGIONS['menu' if name=='return' else name]
        region=digest(b''.join(data[(j*width+x)*4:(j*width+x+w)*4] for j in range(y,y+h)))
        if region!=expected and not (name in ('menu','return') and region in (AUDI_MENU_FR,AUDI_MENU_METAL)):
            return stamp
    else:
        key=re.findall(rb'MMX-KEY-(\d+?)(?=!|\r|\n|\d{2}:\d{2}:)',uart)
        region=digest(data[78*5120:536*5120])
        if region in (MENU,VW_MENU_FR,VW_MENU_METAL) and key[-1:]==[b'78']:
            name='return' if 'radio' in proof else 'menu'
        elif region==RADIO and key[-1:]==[b'15'] and 'menu' in proof:
            name='radio'
        else:
            return stamp
    if name not in proof:
        dest=result/(name+'.png')
        dest.write_bytes(encode(data,width,height))
        proof[name]=dict(path=dest.name,sha256=digest(data),region=region,keys=[int(x) for x in key])
        print('Captured',dest,flush=True)
    return stamp


def probe(part, *, result=None, overlay=None, check_services=False, profile_name=None, install=None):
    check_network()
    cache=WORK.parent/'harman'
    cache.mkdir(parents=True,exist_ok=True,mode=0o700)
    if result is None:
        result=Path(tempfile.mkdtemp(dir=cache,prefix=part+'-'))
    else:
        result=Path(result).resolve()
        if not result.is_dir() or any(result.iterdir()):
            raise ValueError('Harman evidence requires an empty directory')
    print('Evidence',result,flush=True)
    release='MHI2_US_VWG13_P3659_2'
    archive=release+' MU1126.7z'
    audi=part=='audi'
    if audi:
        release=AUDI_RELEASE
        archive='MHI2_US_AUG22_K3347_MU1439 (A4-A5-Q5-Q7).7z'
    src=HERE/'firmware'/archive
    if not src.exists(): src=host_tools.firmware(archive)
    member,expected=PARTS[part]
    path=cache/expected
    stock=path.read_bytes() if path.is_file() else sp.check_output(
        [host_tools.seven,'x','-so',src,release+'/'+member])
    if digest(stock)!=expected: raise ValueError('Unexpected Harman member')
    if not path.exists(): path.write_bytes(stock)
    rcc=part=='rcc'
    parts={} if rcc or os.getenv('MIBLAB_MMX_MINIMAL')=='1' else runtime(cache,src,release)
    graphics=not rcc and os.getenv('MIBLAB_MMX_GL')=='1'
    disk=None
    state=None
    if part=='mmx' and profile_name:
        from shims.audi_disk import vw_disk
        disk=vw_disk('harman','P3659_2',profile_name,install)
    if audi and profile_name:
        if not parts: raise ValueError('Audi filesystem needs the full runtime')
        from shims.audi_state import Profile
        from shims.audi_disk import Disk
        state=Profile(cache/'profiles'/'K3345-50',profile_name)
        disk=Disk(state,install)
        print('Audi profile',state.path,'QNX4',disk.path,'resume',disk.resume,flush=True)
    replay=None
    manual=False
    proof={}
    previous=None
    if overlay is not None and not parts:
        raise ValueError('Harman launcher patches require a full MMX runtime')
    if graphics and not parts:
        raise ValueError('Harman graphics requires a full MMX runtime')
    if rcc:
        base,entry=0x81000000,0x81000840
        image=profile.prepare(stock)
        status,ledger=profile.STATUS,profile.CHANGES
    else:
        base,entry=0x80a00800,0x80a06ad0 if audi else 0x80a06b48
        status,ledger=profile.MMX_STATUS,profile.MMX_CHANGES.copy()
        if parts:
            libraries=()
            if graphics:
                from shims import gl
                from shims.gl.capture import collect
                from shims.gl import live
                manual=live.enabled()
                with tempfile.TemporaryDirectory(dir=result) as directory:
                    libraries=tuple(gl.external(Path(directory),'audi' if audi else 'harman'))
                    libraries+=(profile.window_library(Path(directory),audi),)
                    libraries+=(profile.startup_bridge(Path(directory),audi),)
                    libraries+=tuple(live.guest(audi=audi))
                if audi:
                    from shims.audi_state import Profile
                    if state is None: state=Profile(cache)
                    libraries+=(state.library(),)

                if manual and not audi:
                    ledger['MmxStartup / ComfortViewOptionServiceImpl, HsmTargetCarMirror, HsmTargetCarWipers']='Supply five missing mirror and wiper ECU options, route DSICarComfort commands to OEM callbacks and save flags to /mnt/persist/var/fw/vwcomfort.dat.'
                    ledger['/labgl/MmxStartup.class and TouchBridge.class']='Hold MENU through DSIKeyPanel for Service mode. Supply missing post-startup and test mode flags 1681 and 1701 on request to open Testmode.'
                    ledger['/labgl/GemStore.class']='Route selected GEM EngineeringInfoService integer preferences to /mnt/persist/var/fw/gem because the remote DSI providers are missing. Use volatile memory without a profile. Forward other requests to the original provider.'
                    ledger['/labgl/TouchBridge.class']='Send framebuffer coordinates via labkey and /tmp/miblab.coords to GestureEventDispatcher because there is no physical touchscreen. The original HMI handles hit testing.'
                    ledger['/labgl/labkey and manual.sh']='Route local physical button commands through /tmp/miblab.key to the MMX keypanel handler'
                if not libraries:
                    raise ValueError('No Harman GL shims')
                if not audi:
                    ledger.update(profile.MMX_GL_CHANGES)
            image=profile.mmx(stock,parts['stage'].read_bytes(),parts['efs'].read_bytes(),
                              parts['app'],libraries,overlay=overlay,audi=audi,disk=disk)
            if overlay is not None and not graphics:
                ledger['/lab/lsd.sh']='Use a disposable launcher copy for the test overlay, leaving app.img read-only'
            ledger.update(profile.MMX_FULL_CHANGES)
        else:
            print('MMX shell and timer only. Runtime disabled or stage-two inputs missing.')
            image=profile.mmx(stock,audi=audi)
    if audi:
        ledger=profile.audi_ledger(bool(parts),graphics,manual)
    if manual:
        from shims import swdl
        swdl.save(result)
        ledger.update(swdl.vehicle_ledger('/labgl/',audi))
        ledger['/labgl/SwdlPreview.class']=swdl.AUDI if audi else swdl.VW
        ledger['/labgl/GemStore.class, lsd.sh, /labeng and /labmedia']=swdl.LEDGER+' Use an in-memory copy of stock GEM definitions because app.img is read-only.'
    if disk:
        ledger['devb-ram /dev/persist0t77']='Back /mnt/persist with a per-profile 64 MiB QNX4 device at the reserved profile address. Load with nodinit on reuse and checkpoint after unmount.'
        ledger['/labfs']='Install explicitly supplied apps, run startup and shutdown hooks, stop persistenceTNG, sync and unmount before QMP saves the device.'
        ledger['persistence.json PersistenceA.backends.rcc and mapping']='Use local SQLite on the persistent QNX4 disk in place of the unavailable RCC.'
    write(result/'shims.json',ledger)
    with tempfile.TemporaryDirectory(dir=result) as tmp:
        folder=Path(tmp)
        if graphics:
            gl.plugin(folder,'audi' if audi else 'harman')
        else:
            compile_plugin(folder,rcc=rcc,mmx=not rcc,audi=audi)
        (folder/'image').write_bytes(image)
        (folder/'rom.bin').write_bytes(struct.pack('<8I',*([0xeafffffe]*2+[0xe1b0f00e]+[0xeafffffe]*5)))
        cmd=[QEMU,'-M','virt,secure=on,virtualization=on,gic-version=2','-m','2048' if rcc else '3072',
             '-cpu','cortex-a15' if rcc else 'cortex-a15,cntfrq=6500000','-smp','1','-accel','tcg','-nodefaults','-no-user-config','-no-reboot',
             '-display','none','-nic','none','-monitor','none','-serial','none','-plugin',str((folder/'uart.dylib').resolve()),
             '-device',f'loader,file=image,addr={base:#x},force-raw=on','-device',f'loader,addr={entry:#x},cpu-num=0',
             '-bios','rom.bin','-d','in_asm','-dfilter',f'{base:#x}+0x23000,0xfe000000+0x1000000',
             '-D',str(result/'trace.log')]
        if host_tools.bundled and manual and not rcc:
            cmd[cmd.index('-dfilter')+1]='0xfe085000+0x1000' if audi else '0xfe055000+0x1000'
        if parts:
            app=str(parts['app'].resolve()).replace(',',',,')
            cmd+=['-device',f'loader,file={app},addr=0xa0000000,force-raw=on']
        for addr,val in status.items():
            cmd+=['-device',f'loader,addr={addr:#x},data={val:#x},data-len=4']
        if disk: disk.configure(cmd)
        if manual: swdl.attach(cmd,result)
        if check_services:
            if not (audi and manual):
                raise ValueError('Service replay requires the Audi live bridge')
            from shims.gl.audi_check import Replay, STEPS
            replay=Replay(result)
        check_network()
        with (result/'qemu.log').open('wb') as log:
            proc=sp.Popen(cmd,cwd=tmp,stdin=sp.PIPE if disk else sp.DEVNULL,stdout=sp.PIPE if disk else log,stderr=log,bufsize=0,start_new_session=bool(disk))
            closing=False
            requested=False
            previous_handler=None
            def request_close(signum, frame):
                nonlocal closing
                if closing:
                    raise KeyboardInterrupt
                closing=True
            try:
                if disk and manual:
                    previous_handler=signal.signal(signal.SIGINT,request_close)
                deadline=time.monotonic()+(230 if replay else (float("inf") if host_tools.bundled else 1800) if manual else 300 if graphics else 160 if parts else 10)
                started=time.monotonic()
                while proc.poll() is None and time.monotonic()<deadline:
                    if host_tools.session_expired(result,started): break
                    if disk and manual and not requested and (closing or time.monotonic()>deadline-25):
                        if (result/'live.ready').exists() and not (result/'key.txt').exists():
                            from manual_input import send
                            try:
                                send(result,'quit')
                                requested=True
                                deadline=min(deadline,time.monotonic()+90)
                            except FileExistsError:
                                pass
                    time.sleep(.1)
                    uart=folder/'uart.log'
                    serial=uart.read_bytes() if uart.exists() else b''
                    if disk and manual: disk.poll_media(proc,folder,result,serial)
                    if graphics:
                        if state: state.tick(serial)
                        live.tick(result)
                        previous=visual_sample(result,serial,previous,proof,audi)
                        if replay: replay.tick(serial)
                    if b'MIBLAB-END' in serial:
                        if disk and b'LABFS-CLOSED' in serial:
                            disk.checkpoint(proc,folder)
                        break
                    if disk and (b'LABFS-ERROR:' in serial or b'LABFS-FAILED' in serial): break
            finally:
                if previous_handler is not None:
                    signal.signal(signal.SIGINT,previous_handler)
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait()
                if disk:
                    proc.stdin.close()
                    proc.stdout.close()
                    if not disk.saved:
                        print('QNX4 not saved. Check console.txt for mount, hook or unmount errors.',flush=True)
        if state:
            state.tick((folder/'uart.log').read_bytes())
            state.close()
        (folder/'mmio.log').rename(result/'mmio.log')
        (folder/'uart.log').rename(result/'console.txt')
    text=(result/'console.txt').read_text(errors='replace')
    checks=dict(shell='PD KSH' in text and 'MIBLAB-END' in text,
                kernel='1 procnto-j5-instr' in text if rcc else (b'0xfe085a60:' if audi else b'0xfe055a58:') in (result/'trace.log').read_bytes(),
                no_fault=not any(x in text for x in ('SIGBUS','SIGSEGV','[handleProcessExited]', 'Bus error','Memory fault','Shutdown[','Abort was called in process','Unhandled exception','Type=GPF')))
    details={}
    if not rcc:
        checks.update(timer='TIMER:0' in text)
    if parts:
        child=re.search(r'CHILD:(\d+)',text)
        services=re.search(r'SERVICES:(\d+(?::\d+){6})',text)
        checks.update(services=bool(services and 'LIVE:'+services[1] in text),
                      power=('[SM] proxy to OOC alive' in text and
                             bool(re.search(r'ESO_OOC_DsiPowerManage[^\n]*state OPERATIONAL',text))),
                      service_manager='[SM] STATE = SYSTEM_UP_AND_RUNNING' in text,
                      dsi_startup='[SM] start DSIStartup' in text and 'startDomain(1 ' in text,
                      volatile_storage='RAM:MIBLAB' in text and '/dev/persist0t77 on /mnt/persist/var/fw type qnx4' in text,
                      persistence=('persistence: DSIPersistence connected:' in text and
                                   '/mnt/persist/var/fw/persistence.sqlite' in text and
                                   'ASIPersistence (inst-id=1) TIMEOUT ON CONNECTION' not in text),
                      j9='IBM J9 2.3 QNX arm-32' in text and 'VERSION:0' in text,
                      app_mounted='/dev/hd0 on /mnt/app type qnx6' in text,
                      managed='Starting managed bundles' in text,
                      j9_samples=bool(child and 'FIRST-J9:'+child[1] in text and
                                      'FINAL-J9:'+child[1] in text),
                      no_main_failure=not any(s in text for s in ('ldd:FATAL','UnsatisfiedLinkError','Exception in thread "MAIN_THREAD"','Aborting.')))
        if disk:
            checks.pop('volatile_storage')
            checks.update(qnx4='/dev/persist0t77 on /mnt/persist type qnx4' in text,checkpoint=disk.saved)
            details['filesystem']=dict(path=str(disk.path),resumed=disk.resume,saved=disk.saved)
        if audi and graphics:
            checks.update(managed='StartupManager: Framework startup completed!' in text and
                                  'HMI_AU_MIB2_H_NAR_G22_C6_190300' in text,
                          dsi_startup='[SM] start DSIStartup' in text and
                                      'initDSI( de.esolutions.fw.dsi.startup.DSIStartupProvider@' in text)
        details.update(stock_members=AUDI_PARTS if audi else MMX_PARTS,service_pids=dict(zip(
                         ('broker','traceserver','servicemgr','persistence','mqueue','i2cioc','ooc'),
                         services[1].split(':'))) if services else {},
                     ioc_timeouts=text.count('IOC data timeout'),
                     child=child[1] if child else None,
                     first_screen_timeout='First Screen was not shown in time' in text,
                     domain_timeouts=sorted(set(re.findall(r'DOMAINID_STARTUP_DOMAIN_([A-Z_]+)',text))),
                     dsi_timeouts=sorted(set(re.findall(r'interfaceName=org\.dsi\.ifc\.\w+\.(DSI\w+)',text))),
                     unavailable_dsi=sorted(set(re.findall(r'DSI service instance is not available: org\.dsi\.ifc\.\w+\.(DSI\w+)\[',text))),
                     startup_halted='Startup seemingly halted' in text)
    if graphics:
        checks.update(bridge='MMX-POWER-ON' in text and 'MMX-CONTEXT-' in text and 'MMX-BRIDGE-FAIL' not in text,
                      menu='menu' in proof)
        if audi:
            checks['bridge']='AUDI-POWER-ON' in text and 'AUDI-BRIDGE-FAIL' not in text
            checks.update(clock='AUDI-CLOCK-READY' in text and 'AUDI-TIME-VIS 0 clamp=true' in text,
                          ignition='AUDI-CLAMP-15' in text,vehicle='AUDI-VEHICLE-READY' in text,
                          tone='AUDI-TONE-READY' in text and 'AUDI-AUDIO-AVAILABLE' in text,
                          tuner='AUDI-TUNER' in text,adapters='AUDI-SERVICE-ERROR' not in text)
            if replay:
                checks['interactions']=len(replay.evidence)==len(STEPS)
                details['service_replay']=replay.evidence
        if not manual or replay:
            checks.update(radio='radio' in proof,menu_return='return' in proof)
        details.update(visual=proof,manual=manual,frames=collect(result,compact=True),gl_calls=(result/'calls.log').is_file() and (result/'calls.log').stat().st_size>0)
    print(checks)
    write(result/'summary.json',dict(part=part,member=member,original=expected,guest=digest(image),
        checks=checks,network='denied',ui_verified=bool('return' in proof and all(checks.values())),runtime=bool(parts),**details))
    return int(not all(checks.values()))
