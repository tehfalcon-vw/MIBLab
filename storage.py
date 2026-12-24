"""Build a disposable QNX image filesystem for Delphi P0867D."""
from shims import host_tools
from pathlib import Path
import struct
import hashlib
import subprocess
from formats import ifs
from shims import profile, prebuilt

# Nav ships these outside delphibin.ifs. Include the complete ArchiveProxy chain.
NAV_DISPLAY_LIBS={
    'lib/libxml2.so.1','lib/libsqlite.so','lib/libArchiveProxy.so','lib/libNavConfigProvider.so',
    'lib/libbacktrace.so.1','lib/libSDString-4.3.so','lib/libPropal-3.6.so',
    'lib/libSystemCommon-2.11.so'
}

HASHES={
    'plus':'6befdf2c500e9158e2c4d97847df6f2273655f50d1ca295c7dbbf6491b91bdf7',
    'nav':'6010fb78bd6f0f3c927de99b5c57c81f021a9a171a86dd5ec8185a748fd25c76'
}

SKIN_HASHES={
    'plus':'b190169f04d28cf8ef26bda5066684e845da183be355ed7dbc40144d3e06bbeb',
    'nav':'faadb45a57b4a940467becf4cb6c2dbfe3075df75ef8b137a62d6078caa77f05'
}

def container(variant, skin=False, *, optional=False):
    from boot import WORK, ARCHIVE
    part='EXTBIN_SKIN1' if skin else 'EXTBIN_APPS'
    expected=(SKIN_HASHES if skin else HASHES)[variant]
    member=f'STD2{variant.title()}_NAR_VW/MMC01/{part}/1/default/{part}.bin'
    source=WORK.parent/('skins' if skin else 'delphi')/member
    if not source.exists():
        source=WORK/(variant+'-'+part+'.bin')
        if not source.exists():
            if optional and not ARCHIVE.exists(): return None
            data=subprocess.check_output([host_tools.seven,'x','-so',str(ARCHIVE),member])
            if hashlib.sha256(data).hexdigest()!=expected:
                raise ValueError('Unexpected application container')
            source.write_bytes(data)
    with source.open('rb') as stream:
        if hashlib.file_digest(stream,'sha256').hexdigest()!=expected:
            raise ValueError('Application payload mismatch')
    return source

def apps(variant):
    from miblab import members
    for name,data,target in members(container(variant)):
        rel=name.removeprefix('/extbin/apps.tmp/')
        if rel in ('bin/delphibin.ifs','bin/vwjxe.ifs'):
            prefix='ifs1' if 'vwjxe' in rel else 'ifs2'
            for child,body,link in ifs(data):
                yield prefix+child,body,link
        elif rel.split('/')[0] in ('J9','jar','hmi','lib','usr','cfg','GEM','GEM_PROD','bin'):
            yield 'extbin/apps/'+rel,data,target

def volume(image, items, directory_limit=None, prefix=0):
    buf=bytearray(image)
    start=struct.unpack_from('<I',buf,32)[0]
    if buf[start:start+7]!=b'imagefs': raise ValueError('Unknown filesystem')
    cursor=start+struct.unpack_from('<I',buf,start+12)[0]-4
    if buf[cursor:cursor+4]!=bytes(4): raise ValueError('Directory terminator missing')
    limit=directory_limit or start+struct.unpack_from('<I',buf,start+120+24)[0]
    index=1000
    paths=set()
    def add(name,body=b'',target='',directory=False):
        nonlocal cursor,index
        if name in paths:
            return
        if '..' in name.split('/') or name.startswith('/'):
            raise ValueError(name)
        if '/' in name:
            add(name.rsplit('/',1)[0],directory=True)
        paths.add(name)
        encoded=name.encode()+b'\0'
        if directory:
            mode=0o40755
            entry=encoded
        elif target:
            mode=0o120777
            entry=struct.pack('<HH',len(encoded),len(target.encode()))+encoded+target.encode()+b'\0'
        else:
            mode=0o100755
            buf.extend(bytes((-len(buf)-prefix)%4096))
            entry=struct.pack('<II',len(buf)-start,len(body))+encoded
            buf.extend(body)
        entry+=bytes(-len(entry)%4)
        index+=1
        record=struct.pack('<HH5I',24+len(entry),0,index,mode,0,0,1500000000)+entry
        if cursor+len(record)+4>limit or any(buf[cursor:cursor+len(record)]):
            raise ValueError('No free directory space')
        buf[cursor:cursor+len(record)]=record
        cursor+=len(record)
    for name,data,link in items:
        add(name,data,link)
    buf.extend(bytes(-len(buf)%4096+4))
    for off in (28,36):
        struct.pack_into('<I',buf,off,len(buf))
    struct.pack_into('<I',buf,44,len(buf)-start)
    struct.pack_into('<II',buf,start+8,len(buf)-start,cursor+4-start)
    return buf

