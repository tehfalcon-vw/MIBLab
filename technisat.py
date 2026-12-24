"""Network-denied Technisat P0478T QNX and J9 probe."""
from shims import host_tools
from contextlib import ExitStack
import os
import struct
import time
import re
import subprocess as sp
import tempfile
from pathlib import Path
from boot import QEMU,digest,HERE,WORK
from miblab import check_network,members
from formats import ifs
from shims.technisat import prepare,local_root,local_services,dsi_launcher
from cycle import write

HASHES={
 'plus':('6948719fcb57512bd955d2b728b954270e879772e56895a165a20265a1400de7',
         '25c3764d06cd6941e329c709ef8e1a1ba8716ecb5e6c8d072432bb3bb24178ff',
         'afacc98af6606e91f7bcd6b675361d130a3e776944b1760e7f09828a3ca034d1',
         'c40665a9b3b8247e7b34b7d23aa1687addc00d752e9471ba22fa8708cf061e63'),
 'nav':('dc84413f11451a4a20b924c6fc7c9db1ea70ad691c9e9de6cbd4f1ab8605756b',
        '9df3799d3f5ec0d80983fa8a5da22a6555dc27196b9bd3f5c2161127f7d01091',
        '47ef1d84e24ae3543031618197de20d46b191da80c3bbf055dfd5140980a1be4',
        '92b88f03dddfc900a2fc641e8395af3ddd1de4e0762798796b58a4d5b08bcdaa')}

