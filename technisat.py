"""Network-denied Technisat P0478T QNX and J9 probe."""
from shims import host_tools, pq_nv, pq_disk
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
from shims.technisat import prepare,local_root,local_services,dsi_launcher,rtc_start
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


def pq_board_coding(nar, records):
    """Supply the paired North American board only when no user coding exists."""
    if not nar or 'coding' in records:
        return None
    import json
    folder = host_tools.resources if host_tools.bundled else HERE/'desktop'
    raw = bytes.fromhex(json.loads((folder/'ts.json').read_text())['defaults']['coding'])
    if len(raw) != 25 or raw[9] != 0x22:
        raise ValueError('Invalid P0478T NAR tuner coding')
    return raw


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
                        yield 'proc/boot/cpu.lab',local_services(body,v,native=native and pq_nv.native_audio()),''


def audio_close(script):
    """Allow a transient J5 Qnet file handle to close before checkpointing."""
    command = b'umount /mnt/persist || { echo LABFS-FAILED; exit 1; }'
    if script.count(command) != 1:
        raise ValueError('Unknown PQ shutdown script')
    return script.replace(command, b"""pq_attempt=0
while ! umount /mnt/persist; do
    pq_attempt=$((pq_attempt+1))
    if test "$pq_attempt" -ge 6; then echo LABFS-FAILED; exit 1; fi
    echo PQ-UNMOUNT-RETRY
    sleep 1
done""")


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
    # PersMaster probes the remote path as soon as Qnet is online.
    # Mount once, retaining the usual position of the user startup hooks.
    return script.replace(network,b""". /labfs/mount.sh
vault=/tsd/var/persistence/.persistence.vault
if test -s "$vault"; then echo PQ-VAULT-RESTORED; fi
if test -s /tsd/var/radio/LearnMemoryAm.bin; then echo PQ-RADIO-RESTORED; fi
echo 1 >/tmp/main-startup-no
/sbin/io-pkt-v6-hc -ptcpip stacksize=65535,enmap
waitfor /dev/socket 4
mount -Tio-pkt devn-tsd-imx6.so
/usr/sbin/gns -s
/bin/ksh /sbin/startup_qnet
ls /net
"""+rtc_start()).replace(b' -standalone ',b' -main=10.200.1.2 -swdlfile=/tsd/etc/system/swdl/cpu_swdl.conf ')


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
    from shims import car_images, swdl
    artwork=car_images.overlay(v,hmi) if manual else {}
    disk=vw_disk('technisat',v,profile_name,install)
    nar = native and pq_nv.nar_tuner(disk.path.with_suffix('.tuner'))
    board_coding = pq_board_coding(nar, swdl.records)
    def files():
        if disk:
            from storage import apps
            for name, data, link in disk.files_vw():
                if name == 'labfs/close.sh':
                    data = audio_close(data).replace(b'umount /mnt/persist', b'umount /dev/hd0t177.2')
                    # A running JVM can still hold files from the root overlay.
                    data = data.replace(b'echo PQ-UNMOUNT-RETRY', b'''if test "$pq_attempt" = 1; then
        /bin/slay -f -s TERM j9
        sync || { echo LABFS-FAILED; exit 1; }
    fi
    echo PQ-UNMOUNT-RETRY''')
                yield name, data, link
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
                yield from swdl.guest('tsd/etc/persistence/esd')
                if board_coding is not None:
                    yield 'labmedia/pq-coding', board_coding, ''
                yield from live.guest()
            if native:
                if pq_nv.edma_enabled():
                    from shims.technisat import vault_clock
                    yield 'labgl/pqclock.so',vault_clock(),''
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
                    mount = b'' if native else b'. /labfs/mount.sh\n'
                    b=b.replace(b'echo HMI-BEGIN',mount+b'/bin/ksh /labfs/hooks.sh startup || exit 1\necho HMI-BEGIN')
                    report_vault = b'''if test -s "$vault"; then echo PQ-VAULT-PRESENT; fi
if test -s /tsd/var/radio/LearnMemoryAm.bin; then echo PQ-RADIO-PRESENT; fi
''' if native else b''
                    b=b.replace(b'echo HMI-END',report_vault+b'. /labfs/close.sh\necho HMI-END')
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
            changes['board.dylib and monitor']='Model J5 A8 peripherals, boot monitor, M3 reset, interrupts and C674x including seven reserved startup bus accesses. No physical board.'
            changes['board.dylib M30 and M31 NVIC']='Use guest interrupt priorities and vector order for simultaneous SysTick, PendSV, inter-core and mailbox requests. Fixed ordering let equally ranked mailbox interrupts overtake SysTick.'
            changes['board.dylib M30 McSPI2 and pq_nv.py']='Back the missing 64 KiB SPI EEPROM with profile storage. Seed state records only and save on clean QNX6 close.'
            if pq_nv.native_audio():
                changes['board.dylib C674x audio startup']='Run DSP audio tasks with L2 fetch and SPMASK replay. Discard the single unbound zero byte at PC 0x81185048, bus address 24, before object binding.'
                changes['board.dylib C674x audio peripherals']='Expose observed clock, GPIO, McASP and EDMA registers for native audio initialization. Model PLL lock and status clears. Back McASP FIFO control 0x0a1a9008 and EDMA region access 0x0900025c for late stream setup. Clock audio DMA with silent input and a discard sink. No synthetic acknowledgements.'
                changes['j5.py GPIO 0x48422138']='Supply synthetic VW PQ variant straps for DeviceInfo and AudioMgr on '+v+'. Set DATAIN bits 4..0 to revision 2, the first supported J5e.Radio PQ revision with AM/FM I2C1 and DAB I2C2. Revision zero logged main hwVersion not supported.'
                changes['board.dylib C674x load timing']='Honor the compact load delay at 0x81188898 so A17 receives the audio buffer before the access at 0x81188a38.'
                changes['board.dylib C674x audio instructions']='Model the masked shift and SPKERNEL at 0x811858b0, the indexed halfword store and masked ADD in AM setup at 0x813d3146 and 0x813d31b4, and SUB, SHL and predicated XOR in the packer at 0x813d7ae0 and its caller. Also execute SPKERNEL 2,0 with its parallel store at 0x81184e58. Unhandled instructions stopped the DSP after tuning.'
                if pq_nv.edma_enabled():
                    changes['board.dylib M3 local_io']='Dispatch only the NVIC, 0x40000000 through 0x40001fff and peripheral window 0x48000000 through 0x55082fff. An empty hook on every direct memory poll at 0x41141050 delayed A8 IRQ delivery. All shared pages stay mapped and the guest executes every load.'
                    changes['board.dylib M3 block budget']='Post-reset M30 and M31 count Thumb instructions at translated block boundaries. Defer the first block exceeding 10000 instructions to the next slice, without skipping guest instructions. Per-instruction callbacks delayed A8, DSP and watchdog service.'
                    changes['board.dylib M3 exception return']='Resume the M3 dispatch loop after a guest exception return or PendSV yield for up to four extra passes. A full J5 tick per return delayed HWINFO and AudioMgr IPC during cold boot. Only the first pass advances SysTick.'
                    changes['board.dylib C674x idle interrupts']='End P0478T idle catch-up on the first enabled EDMA or Timer3 interrupt. Charging the remaining idle slice against a newly loaded CH8 buffer could overrun the stock AudioAmpOut refill.'
                    changes['board.dylib and j5.py AudioClient']='Observe the P0478T tsd.mibstd2.audio.audiomgr query at 0x25bb00 and first result at 0x25bb74. If outstanding for 32 ticks, space IRQ passes during its 1000 ms wait so DSP work does not starve the A8 event handler. Command 30 exhausted both waits on a Plus restart.'
                    changes['board.dylib CH8 timing']='Advance the audio device at the first execute packet after each 12500-cycle sample boundary. Deferring several samples to an A8 tick delayed EDMA. Observe both AudioAmpOut ping/pong error branches at 0x811eafc0 and 0x811eb700.'
                    changes['board.dylib EDMA dummy transfers']='AudioAmpOut at 0x811eb044 alternates CH8 reload CCNT between zero and 96 at 0x09004a5c and 0x09004a7c. A valid zero-byte descriptor consumes the event and follows the normal OPT completion and reload rules. Rejecting it stopped interrupts to both output tasks after a late swap.'
                    changes['board.dylib C674x EDMA']='Route enabled audio transfer completions through region 1, event 20 and the guest INTMUX so the stock INT6 handler can service them.'
                    changes['j5.py J9 startup']='Wait up to 65 seconds for J5e.AudioMgr.ready on Nav or J5e.Radio.ready and the first foreground 0x63 FM tune on Plus. Starting J9 earlier can leave the tuner on the initialization frequency.'
                    changes['j5.py IRQ30/33']='After the first tune, service pending I2C transfers even outside the 65-tick windows. A foreground band change delayed the first 0x61 FM_TUNE by 88 ticks. Recheck unmasked IRQ 30 and 33 up to four times between timer edges at 400 microseconds during FM or 180 otherwise. Allow two transfers ahead of a ready GPIO.'
                    changes['j5.py and board.dylib 0x61 AM scan']='Allow four bus checks at 180 microseconds on the background AM sweep without extending the FM sleep. Reusing the 3.5 ms delay on each station stretched one watchdog interval to 12.84 host seconds.'
                    changes['j5.py EDMA scheduling']='Allow up to 48 polls of DSP_BUSY before the next A8 interrupt pass. Reserve 1550 microseconds for 10000 ticks after imageloader asserts DSP reset at 0x48180a10 so Nav Radio can meet the startup dependency for AudioMgr. Leave 450 microseconds between routine passes. Keep the watchdog interval separate. The 3.5 ms FM worker delay drops to 1.2 ms once quality arrives, retaining the 65-tick I2C polling window.'
                    changes['board.dylib McASP sample clock']='Advance silent input at 48 kHz against the same cycle counter as Timer3 and TSCL to meet the 15 ms waits. Use 50000 clocks for idle task 0x81170f58 and target 19000 clocks in nine slices for short jobs. After three busy ticks allow up to 24 slices targeting 50000 executed clocks until idle. HD packing blocked native mailbox service during simultaneous band changes and scans.'
                    changes['board.dylib C674x SPLOOPD 8']='Overlap the two P0478T filter loops at 0x8124f192 and 0x81265928. Serial execution starved lower-priority mailbox work. Decode instructions at runtime and preserve SPMASK, delayed writes and the drain.'
                    changes['board.dylib INTCPS IRQ entry']='Resolve each one-shot request against MIR and NEWIRQAGR on the A8 at IRQ entry. A source could be masked after the host sampled MIR but before QNX read SIR_IRQ. Leave blocked device requests pending.'
                    changes['board.dylib INTCPS masked claims']='Observe every real A8 vector read against MIR and the in-service latch. Repeated masked timer claims overflowed the QNX interrupt stack while ASL was saving.'
                    changes['board.dylib INTCPS_SIR_IRQ and j5.py']='Deassert IRQ when the A8 reads the actual vector from 0x48200040. Fixed-duration pulses caused lost interrupts and repeated spurious acknowledgements. Bound the claim wait to 36 polls of 18 microseconds. Lower IRQ before clearing SIR in qtest. Wait for QNX MIR_SET and NEWIRQAGR before offering another vector. Check the live mask before each assertion. After ten 4 microsecond waits, poll at 32 microseconds for at most another 8 ms of host time. Retire a still asserted, claimed SIR atomically to prevent recursion and yield 64 microseconds on a spurious read instead of spinning. Allow the A8 another 280 microseconds after a busy DSP slice.'
                    changes['board.dylib C674x SPLOOP 2']='Decode the compact bit reduction used by tskHdrBandChange and tskHdrHousekeeping at 0x8140500c. Serial execution blocked mailbox service during the 200 ms FM tune timer. Retire one iteration every two cycles, including the overlapping epilogue.'
                    changes['board.dylib DSIAMFMTunerProxy']='Observe the stock selectStation frequency at 0x21cff4 on Plus and 0x21d01c on Nav. The scale uses selectFrequency at 0x21cc48 or 0x21cc70. The Java HD-mode log covers a single caller. Neither request is changed.'
                    if disk:
                        changes['ts.dylib, manual.sh and DSIPersistence.flushSQLDatabase']='Only on a deferred quit after PersMaster has stopped its 5 s timer, request a native vault flush over J9 DSI. With no motor state, the next 764 s timer is outside the quit deadline. The original result and QNX6 record are required.'
                        changes['TechnisatDsi and pqclock.so']='Expose the P0478T PersMaster snapshot interval through ts.dylib. Pace 5011/200 and 5052/0x101000000 on the original ASL thread so a previous eMMC flush cannot clear the new band selection. No record is copied or replaced by the host.'
                        changes['board.dylib PersMaster and ts.dylib quit']='After an AM/FM change, observe P0478T tsd.mibstd2.persistence.master writeBuffer 5052, eMMC item and successful flush. Hold quit through one quiet 5000-tick interval. An early Nav restart otherwise saves a vault without the selected station. If ASL wrote before DSI, after 10000 quiet ticks require two reads of the matching AmFm schema, common band plan and active frequency in the QNX6 vault across another successful 5000-tick interval. Recheck after unmount. Drain and recheck the watchdog with i.MX6 stopped. Never write a station from the host.'
                    changes['board.dylib J5e.Radio DigitalBandScan_Init']='Record the initial P0478T FM candidate and insertion decisions at 0x488428..0x4885a0 on Nav and 0xc8 earlier on Plus. The foreground can switch to AM after list creation, before the excluded FM station is reached.'
                    changes['board.dylib J5e.Radio AM timing']='Watch receiver 0x61 from Mute_entry to SetActTokenResponse. During band changes the worker can be held before I2C. Give the A8 additional host time from tick 65 up to its original 200 tick deadline. Plus 0x476e40 to 0x477070 and Nav 0x476f08 to 0x477138.'
                    changes['board.dylib J5e.Radio FM timing']='Observe Mute_entry through SetNewQuality separately on each receiver to measure queueing under simultaneous tuning. Background Plus 0x484a90 to 0x4925e8 and Nav 0x484b58 to 0x4926b0. Foreground Plus 0x497dd8 to 0x4ad4c4 and Nav 0x497ea0 to 0x4ad58c. Require the P0478T ARM prologue. Use the live intervals to schedule host time for both A8 workers through the 200 ms deadline, including queue time before the first I2C transfer. Pending watchdog and bus traffic take priority.'
                    changes['board.dylib J5e.Radio tune diagnostics']='Log P0478T AM and FM SetTuneError entries on both variants with a matching ARM prologue. The 0x61 AM path can time out without printing to the UART.'
                    changes['board.dylib C674x PaRAM polling']='While DSP interrupts are masked and the guest is reading CCNT, run up to 40 instruction slices near 600000 cycles per J5 tick. The regular nine-slice budget stretched two 20 ms waits to about 145 A8 ticks. No synthetic transfers or timeout suppression.'
                    changes['board.dylib C674x TSC']='Latch TSCH on MVC TSCL. A stale high word made J5e.Radio.DSP report a heartbeat interval near 4294960237 ms on rollover despite continuous native watchdog replies.'
                    changes['board.dylib C674x timing trace']='Observe the CCNT failure branch at 0x81212a10, first write to 0x0900449c, channel 36 frames and 15 ms waits at 0x81257660. Count failures even when guest logs are suppressed.'
                changes['board.dylib McASP GBLCTL']='Latch GBLCTL on the configured RX and TX bit clocks. Immediate readback let AudioMost pass McASP3 setup and block the task that programs CH36. RGBLCTL and XGBLCTL expose the requested bits immediately.'
                changes['pq_nv.py HWINFO']='Provision VW NAR namespace 0x80000001 key 4 only if all three EEPROM copies are erased.'
                changes['cpu.lab dsi.audio']='Bind the native J5e.AudioMgr proxy from cpu.conf so firmware audio events reach the J5 service.'
                changes['board.dylib i2c-omap35xx-j5 unit 0']='Model the audio control bus on IRQ 31 so ampcontrol register requests can finish.'
            changes['board.dylib i2c-omap35xx-j5 unit 1']='Model I2C IRQ 30 and GPIO2 IRQ 33 for J5e.Radio. Pins 18 through 20 signal readiness for Si4761 addresses 0x63 through 0x61 to avoid command timeouts. Report in-band FM completion on RSQ before INTACK. No physical RF input.'
            changes['board.dylib spi-dm816x.so McSPI0']='Serve stock FAST_READ through the 16-byte receive FIFO and IRQ 65. The single-byte boot interface left QNX waiting for RX and end-of-transfer interrupts.'
            changes['j5.py IRQ 67']='Pace timer delivery through 50000 ticks on the standard board and 25000 with native audio. Early acceleration lost native PCIe watchdog replies during radio startup.'
            changes['board.dylib J5 UART 0x48020000']='Keep A8 and M3 UART lines intact in j5.log. Board EEPROM diagnostics could split the AudioMgr readiness marker and trigger the J9 startup fallback.'
            changes['imx.dylib CPU root watchdog trace']='Record the stock 10 s timer calls at 0x1160a4/0x1160a8 and timeout arm at 0x116e18/0x116e1c in qemu.log. Accepted response counts alone can miss an expiry on i.MX6.'
            changes['imx.dylib and qtest']='Route PCIe doorbells, DMA, mailbox, timer and GPIO between the two emulated processors.'
            if board_coding is not None:
                changes['TechnisatDsi P0478T NAR tuner coding']='Supply the missing diagnosis record 28180695/1 via /labmedia/pq-coding. Byte 9 selects NAR on AM and FM so the HMI and both J5 FM receivers agree. Keep the existing SDS, navigation and RVC flags. Only on new or reset desktop profiles. User coding always wins.'
            changes['TechnisatDsi DSIPersistence.readBuffer 5052']='Let J5 PersMaster answer AM/FM reads without the standalone missing-key reply, which can replace the saved station with the default.'
            changes['/labgl/labwait and ts.dylib']='Wait for native DSI, MCP and HMI mount before launching J9. Earlier launch timed out in DSI.'
            changes['/tsd/var/persistence']='Expose the factory QNX6 data partition over Qnet before J5e.PersMaster opens /net/imx6/tsd/var/persistence/.persistence.vault. Missing storage caused repeated eMMC flush failures.'
            changes['/tsd/var/radio']='Map J5 Radio station data to the matching i.MX6 profile. The stock /cpu link resolves to /net/imx6 and LearnMemoryAm.bin needs a writable parent.'
            changes['/proc/boot/tsd.lab J5 and i.MX6 RTC']='Use stock /bin/date over Qnet to seed the J5 fallback clock from the boot UTC, then sync the i.MX6 fallback from J5. Without a battery clock, Radio treats saved AM observations as new on restart.'
            changes['/tsd/var/root']='Volatile reset counters because J5 storage is session-local.'
        else:
            changes['/sbin/io-pkt-v6-hc']='Guest-only loopback for ComMgr after socket failed. No hardware driver, Qnet, external NIC or host service.'
            changes['/tsd/bin/root/tsd.mibstd2.cpu.root '+('0x111bcc' if v=='plus' else '0x111bc8')]='Omit ClockManagerIMX6 thread because absent J5 clock channels trigger ClockManagerIMX6.cpp:120 assertion'
            if manual: changes['/labgl/labj5.so (tsd.mibstd2.cpu.root)']='Simulate missing J5 heartbeat by rearming the native ten-second timer every four seconds'
        changes['/proc/boot/cpu.lab']='Bind dsi.root to MountHMI or MountJxe in place of J5 persistence, keypanel, BAP and hardware display manager. Retain dsi.early_apps so startup domain 1 can reach 8 instead of error 80.'
        changes['/tsd/hmi/runHMI.sh and /j9/TechnisatDsi.class']='Wrap original MIBMain to deliver ignition ON and fallback persistence responses via real DSIPowerManagement and DSIPersistence listeners. The full persistence path is unavailable, so return INVALID_KEY on readBuffer for WORKUNIT_EARLY_PERSISTENCE (IDs 5000 and 5050) and readInt for WORKUNIT_BAP_PQ.'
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
        swdl.save(result)
        changes.update(swdl.vehicle_ledger('/j9/'))
        changes['/j9/SwdlPreview.class, TouchBridge and TechnisatDsi']=swdl.STD
        changes['/tsd/etc/persistence/esd/MIBLab_SWDL.esd and /labmedia']=swdl.LEDGER
        changes['/j9/TouchBridge.class']='Send framebuffer coordinates via labkey and /tmp/miblab.coords to GestureEventDispatcher because there is no physical touchscreen. The original HMI handles hit testing.'
        changes['/labgl/labkey and /labgl/manual.sh']='Send physical key codes through guest-only /tmp/miblab.key instead of the automatic menu-radio-menu test.'
    if disk:
        changes['/labfs and /sbin/devb-ram']='Stock devb-sdmmc-mx6q_mibstd2 uses USDHC4 at 0x0219c000 IRQ 57 for the first QEMU SD device. P0478T mount_root mounts hd0t177 and .1 read-only and .2 writable. Stage system patches at /mnt/pqroot before boot. Link /mnt/persist to /tsd/var/miblab for older hooks. devb-ram handles removable disks and legacy import only.'
        changes['labfs/close.sh']='On a busy QNX6 data volume after shutdown hooks, ask J9 to exit with TERM, sync and retry normal unmount for up to five seconds. Never checkpoint a busy disk.'
        if disk.legacy:
            changes['/dev/legacy0']='Import the previous '+disk.legacy.suffix+' profile read-only at 0x44000000 before running hooks. Preserve the original file.'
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
            board=DesktopBoard(stack,Path(tmp),v,cmd,
                               disk.path.with_suffix('.eeprom') if disk else None, nar=board_coding is not None)
        if disk: disk.configure(cmd,Path(tmp))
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
                        if disk and b'LABFS-CLOSED' in data:
                            if not pq_disk.mounted(data):
                                raise RuntimeError('Incomplete P0478T mounts. Retaining previous profile.')
                            if native:
                                # RADIO_KHZ is published only on changes after startup.
                                station = struct.unpack_from('<I', board.events, 144)[0]
                                if station and pq_disk.saved_radio(Path(tmp)/'snapshot.raw', nar=board.nar) != station:
                                    raise RuntimeError('Radio checkpoint changed during unmount. Retaining previous profile.')
                            disk.checkpoint(q,Path(tmp), pause=board.stop_for_checkpoint if native else None)
                            if native and disk.saved: board.checkpoint()
                        break
            finally:
                if q.poll() is None:
                    if native and disk and not disk.saved and not board.closed and not board.error:
                        board.drain_reply()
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