def guest_client(directory,base,name,*libraries):
    body=prebuilt.read('arm/'+name)
    if body is not None:
        return body
    # The boot libc has no section table for GNU ld. Provide only its import
    # name at link time. QNX loads the original libc, never this stub.
    stub=directory/'imports.so'
    cc=['arm-none-eabi-gcc','-march=armv7-a','-marm','-nostdlib']
    subprocess.run(cc+['-shared','-fPIC','-Wl,-soname,libc.so.3','-o',stub,'-xc','-'],
                   input=b'void _exit(int n){__builtin_unreachable();}'
                         b'int write(int fd,const void *p,unsigned n){return -1;}'
                         b'int access(const char *s,int i){return -1;} void sync(void){} int umount(const char *s,int i){return -1;} int usleep(unsigned us){return -1;}',check=True)
    client=directory/name
    subprocess.run(cc+['-Wl,--allow-shlib-undefined,--hash-style=sysv,-Ttext-segment=0x100000',
                       '-Wl,-dynamic-linker,/usr/lib/ldqnx.so.2','-o',client,
                       base/(name+'.c'),*libraries,stub],check=True)
    return client.read_bytes()


def pixmap_client(directory,base,screen):
    library=directory/'libscreen.so.1'
    library.write_bytes(screen)
    return guest_client(directory,base,'pixmap',library)


def screen_probe(directory,base):
    body=prebuilt.read('arm/screen-sw.so')
    if body is not None:
        return body
    probe=directory/'screen-sw.so'
    subprocess.run(['arm-none-eabi-gcc','-march=armv7-a','-marm','-fPIC','-shared',
                    '-nostdlib','-Wl,--hash-style=sysv,-soname,screen-sw.so',
                    '-o',probe,base/'screen_probe.c'],check=True)
    return probe.read_bytes()


def build(image,variant,mode,directory,resume=False,display=False,fs=None):
    from boot import guest_command
    base=Path(__file__).parent/'shims'/'guest'
    script=(base/'storage.sh').read_bytes()
    if resume:
        script=script.replace(b'address=0x60000000',b'address=0x60000000,nodinit')
    if mode=='hmi':
        if display:
            script+=b'MIBLAB_DISPLAY=1\n'
            if profile.diagnostic_bridge():
                script+=b'MIBLAB_DELPHI_UI=1\n'
            if profile.software_gl():
                script+=b'MIBLAB_GL=1\n'
                if profile.live():
                    script+=b'MIBLAB_LIVE=1\n'
            probe=screen_probe(directory,base)
        script+=(base/'hmi.sh').read_bytes()
        if display:
            script+=(base/'display.sh').read_bytes()
    if fs:
        script=script.replace(b'/ifs2/ImageLoader &',b'. /labfs/mount.sh\n/bin/ksh /labfs/hooks.sh startup || exit 1\n/ifs2/ImageLoader &')
        script+=b'\n. /labfs/close.sh\n'
    script+=b'echo MIBLAB-END\n'

    def contents():
        if fs:
            yield from fs.files_vw()
            yield 'labfs/labclose',guest_client(directory,base,'labclose'),""
        from miblab import members
        if display and profile.software_gl():
            from shims.gl import libraries
            yield from libraries(directory)
            yield 'proc/boot/labwait',guest_client(directory,base,'labwait'),''
            if profile.live():
                from shims.gl.live import touch_class
                from shims import swdl
                yield from swdl.guest('extbin/apps/GEM')
                yield touch_class('ifs1')
                yield touch_class('ifs1','GemStore')
                yield touch_class('ifs1','SwdlPreview')
                yield 'proc/boot/labkey',guest_client(directory,base,'labkey'),''
                yield 'proc/boot/live.sh',(base/'live.sh').read_bytes(),''
        yield 'proc/boot/rc.lab',script,''
        yield 'ffs',b'','/ramdisk'
        for name,data,link in members(container(variant,skin=True)):
            yield 'extbin/apps/hmi/Resources/skin1'+name,data,link
        if display:
            if profile.diagnostic_bridge():
                for name,data in prebuilt.java('DiagnosticBridge','DelphiVehicle','VwComfort').items():
                    yield 'ifs1/'+name+'.class',data,''

            yield from flash_tools(variant)
            # The NAR skin lacks the launcher's German size-specific translation.
            yield 'extbin/apps/hmi/Resources/skin1/i18n/de_DE-0.res',b'','/extbin/apps/hmi/Resources/skin1/i18n/en_US-0.res'
            yield 'media',b'','/persistence'
            yield 'persistence/.mountpoint',b'',''
            yield 'capture/.mountpoint',b'',''
            yield 'extbin/apps/usr/lib/graphics/jacinto6/screen-sw.so',probe,''
        for item in apps(variant):
            name=item[0].removeprefix('extbin/apps/')
            if display and name=='usr/lib/graphics/libscreen.so.1':
                yield 'proc/boot/pixmap',pixmap_client(directory,base,item[1]),''
            if display and (name in ('bin/SysServices','ifs2/AudioManager') or
                            (name=='lib/libAudioFilePlayer.so' and profile.diagnostic_bridge())):
                yield item[0],profile.configure(item[0],item[1]),item[2]
            elif display and profile.diagnostic_bridge() and name=='bin/PhoneServer':
                yield item
            elif display and (name in ('bin/keysim','bin/MediaHandler','bin/MediaServer','bin/TunerManager','bin/TunerManager_SDARS',
                                    'lib/libz.so.2','lib/libUtilities.so') or
                            (variant=='nav' and name in NAV_DISPLAY_LIBS)):
                yield item
            elif display and item[0] in (profile.BUNDLES,profile.GRAPHICS,profile.LOGGING,profile.APPS,profile.DOMAINS):
                yield item[0],profile.configure(item[0],item[1]),item[2]
            elif display and item[0]==profile.LAUNCHER:
                yield item
                yield profile.RUNTIME,profile.configure(item[0],item[1]),''
            elif name=='hmi/Resources/skin0/images.mcf':
                resource_disk(directory/'images.raw',item[1])
                yield item[0],b'','/assets/IMAGES.MCF'
            elif name.startswith(('ifs','J9/','hmi/','jar/','usr/bin/graphics/','GEM/','GEM_PROD/')) or name=='usr/bin/devb-ram':
                yield item
            elif name.startswith('usr/lib/graphics/') and ('/' not in name[17:] or '/jacinto6/' in name):
                yield item
            elif name.startswith('lib/') and name[4:].startswith(('fs-dos','libswap','libxip','libMlp','libDtMlp','libzlib','libimg.', 'libfreetype','libmcfobjectreader','libjpeg','libpng','libexif','libAudioFilePlayer','fs-qnx4','libasound','libpps','libstdc++','libfont','libsocket')):
                yield item
            elif name.startswith('cfg/') and name.count('/')==1:
                yield item
    out=volume(guest_command(profile.virtual_boot(image),b'ksh /proc/boot/rc.lab'),contents())
    if len(out)>=256*1024*1024:
        raise ValueError('Image exceeds the contiguous test region')
    return profile.board(out)

