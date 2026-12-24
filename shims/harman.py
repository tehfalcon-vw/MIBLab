"""Harman RCC Jacinto 5 bench startup profile, separate from MMX."""
import struct
from formats import imagefs,image_members

STATUS={0x48020014:0x60,0x48200014:1}
CHANGES={
    'virt ROM':'Return from board monitor calls at startup SMC 0x8100086c',
    'startup-jacinto5 @ 0x81016000':'Match TCG Cortex A15 MIDR in the A8 board descriptor after CPU lookup fault',
    'startup-jacinto5 argv':'-m 0x10000000 supplies 256 MiB after No memory configured',
    'UART0 0x48020014':'Transmit ready for boot console and devc-seromap',
    'INTC 0x48200014':'Reset complete after endless wait at 0x81000cf8. No interrupt routing',
    'USB 0x47401014 and 0x47401814':'Self-clear reset bit 0 following wait at 0x81001a1c',
    'RCC ifs-root.ifs':'Expand LZO imagefs in disposable RAM for diagnostic boot records',
    '/proc/boot/.script':'Keep loader, slogger, setconf and UART. Omit iocBootMode, checkFreeMem, serverstarterboot, sleep and login. flashReader faults on missing address 0x28000000',
    '/bin/ksh':'Run guest shell and process inventory over the stock console'
}

def prepare(stock):
    start=139536
    if stock[14]!=9 or stock[0x16000:0x16004]!=bytes.fromhex('80c00000'):
        raise ValueError('Unexpected RCC startup')
    raw=bytearray(stock[:start])+imagefs(stock,start)
    raw[14]=1
    struct.pack_into('<I',raw,44,len(raw)-8)
    raw[0x16000:0x16004]=(0xc0f0).to_bytes(4,'little')
    extra=b'-m\x000x10000000\0'
    raw[0x20098]+=len(extra)
    raw[0x2009a]+=2
    raw[0x200d7:0x200d7+len(extra)]=extra
    script=next(b for n,b,l in image_members(raw[start:]) if n.endswith('/.script'))
    if len(script)!=1604 or raw.count(script)!=1: raise ValueError('Unknown RCC script')
    args=(b'/bin/ksh\0ksh\0-c\0echo MIBLAB-BEGIN; echo ${KSH_VERSION%% v*}; /bin/pidin ar; echo MIBLAB-END\0'
          +script[script.index(b'SYSNAME=',840):1056])
    size=(12+len(args)+3)&~3
    rec=struct.pack('<H8xBB',size,3,4)+args
    new=script[:152]+script[200:608]+rec.ljust(size,b'\0')
    return raw.replace(script,new.ljust(len(script),b'\0'))


def mmx_console(raw, full, launcher=None, manual=False, audi=False, disk=None):
    # The observed receive/transmit driver reloads the FIFO only once per
    # IRQ. Without Tegra UART interrupts drain the whole 2048-byte output
    # buffer on each kick. Keep the original serial and tty logic.
    uart=next(b for n,b,l in image_members(raw[0x1a110:]) if n.endswith('/devc-ser8250-tegra2'))
    off=raw.index(uart)+0x3a04
    if raw.count(uart)!=1 or raw[off:off+4]!=bytes.fromhex('5933d4e5'):
        raise ValueError('Unknown MMX UART FIFO loop')
    raw[off:off+4]=bytes.fromhex('023ba0e3')  # mov r3, #2048
    script=next(b for n,b,l in image_members(raw[0x1a110:]) if n.endswith('startup.script'))
    if len(script)!=(4920 if audi else 4872) or raw.count(script)!=1: raise ValueError(len(script))
    pos,stop=(1348,1792) if audi else (1336,1776)
    begin=920 if audi else 912
    env=script[script.index(b'TERM=',pos):stop]
    cmd=b'echo MIBLAB-BEGIN; echo $KSH_VERSION; echo /proc/boot/*; sleep 1; echo TIMER:$?; '
    if full:
        if launcher:
            cmd+=MMX_HMI.replace(b'. /eso/hmi/lsd/lsd.sh',b'. /'+launcher.encode())
        else:
            cmd+=MMX_HMI
    if launcher=='labgl/lsd.sh':
        cmd=cmd.replace(b'sleep 24', b'. /labgl/manual.sh' if manual else b'sleep 54' if audi else b'sleep 44')
    if audi:
        cmd=cmd.replace(b'capacity=2809792',b'capacity=1466304')
    if disk:
        before,rest=cmd.split(b'devb-ram blk cache=512k',1)
        cmd=before+b'. /labfs/mount.sh\nmount\nexport RUN_MODE'+rest.split(b'export RUN_MODE',1)[1]
        cmd=cmd.replace(b'export IPL_CONFIG_MYPROCNAME=hmi',b'/bin/ksh /labfs/hooks.sh startup || exit 1\nexport IPL_CONFIG_MYPROCNAME=hmi')
        cmd+=b'. /labfs/close.sh || exit 1\n'
    args=b'/bin/ksh\0ksh\0-c\0'+cmd+b'echo MIBLAB-END\0'+env
    size=(12+len(args)+3)&~3
    rec=struct.pack('<H8xBB',size,3,script[pos+11])+args
    if begin+size+4>len(script): raise ValueError('MMX console script too large')
    new=script[:begin]+rec.ljust(size,b'\0')
    return raw.replace(script,new.ljust(len(script),b'\0'))