PROCESS_COMMANDS = {'mibmain': r'/j9/bin/j9 .* de\.vw\.mib\.MIBMain',
               'screen': r'/sbin/screen -c /usr/lib/graphics/iMX6X/graphics\.conf',
               'root': r'/tsd/bin/root/tsd\.mibstd2\.cpu\.root -(?:standalone|main=10\.200\.1\.2) .*'}


# The second line has no timestamp. Both lines must name the same namespace.
DECLARATION_WARNING = (
    r'Could not load declaration data for module [^,\n]+,'
    r' [^\n]* namespace = (\d+), key = \d+\) *\r*\n\n?'
    r'Using defaults values instead! Cause: Invalid data for NS=\1, key=\d+ cause=data is null')


def j9_identity(initial, final, log):
    """Require exactly one J9 command in each sample, with one intact reference.

    pidin writes a long row in 1024-byte chunks. The shared UART can insert
    J9 logs at either boundary or both, even in the final snapshot. Never
    remove arbitrary text from a command or compare just its PID.
    """
    row = re.compile(r'^[ \t]*\d+ ' + PROCESS_COMMANDS['mibmain'] + r'[ \t]*$', re.M)
    intact = []
    for sample in (initial, final):
        if len(re.findall(r'\b\d+ /j9/bin/j9 ', sample)) != 1:
            return False
        intact.append([s for s in row.findall(sample) if not re.search(log, s)])
    if all(intact):
        return intact[0] == intact[1]
    if not any(intact):
        return False
    full = (intact[0] or intact[1])[0]
    other = initial if intact[1] else final
    if not full.isascii():
        return False
    start = other.find(full[:1024])
    if start < 0:
        # Short pidin rows can share one UART write with a timestamped
        # record. Require the complete reference after removing that log.
        if len(full) <= 1024:
            return row.findall(re.sub(log + r'.*\n', '', other)) == [full]
        return False
    prefix = other[other.rfind('\n', 0, start)+1:start]
    if prefix and not re.match(log, prefix):
        return False
    end = start + min(len(full), 1024)
    open_record = bool(prefix)
    for index in range(1024, len(full), 1024):
        part = full[index:index+1024]
        at = other.find(part, end)
        if at < 0:
            return False
        gap = other[end:at]
        # The logger may resume after the next pidin chunk solely to
        # terminate its interrupted line. Accept this exact LF only with
        # a preceding, unterminated, verified timestamped record.
        if gap == '\n' and open_record:
            open_record = False
        elif gap:
            # Limit normalization to the gap between exact command chunks.
            # A nested UART writer contributes its own extra line ending.
            imx = r'\d\d:\d\d:\d\d\.\d{3}\t\[Error\]\t\[iMX6\.[\w.]+\]\t.+'
            record = rf'^{log}(?:{DECLARATION_WARNING}(?:{imx}\n)?|.+TS-PERSISTENCE-EMPTY\n)$'
            lines = re.sub(record, lambda m: m[0].replace('\n', ' '),
                           gap.removeprefix('\n'), flags=re.M).splitlines()
            if not lines or not re.match(log, lines[0]):
                return False
            if any(not re.match(log, line) and not line.startswith(
                    ('java.lang.Exception:', '\tat ')) for line in lines[1:]):
                return False
            open_record = not gap.endswith('\n') and bool(re.match(log, lines[-1]))
        end = at + len(part)
    return other.startswith('\n', end)


