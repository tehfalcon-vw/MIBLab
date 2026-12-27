"""Measured P0478T i.MX6 board and virtual boot-script changes."""
import struct
from formats import ifs
from storage import volume


def prepare(raw,items,hmi_mode=False,reserve=False,*,ipc_command=None):
    image=bytearray(raw[8:])
    if image[0x1c01c:0x1c020]!=b'\xff'*4: raise ValueError('Unexpected private base')
    struct.pack_into('<I',image,0x1c01c,0xa00000)
    if raw[0x1c034:0x1c04d]==b'startup-imx6x-mibstd2_cpu':
        if image[0x1c024:0x1c028]!=bytes([38,0,2,0]): raise ValueError('Unknown argv')
        image[0x1c024:0x1c028]=bytes([42,0,3,0])
        image[0x1c049:0x1c04d]=b'-P1\0'
        offset=0x36a8-8
    else:
        offset=0x36b4-8
    if struct.unpack_from('<I',image,offset)[0]!=0xe1a01311: raise ValueError('Unknown MMDC sizing')
    struct.pack_into('<I',image,offset,0xe3a01203 if reserve else 0xe3a01101)  # mov r1, #1 GiB
    script=next(b for n,b,_ in ifs(bytes(512)+image) if n=='/proc/boot/.script')
    if len(script)!=2640 or script[840:856]!=b'/sbin/devc-sermx':
        raise ValueError('Unexpected i.MX6 boot script')
    command=(b'exec 2>&1; echo MIBLAB-BEGIN; echo $KSH_VERSION; /bin/ls -l /j9/bin/j9; '
             b'echo J9-RUN; export JAVA_HOME=/j9; export LD_BOOTLIBRARY_PATH=$LD_LIBRARY_PATH; '
             b'/bin/on /j9/bin/j9 -jcl:foun11 -Xbootclasspath:/tsd/hmi/ifs/tsd.mibstd2.hmi.v2.jxe:/tsd/hmi/ifs/MIBHMI.jxe:/j9/lib/charconv.zip:/j9/lib/jclFoundation11/locale.zip -classpath /j9 LabCheck; '
             b'echo JAVA-EXIT:$?; sloginfo; /usr/bin/sleep 1; echo TIMER:$?; echo MIBLAB-END')
    if hmi_mode:
        config=next(b for n,b,l in ifs(bytes(512)+image) if n.endswith('/graphics.conf'))
        if image.count(config)!=1: raise ValueError('Unknown graphics profile')
        at=image.index(config)
        # Galcore hangs on missing GPU. Without an explicit sw composition
        # module, win_draw calls a null function. The physical IPU drops
        # writes to IPU_DISP_GEN. Virtual port 5 has no hardware layers.
        for entry,replacement in (
                (b'gpu-dlls = libGalcore-3dvg.so',b'#'),
                (b'blit-config = gc320v0',b'blit-config = sw'),
                (b'usage = gc320v0',b'usage = sw'),
                (b'   wfd-port-lvds0 = 1',b'   wfd-port-lvds0 = 0'),
                (b'wfd-port-lvds1 = 1',b'wfd-port-lvds1 = 0'),
                (b'wfd-port-virtual5 = 0',b'wfd-port-virtual5 = 1'),
                (b'pipeline = 2',b'#')):
            if config.count(entry)!=(3 if entry.startswith(b'usage') and offset==0x36a8-8 else 1): raise ValueError('Unexpected hardware graphics entry')
            config=config.replace(entry,replacement.ljust(len(entry)))
        image[at:at+len(config)]=config
        command=command.replace(b'on /j9/bin/j9 ',b'on /j9/bin/labj9 ')
        command+=b'; /bin/ksh /proc/boot/tsd.lab'
    if ipc_command is not None:
        command=ipc_command
    args=(b'/bin/ksh\0ksh\0-c\0'+command+b'\0PATH=/bin:/usr/bin:/sbin:/usr/sbin\0'
          b'LD_LIBRARY_PATH=/proc/boot:/lib:/usr/lib:/j9/bin:/tsd/hmi/ifs\0SYSNAME=nto\0')
    n=(12+len(args)+3)&~3
    rec=struct.pack('<H8xBB',n,3,3)+args
    # Keep the loader, banner, logger, pipe and primary serial driver.
    new=script[:132]+script[696:792]+script[828:948]+rec.ljust(n,b'\0')
    if len(new)>len(script): raise ValueError("Boot command exceeds script space")
    image=image.replace(script,new.ljust(len(script),b'\0'))
    start=struct.unpack_from('<I',image,32)[0]
    if hmi_mode or ipc_command is not None:
        # Keep all boot file positions intact. Relocate the directory after the
        # old image to make room for the application tree and its dependencies.
        end,pos=struct.unpack_from('<II',image,start+12)
        if (end,pos)!=(9180,92): raise ValueError('Unexpected boot directory')
        newpos=len(image)-start
        image.extend(image[start+pos:start+end])
        struct.pack_into('<II',image,start+12,newpos+end-pos,newpos)
        image.extend(bytes(256*1024))
        return raw[:8]+volume(image,items,len(image),prefix=8)
    # Move five early files as a group, leaving procnto at its stock address.
    delta=len(image)-(start+9180)
    image.extend(image[start+9180:start+12016])
    for i in (564,612,672,728,788):
        off=struct.unpack_from('<I',image,start+i+24)[0]
        if not 9180<=off<12016: raise ValueError('Unexpected early extent')
        struct.pack_into('<I',image,start+i+24,off+delta)
    image[start+9180:start+12016]=bytes(2836)
    return raw[:8]+volume(image,items,start+12016,prefix=8)