MMX_STATUS={0x70006314:0x60,0x60006020:0x20000000}
MMX_CHANGES={
    'virt ROM':'Return from board monitor calls without a physical bootloader',
    'startup-nvidia-tegra3-mmx2 0x80a18f98':'Supply private base 0x50040000 after unresolved SCU read at 0x80a01398',
    'startup-nvidia-tegra3-mmx2 0x80a03528':'Supply 1 GiB after zero RAM passed to add_ram and failed page allocation',
    'startup-nvidia-tegra3-mmx2 0x80a02d78':'Use virt GICv2 distributor 0x08000000 and CPU 0x08010000 for IRQ setup',
    'Tegra CAR 0x60006020':'Run state to avoid STDBY clock discovery failure at 0x80a040b4',
    'PL310 0x5004377c':'Complete invalidate-by-way writes after startup wait at 0x80a01bf8',
    'devc-ser8250-tegra2 0x70006314':'Transmit ready. Observe UART 0x70006300. No serial IRQ model',
    'devc-ser8250-tegra2 0x103a04':'Raise transmit burst from 12 to 2048 to prevent truncated output with missing serial IRQ',
    'startup-nvidia-tegra3-mmx2 0x80a018b0, 0x80a01914, 0x80a01968':'Replace absent SCU timer load, elapsed and ACK with virtual timer PPI 27 after sleep stalls',
    'SCU 0x50040200/4':'ClockCycles doubles the counter on one CPU. Use 3.25 MHz for the emulated SCU and 6.5 MHz CNTFRQ to match guest pidin syspage=qtime CPS 0x632ea0 and load 65000 per 10 ms',
    'procnto-smp-instr 0xfe05c6a8 and 0xfe05c6b4':'Route debug output r1 to QEMU plugin instead of null character callback that raised prefetch abort',
    '/proc/boot/startup.script':'Use short ksh probe after serial and slogger. Skip physical mnand-starter.sh, devg-nvsku, i2c-tegra2, devg-nvpower, devg-nvgpio, info, echo and startup.sh'
}