def serial_identity(text, name):
    """Require one intact pidin row and an exact copy after UART deinterleaving."""
    before, sep, after = text.partition('FINAL-PROCESSES\n')
    initial = before.partition('SNAPSHOT\n')[2]
    final, end, _ = after.partition('FINAL-END\n')
    if not sep or not end or not initial:
        return False
    command = PROCESS_COMMANDS[name]
    row = re.compile(r'^[ \t]*(\d+ ' + command + r')[ \t]*$', re.M)
    # The J9 level is right-aligned (two spaces for ERROR, three for INFO).
    log = r'\d{10,13} +(?:INFO|WARN|ERROR|DEBUG|TRACE|FATAL) \[0x[\da-fA-F]+, 0x[\da-fA-F]+, 0x[\da-fA-F]+\] '
    # J9 also emits a two-line persistence warning. Its second line can
    # run straight into pidin. Match both lines including the namespace,
    # then restore only the lost record boundary before the PID field.
    warning = re.compile('^' + log + DECLARATION_WARNING
                         + r'(?=[ \t]+\d+ /(?:sbin/screen |tsd/bin/root/|j9/bin/j9 ))', re.M)
    initial = warning.sub(r'\g<0>\n', initial)
    final = warning.sub(r'\g<0>\n', final)
    if name == 'mibmain':
        return j9_identity(initial, final, log)
    expected = row.findall(final)
    if len(expected) != 1:
        return False
    if row.findall(initial):
        return (row.findall(initial) == expected
                and len(re.findall(r'\b\d+ ' + command, initial)) == 1)
    # A log may interrupt a row or end immediately before a pidin record.
    initial = re.sub('^' + log + r'.*?(?= +\d+ /(?:j9/bin/j9 |tsd/bin/root/|sbin/screen ))', '', initial, flags=re.M)
    cleaned = re.sub(log + r'.*\n', '', initial)
    if row.findall(cleaned) == expected:
        return True
    # QNX also emits long pidin rows in 1024-byte writes. A newline from
    # the preceding logger can separate the two writes. Match both pieces
    # verbatim and accept only complete timestamped messages in the gap.
    # pidin right-aligns the PID. A seven-digit PID has just one
    # leading space. Preserve its actual field width at the UART split.
    full = row.search(final).group(0)
    if len(full) <= 1024 or not full.isascii():
        return False
    prefix, suffix = re.escape(full[:1024]), re.escape(full[1024:])
    split = '^' + prefix + r'\n(?:' + log + r'.*\n)+' + suffix + '$'
    return initial.count(full[:1024]) == 1 and bool(re.search(split, initial, re.M))


