"""Read-only parsers for the supplied QNX6 app images and little-endian ELF32."""
from shims import host_tools
import mmap
import stat
import struct


def unpack(fmt, buf, offset=0):
    return struct.unpack_from('<'+fmt, buf, offset)


def qnx6(image, *, offset=0, length=0, superblock=8192, member=None):
    """Read a volume or a selected member of a bounded partition."""
    with image.open('rb') as f, mmap.mmap(f.fileno(), length, access=mmap.ACCESS_READ, offset=offset) as data:
        sb = data[superblock:superblock+512]
        bs, count = unpack('II', sb, 48)
        if sb[:4] != bytes.fromhex('22111968') or bs not in (512,1024,2048,4096):
            raise ValueError(f'Unsupported QNX6 layout in {image}')
        def block(n):
            start = 12288+n*bs
            if start+bs > len(data):
                raise ValueError(f'Bad block {n}')
            return data[start:start+bs]

        def contents(record, offset, limit=512<<20):
            size = unpack('Q', record)[0]
            level = record[offset+64]
            if size > limit or level > 4:
                raise ValueError(f'Unsupported inode size or depth {size}, {level}')
            def walk(table, depth):
                for n, in struct.iter_unpack('<I',table):
                    if n == 0xffffffff:
                        return
                    if depth:
                        yield from walk(block(n), depth-1)
                    else:
                        yield block(n)
            buf = bytearray()
            if size:
                for part in walk(record[offset:offset+64],level):
                    buf.extend(part)
                    if len(buf)>=size:
                        break
            if len(buf)<size:
                raise ValueError('Incomplete block chain')
            return bytes(buf[:size])

        inodes = contents(sb[72:],8)
        names = contents(sb[232:],8)
        visited = set()
        def visit(n, path):
            if not 1<=n<=count or len(path)>4096:
                raise ValueError('Invalid directory entry')
            inode = inodes[(n-1)*128:n*128]
            mode = unpack('H',inode,32)[0]
            if stat.S_ISDIR(mode):
                if n in visited:
                    return
                visited.add(n)
                directory = contents(inode,36)
                for i in range(0,len(directory),32):
                    child, length = unpack('IB',directory,i)
                    if not child or not length:
                        continue
                    if length==255:
                        idx = unpack('I',directory,i+8)[0]*bs
                        length = unpack('H',names,idx)[0]
                        name = names[idx+2:idx+2+length]
                    else:
                        name = directory[i+5:i+5+length]
                    if name not in (b'.',b'..'):
                        target = path+'/'+name.decode('utf8','replace')
                        if member is None or member == target or member.startswith(target+'/'):
                            yield from visit(child, target)
            elif stat.S_ISREG(mode):
                yield path,contents(inode,36),''
            elif stat.S_ISLNK(mode):
                yield path,b'',contents(inode,36).decode('utf8','replace').rstrip(chr(0))
        yield from visit(1,'')


def elf(data):
    """Use program headers so stripped binaries work without section names."""
    if data[:6] != b'\x7fELF\x01\x01':
        raise ValueError('Expected ELF32 little endian')
    kind, machine = unpack('HH',data,16)
    start, = unpack('I',data,28)
    step, num = unpack('HH',data,42)
    segments, tags, interp = [], [], ''
    def string(i,end):
        return data[i:data.index(b'\0',i,end)].decode('utf8','replace')
    for i in range(num):
        typ,off,va,_,size = unpack('5I',data,start+i*step)
        if typ==1:
            segments.append((va,off,size))
        elif typ==3:
            interp=string(off,off+size)
        elif typ==2:
            for pos in range(off,off+size,8):
                tag,value=unpack('II',data,pos)
                if not tag:
                    break
                tags.append((tag,value))
    strings={}
    if any(t in (1,14,15,29) for t,v in tags):
        addr=dict(tags)[5]
        base=next(off+addr-va for va,off,size in segments if va<=addr<va+size)
        end=base+dict(tags)[10]
        for tag,value in tags:
            if tag in (1,14,15,29):
                strings.setdefault(tag,[]).append(string(base+value,end))
    return dict(machine={40:'ARM',3:'x86'}.get(machine,str(machine)),kind=kind,
                interpreter=interp,soname=''.join(strings.get(14,[])),
                search=':'.join(strings.get(15,[])+strings.get(29,[])),
                needed=strings.get(1,[]))


def imagefs(data, start):
    """Expand size-prefixed LZO1X blocks using the host's bounded decoder."""
    import ctypes as c
    lib = c.CDLL(host_tools.lzo)
    decoder=lib.lzo1z_decompress_safe if data.startswith(b'LZOZ') else lib.lzo1x_decompress_safe
    decoder.argtypes=[c.c_char_p,c.c_size_t,c.c_void_p,c.POINTER(c.c_size_t),c.c_void_p]
    decoder.restype=c.c_int
    harm=data.startswith(b'LZOZ')
    sizes=iter(unpack('510I',data,8)) if harm else None
    buf=c.create_string_buffer(2097152 if harm else 131072)
    result=bytearray()
    while start+2<=len(data):
        if harm:
            n=next(sizes)
        else:
            n=int.from_bytes(data[start:start+2],'big')
            start+=2
        if not n:
            break
        length=c.c_size_t(len(buf))
        chunk=data[start:start+n]
        if len(chunk)!=n or decoder(chunk,n,buf,c.byref(length),None):
            raise ValueError(f'LZO block at {start}')
        result.extend(buf.raw[:length.value])
        if len(result)>256<<20:
            raise ValueError('IFS exceeds limit')
        start+=n
        if harm:
            start=(start+511)//512*512
    return result


def ifs(data):
    if data.startswith(b'LZOZ'):
        image=imagefs(data,2048)
    elif data.startswith(b'\xeb\x7e\xff\x00') and data[6]==8:
        image=imagefs(data,unpack('I',data,32)[0])
    elif data[512:516]==b'\xeb\x7e\xff\x00':
        image=data[512+unpack('I',data,544)[0]:]
    else:
        raise ValueError('Unsupported IFS')
    yield from image_members(image)


def image_members(image):
    total,end,pos=unpack('III',image,8)
    if image[:7]!=b'imagefs' or not 0<pos<end<=total<=len(image):
        raise ValueError(f'Unknown imagefs layout {len(image)} {total} {pos} {end}')
    while pos<end:
        length,_,_,mode=unpack('HHII',image,pos)
        if length==0:
            break
        if length<24 or pos+length>end:
            raise ValueError('Invalid directory size')
        entry=image[pos:pos+length]
        pos+=length
        if stat.S_ISREG(mode):
            off,size=unpack('II',entry,24)
            if off+size>total:
                raise ValueError('Invalid file extent')
            name=entry[32:].split(b'\0')[0].decode('utf8','replace')
            yield '/'+name.lstrip('/'),bytes(image[off:off+size]),''
        elif stat.S_ISLNK(mode):
            name,target=entry[28:].split(b'\0')[:2]
            yield '/'+name.decode().lstrip('/'),b'',target.decode()