# Equivalent to setting up the production IPL context in runHMI.sh before
# sourcing lsd.sh. Leave the VM options, JXE and application config intact.
MMX_HMI=b"""
export JAVA_HOME=/ifs/jre
export LD_LIBRARY_PATH=/ifs/jre/bin:$LD_LIBRARY_PATH
export LD_BOOTLIBRARY_PATH=$LD_LIBRARY_PATH
/bin/pidin ar
/bin/on /ifs/jre/bin/j9 -jcl:foun11 -Xbootclasspath/a:/ifs/lsd.jxe:/ifs/jre/lib/charconv.zip -version
echo VERSION:$?
devb-ram ram capacity=2809792,address=0xa0000000,nodinit blk delwri=0 &
waitfor /dev/hd0 5 || exit 1
mount -t qnx6 -o ro /dev/hd0 /mnt/app || exit 1
devb-ram blk cache=512k ram capacity=32768 disk name=persist &
waitfor /dev/persist0t77 5 || exit 1
mount -t qnx4 /dev/persist0t77 /mnt/persist/var/fw || exit 1
echo MIBLAB >/mnt/persist/var/fw/probe || exit 1
read check </mnt/persist/var/fw/probe
echo RAM:$check
mount
export RUN_MODE=normal
cd /eso || exit 1
export IPL_CONFIG_DIR=/etc/eso/production
export LD_LIBRARY_PATH=/lib:/eso/lib:/proc/boot:/armle/lib:/armle/usr/lib:/root/lib-target
/bin/pidin syspage=qtime
/bin/broker &
bpid=$!
waitfor /dev/eso/broker 3
export LD_LIBRARY_PATH=$LD_LIBRARY_PATH:/lib/tracingPlugins:/eso/lib/tracingPlugins
/eso/bin/traceserver &
tpid=$!
sleep 1
mqueue &
mpid=$!
/bin/on -p 19 i2cioc -c INFO -s WARN &
ipid=$!
waitfor /dev/ooc/i2c 5
/bin/on -p 19 /usr/sbin/ooc -l INFO &
opid=$!
waitfor /dev/eso/ooc 5
echo OOC /dev/ooc/*
/eso/bin/servicemgrmibhigh &
smpid=$!
waitfor /dev/eso/servicemgr 5
/eso/bin/apps/persistenceTNG_mibhigh &
pspid=$!
waitfor /dev/eso/persistence 5
echo RESMAN /dev/eso/*
echo SERVICES:$bpid:$tpid:$smpid:$pspid:$mpid:$ipid:$opid
/bin/pidin ar
export IPL_CONFIG_MYPROCNAME=hmi
export VMOPTIONS="-Dipl.config.dir=$IPL_CONFIG_DIR -Dipl.config.myProcName=hmi"
. /eso/hmi/lsd/lsd.sh
child=$!
echo CHILD:$child
sleep 8
if kill -0 $child; then echo FIRST-J9:$child; fi
/bin/pidin -p $child threads
/bin/pidin -p $bpid threads
sleep 24
if kill -0 $child; then echo FINAL-J9:$child; fi
if kill -0 $bpid && kill -0 $tpid && kill -0 $smpid && kill -0 $pspid && kill -0 $mpid && kill -0 $ipid && kill -0 $opid; then echo LIVE:$bpid:$tpid:$smpid:$pspid:$mpid:$ipid:$opid; fi
/bin/pidin ar
/bin/pidin -p $child mem
echo FINAL /dev/eso/* /mnt/persist/var/fw/*
"""