def hmi_status(text,checks):
    # Only count command lines from pidin ar in both distinct sample windows.
    before,_,rest=text.partition('FINAL-PROCESSES\n')
    first=before.partition('SNAPSHOT\n')[2]
    last=rest.partition('FINAL-END\n')[0]
    for name, cmd in PROCESS_COMMANDS.items():
        pattern = re.compile(r'^[ \t]*(\d+) ' + cmd + r'[ \t]*$', re.M)
        pids = pattern.findall(first)
        if pids and name != 'mibmain':
            checks[name] = (len(pids) == 1 and pids == pattern.findall(last)
                            and len(re.findall(r"\b\d+ " + cmd, first)) == 1)
        else:
            checks[name] = serial_identity(text, name)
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


# J9 and the screen helper share a UART. Match complete guest
# log headers on either side of a whole frame record, including END.
J9_LOG = r'\d{11,12} +(?:INFO|WARN|ERROR|DEBUG|TRACE|FATAL) \[0x[0-9a-f]+, 0x[0-9a-f]+, 0x[0-9a-f]+\] '


def extract_frames(result,text):
    """Only decode complete BMPs. Preserve the original console."""
    import zlib
    frames={}
    record = r'(?:BMP (?:[a-f0-9]{2}){1,128}|BMP-END|BMP-BEGIN /dev/screen/0/win-\d+/win-\d+-\d+\.bmp)'
    text = re.sub('^(' + record + ')' + J9_LOG + r'[^\n]*$', r'\1', text, flags=re.M)
    text = re.sub('^' + J9_LOG + r'[^\n]*?(' + record + r')$', r'\1', text, flags=re.M)
    # The next println after a startup-domain ERROR can be the exception
    # itself. LabCheck writes 128 bytes per full row. Only separate a whole
    # row followed by the exception and its stack, then check zlib and BMP.
    text = re.sub(r'^(BMP [a-f0-9]{256})java\.lang\.Exception: \(SOUTHSIDE\)'
                  r'Domain timeout\(s\) for: [^\n]+(?=\n\tat de\.vw\.mib\.)',
                  r'\1', text, flags=re.M)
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
        if not z.eof or z.unused_data or len(data)<54 or data[:2]!=b'BM': continue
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
# The same reviewed stock menus can settle with slightly different
# raster rounding. Plus differed by one level in eight colour channels.
MENU_ART={
    'plus':{MENU_TILES['plus'], 'c2b4da17c25b937e17db7cbd2b75a8ecee89ba428ddf37ab78e83939576fbdb6'},
    'nav':{MENU_TILES['nav'], '738396121a0520c98485f47a0b38fd853a8a0f230853d1f841c97fc327aef7dc'},
}
FM_CONTROLS='69a3e982b48e06f476c4a873ba33550c0e82d7e5db096023a3a23a76995ef87d'