def resource_disk(path, body):
    # FAT16 superfloppy. 4 KiB clusters, two FAT copies and a 512-entry root.
    sectors=262144
    fat_size=128
    header=bytearray(512)
    header[:11]=b'\xeb\x3c\x90MIBLAB  '
    struct.pack_into('<HBHBHHBHHHII',header,11,512,8,1,2,512,0,248,fat_size,32,64,0,sectors)
    header[36:62]=struct.pack('<BBBI11s8s',128,0,41,42,b'MIBLAB     ',b'FAT16   ')
    header[510:]=b'\x55\xaa'
    fat=bytearray(fat_size*512)
    count=(len(body)+4095)//4096
    if not 1<=count<=32730:
        raise ValueError('Resource too large')
    struct.pack_into('<HH',fat,0,0xfff8,0xffff)
    for i in range(2,2+count):
        struct.pack_into('<H',fat,2*i,0xffff if i==count+1 else i+1)
    root=bytearray(512*32)
    root[:12]=b'IMAGES  MCF\x21'
    struct.pack_into('<HHI',root,24,0x5021,2,len(body))
    with path.open('wb') as out:
        out.write(header+fat+fat+root)
        out.write(body)
        out.truncate(sectors*512)


def flash_tools(variant):
    """P0867D STDF only. Never execute recovered tools on the host."""
    import json
    from boot import ARCHIVE,VARIANTS,WORK,digest
    expected={'plus':'6b1581828bd5f017e87dbefdbc9df7382eced3147d87d60d87b6ab632fe7b49e',
              'nav':'8b129fa190f13e9969c8606e7926000a29dbbbf759e55c52cbb958267689c8c0'}
    cache=WORK/(variant+'-stdf.bin')
    if cache.exists():
        b=cache.read_bytes()
    else:
        member=VARIANTS[variant][0]+'/STDF/1/default/STDF.bin'
        b=subprocess.check_output([host_tools.seven,'x','-so',str(ARCHIVE),member])
    if digest(b)!=expected[variant]: raise ValueError('Unexpected STDF')
    if not cache.exists(): cache.write_bytes(b)
    at=b.index(b'trace_config.json\0')+56
    _,size=json.JSONDecoder().raw_decode(b[at:at+20000].decode('latin1'))
    yield 'proc/boot/trace_config.json',b[at:at+size],''
    at={'plus':1686720,'nav':1810752}[variant]
    if b[at-56:at-50]!=b'mkdir\0' or b[at:at+4]!=b'\x7fELF':
        raise ValueError('Unexpected mkdir extent')
    yield 'proc/boot/mkdir',b[at:at+8736],''
    # One F3S unit transition. Offsets differ, reconstructed executables match.
    at=b.index(b'MountPathSync\0')+56
    split=((at+65536)&~65535)-320
    body=b[at:split]+b[split+512:at+62128+512]
    if digest(body)!='829094e1bf1003cc23388d22f489f20bb48b73936bba45ad3bb1c201fdb21e42':
        raise ValueError('Unexpected MountPathSync extent')
    yield 'proc/boot/MountPathSync',body,''
