"""Delphi P0867D emulation changes. Never read user patches here."""
import struct
import os

def live():
    return os.environ.get("MIBLAB_LIVE")=="1" and software_gl()


def software_gl():
    return os.environ.get("MIBLAB_GL")=="1" and diagnostic_bridge()


def diagnostic_bridge():
    return os.environ.get("MIBLAB_DELPHI_UI")=="1"


LAUNCHER='extbin/apps/hmi/HMI/runHMI.sh'
RUNTIME='proc/boot/runDisplay.sh'
BUNDLES='extbin/apps/hmi/HMI/config/bundles.properties'
LOGGING='extbin/apps/hmi/HMI/config/logging.properties'
DOMAINS='extbin/apps/cfg/domains.txt'
APPS='extbin/apps/cfg/apps.txt'
GRAPHICS='extbin/apps/usr/lib/graphics/jacinto6/graphics.conf'
GIC=((0x27c8,0xe2832a01,0xe1a02003),(0x27d0,0xe2833a02,0xe2833801))

def board(image):
    for offset,before,after in GIC:
        if struct.unpack_from('<I',image,offset)[0]!=before:
            raise ValueError('Unexpected J6 startup revision')
        struct.pack_into('<I',image,offset,after)
    return image

def edit(body,old,new):
    if body.count(old)!=1:
        raise ValueError(f'Unexpected shim input {old!r}')
    return body.replace(old,new)

def configure(path,body):
    if path=='extbin/apps/lib/libAudioFilePlayer.so':
        # MP_MSGQCreate normally waits for DSP queue readers forever.
        # Use its stock unavailable-queue path so WavePlayer can register.
        import hashlib
        if hashlib.sha256(body).hexdigest() not in {
            '3069b03f42fd0452f7c1c729455b72ae54254e5092967ff0c1a830d3474bdd2e',
            '0b0386aefddce00907f4c421b29216a703121dfb6009e1af1013f5f50f309b55'}:
            raise ValueError('Unknown libAudioFilePlayer revision')
        if body[0x7d86c:0x7d874]!=bytes.fromhex('0010a0e39855feeb'):
            raise ValueError('Unexpected EasyLink_openReader call')
        return body[:0x7d86c]+bytes([1])+body[0x7d86d:]
    if path=='ifs2/AudioManager':
        # Both writers block in EasyLink_open with no DSP. With nonblocking
        # opens, allocation through the absent handle faults at [queue+16].
        # Report allocation failure to the original command error paths.
        import hashlib
        if hashlib.sha256(body).hexdigest() not in {
            '29510eb346a06e04e41b37bcb3a1ea59f0c99beebb90efd660801a98f79e5fa1',
            '68dcd2bc37c3e286a8f0caf097610cb631b81e7bee28f467bdcf6569a0c4e426'}:
            raise ValueError('Unknown AudioManager revision')
        result=bytearray(body)
        for address,old,new in (
                (0x216ce8,'0010a0e3','0110a0e3'),
                (0x221558,'0010a0e3','0110a0e3'),
                (0x222d28,'10402de948d04de2','0100a0e31eff2fe1')):
            at=address-0x100000
            end=at+len(old)//2
            if result[at:end]!=bytes.fromhex(old): raise ValueError('Unexpected DSP call')
            result[at:end]=bytes.fromhex(new)
        return result
    if path=='extbin/apps/bin/SysServices':
        # SUPowerManagement::onMessage stores state then validity. The normal
        # ON handler at VA 0x119b38 stores (1,1). Only adapt the absent VIP's
        # OFF response on this disposable bench image. Leave the HMI untouched.
        import hashlib
        if hashlib.sha256(body).hexdigest() not in {
            'acdf7baa6f575d9301c04e4a5571d0eaa7a53861eb508633c630ca041166365c',
            'e00be2ea1e8066be32a73ff7d3d8aed2e5122b3aa7c5ab638817d4c9326fd680'}:
            raise ValueError('Unknown SysServices revision')
        if body[0x19ab8:0x19ac8]!=bytes.fromhex('0010a0e3241085e50130a0e3283085e5'):
            raise ValueError('Unexpected power handler')
        return body[:0x19ab8]+bytes([1])+body[0x19ab9:]
    if path==DOMAINS:
        body=edit(body,b'\nMEDIA DISABLED',b'\nMEDIA DSIMediaBase\r\nMEDIA DSIMediaPlayer\r\nMEDIA DSIMediaBrowser')
        return edit(body,b'\nTUNER DISABLED',
                    b'\nTUNER DSIAMFMTuner\r\nTUNER DSITunerAnnouncement\r\nTUNER DSISDARSTuner\r\nTUNER DSISDARSSeek')
    if path==APPS:
        body=edit(body,b'MEDIA 7',b'#MEDIA 7')
        return edit(body,b'TUNER 5',b'#TUNER 5')
    if path==LOGGING:
        if diagnostic_bridge():
            for label in (b'LSC.GUI_LISTENER',b'STARTUP.STARTUPMANAGER',b'GRAPHICS.DISPLAY_MANAGER'):
                body=edit(body,label+b' = false',label+b' = true')
        body=edit(body,b'logging.debugspi.tcp.enabled = true',b'logging.debugspi.tcp.enabled = false')
        return edit(body,b'ASL2.KEYPANEL = false',b'ASL2.KEYPANEL = true')
    if path==LAUNCHER:
        if diagnostic_bridge():
            body=edit(body,b'BOOTCLASSPATH="/ifs1/delphi.jxe',b'BOOTCLASSPATH="/ifs1:/ifs1/delphi.jxe')
            opts=b'-Dde.vw.mib.log4mib.thread.prio=7 -Dde.vw.mib.log4mib.heartbeat.startuptime=600000 ' if software_gl() else b''
            body=edit(body,b' de.vw.mib.MIBMain &',b' '+opts+b'DiagnosticBridge &')
        body=edit(body,b'-Dde.vw.mib.log4mib.mlp.enabled=true',
                  b'-Dde.vw.mib.log4mib.mlp.enabled=false -Dde.vw.mib.log4mib.console.traces.enabled=true '
                  b'-Dde.vw.mib.log4mib.console.textual.classifiers.enabled=true')
        return edit(edit(body,b'JDSI_DEBUG=0',b'JDSI_DEBUG=1'),
                    b'-DdomainTimeout=120000',b'-DdomainTimeout=30000')
    if path==BUNDLES:
        body=edit(body,b'SPIPreload = 2,3,4,5,6,7',b'SPIPreload = 2,3,5,6,7')
        return edit(body,b'Autostart = 1,10,76,19,11,16,18,44,12,13,14,72,17,15',
                    b'Autostart = 1,10,76,19,11,16,18,44,12,13,14,72,17,4,15')
    if path==GRAPHICS:
        return b''.join(line for line in body.splitlines(keepends=True)
                        if not line.strip().startswith((b'gpu-dlls =',b'blit-config = pvr2d',b'usage = pvr2d')))
    return body