# The control bands include station digits. These stock FM screens were
# captured after a profile restore and verified against the tuner commands.
RESTORED_FM = {
    'nav': 'aacbaa7ad412b1a4ada551785e3801e78dd751132c70db15f472943a74e72ca4',  # 101.1
    'plus': 'aa7124ead366da8d77c94897141333213578f29d8b99780372ab25eea1c727c6',  # 97.9
}


# Normal and compact 99.7 FM views following a North American restore.
FM_997_RESTORED = {'f352ca9f78511ced22213774d142e16bece34a83b8a9dd164f6fbcf2cbe23d76',
                   '687305b382a644d58dacea689e754addd18d9924c766ab7291f8f35cc3fa67a1'}


# Both reviewed P0478T AM screens have identical digits, arrows and controls.
AM_1170_CONTROLS = 'cd40e32efcbfe803d20432e113b73dfa31b756eda7b64934b4f87f1c3b2dea7b'


# The proximity strip collapses a few seconds after the last input.
AM_1170_COMPACT = '4bc3d7e836d7f1e292420d12aac2b7fe3b051f069cc96af568645a2c738f13e4'
AM_1170_SCALE = '41b5585d112323a6f372b8048f81568a547e90e7c7f74bd0fb6eda5b3699263b'
AM_1170_NAR_SCALE = '84d706c561930059994c8a296ea6643d8f489dbdeb3e9609adc5bbee52c56d3b'
FM_883_COMPACT = '693df6b676f3038a3f6360d8ddf920a48302370412392661851696163ca29872'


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
    tuner = {FM_CONTROLS, FM_883_COMPACT, AM_1170_CONTROLS, AM_1170_COMPACT, AM_1170_SCALE, AM_1170_NAR_SCALE}
    if b'PQ-VAULT-RESTORED' in uart:
        tuner.add(RESTORED_FM[v])
        tuner.update(FM_997_RESTORED)
    events=[]
    for i,item in enumerate(inputs):
        context=expectations.get(item.group())
        if context is None: continue
        end=inputs[i+1].start() if i+1<len(inputs) else len(uart)
        logged=uart.find(b'ContextChangeEvent - context: '+context.encode(),item.end(),end)
        region,references=('menu_tiles',MENU_ART[v]) if context=='Menu' else ('fm_controls',tuner)
        matches=[f['path'] for f in frames if logged>=0 and logged<offsets.get(f['path'],-1)<=end
                 and f.get(region) in references and not f['uniform']]
        events.append(dict(input=item.group().decode(),context=context,logged=logged>=0,
                           frame=matches[-1] if matches else None))
    good=[e['context'] for e in events if e['frame']]
    return dict(events=events,ui_verified='Menu' in good,
                interaction_verified='Menu' in good and 'Tuner' in good,
                round_trip=good==['Menu','Tuner','Menu'])