MMX_FULL_CHANGES={
    'startup-nvidia-tegra3-mmx2 0x80a03528':'Supply 512 MiB above 0x80000000. Reserve 0xa0000000 onward for the app volume',
    'mqueue, i2cioc, /usr/sbin/ooc':'Use normal-mode arguments from ooc-starter.sh with /dev/ooc/i2c, without waiting for the missing LP GPIO. DSIPowerManagement is provided by libooc_fw.so. Physical IOC frames are absent',
    '/dev/nvtmon/current':'Expose a fixed simulated 24 C sensor after OOC AsiTempMon tempmon.cpp:803 repeatedly failed to open this hardware node',
    '/bin/broker + /eso/bin/traceserver + /eso/bin/servicemgrmibhigh':'Resume factory start_early_framework/start_framework on local /dev/eso IPC for missing DSIStartup. Skip physical drivers and networking',
    'framework.json comm_settings.cpp.factory_path':'Use /lib/factories with stock app links and stage-two proxies. Missing libbrokerproxy.so caused broker registration failure and ServiceMgr abort',
    'servicemgr.json + sm_disable_wd':'Redirect watchdog trigger to a guest-only file, disable broker supervision, automatic restarts and internal watchdog resets without physical IOC',
    'dsistartup.json':'Skip wait for a physical IOC startup mode and display-manager supervision, extend HMI grace to 600000 ms and clear top-level on_* auto-launch lists to avoid starting physical-unit jobs',
    '/eso/bin/apps/persistenceTNG_mibhigh':'Start stock persistence provider manually for DSIPersistence on local /dev/eso. Use the standard HMI IPC transport',
    'persistence.json PersistenceA.backends.rcc and mapping':'ASIPersistence instance 1 timed out with no RCC. Route those partitions to the stock SQLite default on disposable RAM. Other backends stay unchanged',
    'devb-ram /dev/persist0t77':'Create a disposable 16 MiB QNX4 filesystem for the SQLite backend under /mnt/persist/var/fw, independent of physical NAND',
    'stage-two /eso/bin':'Expose under /bin so the app symlink cannot hide the original broker',
    'MMX2 mifs-stage2.img / ifsloader':'Extend imagefs in memory and relocate directory to preserve kernel placement. Keep stage-one duplicates, omit /var/FwImage under absent persistence',
    'stage-two /eso/lib':'Expose under /lib because the /eso application symlink hid libutil.so, required by TimerSPI',
    'devb-ram /dev/hd0':'Serve original app.img from RAM at 0xa0000000. Mount QNX6 read-only on /mnt/app in place of NAND',
    '/mnt/system/etc/eso/production':'Restore framework, tracing, dsiadapter, fwservices, broker, probes, servicemgr, servicemgr_restart, servicemgr_usercommands, dsiagentmapping, persistence and dsistartup JSON resources from EFS after AgentBase abort on missing framework.json',
    '/eso/hmi/lsd/lsd.sh':'Supply normal IPL config and invoke factory launcher directly for reproducible guest PID sampling',
    '/ifs/jre/bin/j9 and /bin/pidin':'Record stage-two runtime version, PID and thread/memory observations'
}


def startup_bridge(directory,audi=False):
    from shims import prebuilt
    name='AudiStartup' if audi else 'MmxStartup'
    return 'labgl/'+name+'.class',prebuilt.java(name)[name],''


def window_library(directory,audi=False):
    from pathlib import Path
    import subprocess
    from shims import prebuilt
    lib=directory/'libdisplayinit.so'
    platform='audi' if audi else 'harman'
    body=prebuilt.read(platform+'/'+lib.name)
    if body is not None:
        return 'labgl/'+lib.name,body,''
    subprocess.run(['arm-none-eabi-gcc','-Os','-march=armv7-a','-marm','-shared',
                    '-nostdlib','-s','-fPIC','-Wl,--hash-style=sysv,-soname,'+lib.name,
                    '-DLAB_AUDI='+str(int(audi)),'-o',lib,Path(__file__).with_name('mmx_display.c')],check=True)
    return 'labgl/'+lib.name,lib.read_bytes(),''


# Hardware domains that the factory startup table would otherwise try to
# execute when short GL timeouts move the HMI past the first domain group.
GL_LAUNCHERS={
    'media':'medialauncher','addressbook':'organizer','phone':'connectivity_launcher',
    'navigation':'navigation','sds':'speech','gemmi':'gemib','browser':'browser',
    'explorer':'explorer','picturestore':'coverflow','streetview':'streetview',
    'mobilityhorizon':'rdv_controller','search':'esosearch','asialanguagesupport':'awp',
    'exlap':'rdiserverApp','tvtuner':'videoovermostApp','mediaonline':'mediaonline',
    'mediarouter':'mediarouter','radiodataserver':'radiodata',
    'smartphone_integration':'smartphone_integrator',
}


MMX_GL_CHANGES={
    'dsistartup.json launcher':'Use stock always_ack mode for isolated HMI domains. The absent vehicle filesystems caused SIGSEGV in medialauncher, explorer and mediarouter and organizer database failure. Suppressed jobs: '+', '.join(GL_LAUNCHERS.values()),
    '/labgl/MmxStartup.class':'Call original MIBMain on the JXE boot path. Supply missing clamp-15 ON and pending display acknowledgments through ASL. Without them power remained -1 and activeContext never arrived. Feed panel 13 key events to the original handler',
    '/labgl/libdisplayinit.so':'Supply the measured 1280x640 HMI viewport dimensions and window handles to libjogl.so after kdInitializeNV failed and UI-Thread faulted inside EGL.kdWindowCreate1',
    '/labgl/lsd.sh DSI waits':'Limit guest dsiTimeout to 1500 ms and domainTimeout to 10000 ms while physical RCC services remain absent. The original 20 s / 120 s waits deferred graphics past the observation window',
    '/labgl/libEGL.so + /labgl/libGLESv2.so':'Use the ARM graphics bridge for Tegra EGL and GLES calls from libjogl.so and libmibhighvwspi.so on hosts without NVIDIA hardware',
    'libKD.so NvEglRegClientApi':'Satisfy the unresolved import with the zero return seen in libEGL.so at 0x7da8 when no NVIDIA driver context is present',
    '/labgl/lsd.sh':'Prepend /labgl to the stock launcher library path in a disposable copy. Leave the installed application volume unchanged',
}