def ledger(variant,mode,display,registers):
    rows=[
        ('rom.bin','Minimal ARM vectors and monitor return for virt'),
        ('STDB.bin / startup-j6', 'Static UART, clock and QSPI status responses to absent J6 devices'),
        ('shims/uart.c','Capture Jacinto UART writes because virt lacks this serial device')]
    if mode!='stock':
        rows.append(('/proc/boot/.script','Redirect first ksh to isolated lab commands instead of factory rc'))
    if mode in ('j9','hmi'):
        rows.extend([
            ('/proc/boot/.script','Skip RTCTimeSync, physical devf/flash and factory /ffs/etc/rc wait and launch. Virtual volumes are mounted by rc.lab'),
            ('STDB.bin / startup-j6','GICv2 distributor and CPU address fixups for virt'),
            ('/proc/boot/rc.lab','Reconstruct /ifs1, /ifs2, EXTBIN_APPS, SKIN1 and guest search paths without factory mounts'),
            ('devb-ram /dev/hd0t77','QNX4 scratch at 0x60000000 for /ramdisk and /ffs instead of flash'),
            ('devb-ram /dev/hd1','Read-only FAT16 at 0x62000000 for skin0 images.mcf outside IFS')])
    if mode=='hmi':
        rows.append(('procman -n, /ifs2/ImageLoader','Start name server and loader without the factory process supervisor'))
    if display:
        rows.extend([
            ('/media','Map backup path to disposable /persistence for PersistenceManager gzip outputs'),
            ('STDF.bin /etc/trace_config.json, mkdir, MountPathSync','Recover factory logging and persistence utilities missing from STDB'),
            ('/extbin/apps/bin/SysServices SUPowerManagement::onMessage 0x119ab8',
             'Bench-only VIP power response OFF to ON after HMI_USER_PERCEIVED_OFF. Cannot test power-off behavior.'),
            ('SysServices','Delay launch 15 guest seconds because SUHmiWatchdog expired before J9 readiness'),
            ('/extbin/apps/bin/TunerManager -v1 -g60002 -t and TunerManager_SDARS',
             'Use procman_core.cfg options for missing DSIAMFMTuner and DSISDARSTuner. Plus needs libz.so.2 and Nav needs libxml2.so.1 in /extbin/apps/lib'),
            ('/ifs2/AudioManager 0x216ce8 and 0x221558','Nonblocking EasyLink opens for missing AudioControl and SoundTuningTool DSP command queues'),
            ('/ifs2/AudioManager 0x222d28','Report DSP allocation failure because a missing queue would cause SIGSEGV. No DSP audio is processed'),
            ('EasyLinkMgr and ECD -j -v2','Start factory layer 2 queue manager and simulator-only AP/VIP route for missing XSAL app 7'),
            ('EasyLinkMgr /tmp/EasyLinkReady.lock and /tmp/EasyLinkReady.txt','Wait for both files before audio and tuner clients because AudioManager exits with status 0 when EasyLink_open exhausts its retries'),
            ('/extbin/apps/bin/keysim 8 E','Exercise MENU press and release without a physical key panel'),
            ('SystemManager (Nav /proc/boot -m400,500, Plus /ifs2)','Start original controller to test missing VIP and power state dispatch'),
            ('screen-cda / libWFDjacinto6ECO.so','Synthetic PLL status 0x58004304=0x7ff and LCD GO acknowledgement at 0x58001040'),
            ('libTSD.so','Timer3 0x4803403c/4c at 20 MHz, real time through first GL swap' if software_gl() else 'Timer3 0x4803403c/4c at 20 MHz, 8x host elapsed time to advance guest timers'),
            ('/'+GRAPHICS,'Omit gpu-dlls, PVR2D blit and usage because SGX initialization fails'),
            ('screen-sw.so','Supply missing 32-bit software blitter for QNX Screen'),
            ('/proc/boot/pixmap and SlogPrinter','Offscreen drawing readback and service diagnostics. Retry screen_create_context on exit 30 if the display node appears first'),
            ('/'+DOMAINS+' and /'+APPS,'Replace unavailable supervisor app 5 status with actual DSIAMFMTuner, DSITunerAnnouncement, DSISDARSTuner and DSISDARSSeek registrations'),
            ('/extbin/apps/bin/MediaHandler and MediaServer','Start procman services for absent media interfaces with absolute MHConfig.cfg and MediaServerConfig.xml paths'),
            ('/'+DOMAINS+' and /'+APPS,'Track DSIMediaBase, DSIMediaPlayer and DSIMediaBrowser registrations instead of absent supervisor 7'),
            ('/'+LOGGING+' and /'+RUNTIME,'Use local textual console traces with MLP and TCP sinks disabled to verify ASL key events'),
            ('/'+BUNDLES,'Move ImageSPI before StartupManager after JDSI so XSAL can initialize'),
            ('/'+RUNTIME,'Copy /'+LAUNCHER+' with JDSI trace and 30 s domain timeout to observe missing services'),
            ('/extbin/apps/hmi/Resources/skin1/i18n/de_DE-0.res','Link missing German translation to en_US-0.res on NAR'),
            ('/extbin/apps/bin/SysServices, /ifs2/{PersistenceManager,PersistenceServices,DisplayManagement,CarServices,InfotainmentRecorder,AudioManager,PictureServices}','Launch original domain services with libUtilities.so in place of factory startup'),
            ('devb-ram /dev/hd2t77','Disposable QNX4 persistence volume at 0x6a000000 to provide missing mount'),
            ('devb-ram /dev/hd3t77','Separate capture volume at 0x61000000 for Screen BMP exports')])
        if software_gl():
            if live():
                rows.append(('/ifs1/TouchBridge.class','Send framebuffer coordinates via labkey and /tmp/miblab.coords to GestureEventDispatcher because there is no physical touchscreen. The original HMI handles hit testing.'))
            rows.extend([
                ('/'+RUNTIME,'Raise Log4MIB priority to 7 and defer heartbeat to 600000 ms to retain the UI thread stack during shader creation'),
                (('/proc/boot/live.sh and /proc/boot/labkey','Feed local key requests to stock keysim at priority 25 to avoid long presses while rendering') if live() else
                 ('/proc/boot/rc.lab','Press RADIO then MENU with keysim 1 E and 8 E at priority 25 to avoid delayed releases while rendering')),
                ('/proc/boot/labwait','Poll host pixel checks before sending the next key. A fixed 230s delay sent RADIO before the first visible menu under load'),
                ('libTSD.so after first EGL swap','Advance 20 MHz Timer3 at 2x after first swap. 8x during launch caused premature first-screen timeout and delayed MENU release'),
                ('/ifs2/libEGL.so.1','Route the JSR231 window to an 800x480 host ANGLE SwiftShader pbuffer because the OMAP GPU is absent'),
                ('/ifs2/libGLESv2.so.1','Marshal supported ES2 commands through the QEMU plugin and capture RGBA on changed swaps')])
        if diagnostic_bridge():
            rows.extend([
                ('/proc/boot/rc.lab','Wait for menu pixels with a bounded fallback under GL' if software_gl() else 'Wait 230 guest seconds after MENU because Nav can start JSR231 after the 125 second display probe'),
                ('/extbin/apps/bin/PhoneServer -v1 -t','Start stock procman app 8 after persistence with disposable /persistence/phone for missing DSIAdbInit, DSIAdbSetup and DSIMobileEquipmentTopology'),
                ('/ifs2/WavePlayer -f/extbin/apps/cfg/wavePlayerCfg.xml','Start the original DSIWavePlayer instances 0 and 1 after SOUTHSIDE timeouts'),
                ('/extbin/apps/lib/libAudioFilePlayer.so 0x7d86c','Use nonblocking EasyLink_openReader in MP_MSGQCreate for absent PhoneRTPlayer_Dsp2ArmQueue and SysTonesPlayer_Dsp2ArmQueue. DSP playback is unavailable'),
                ('/'+RUNTIME+' and /ifs1/DiagnosticBridge.class',
                 'Start original MIBMain through a local helper. Supply unanswered diagnosis keys 52166966/201,202, 28442848/100 and 28180695/1 from diagApi.properties for initial skin, language and tuner settings without a VIP'),
                ('/'+LOGGING,'Trace LSC.GUI_LISTENER, STARTUP.STARTUPMANAGER and GRAPHICS.DISPLAY_MANAGER to diagnose first-frame readiness')])
        if variant=='nav':
            rows.append(('ImageLoader, PersistenceManager, AudioManager','Include Nav ArchiveProxy chain, NavConfigProvider and SQLite outside delphibin.ifs'))
    return dict(variant=variant,mode=mode,display=display,
                registers={hex(k):hex(v) for k,v in registers.items()},
                gic=[[hex(n) for n in r] for r in GIC] if mode in ('j9','hmi') else [],
                shims=[dict(target=t,reason=r) for t,r in rows])


def virtual_boot(image):
    """Omit RTC sync and physical flash startup when using RAM-backed storage."""
    from formats import ifs
    script=next(b for n,b,_ in ifs(bytes(512)+image) if n=='/proc/boot/.script')
    if image.count(script)!=1: raise ValueError('Ambiguous startup records')
    cursor=0
    records=[]
    removed=[]
    while cursor<len(script)-4:
        size=struct.unpack_from('<H',script,cursor)[0]
        if size<4 or cursor+size>len(script): raise ValueError('Bad script record')
        record=script[cursor:cursor+size]
        if (record[12:].startswith((b'RTCTimeSync\0',b'devf-generic\0')) or
                b'/proc/boot/flash' in record or b'/ffs/etc/rc\0' in record):
            removed.append(cursor)
        else:
            records.append(record)
        cursor+=size
    if removed not in ([128,424,1016,1036],[128,424,1044,1064]):
        raise ValueError(f'Unexpected hardware startup records {removed}')
    return image.replace(script,b''.join(records).ljust(len(script),b'\0'))