def local_root(body,v):
    # startup sets r1,r2,r3 to the three imx6.root/app clock channel names,
    # constructs ClockManagerIMX6 then calls tsd::common::system::Thread::start().
    pos=0x11bcc if v=="plus" else 0x11bc8
    if body[pos-12:pos+4]!=bytes.fromhex('c5be01eb0400a0e1d05b9fe5d1f6ffeb'):
        raise ValueError('Unknown ClockManager startup')
    return body[:pos]+bytes.fromhex('0000a0e1')+body[pos+4:]


def local_services(body,v,native=False):
    """Bind the standalone root domain to the RAM-backed HMI volume."""
    mount=b'iMX6.MountHMI' if v=='plus' else b'iMX6.MountJxe'
    base=body.split(b'service iMX6.DispMg')[0].split(b'service iMX6.NavLibIfs')[0]
    early=b'service dsi.early_apps\n   requires dsi.root\n   autostart yes'
    if (body.count(b'service iMX6.DispMg')!=1 or body.count(b'service dsi.root\n')!=1
            or base.count(b'service '+mount+b'\n')!=1 or body.count(early)!=1):
        raise ValueError('Unknown cpu.conf domain declarations')
    # Without dsi.root, DSIStartup reports error 80 for domain 1, awaited 8.
    services=base+b'\nservice dsi.root\n   requires '+mount+b'\n\n'+early+b'\n'
    if native:
        audio=b'iMX6.AudioMgr' if v=='nav' else b'iMX6.audio'
        proxy=b'proxyservice '+audio+b'\n   proxy J5e.AudioMgr J5e\n'
        if body.count(proxy)!=1:
            raise ValueError('Unknown J5e.AudioMgr proxy')
        services+=b'\n'+proxy
    # Domain 9 and then domain 2 report the same unavailable-service status
    # after the early persistence reads and skin initialization complete.
    for name in (b'audio',b'tuner',b'media',b'address',b'car',b'blue',b'phone',b'mirrorlink',b'smartphone'):
        if body.count(b'service dsi.'+name+b'\n')!=1: raise ValueError('Unknown DSI service')
        dependency=audio if native and name==b'audio' else b'dsi.root'
        services+=b'\nservice dsi.'+name+b'\n   requires '+dependency+b'\n   autostart yes\n'
    if body.count(b'service dsi.picturestore\n   requires dsi.media')!=1:
        raise ValueError('Unknown picture store service')
    return services+b'\nservice dsi.picturestore\n   requires dsi.media\n   autostart yes\n'


def rtc_start(utc=None):
    """Seed only the unprovisioned P0478T clock, as each QNX clock starts."""
    import time
    epoch = int(time.time()) if utc is None else int(utc)
    # Keep 32-bit QNX time_t in range, including the readback window.
    if not 1356998520 <= epoch <= 0x7fffffff - 30:
        return b'echo PQ-RTC-INVALID-HOST\n'
    stamp = time.strftime('%Y%m%d%H%M.%S', time.gmtime(epoch))
    # J5 starts at midnight UTC on 1 January 2013. ClockManagerIMX6
    # receives that same initial value later. Waiting for both before
    # setting J5 caused a wall-clock jump during its first watchdog wait.
    return b"""(
    waitfor /net/J5/bin/date 15 || { echo PQ-RTC-UNAVAILABLE; exit 1; }
    left=16
    result=
    while test "$left" -gt 0; do
        if test -z "$result"; then
            j5=$(on -f J5 /bin/date -u -t) || break
            if test "$j5" -ge 1356998520; then
                result=PQ-RTC-PRESERVED
            elif test "$j5" -ge 1356998400; then
                on -f J5 /bin/date -u @STAMP@ >/dev/null || break
                result='PQ-RTC-SET @UTC@'
            fi
        fi
        imx=$(date -u -t) || break
        if test -n "$result" && test "$imx" -ge 1356998400; then
            if test "$imx" -lt 1356998520; then
                peer=$(on -f J5 /bin/date -u '+%Y%m%d%H%M.%S') || break
                date -u "$peer" >/dev/null || break
                imx=$(date -u -t) || break
            fi
            j5=$(on -f J5 /bin/date -u -t) || break
            echo "$result" "$imx" "$j5"
            exit 0
        fi
        left=$((left - 1))
        sleep 1
    done
    echo PQ-RTC-FAILED
) &
""".replace(b'@STAMP@', stamp.encode()).replace(b'@UTC@', str(epoch).encode())


def dsi_launcher(body):
    entry=b' de.vw.mib.MIBMain'
    if body.count(entry)!=1: raise ValueError('Unknown MIBMain entry')
    return body.replace(entry,b' -classpath /j9 TechnisatDsi'+entry)


def j5_bridge():
    return _bridge('labj5.so', 'j5.c')


def vault_clock():
    return _bridge('pqclock.so', 'pqclock.S')


def _bridge(name, source):
    from . import prebuilt
    from pathlib import Path
    import subprocess, tempfile
    body=prebuilt.read('arm/'+name)
    if body is not None: return body
    with tempfile.TemporaryDirectory() as tmp:
        lib=Path(tmp)/name
        subprocess.run(['arm-none-eabi-gcc','-march=armv7-a','-marm','-Os','-shared',
                        '-fPIC','-nostdlib','-Wl,--hash-style=sysv,-soname,'+name,
                        '-o',lib,Path(__file__).parent/'guest'/source],check=True)
        return lib.read_bytes()