def stage_two(raw,stage,efs,app,libraries,launcher,overlay,audi=False,disk=None):
    import json,re
    from formats import ifs,qnx6
    from storage import volume
    existing={n for n,_,_ in image_members(raw[0x1a110:])}
    def extras():
        manual = any(n=='labgl/GemStore.class' for n,_,_ in libraries)
        if manual:
            from shims import swdl
            yield from swdl.guest('labeng',True)
        yield from libraries
        if disk:
            yield from disk.files
            yield from disk.scripts()
        yield 'dev/nvtmon/current',b'24\n',''
        # The 128 KiB flash units have a metadata trailer and 40-byte
        # preamble. Only tracing.json crosses a boundary on this build.
        for name,body in (
            ('tracing',(efs[0x41514:0x51454] if audi else efs[0x156bc:0x1f820]+efs[0x20028:0x26a70])),
            ('framework',(efs[0x996c8:0x9f816] if audi else efs[0x4278:0xa33b]).replace(b'/eso/lib/factories',b'/lib/factories')),
            ('fwservices',(efs[0x53bc0:0x5530c] if audi else efs[0x79504:0x7ac51])),
            ('dsiadapter',(efs[0x2d4b0:0x2d585] if audi else efs[0x3f3f8:0x3f4ce]))):
            json.loads(re.sub(r'#.*','',body.decode('latin1')))
            yield 'mnt/system/etc/eso/production/'+name+'.json',body,''
        text=(efs[0x2f6f4:0x34010] if audi else efs[0x38348:0x3cef0]).decode('latin1')
        cfg=json.loads(re.sub(r'#.*','',text))
        yield 'mnt/system/etc/eso/production/sm_disable_wd',b'1',''
        if libraries:
            for domain,process in GL_LAUNCHERS.items():
                if cfg['launcher'][domain].get('launcher')!=process:
                    raise ValueError('Unknown launcher '+domain)
                cfg['launcher'][domain]={'always_ack':True}
        cfg['wait_for_ooc']=False
        cfg['dm_supervision_enabled']=False
        for key in cfg:
            if key.startswith('on_'): cfg[key]=[]
        cfg['hmi_supervision']['hmi_supervision_ms']=600000
        persistence=json.loads(re.sub(rb'#.*',b'',(efs[0x35a64:0x36739] if audi else efs[0x28c24:0x29972])))
        ps=persistence['PersistenceA']
        if ps['backends']['rcc'][:2]!=['asi.persistence',1] or ps['default']!='database':
            raise ValueError('Unexpected Harman persistence configuration')
        del ps['backends']['rcc']
        ps['mapping']=[m for m in ps['mapping'] if m['backend']!='rcc']
        sm=json.loads((efs[0x994dc:0x99699] if audi else efs[0x3f4fc:0x3f6ba]))
        sm.update(wd_disable_trigger_file='/etc/eso/production/sm_disable_wd', broker_supervision=False,restart_enabled=False,internal_wd_reset=False)
        for name,body in (
            ('probes',(efs[0x9f840:0x9f865] if audi else efs[0x418f4:0x4191a])),
            ('broker',(efs[0xa8390:0xa83d2] if audi else efs[0x1564c:0x1568f])),
            ('servicemgr',(json.dumps(sm,indent=2)+'\n').encode()),
            ('dsistartup',(json.dumps(cfg,indent=2)+'\n').encode()),
            ('dsiagentmapping',(efs[0x2b934:0x2b949] if audi else efs[0x7ac88:0x7ac9e])),
            ('persistence',(json.dumps(persistence,indent=2)+'\n').encode()),
            ('servicemgr_restart',(efs[0xa1d04:0xa2343] if audi else efs[0x37a58:0x38099])),
            ('servicemgr_usercommands',(efs[0x55688:0x558c7] if audi else efs[0x380d8:0x3831a]))):
            json.loads(re.sub(r'#.*','',body.decode('latin1')))
            yield 'mnt/system/etc/eso/production/'+name+'.json',body,''
        for n,b,l in ifs(stage):
            if n in existing or n.startswith('/var/'): continue
            if n.startswith('/eso/'): n=n[4:]
            yield n[1:],b,l
        # /eso points at the read-only QNX6 volume. Publish both sets of
        # factory libraries at the configured path without copying the app.
        copied=False
        for n,data,_ in qnx6(app):
            if manual and n.startswith('/eso/hmi/engdefs/') and n.endswith('.esd'):
                yield 'labeng/'+n.rsplit('/',1)[1],data,''
            if audi and libraries and n=='/eso/lib/libeal.so':
                # ipteOpen cannot attach to dm_ipte on an isolated head unit.
                # Leave the external video handle null. Kanzi owns the GL scene.
                if data[0x6e27c:0x6e280]!=bytes.fromhex('0000a0e3'):
                    raise ValueError('Unknown Audi IPTE setup')
                if data[0x2e1d74:0x2e1d79]!=b"Tegra": raise ValueError("Unknown Kanzi GPU")
                data=data[:0x2e1d74]+b"ANGLE"+data[0x2e1d79:]
                data=data[:0x2b0000].replace(b"Tegra\0",b"ANGLE\0")+data[0x2b0000:]
                yield 'labgl/libeal.so',data[:0x6e27c]+bytes.fromhex('0100a0e3')+data[0x6e280:],''
            if launcher and n=='/eso/hmi/lsd/lsd.sh':
                if overlay is not None:
                    data=overlay(n,data)
                    if not isinstance(data,bytes):
                        raise TypeError('Harman launcher overlay must return bytes')
                if libraries and audi:
                    marker=b'LD_LIBRARY_PATH=.:$GRAPHICS_DIR:'
                    if data.count(marker)!=1: raise ValueError('Unknown Audi library path')
                    data=data.replace(marker,b'LD_LIBRARY_PATH=/labgl:.:$GRAPHICS_DIR:')
                    data=data.replace(b"all=0,Ext.Power=5",b"all=2,Ext.Power=5,Fw.Startup=5,Fw.Domain=5,Ext.Startup=5,Fw.Error=5").replace(b"#VMOPTIONS=\"$VMOPTIONS -DDebug3DToConsole=true",b"VMOPTIONS=\"$VMOPTIONS -DDebug3DToConsole=true")
                    data=data.replace(b"JARS=$(find $BASE_DIR/lsd/jars/ -name '*.zip' -or -name '*.jar')",b'JARS="$BASE_DIR/lsd/jars/*.zip $BASE_DIR/lsd/jars/*.jar"')
                    data=data.replace(b'info "starting j9 ...."',b'echo "starting j9 ...."')
                    data=data.replace(b"-DLOG=all",b"-DpartialRenderingEnabled=false -DLOG=all")
                    data=data.replace(b'-jxe:$LSD_JXE &',b'-cp /labgl AudiStartup &')
                elif libraries:
                    marker=b'export LD_LIBRARY_PATH=$JAVA_HOME/bin:'
                    if data.count(marker)!=1:
                        raise ValueError('Unexpected Harman lsd.sh library path')
                    data=data.replace(marker,b'export LD_LIBRARY_PATH=/labgl:$JAVA_HOME/bin:')
                    waits=b'-DdsiTimeout=20000 -DdomainTimeout=120000'
                    if data.count(waits)!=1:
                        raise ValueError('Unexpected Harman DSI waits')
                    data=data.replace(waits,b'-DdsiTimeout=1500 -DdomainTimeout=10000')
                    start=b'$J9 $VMOPTIONS $BOOTCLASSPATH -jxe $HMI_JXE &'
                    if data.count(start)!=1:
                        raise ValueError('Unexpected Harman J9 command')
                    data=data.replace(start,b'$J9 $VMOPTIONS $BOOTCLASSPATH -cp /labgl MmxStartup &')
                if manual:
                    path = b'$BASE_DIR/engdefs' if audi else b'/eso/hmi/engdefs'
                    data = data.replace(b'-Dde.audi.gem.path.esdfiles='+path,
                                        b'-Dde.audi.gem.path.esdfiles=/labeng')
                yield launcher,data,''
                copied=True
            if n.startswith('/eso/lib/factories/'):
                yield n[5:],b'',n
        if launcher and not copied:
            raise ValueError('Missing Harman lsd.sh')

    # Append a directory copy to keep all original file offsets (including
    # procnto) unchanged. Align new ELF payloads relative to load 0x80a00800.
    image=bytearray(raw[8:])
    start=struct.unpack_from('<I',image,32)[0]
    length,offset=struct.unpack_from('<II',image,start+12)
    if (start,length,offset)!=(0x1a108,0x172c,92):
        raise ValueError('Unexpected Harman stage-one directory')
    new_offset=len(image)-start
    image.extend(image[start+offset:start+length])
    struct.pack_into('<II',image,start+12,new_offset+length-offset,new_offset)
    image.extend(bytes(262144))
    out=raw[:8]+volume(image,extras(),len(image),prefix=0x808)
    if 0x80a00800+len(out)>=0x90000000: raise ValueError('MMX image overlaps reserved RAM')
    return out


