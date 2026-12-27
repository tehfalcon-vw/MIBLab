#!/usr/bin/env python3
"""Exercise the P0478T interrupt controller against an original bare ARM test."""
import argparse
import mmap
from pathlib import Path
import struct
import subprocess as sp
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from miblab import check_network

VECTORS = (12, 30, 31, 33, 63, 65, 67, 77)

# r0 = INTCPS, r1 = handshake page. Test code clears its own mask
# between offers. The host must post the offer before this mask change.
ARM = """
.syntax unified
.arm
b start
.org 0x18
b handler
.org 0x100
start:
    ldr r0, =0x48200000
    ldr r1, =0x10000
    mov r3, #1
    mov r4, #0
next:
    add r4, r4, #1
    str r4, [r1]
arm:
    ldr r5, [r1, #4]
    cmp r5, r4
    bne arm
    ldr r7, [r1, #24]
    ldr r2, [r1, #28]
    tst r4, #1
    strne r2, [r7, #12]
    str r4, [r1, #8]
    cpsie i
spin:
    b spin
handler:
    ldr r6, [r0, #0x40]
    str r6, [r1, #12]
    str r4, [r1, #16]
release:
    ldr r5, [r1, #20]
    cmp r5, r4
    bne release
    str r3, [r0, #0x48]
    str r2, [r7, #8]
    b next
"""


def put(mem, offset, value):
    struct.pack_into('<I', mem, offset, value)


def get(mem, offset):
    return struct.unpack_from('<I', mem, offset)[0]


def exercise(folder, plugin, qemu, events, ram, pairs):
    (folder/'irq.s').write_text(ARM)
    sp.run(['arm-none-eabi-as', '-mcpu=cortex-a8', 'irq.s', '-o', 'irq.o'], cwd=folder, check=True)
    sp.run(['arm-none-eabi-objcopy', '-O', 'binary', 'irq.o', 'irq.bin'], cwd=folder, check=True)
    put(events, 104, 1)  # Enable native EDMA and its interrupt controller.
    put(events, 68, 1)   # Exercise the same line-down wait as a running board.
    # Exercise the 24-bit claim number rolling over on the second valid IRQ.
    put(events, 112, 0xfffffe00 | VECTORS[0])
    command = [str(qemu), '-object', 'memory-backend-file,id=ram,size=3072M,mem-path=physical,share=on',
               '-M', 'none,memory-backend=ram', '-cpu', 'cortex-a8', '-accel', 'tcg', '-m', '3072',
               '-display', 'none', '-nodefaults', '-no-user-config', '-nic', 'none', '-monitor', 'none',
               '-plugin', str(plugin), '-device', 'loader,file=irq.bin,addr=0,cpu-num=0,force-raw=on',
               '-qtest', 'stdio', '-qtest-log', '/dev/null']
    pin = b'set_irq_in /machine/unattached/device[0] unnamed-gpio-in 0 '
    check_network()
    process = sp.Popen(command, cwd=folder, stdin=sp.PIPE, stdout=sp.DEVNULL, bufsize=0)

    def wait(offset, n):
        until = time.monotonic() + 4
        while get(ram, offset) != n:
            if process.poll() is not None or time.monotonic() > until:
                masks = struct.unpack_from('<III', events, 32)
                raise RuntimeError(f'guest stopped on {n} at {offset} MIR={masks} IRQ={get(events, 112)}')
            time.sleep(.00004)

    try:
        for n in range(1, pairs*2 + 1):
            wait(0, n)
            v = VECTORS[((n-1)//2) % len(VECTORS)]
            bank, bit = divmod(v, 32)
            if get(events, 32 + bank*4) & (1 << bit) or get(events, 160):
                raise RuntimeError('stale mask or in-service latch')
            put(ram, 24, 0x48200080 + 32*bank)
            put(ram, 28, 1 << bit)
            put(events, 164, v + 1)
            put(ram, 4, n)
            wait(8, n)
            if bool(get(events, 32 + bank*4) & (1 << bit)) != bool(n & 1):
                raise RuntimeError('test CPU did not change MIR as requested')
            claim = get(events, 112)
            process.stdin.write(pin + b'1\n')
            # A valid SIR read waits for line release. A masked offer
            # produces a spurious read and must not update IRQ_CLAIM.
            until = time.monotonic() + 2
            while get(events, 112) == claim and get(ram, 16) != n:
                if time.monotonic() > until or process.poll() is not None:
                    raise RuntimeError(f'no vector for offer {n}')
                time.sleep(.000025)
            # The last qtest write allows the test CPU to issue NEWIRQAGR
            # only after the pin has actually dropped on the I/O thread.
            process.stdin.write(pin + b'0\nwritel 0x48200040 0xffffffff\n'
                                + f'writel 0x10014 {n}\n'.encode())
            wait(16, n)
            result = get(ram, 12)
            expected = claim if n & 1 else ((claim + 256) & 0xffffff00) | v
            if (result != (0xffffffff if n & 1 else v) or get(events, 112) != expected
                    or get(events, 164)):
                raise RuntimeError(f'incorrect vector {result:#x} or claim for offer {n} IRQ {v}')
        wait(0, pairs*2 + 1)
        print(f'Passed {pairs} masked and {pairs} unmasked offers on {len(VECTORS)} IRQ sources')
    finally:
        process.stdin.close()
        if process.poll() is None:
            process.terminate()
        try:
            process.wait(timeout=3)
        except sp.TimeoutExpired:
            process.kill()
            process.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('app', type=Path, help='local MIBLab desktop application')
    parser.add_argument('--pairs', type=int, default=1024)
    args = parser.parse_args()
    if args.pairs < len(VECTORS) or args.pairs % len(VECTORS):
        parser.error(f'--pairs must be a positive multiple of {len(VECTORS)}')
    runtime = args.app.expanduser().resolve()/'Contents/Resources/Runtime'
    plugin = runtime/'lib/board.dylib'
    qemu = runtime/'bin/qemu-system-arm'
    check_network()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name, size in [('physical', 3072 << 20), ('events', 4096), ('flash.bin', 1 << 24)]:
            with (root/name).open('xb') as f:
                f.truncate(size)
        with (root/'events').open('r+b') as ev, (root/'physical').open('r+b') as board:
            with mmap.mmap(ev.fileno(), 4096) as e, mmap.mmap(board.fileno(), 4096, offset=65536) as p:
                exercise(root, plugin, qemu, e, p, args.pairs)


if __name__ == '__main__':
    main()
