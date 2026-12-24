"""Soft-float ARM EABI entry points for the Delphi JSR231 libraries."""
from pathlib import Path
import re
import os
import subprocess

def libraries(directory,platform="delphi"):
    from shims import prebuilt
    suffix = '' if platform in ('harman','audi') else '.1'
    folder = 'ifs2/' if platform=='delphi' else 'labgl/'
    if platform not in ('harman','audi','technisat','delphi'):
        raise ValueError('Unknown guest GL platform')
    if 'MIBLAB_PREBUILT' in os.environ:
        for lib in ('EGL', 'GLESv2'):
            name = f'lib{lib}.so{suffix}'
            yield folder+name, prebuilt.read(platform+'/'+name), ''
        return
    symbols = re.findall(r'\[(\d+)\]="(\w+)"', Path(__file__).with_name('calls.h').read_text())
    for lib, prefix in [('EGL', 'egl'), ('GLESv2', 'gl')]:
        code = '.syntax unified\n.arm\n.text\n'
        if platform in ('harman','audi') and lib == 'EGL':
            # libKD.so imports the NVIDIA client registration hook. The stock
            # 0x7da8 branch returns zero when there is no EGL driver context.
            code += '''
.global NvEglRegClientApi
.type NvEglRegClientApi,%function
NvEglRegClientApi:
mov r0,#0
bx lr
'''
        clock = platform=='audi' and lib=='EGL'
        for index, name in symbols:
            if clock and name=='eglGetProcAddress': continue
            if not name.startswith(prefix):
                continue
            if platform=='delphi' and 13<=int(index)<50:
                continue
            if name == 'eglQueryString':
                code += """
.global eglQueryString
.type eglQueryString,%function
eglQueryString:
ldr r2,1f
0: add r2,pc,r2
and ip,r1,#3
add r2,r2,ip,lsl #8
b eglstr
1: .word strings-0b-8
.bss
.align 4
strings: .space 1024
.text
"""
                name = 'eglstr'
            if name == 'glGetString':
                # Four stable guest buffers for vendor, renderer, version and extensions.
                code += """
.global glGetString
.type glGetString,%function
glGetString:
ldr r1,1f
0: add r1,pc,r1
and ip,r0,#3
add r1,r1,ip,lsl #12
b getstr
1: .word space-0b-8
.bss
.align 4
space: .space 16384
.text
"""
                name = 'getstr'
            # Stack words 0..3 are the argument registers, followed by stack arguments.
            # The plugin replaces word zero with the guest return value.
            code += f"""
.global {name}
.type {name},%function
{name}:
push {{r0-r3}}
movw ip,#{index}
movt ip,#0x4d42
orr ip,ip,ip
pop {{r0-r3}}
bx lr
"""
        path = directory / f'lib{lib}.so{suffix}'
        subprocess.run(['arm-none-eabi-gcc','-march=armv7-a','-marm','-shared',
                        '-nostdlib','-s','-fPIC','-Wl,--hash-style=sysv,-soname,'+path.name,
                        '-o',path,*([Path(__file__).with_name('audi_time.c')] if clock else []),'-xassembler','-'],input=code.encode(),check=True)
        yield folder+path.name, path.read_bytes(), ''


def external(directory, platform):
    if platform not in ('technisat', 'harman','audi'):
        raise ValueError('Unknown JSR231 or JOGL platform')
    return list(libraries(directory, platform))


def plugin(directory, platform):
    from boot import compile_plugin
    if platform not in ('technisat', 'harman','audi'):
        raise ValueError('Unknown GL plugin target')
    compile_plugin(directory, mmx=platform in ('harman','audi'), gl=True,audi=platform=='audi')