def mmx(stock,stage=None,efs=None,app=None,libraries=(),*,overlay=None,audi=False,disk=None):
    import zlib
    decoder=zlib.decompressobj()
    raw=bytearray(decoder.decompress(stock[2048:],16<<20))
    if not decoder.eof or len(raw)!=(7099344 if audi else 6837164): raise ValueError('Unknown MMX image')
    if (stage is None)!=(efs is None): raise ValueError('Incomplete MMX runtime')
    full=stage is not None
    if audi:
        # The Audi boot list starts kdumper before procnto. Its physical
        # debug callback traps at 0xfe01fec8. Boot the original kernel directly.
        if struct.unpack_from("<II",raw,0x1a124)!=(0xe0000002,0xe0000003):
            raise ValueError("Unexpected Audi bootstrap order")
        struct.pack_into("<II",raw,0x1a124,0xe0000003,0)
        struct.pack_into("<I",raw,0x1a18c,2)  # clear bootstrap flag on kdumper inode
    edits=[
        # PPI 27 is already selected by startup. Program CNTV_TVAL from
        # qtime.timer_load and enable CNTV_CTL. The measured tick is 65000.
        (0x10b0,'08309ce50f30c3e308308ce50100a0e30c008ce5300091e5',
         '300091e5130f0eee0100a0e3330f0eee0000a0e30ef0a0e1'),
        # Return elapsed ticks as 65000 minus CNTV_TVAL.
        (0x1114,'04109ce500009ce504209ce5010032e1','e80d0fe3131f1eee010040e00ef0a0e1'),
        # Reload CNTV_TVAL to acknowledge each tick.
        (0x1168,'0100a0e30c008ce50ef0a0e1','e80d0fe3130f0eee0ef0a0e1'),
        (0x18798,'ffffffff','00000450'),
        (0x2d28,'0410a0e1','0212a0e3' if full else '0111a0e3'),
        (0x2578,'000093e5011c80e2010a80e2','0203a0e3011880e20000a0e1'),
        (0x5cea8,'37ff2fe1','0000a0e1'),
        (0x5ceb4,'37ff2fe1','0000a0e1')]
    for at,expected,new in edits:
        if audi: at={0x2d28:0x2cf4,0x2578:0x2544,0x5cea8:0x8deb0,0x5ceb4:0x8debc}.get(at,at)
        end=at+len(expected)//2
        if raw[at:end]!=bytes.fromhex(expected): raise ValueError(f'Unknown MMX instruction {at:x}')
        raw[at:end]=bytes.fromhex(new)
    launcher='labgl/lsd.sh' if libraries else 'lab/lsd.sh' if overlay is not None else None
    out=mmx_console(raw,full,launcher,any(n=='labgl/manual.sh' for n,_,_ in libraries),audi,disk)
    return stage_two(out,stage,efs,app,libraries,launcher,overlay,audi,disk) if full else out