def decode(data):
    # P0478T HSB stream. 16-bit flags count halfwords, including overlapping copies.
    out=bytearray()
    pos=280
    if data[264:268]!=b'HSB$': raise ValueError('Unknown boot container')
    while pos+2<=len(data):
        flags=int.from_bytes(data[pos:pos+2],'little')
        pos+=2
        for i in range(16):
            if pos+2>len(data): break
            word=data[pos:pos+2]
            pos+=2
            if flags & (1<<i):
                out.extend(word)
            else:
                v=int.from_bytes(word,'little')
                dist=((v&4095)+1)*2
                size=((v>>12)+2)*2
                if dist>len(out): raise ValueError('Invalid copy distance')
                out.extend((out[-dist:]*((size+dist-1)//dist))[:size])
        if len(out)>16<<20: raise ValueError('Oversized boot image')
    return bytes(out[:8+struct.unpack_from('<I',out,36)[0]])

def packages(v,cache):
    archive='MST2_US_VW_PQ_P0478T_3G0919360JP.7z'
    src=HERE/'firmware'/archive
    if not src.exists(): src=host_tools.firmware(archive)
    stem=src.stem+('/cpuplus/' if v=='plus' else '/cpu/')
    paths=[]
    for pattern,expected in zip(('cpuimage*/20/default/*.boot','j9/20/default/*.tar.gz','hmipq*/20/default/*.tar.gz'),
                                (HASHES[v][0],*HASHES[v][2:])):
        path=cache/(expected+('.boot' if pattern.endswith('boot') else '.tar.gz'))
        if not path.exists():
            b=sp.check_output([host_tools.seven,'x','-so',str(src),stem+pattern])
            if digest(b)!=expected: raise ValueError('Unexpected package '+pattern)
            path.write_bytes(b)
        if digest(path.read_bytes())!=expected: raise ValueError('Changed cache')
        paths.append(path)
    return paths

def runtime(j9,hmi,hmi_mode=False):
    probes=['LabCheck']+(['TechnisatFrame','TechnisatDsi','DelphiVehicle','VwComfort'] if hmi_mode else [])
    from shims import prebuilt
    for name,body in prebuilt.java(*probes).items():
        yield 'j9/'+name+'.class',body,''
    for path in [j9,hmi]:
        for n,b,l in members(path):
            if n.endswith('.ifs'):
                for name,body,link in ifs(b):
                    yield ('j9'+name if path==j9 else name[1:]),body,link
            elif n.endswith(('/charconv.zip','/locale.zip')):
                yield n.removeprefix('/tsd/tmp/'),b,l

SUPPORT={
    'plus':{
        'esd_sec':'31f3908730bb1124aae63ea63e86a3e2730ac8966a9cf4ea791487d2bfbc426b',
        'cpubspfs':'292fbf2566901908e25132970cf9a44380312790d001591e26371c98a3a27b0a',
        'config_NAR_sec_stdPQ':'0e5d6103e53623655d8f9c474f1e920b3cb59db3ac5b616d4fb1ce83efc60d05',
        'systemimage_hwr0_sec_stdPlus':'e54164de0b8b0a157bbe7f3e28b04901decfee9f62500c1ecc0031d35646039f'},
    'nav':{
        'esd_sec':'a10585e4710a31e6311fa20440dc0048647c3a49118e3653d0e84346d5a40fe8',
        'cpubspfs':'419978fb08065fa937f192d76c2c2bb9272c2ec8a80c1db1c37bedf8fe9df479',
        'config_NAR_sec_stdPQ':'40ac96829af49b9d9fb029d7adff813fa3c8afd0bbc33518751b1ac8e68ae1b0',
        'displaymanager':'c3b2c54a7956e971768f853a5487f90fb7b1760c8a89c2cad52862a23a585dc7',
        'cpuroot_sec':'bace0631499587b77b11f91dfc54ef396eea6aad4801737b52a11626d5fb601d',
        'common':'eba046ae508d77999d3ff950ef7b193f9bbd2d8b69f68fc358609a9b35b48a27'}
}


def hmi_files(v,cache,raw,j9,hmi,native=False):
    yield 'tsd/hmi/Resources/skin1/i18n/de_DE-0.res',b'','en_US-0.res'
    yield 'proc/boot/tsd.lab',(HERE/'shims/guest/technisat.sh').read_bytes(),''
    for path in (j9,hmi):
        for n,b,l in members(path):
            if n.endswith('.ifs'): continue
            if n.startswith('/tsd/tmp/hmi/'):
                yield n.replace('/tsd/tmp/','tsd/',1),b,l
            elif n.startswith('/tsd/tmp/j9/lib/') and '/source/' not in n:
                yield n.removeprefix('/tsd/tmp/'),b,l
    bootpaths={n for n,b,l in ifs(bytes(504)+raw)}
    archive='MST2_US_VW_PQ_P0478T_3G0919360JP.7z'
    src=HERE/'firmware'/archive
    if not src.exists(): src=host_tools.firmware(archive)
    folder=cache/'support'
    folder.mkdir(mode=0o700,exist_ok=True)
    platform='cpuplus' if v=='plus' else 'cpu'
    support=dict(SUPPORT[v])
    extra=()
    if native:
        from j5 import DSP_HASH
        support['dsp_NAR_stdPQ']=DSP_HASH[v]
        extra=('/tsd/bin/system/startup','/tsd/dsp/')
        yield 'tsd/var/root',b'','/tmp'
    for name,expected in support.items():
        p=folder/f'{platform}_{name}_20_default.tar.gz'
        if not p.exists():
            member=f'{src.stem}/{platform}/{name}/20/default/{p.name}'
            data=sp.check_output([host_tools.seven,'x','-so',src,member])
            if digest(data)!=expected: raise ValueError('Unexpected '+name)
            p.write_bytes(data)
        if digest(p.read_bytes())!=expected: raise ValueError('Unexpected cached '+name)
        for n,b,l in members(p):
            for item,body,link in (ifs(b) if n.endswith('.ifs') else [(n,b,l)]):
                if item not in bootpaths and item.startswith(('/usr/lib/','/lib/','/tsd/lib/common/',
                        '/tsd/etc/system/','/tsd/etc/persistence/esd/','/bin/pidin','/sbin/screen','/tsd/bin/root/','/tsd/bin/displaymanager/')+extra):
                    if not native and item.endswith("/tsd.mibstd2.cpu.root"): body=local_root(body,v)
                    yield item[1:],body,link
                    if item=='/tsd/etc/system/cpu.conf':
                        yield 'proc/boot/cpu.lab',local_services(body,v),''


def native_launcher(script):
    network=b'/sbin/io-pkt-v6-hc\nwaitfor /dev/socket 2'
    if script.count(b'sleep 5\n')!=1 or script.count(network)!=1 or script.count(b' -standalone ')!=1:
        raise ValueError('Unexpected Technisat launcher')
    script=script.replace(b'sleep 5\n',b"""remaining=90
while true; do
    /labgl/labwait
    if test "$?" = 1; then break; fi
    remaining=$((remaining - 1))
    if test "$remaining" -le 0; then echo J5-STARTUP-TIMEOUT; exit 1; fi
    sleep 1
done
""")
    return script.replace(network,b"""echo 1 >/tmp/main-startup-no
/sbin/io-pkt-v6-hc -ptcpip stacksize=65535,enmap
waitfor /dev/socket 4
mount -Tio-pkt devn-tsd-imx6.so
/usr/sbin/gns -s
/bin/ksh /sbin/startup_qnet
ls /net""").replace(b' -standalone ',b' -main=10.200.1.2 -swdlfile=/tsd/etc/system/swdl/cpu_swdl.conf ')


def probe(v,hmi_mode=False,*,result=None,overlay=None,profile_name=None,install=None):
    check_network()
    cache=WORK.parent/'technisat'
    cache.mkdir(parents=True,exist_ok=True,mode=0o700)
    if result is None: result=Path(tempfile.mkdtemp(dir=cache,prefix=v+'-'))
    print('Evidence',result,flush=True)
    packed,j9,hmi=packages(v,cache)
    raw=decode(packed.read_bytes())
    if digest(raw)!=HASHES[v][1]: raise ValueError('Failed boot expansion')
    entry=struct.unpack_from('<I',raw,20)[0]
    from shims.gl import live
    manual=hmi_mode and live.enabled()
    native=manual and profile_name=='desktop'
    graphics=hmi_mode and os.environ.get('MIBLAB_TS_GL','1')=='1'
    if manual and not graphics: raise ValueError('Manual mode requires software GL')
    from shims.audi_disk import vw_disk
    from shims import car_images
    artwork=car_images.overlay(v,hmi) if manual else {}
    disk=vw_disk('technisat',v,profile_name,install)
    def files():
        if disk:
            from storage import apps
            yield from disk.files_vw()
            yield 'lib/dll/fs-qnx4.so',next(b for n,b,l in apps(v) if n.endswith('/fs-qnx4.so')),''
            bsp=cache/'support'/('cpuplus_cpubspfs_20_default.tar.gz' if v=='plus' else 'cpu_cpubspfs_20_default.tar.gz')
            if not bsp.exists(): list(hmi_files(v,cache,raw,j9,hmi,native))
            if digest(bsp.read_bytes())!=SUPPORT[v]['cpubspfs']: raise ValueError('Unexpected TechniSat BSP')
            for n,b,l in members(bsp):
                for path,data,link in (ifs(b) if n.endswith('.ifs') else [(n,b,l)]):
                    if path=='/sbin/devb-ram': yield path[1:],data,link
        for n,b,l in runtime(j9,hmi,hmi_mode):
            yield n,b,l
            if hmi_mode and n=='j9/bin/j9':
                yield 'j9/bin/labj9',b,l
                yield 'j9/bin/framej9',b,l
        if graphics:
            from shims.gl import external
            if manual:
                from shims import swdl
                yield from swdl.guest('tsd/etc/persistence/esd')
                yield from live.guest()
            if native:
                from storage import guest_client
                with tempfile.TemporaryDirectory() as folder:
                    yield 'labgl/labwait',guest_client(Path(folder),HERE/'shims/guest','labwait'),''
            if manual and not native:
                from shims.technisat import j5_bridge
                yield 'labgl/labj5.so',j5_bridge(),''
            with tempfile.TemporaryDirectory() as folder:
                yield from external(Path(folder),'technisat')
        if hmi_mode:
            for n,b,l in hmi_files(v,cache,raw,j9,hmi,native):
                if n in artwork: b=artwork[n]
                if overlay and n=='tsd/hmi/runHMI.sh': b=overlay('/'+n,b)
                if n=='tsd/hmi/runHMI.sh': b=dsi_launcher(b)
                if disk and n=='proc/boot/tsd.lab':
                    b=b.replace(b'echo HMI-BEGIN',b'. /labfs/mount.sh\n/bin/ksh /labfs/hooks.sh startup || exit 1\necho HMI-BEGIN')
                    b=b.replace(b'echo HMI-END',b'. /labfs/close.sh\necho HMI-END')
                if graphics and n=='proc/boot/tsd.lab':
                    if manual:
                        b=b.replace(b'sleep 12\necho FINAL-PROCESSES',b'. /labgl/manual.sh\necho FINAL-PROCESSES')
                    # Keep Screen, CPU root and any non-HMI client on stock libraries.
                    if b.count(b'LD_PRELOAD=')!=1: raise ValueError('Unknown HMI launcher')
                    b=b.replace(b'LD_PRELOAD=',b'LD_LIBRARY_PATH=/labgl:$LD_LIBRARY_PATH LD_PRELOAD=')
                    if native:
                        b=native_launcher(b)
                    elif manual:
                        b=b.replace(b'on -p25 /tsd/bin/root/',b'LD_PRELOAD=/labgl/labj5.so on -p25 /tsd/bin/root/')
                yield n,b,l
    guest=prepare(raw,files(),hmi_mode,reserve=bool(disk))
    changes={'/j9/LabCheck.class':'Report VM name and exit 37 to detect shell fallback',
        ('startup-imx6x @ 0x108036b4' if v=='plus' else 'startup-imx6x @ 0x108036a8'):
        'Use 1 GiB RAM since zero MMDC registers report only 16 MiB',
        'startup+0x1c01c':'A9 private base 0xa00000 for sabrelite GIC instead of unresolved -1',
        '/proc/boot/.script':'Virtual console instead of SD, Qnet and factory car services',
        'imagefs':'Relocate early files for directory space and mount j9.ifs and HMI JXE assets in RAM'}
    if v=='nav': changes['startup-imx6x-mibstd2_cpu']='-P1 avoids waiting for offline secondary CPU'
    if hmi_mode:
        changes['/tsd/hmi/Resources/skin1/i18n/de_DE-0.res']='Link missing default German initial translation to en_US-0.res for this North American build'
        changes['/usr/lib/graphics/iMX6X/graphics.conf']='Disable Galcore after EGL wait, select sw for blit and composition to avoid null win_draw. Route LVDS to virtual5 without pipeline 2 because IPU_DISP_GEN writes fail and virtual port has no hardware layers.'
        changes['/sbin/screen']='Run native QNX Screen with software blitter instead of the physical J5 boot animation'
        if native:
            changes['/sbin/io-pkt-v6-hc and devn-tsd-imx6.so']='Connect Qnet to the emulated J5 over local PCIe shared memory. No host NIC.'
            changes['/proc/boot/.script']='Start local Qnet, screen and the HMI service subset from RAM without physical SD.'
            changes['board.dylib and monitor']='Model J5 A8 peripherals, boot monitor, blank EEPROM, M3 reset, interrupts and C674x including seven reserved startup bus accesses. No physical board.'
            changes['imx.dylib and qtest']='Route PCIe doorbells, DMA, mailbox, timer and GPIO between the two emulated processors.'
            changes['/labgl/labwait and ts.dylib']='Wait for native DSI, MCP and HMI mount before launching J9. Earlier launch timed out in DSI.'
            changes['/tsd/var/root']='Volatile reset counters because J5 storage is session-local.'
        else:
            changes['/sbin/io-pkt-v6-hc']='Guest-only loopback for ComMgr after socket failed. No hardware driver, Qnet, external NIC or host service.'
            changes['/tsd/bin/root/tsd.mibstd2.cpu.root '+('0x111bcc' if v=='plus' else '0x111bc8')]='Omit ClockManagerIMX6 thread because absent J5 clock channels trigger ClockManagerIMX6.cpp:120 assertion'
            if manual: changes['/labgl/labj5.so (tsd.mibstd2.cpu.root)']='Simulate missing J5 heartbeat by rearming the native ten-second timer every four seconds'
        changes['/proc/boot/cpu.lab']='Bind dsi.root to MountHMI or MountJxe in place of J5 persistence, keypanel, BAP and hardware display manager. Retain dsi.early_apps so startup domain 1 can reach 8 instead of error 80.'
        changes['/tsd/hmi/runHMI.sh and /j9/TechnisatDsi.class']='Wrap original MIBMain to deliver ignition ON and an empty flash volume via real DSIPowerManagement and DSIPersistence listeners. The full persistence path is unavailable, so return INVALID_KEY on readBuffer for WORKUNIT_EARLY_PERSISTENCE (IDs 5000 and 5050) and readInt for WORKUNIT_BAP_PQ.'
        changes['/proc/boot/cpu.lab dsi.audio and dsi.tuner']='Bind local audio and tuner domain readiness to dsi.root after StartDomainsOperation reports 80 instead of 8 on domains 9 and 2. No radio hardware is present.'
        changes['/proc/boot/cpu.lab vehicle startup']='Register address, car, blue, phone, mirrorlink and smartphone under dsi.root. The startup sequence stalls before WORKUNIT_CAR__GENERIC without these ComMgr domains.'
        changes['/proc/boot/cpu.lab dsi.media and dsi.picturestore']='Keep picturestore dependent on media. Tie media readiness to root because domain 23 reports 80 after tuner startup and the physical media devices are absent.'
        changes['/tmp/displaymanager_screen_ready and /tmp/displaymanager_ready']='Signal the virtual Screen port 5 after waitfor succeeds. The native display manager asserts in PersClient.cpp:129 without provisioned persistence, otherwise EGL waits 60s for Screen and 10s for DisplayManager. Host GL captures the HMI directly.'
        changes['/j9/bin/framej9 and /j9/TechnisatFrame.class']='Read Screen BMP files via a separate J9 copy and send zlib data over UART for visual inspection'
        changes['/j9/bin/labj9']='Separate probe copy because the boot IFS removes the executed J9 entry'
        changes['imagefs']='Relocate directory behind boot data and mount original J9, BSP and HMI assets in RAM'
        changes['/proc/boot/tsd.lab']='Launch /tsd/hmi/runHMI.sh after the MCP 4s power timeout. Early launch missed DSIStartup.ready and stayed at DSIStartup alone. Use cpu.conf environment without J5, APS, Qnet or physical storage'
    if graphics:
        changes['/labgl/libEGL.so.1 and /labgl/libGLESv2.so.1']='Route HMI JSR231 calls via QEMU uart.dylib to software GL because the virtual WFD port lacks a Vivante GPU'
    if hmi_mode:
        changes['/tsd/etc/persistence/esd/']='Mount the matching stock esd_sec definitions so GEM can populate its production tree.'
        changes['DSIPowerManagementListener and DSIKeyPanelListener']='Deliver a second ignition ON and last-on broadcast after HMI startup so Hocs leaves the black desktop for Tuner. Emulate front-panel press and release through updateKey2 on the registered listener.'
    if manual:
        for resource in artwork:
            changes['/'+resource]='P0478T lacks the default CarImages/Car entries requested by Cmc. Append only absent default vehicle PNG records from the matching local P0867D skin, preserving every original ID.'
        changes['/j9/TechnisatDsi.class CarEarly']='Supply LAST_CAR_PQ_VIEW_PERSISTENCE=2 (Offroad) because the last view is unavailable. With both the last view and the menu selection undefined, CarActivity waits in Gdna even after the CAR domain starts.'
        changes['/j9/DelphiVehicle.class']='Emulate the missing unit master through AslTargetSystemUnits for six unit settings. Save in the guest profile when mounted.'
        changes['/j9/TechnisatDsi.class and TouchBridge.class']='Hold MENU through DSIKeyPanel for Service mode. Supply missing post-startup and test mode flags 1681 and 1701 on request to open Testmode.'
        changes['/j9/GemStore.class']='Route selected GEM EngineeringInfoService integer preferences to /mnt/persist/var/fw/gem because the remote DSI providers are missing. Use volatile memory without a profile. Forward other requests to the original provider.'
        from shims import swdl
        swdl.save(result)
        changes.update(swdl.vehicle_ledger('/j9/'))
        changes['/j9/SwdlPreview.class, TouchBridge and TechnisatDsi']=swdl.STD
        changes['/tsd/etc/persistence/esd/MIBLab_SWDL.esd and /labmedia']=swdl.LEDGER
        changes['/j9/TouchBridge.class']='Send framebuffer coordinates via labkey and /tmp/miblab.coords to GestureEventDispatcher because there is no physical touchscreen. The original HMI handles hit testing.'
        changes['/labgl/labkey and /labgl/manual.sh']='Send physical key codes through guest-only /tmp/miblab.key instead of the automatic menu-radio-menu test.'
    if disk:
        changes['/labfs and /sbin/devb-ram']='Run startup and shutdown scripts on QNX4 at 0x48000000. Reserve top 256 MiB in the iMX6 RAM sizing shim. Supply missing fs-qnx4.so from the local Delphi runtime.'
    if native:
        changes['/proc/boot/tsd.lab']='Start stock CPU root in main mode, then wait for the HMI volume and DSI via labwait.'
    write(result/'shims.json',changes)
    with tempfile.TemporaryDirectory(dir=result) as tmp, ExitStack() as stack:
        Path(tmp,'image').write_bytes(guest)
        cmd=[QEMU,'-M','sabrelite','-m','1024','-smp','1','-accel','tcg','-nodefaults','-no-user-config',
             '-no-reboot','-display','none','-nic','none','-monitor','none','-device',
             'loader,file=image,addr=0x10800000,force-raw=on','-device',f'loader,addr={entry:#x},cpu-num=0',
             '-serial','file:'+str(result/'console.txt')]
        if not (host_tools.bundled and manual):
            cmd+=['-d','in_asm','-dfilter','0x10800000+0x20000,0xfe000000+0x1000000','-D',str(result/'trace.log')]
        for i in range(1,5): cmd.extend(['-serial','file:'+str(result/f'uart{i}.txt')])
        if graphics:
            from shims.gl import plugin
            plugin(Path(tmp),'technisat')
            cmd.extend(['-plugin',str((Path(tmp)/'uart.dylib').resolve())])
        if native:
            from j5 import DesktopBoard
            board=DesktopBoard(stack,Path(tmp),v,cmd)
        if disk: disk.configure(cmd)
        if manual: swdl.attach(cmd,result,sabrelite=True)
        with (result/'qemu.log').open('wb') as log:
            check_network()
            q=sp.Popen(cmd,cwd=tmp,stdin=sp.PIPE if disk else sp.DEVNULL,stdout=sp.PIPE if disk else log,stderr=log,bufsize=0,start_new_session=bool(disk))
            if disk: disk.monitor(manual)
            try:
                if native: board.start()
                end=time.monotonic()+((float("inf") if host_tools.bundled else 1800) if manual else 180 if hmi_mode else 18)
                marker=b'HMI-END' if hmi_mode else b'MIBLAB-END'
                started=time.monotonic()
                while time.monotonic()<end and q.poll() is None:
                    time.sleep(.15)
                    if native and board.error: raise board.error
                    if manual: live.tick(result)
                    if host_tools.session_expired(result,started): break
                    if disk and manual: disk.poll_close(result,end)
                    console=result/'console.txt'
                    data=console.read_bytes() if console.exists() else b''
                    if disk and manual: disk.poll_media(q,tmp,result,data)
                    if native:
                        if b'J5-STARTUP-TIMEOUT' in data:
                            raise RuntimeError('J5 failed to reach DSI readiness. See console.txt and j5.log')
                        board.update(data, v)
                    if disk and (b'LABFS-FAILED' in data or b'LABFS-ERROR:' in data): break
                    if marker in data:
                        if disk and b'LABFS-CLOSED' in data: disk.checkpoint(q,Path(tmp))
                        break
            finally:
                if q.poll() is None:
                    q.terminate()
                    try:q.wait(timeout=3)
                    except sp.TimeoutExpired:q.kill();q.wait()
                if disk: disk.finish(q)
    text=(result/'console.txt').read_text(errors='replace')
    checks=dict(qnx='Welcome to QNX Neutrino' in text,shell='PD KSH' in text,
                j9='\nJ9\nJAVA-EXIT:37\n' in text,timer='TIMER:0' in text and 'MIBLAB-END' in text)
    if disk: checks["checkpoint"]=disk.saved
    if hmi_mode:
        hmi_status(text,checks)
        frames=extract_frames(result,text)
        expected={f'win-{window}-{index}.bmp'
                  for window in range(3 if v=='nav' else 1) for index in range(1,4)}
        checks['capture']=expected<=frames.keys() and '\nFRAME-EXIT:0\n' in text
    report=dict(variant=v,original=digest(raw),guest=digest(guest),checks=checks,network='denied')
    if disk: report["filesystem"]=disk.report()
    if hmi_mode:
        report.update(frames=frames,ui_verified=False,interaction_verified=False,
                      diagnostics=list(dict.fromkeys(line for line in text.splitlines()
                          if any(k in line for k in ('[Error]', '[Fatal]', 'Exception', ': ERROR:', '[DSIProxy]')))))
        checks['dsi_bridge']=all(s in text for s in ('TS-POWER-ON','TS-PERSISTENCE-EMPTY','send STARTUP_SKIN_READY')) and 'TS-DSI-' not in text
    if graphics:
        from shims.gl.capture import collect
        report['gl_frames']=collect(result,compact=True)
        calls=(result/'calls.log').read_text(errors='replace') if (result/'calls.log').exists() else ''
        report.update(visual_status(v,report['gl_frames'],calls,(result/'console.txt').read_bytes()))
        if manual:
            checks['input_ready']='TS-KEY-READY' in text and 'MIBLAB-LIVE-END' in text
        else:
            checks['menu_radio_menu']=report['round_trip'] and 'TS-KEYS-DONE' in text
        print('GL captures',len(report['gl_frames']),'Input evidence',report['events'])
    print(checks)
    write(result/'summary.json',report)
    return int(not all(checks.values()))


def hmi_status(text,checks):
    # Only count command lines from pidin ar in both distinct sample windows.
    before,_,rest=text.partition('FINAL-PROCESSES\n')
    first=before.partition('SNAPSHOT\n')[2]
    last=rest.partition('FINAL-END\n')[0]
    for name,cmd in (
            ('mibmain',r'/j9/bin/j9 .* de\.vw\.mib\.MIBMain'),
            ('root',r'/tsd/bin/root/tsd\.mibstd2\.cpu\.root -(?:standalone|main=10\.200\.1\.2) .*'),
            ('screen',r'/sbin/screen -c /usr/lib/graphics/iMX6X/graphics\.conf')):
        pattern=re.compile(r'^[ \t]*(\d+) '+cmd+r'[ \t]*$',re.M)
        pids=pattern.findall(first)
        checks[name]=len(pids)==1 and pids==pattern.findall(last)
    checks.update(managed='Starting managed bundles' in text,
                  text_layout='TextLayoutManager initialized' in text,
                  dsi_startup='iMX6.DSIStartup.ready' in text,
                  mcp='iMX6.MCP.init.ready' in text,
                  composition='screen: loading composition module sw...' in text,
                  virtual_display='dpy-5' in text and 'win-0-1.bmp' in text,
                  no_crash=not any(k in text for k in (
                      'Watchdog triggered:', 'SIGSEGV code=', 'Memory fault', 'Abort ',
                      'SCREEN-EXIT:', 'LAUNCHER-EXIT:', 'IPU_DISP_GEN', 'invalid layer')),
                  finished='FINAL-END\n' in text and '\nLAUNCHER-ALIVE\n' in text and '\nHMI-END\n' in text)


def extract_frames(result,text):
    """Only decode complete BMPs. UART log lines may interleave with the HMI."""
    import zlib
    frames={}
    for part in text.split('\nBMP-BEGIN ')[1:]:
        name,_,body=part.partition('\n')
        block,done,_=(body+'\n').partition('\nBMP-END\n')
        if not done or not re.fullmatch(r'/dev/screen/0/win-\d+/win-\d+-\d+\.bmp',name):
            continue
        try:
            packed=bytes.fromhex(''.join(re.findall(r'^BMP ([a-f0-9]+)$',block,re.M)))
            z=zlib.decompressobj()
            data=z.decompress(packed,4<<20)
        except (zlib.error,ValueError):
            continue
        if not z.eof or len(data)<54 or data[:2]!=b'BM': continue
        start,_,width,height,planes,bits=struct.unpack_from('<IIiiHH',data,10)
        if not (54<=start<len(data) and 0<width<=2048 and 0<abs(height)<=2048
                and planes==1 and bits in (16,24,32)): continue
        if start+((width*bits+31)//32)*4*abs(height)!=len(data): continue
        filename=Path(name).name
        (result/filename).write_bytes(data)
        frames[filename]=dict(width=width,height=height,bits=bits,sha256=digest(data),
                              uniform=data[start:]==data[start:start+bits//8]*(width*abs(height)))
    return frames


# Digests of reviewed guest pixels, independent of each run's changing clocks.
# The renderer and guest never receive these values or a reference image.
MENU_TILES={
    'plus':'a265b39232293f68620ed7919bc7dd36a1c0b5d8a6ff59c556f2ef4093fc371e',
    'nav':'b1c128e994c4d61207ccf10692fc0bd8289e7fe8026b0ba89ceb20e29d07bc1a',
}
FM_CONTROLS='69a3e982b48e06f476c4a873ba33550c0e82d7e5db096023a3a23a76995ef87d'


def visual_status(v,frames,calls,uart):
    """Match key requests, stock ContextChangeEvent logs and captured swaps."""
    from shims.gl.capture import LIMIT
    offsets={}
    # Older plugin builds had a 64 frame ceiling. The last slot contains
    # the final swap, even when the total count was higher.
    ceiling=min(LIMIT,max((int(f['path'][6:-4]) for f in frames),default=0))
    for index,pos in re.findall(r'^frame \d+ capture (\d+) uart (\d+)$',calls,re.M):
        offsets[f'frame-{min(ceiling,int(index)):05d}.png']=int(pos)
    inputs=list(re.finditer(rb'TS-(?:MENU|RADIO|RETURN)-INPUT|LIVE-INPUT:\d+',uart))
    expectations={b'TS-MENU-INPUT':'Menu',b'TS-RETURN-INPUT':'Menu',
                  b'LIVE-INPUT:78':'Menu',b'TS-RADIO-INPUT':'Tuner',b'LIVE-INPUT:15':'Tuner'}
    events=[]
    for i,item in enumerate(inputs):
        context=expectations.get(item.group())
        if context is None: continue
        end=inputs[i+1].start() if i+1<len(inputs) else len(uart)
        logged=uart.find(b'ContextChangeEvent - context: '+context.encode(),item.end(),end)
        region,reference=('menu_tiles',MENU_TILES[v]) if context=='Menu' else ('fm_controls',FM_CONTROLS)
        matches=[f['path'] for f in frames if logged>=0 and logged<offsets.get(f['path'],-1)<=end
                 and f.get(region)==reference and not f['uniform']]
        events.append(dict(input=item.group().decode(),context=context,logged=logged>=0,
                           frame=matches[-1] if matches else None))
    good=[e['context'] for e in events if e['frame']]
    return dict(events=events,ui_verified='Menu' in good,
                interaction_verified='Menu' in good and 'Tuner' in good,
                round_trip=good==['Menu','Tuner','Menu'])
