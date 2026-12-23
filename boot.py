"""Bounded offline boots of the two known Delphi P0867D STDB images."""
from pathlib import Path
import hashlib
import json
import os
import re
import socket
import struct
import subprocess as sp
import tempfile
import time

HERE=Path(__file__).resolve().parent
# Preserve disks in the original workspace. Standalone clones use ignored local storage.
WORK=HERE/'work'/'delphi-boots'
if HERE.parent.name=='outputs' and (HERE.parent.parent/'work'/'delphi-boots').is_dir():
    WORK=HERE.parent.parent/'work'/'delphi-boots'
ARCHIVE=Path.home()/'Downloads'/'MST2_US_VW_P0867D_MU0867.7z'
QEMU='/opt/homebrew/bin/qemu-system-arm'
VARIANTS={
    'plus': ('STD2Plus_NAR_VW/AP_ZR_BASE4',2048,
             '60576c2fb8fa01d472beb576830389708c094c6b922f66db81812f4f2b5685c8'),
    'nav': ('STD2Nav_NAR_VW/AP_ZR_NAV2',3072,
            '43f83c06c080eb1e4acfa5b6d938982fc3a5688ff14c756e9690a4c982a28935')
}
# These are static, RAM-backed responses, not actual J6 peripherals.
REGISTERS={
    0x48020014:0x60,      # UART TX ready
    0x4ae06110:2,         # 20 MHz clock source
    0x4a00516c:0x3200, 0x4a005170:1,  # PLL ratios
    0x4a080014:1, 0x4a084c04:2,      # peripheral status polls
    0x4b30004c:2,         # QSPI transfer completion, no backing flash
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def guest_command(image, command):
    # Replace only the first ksh invocation in a disposable boot-script record.
    marker=b'ksh\0ksh\0SYSNAME'
    if image.count(marker)!=1:
        raise ValueError('Unexpected shell layout')
    pos=image.index(marker)-12
    length=struct.unpack_from('<H',image,pos)[0]
    env_count=image[pos+11]
    entries=image[pos+12:pos+length].split(b'\0')[2:2+env_count]
    env=[x for x in entries if x.startswith((b'PATH=',b'LD_LIBRARY_PATH=',b'SYSNAME=',b'TERM=',b'SHELL='))]
    args=[b'ksh',b'ksh',b'-c',command]+env
    content=b'\0'.join(args)+b'\0'
    if b'\0' in command or len(content)>length-12:
        raise ValueError('Diagnostic command too long or contains NUL')
    copy=bytearray(image)
    copy[pos+10:pos+12]=bytes((3,len(env)))
    copy[pos+12:pos+length]=content.ljust(length-12,b'\0')
    return bytes(copy)


def compile_plugin(directory,display=False):
    flags=sp.check_output(['/opt/homebrew/bin/pkg-config','--cflags','glib-2.0'],text=True).split()
    sp.run(['/usr/bin/clang','-O2','-dynamiclib','-undefined','dynamic_lookup',
            '-I/opt/homebrew/opt/qemu/include',*flags,f'-DLAB_LCD={int(display)}',str(HERE/'uart.c'),
            '-o',str(directory/'uart.dylib')],check=True)


def load(variant, directory):
    prefix,ram,expected=VARIANTS[variant]
    cache=WORK/(variant+'.data')
    if not cache.exists():
        member=prefix+'/STDB/1/default/STDB.bin'
        data=sp.check_output(['/opt/homebrew/bin/7zz','x','-so',str(ARCHIVE),member])
        if digest(data)!=expected:
            raise ValueError('Unexpected Delphi boot container')
        temp=directory/'verified.data'
        temp.write_bytes(data)
        temp.replace(cache)
    data=cache.read_bytes()
    if digest(data)!=expected:
        raise ValueError('Cached STDB differs from the measured image')
    entry,_,base=struct.unpack_from('<III',data,512+12)
    size=struct.unpack_from('<I',data,512+36)[0]
    if (entry,base)!=(0x88000c40,0x88000000):
        raise ValueError('Unexpected image header')
    return data[512:512+size],ram,entry,base


def boot(variant,mode,script=None,disk=None,display=False):
    from miblab import check_network
    check_network()
    WORK.mkdir(parents=True,exist_ok=True,mode=0o700)
    result=Path(tempfile.mkdtemp(dir=WORK,prefix=variant+'-'+mode+'-'))
    runtime=mode in ('j9','hmi')
    if disk and (not runtime or not re.fullmatch('[A-Za-z0-9_-]{1,48}',disk)):
        raise SystemExit('Use a simple disk name with j9 or hmi')
    if display and mode!='hmi':
        raise SystemExit('--display-test requires hmi')
    drive=WORK/f'{variant}-{disk}.raw' if disk else None
    resume=bool(drive and drive.exists())
    if resume and (drive.is_symlink() or drive.stat().st_size!=16*1024*1024):
        raise SystemExit('Expected a local MIBLab 16 MiB disk')
    saved=False
    frames=[]
    with tempfile.TemporaryDirectory(dir=result) as tmp:
        directory=Path(tmp)
        image,ram,entry,base=load(variant,directory)
        original=digest(image)
        if runtime:
            from storage import build
            image=build(image,variant,mode,directory,resume,display)
        elif mode=='probe':
            image=guest_command(image,b'echo MIBLAB-BEGIN; uname -a; echo $KSH_VERSION; pidin ar; echo MIBLAB-END')
        elif mode=='script':
            snippet=script.read_bytes()
            if not snippet.strip() or len(snippet)>140:
                raise ValueError('Supply 1 to 140 bytes of guest shell text')
            image=guest_command(image,b'echo MIBLAB-BEGIN\n'+snippet+b'\necho MIBLAB-END:$?')
        (directory/'image.bin').write_bytes(image)
        # Minimal exception vectors. Monitor calls return immediately without a service.
        vectors=[0xeafffffe]*8
        vectors[2]=0xe1b0f00e
        (directory/'rom.bin').write_bytes(struct.pack('<8I',*vectors))
        compile_plugin(directory,display)
        cmd=[QEMU,'-M',f'virt,secure=on,virtualization=on,gic-version={2 if runtime else 3}',
             '-cpu','cortex-a15','-accel','tcg','-m',str(ram),'-smp','1',
             '-nodefaults','-no-user-config','-nic','none','-display','none',
             '-monitor','stdio' if drive or display else 'none','-serial','none','-no-reboot','-bios','rom.bin',
             '-plugin','./uart.dylib',
             '-device',f'loader,file=image.bin,addr={base:#x},force-raw=on',
             '-device',f'loader,addr={entry:#x},cpu-num=0',
             '-d','in_asm','-dfilter','0x88000000+0x800000,0xfe000000+0x1000000,0x100000+0x2000000',
             '-D','trace.log']
        if display:
            # Synthetic DSS PLL status to let the Jacinto driver pass its first wait.
            cmd+=["-device","loader,addr=0x58004304,data=0x7ff,data-len=4"]
        for addr,val in REGISTERS.items():
            cmd+=['-device',f'loader,addr={addr:#x},data={val:#x},data-len=4']
        if runtime:
            cmd+=['-device','loader,file=images.raw,addr=0x62000000,force-raw=on']
        if resume:
            (directory/'saved.raw').write_bytes(drive.read_bytes())
            cmd+=['-device','loader,file=saved.raw,addr=0x60000000,force-raw=on']
        check_network()
        with (result/'qemu.log').open('wb') as log:
            proc=sp.Popen(cmd,cwd=directory,stdin=sp.PIPE if drive or display else sp.DEVNULL,stdout=log,stderr=log)
            try:
                until=time.monotonic()+(95 if display else 20 if mode=='hmi' else 10 if runtime else 5)
                data=b''
                while time.monotonic()<until and proc.poll() is None:
                    time.sleep(.05)
                    path=directory/'uart.log'
                    data=path.read_bytes() if path.exists() else b''
                    if (runtime and b'MIBLAB-END' in data) or (not runtime and b'flash devices' in data and (mode=='stock' or b'MIBLAB-END' in data)):
                        time.sleep(.15)
                        break
            finally:
                if proc.poll() is None:
                    if (drive or display) and b'READ:MIBLAB' in data and b'MIBLAB-END' in data:
                        commands=['stop']
                        if drive:
                            commands.append('pmemsave 0x60000000 0x1000000 disk.raw')
                        if display:
                            commands.append('pmemsave 0x61000000 0x1000000 capture.raw')
                        proc.stdin.write(('\n'.join(commands)+'\nquit\n').encode())
                        proc.stdin.flush()
                    else:
                        proc.terminate()
                    try:
                        proc.wait(timeout=2)
                    except sp.TimeoutExpired:
                        proc.kill()
                        proc.wait()
        snapshot=directory/'disk.raw'
        if drive and snapshot.exists() and snapshot.stat().st_size==16*1024*1024:
            raw=snapshot.read_bytes()
            if raw[510:512]==bytes.fromhex('55aa') and b'MIBLAB' in raw and (not resume or b'PREVIOUS:MIBLAB' in data):
                snapshot.replace(drive)
                saved=True
        capture=directory/'capture.raw'
        if display and capture.exists() and all(f'COPIED:{i}'.encode() in data for i in (1,2,3)):
            from display import extract
            frames=extract(capture.read_bytes(),result)
        for name in ('uart.log','mmio.log','trace.log'):
            if (directory/name).exists():
                (directory/name).replace(result/name)
    print('Local logs',result)
    if not (result/'uart.log').exists():
        raise SystemExit((result/'qemu.log').read_text())
    uart=(result/'uart.log').read_bytes()
    text=re.sub(rb'[^\x20-\x7e\n]',b'',uart).decode()
    trace=(result/'trace.log').read_bytes()
    markers={'startup':'0x88000c40:', 'kernel':'0xfe05bb84:', 'shell':'0x00104114:'}
    evidence={k:v.encode() in trace for k,v in markers.items()}
    evidence['banner']='Welcome to QNX Neutrino' in text
    if mode!='stock':
        evidence['command']='MIBLAB-BEGIN' in text and 'MIBLAB-END' in text
    if mode=='probe':
        evidence['version']='QNX localhost 6.5.0' in text
        evidence['pid1']=bool(re.search(r'\b1 procnto-smp-instr',text))
    if mode=='script':
        evidence['exit_zero']='MIBLAB-END:0' in text
    if runtime:
        evidence.update(qnx4='/dev/hd0t77 on /ramdisk type qnx4' in text,
                        fat16='/dev/hd1 on /assets type dos' in text,
                        writable='READ:MIBLAB' in text,
                        images=bool(re.search(r'115280188 .*?/extbin/apps/hmi/Resources/skin0/images.mcf',text)),
                        j9='IBM J9 2.3 QNX arm-32' in text and 'VERSION:0' in text,
                        timer='CLOCK-TICK' in text)
        if drive:
            evidence['disk_saved']=saved
        if resume:
            evidence['previous_write']='PREVIOUS:MIBLAB' in text
    if mode=='hmi':
        child=re.search(r'CHILD:(\d+)',text)
        evidence.update(managed='Starting managed bundles' in text,
                        live_j9=bool(child and 'HMI-ALIVE:'+child[1] in text and
                                     re.search(r'\b'+child[1]+r'\s+/ifs2/j9 ',text)),
                        no_fatal_error=not any(x in text for x in ('Unhandled exception','Exception in thread','Memory fault','Shutdown[')))
    if display:
        from display import startup
        services=startup(text)
        evidence.update(pixmap_readback='PIXMAP:0' in text,
                        cpu_blit_test='MIBLAB-CPU-BLIT:PASS' in text,
                        root_ready='ROOT' in services['ready'],
                        early_apps_ready='EARLY_APPS' in services['ready'],
                        display_j9=bool(child and 'DISPLAY-J9-ALIVE:'+child[1] in text))
        evidence['screen_device']='SCREEN:yes' in text
        evidence['root_framebuffer']='buffer size = 800x480' in text and 'class = framebuffer' in text
        evidence['captured_three']=len(frames)==3
        evidence['lcd_ack']='lcd1_Enable wait timed out' not in text and bool(re.search(
            rb'DSS .* R 58001040 02000309', (result/'mmio.log').read_bytes()))
        print('Root buffers captured',len(frames),'with nonuniform pixels',sum(not f['uniform'] for f in frames))
        print('Fully operable domains',services['ready'])
        print('Domain timeouts',services['timed_out'])
        print('First screen timeout',services['first_screen_timeout'])
    summary=dict(disk=disk,resumed=resume,display_test=display,variant=variant,mode=mode,original_sha256=original,guest_sha256=digest(image),
                 network_tests='denied',qemu=sp.check_output([QEMU,'--version'],text=True).splitlines()[0],
                 evidence=evidence)
    if display:
        summary['services']=services
        summary['display']=dict(buffers=frames,empty_window_list='windows = (none)' in text,
                                hmi_rendering_verified=False)
    (result/'summary.json').write_text(json.dumps(summary,indent=2)+'\n')
    (result/'console.txt').write_text(text)
    if runtime:
        for line in text.splitlines():
            if any(key in line for key in ('READ:', 'PREVIOUS:', 'type qnx4','type dos','IBM J9 2.3','VERSION:', 'CLOCK-TICK','Starting HMI','Starting managed','TextLayoutManager initialized','HMI-ALIVE:', 'SCREEN:', 'SAL_Connect','Screen startup failed','Resource not exists')):
                print(line[:240])
    else:
        print(text[:2500])
    print(evidence)
    if display:
        print('VW HMI unverified. Empty window list observed:',summary['display']['empty_window_list'],
              'All-zero buffers:',sum(f['all_zero'] for f in frames),'of',len(frames))
    return int(not all(evidence.values()))