def audi_ledger(full, graphics, manual):
    changes = MMX_CHANGES.copy()
    if full:
        changes.update(MMX_FULL_CHANGES)
    for before, after in [('0x80a03528','0x80a034f4'), ('0x80a02d78','0x80a02d44'),
                          ('0xfe05c6a8 and 0xfe05c6b4','0xfe08deb0 and 0xfe08debc')]:
        changes={key.replace(before,after):value for key,value in changes.items()}
    changes['mifs-stage1 kdumper']='Skip the missing debug callback at 0xfe01fec8 and enter the stock procnto bootstrap directly'
    if graphics:
        changes.update({
            'libKD.so NvEglRegClientApi':MMX_GL_CHANGES['libKD.so NvEglRegClientApi'],
            'dsistartup.json launcher':MMX_GL_CHANGES['dsistartup.json launcher'],
            '/labgl/AudiStartup.class':'Start OEM de.dreisoft.lsd.LSD, provide missing ignition through the power listener and send keys through ATIPKbdServices',
            '/labgl/lsd.sh':'Prepend the isolated libraries and startup class. Use shell globs and echo without find and info. Enable startup logging and full repaint because partial rendering left the pbuffer blank',
            '/labgl/libdisplayinit.so':'Supply the absent display window and the 1024x480 G22 viewport',
            'AudiStartup / CodingImpl.codingData':'Supply B9 sedan class 4, generation 9, derivative 1 for the empty K3345 model bytes. The absent RCC record otherwise causes InvalidCarCodingException in CarCodingHelper.',
            'AudiStartup / ATIP power and MenuEntryRegistry':'Report terminal 15 on and standstill because the simulated MMX has no ignition or vehicle bus',
            'AudiStartup / HMICar, SMCar, AppCar and DSICarComfort':'Start missing bundles, publish component readiness and comfort options, acknowledge locking, easy entry and wiper requests without an ECU',
            'AudiStartup / AppSettings and DSICarTimeUnitsLanguage':'Start the Settings bundles, enable adaptation 20, supply clock and unit options and repeat terminal 15 for the late TimeHandler. Send virtual clock samples and report AppSettings ready to unlock Date & time',
            '/labgl/audi.properties and AUDI-SAVE':'Bridge supported K3345 comfort, clock, tone, station and preset values to a local profile because guest persistence is volatile. Restore the saved station during the initial 88.3 MHz tune',
            'AudiStartup / ATIPAudio, HMIAudioService and DSISound':'Report an available FM source, amplifier and tone ranges and echo control values without audio hardware',
            'AudiStartup / AMFM tuner and MemoryListHandler':'Publish three synthetic stations and preset slots and acknowledge tuning because no radio receiver is attached',
            '/labgl/libeal.so 0x6e27c':'Continue after missing dm_ipte video service. External video remains unavailable',
            '/labgl/libeal.so 0x2e1d74 and embedded Tegra records':'Select Kanzi GLSL for ANGLE. Substitute reflected GLES materials for Tegra-only programs without shader source',
            '/labgl/libEGL.so and libGLESv2.so':'Bridge EAL graphics to host ANGLE, including the two missing NV clock callbacks and mixed element and vertex buffers',
        })
        if manual:
            changes['/labgl/AudiStartup.class / Engineering and Development']='Replace absent combo keys with KbdListener events 24 and 25 on terminal 0. Start HMIEngineering, SMEngineering and AppEngineering or AppDevelopment and report component readiness to avoid an initialization stall. Set choice 112 to 0 for GEM in place of the missing RCC developer adaptation.'
            changes['/labgl/GemStore.class']='Route selected GEM EngineeringInfoService integer preferences to /mnt/persist/var/fw/gem because the remote DSI providers are missing. Use volatile memory without a profile. Forward other requests to the original provider.'
            changes['/labgl/labkey and manual.sh']='Pass local mouse and button input to AudiStartup. Use frame focus, rotary steps and key 16 for the controller-driven MMI'
    return changes
