"""Host-only checks for incomplete or stale paired-guest evidence."""
import unittest

from j5 import dsp_started, validate_dsp, validate_ipc, validate_services


class IpcEvidence(unittest.TestCase):
    board = """PCIe BAR 4f950000
Mailbox M3-0 posted queue 3 word 00000001
Mailbox A8 received queue 3 word 00000001
Mailbox A8 posted queue 2 word 00000001"""
    guest = """80600000 : 80600000
global         gns_client
MIBLAB-QNET-run1"""

    def test_pair(self):
        self.assertFalse(validate_ipc(self.board, self.guest, "run1"))

    def test_every_observation_required(self):
        for part in (self.board, self.guest):
            for line in part.splitlines():
                with self.subTest(line=line):
                    self.assertTrue(validate_ipc(self.board.replace(line, ""),
                                                 self.guest.replace(line, ""), "run1"))

    def test_stale_or_crashed(self):
        self.assertTrue(validate_ipc(self.board, self.guest, "run2"))
        self.assertTrue(validate_ipc(self.board, self.guest + "\nShutdown[0]", "run1"))

    def test_file_probe_requires_remote_script_and_nonce(self):
        board = self.board.split("Mailbox A8")[0]
        guest = ("mount -Tio-pkt -orx_threshold=0,tx_threshold=0 devn-tsd-j5.so\n"
                 "global gns_client\nMIBLAB-QNET-run1")
        self.assertFalse(validate_ipc(board, guest, "run1", files=True))
        self.assertTrue(validate_ipc(board, guest, "old", files=True))
        self.assertTrue(validate_ipc(board, guest, "run1"))
        self.assertTrue(validate_ipc(board, self.guest, "run1", files=True))


class ServiceEvidence(unittest.TestCase):
    board = """J5e.QNX.init.ready
J5e.MCP.init.ready
J5e.Bap.ready
NVIC M0 SysTick=100 PendSV=101 intercore=8 ack=8 mailbox=32
NVIC M1 SysTick=100 PendSV=104 intercore=7 ack=7 mailbox=0
Native watchdog accepted sequence=1 response=31
Native watchdog accepted sequence=2 response=72
Native watchdog accepted sequence=3 response=56"""
    imx = "iMX6.MCP.init.ready"

    def test_native(self):
        self.assertFalse(validate_services(self.board, self.imx, 3, 3, 32, 32))

    def test_missing_interrupts_and_stale_responses(self):
        for before, after in (("ack=7", "ack=0"), ("mailbox=32", "mailbox=0"),
                              ("sequence=2", "sequence=1"), ("J5e.Bap.ready", "")):
            with self.subTest(before=before):
                self.assertTrue(validate_services(self.board.replace(before, after),
                                                  self.imx, 3, 3, 32, 32))
        self.assertTrue(validate_services(self.board, self.imx, 3, 2, 32, 32))
        self.assertTrue(validate_services(self.board, self.imx, 3, 3, 0, 32))

    def test_no_shim_or_watchdog_failure(self):
        for marker in ("MIBLAB-J5 heartbeat", "Watchdog triggered: DSP watchdog timed out",
                       "Reset requested!", "Invalid i.MX watchdog response", "Shutdown[0,0]"):
            self.assertTrue(validate_services(self.board, self.imx + "\n" + marker, 3, 3, 32, 32))


class BoardPeripherals(unittest.TestCase):
    def test_snapshot_isolation(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        from unittest.mock import patch
        from j5 import eeprom_image, service_run

        with TemporaryDirectory() as folder:
            work = Path(folder)
            source, dest = work / "src", work / "out"
            source.mkdir()
            dest.mkdir()
            opts = SimpleNamespace(eeprom_dir=source, save_eeprom=dest, ticks=500, dsp_startup=False)
            for variant, byte in (("plus", b"P"), ("nav", b"N")):
                seed = source / (variant + ".bin")
                seed.write_bytes(byte)
                with self.assertRaises(ValueError):
                    eeprom_image(source, variant)
                seed.write_bytes(byte * 65536)

                def emulate(*args):
                    image = work / "eeprom"
                    self.assertEqual(image.read_bytes(), seed.read_bytes())
                    image.write_bytes(b"X" + byte * 65535)
                    return 1

                with patch("j5.pair", emulate):
                    self.assertEqual(service_run(work, variant, opts), 1)
                    self.assertEqual(eeprom_image(dest, variant), b"X" + byte * 65535)
                    self.assertEqual(seed.read_bytes(), byte * 65536)
                    with self.assertRaises(FileExistsError):
                        service_run(work, variant, opts)
            self.assertEqual(eeprom_image(None, "plus"), b"\xff" * 65536)

    def test_dsp_startup_proof(self):
        progress = ("C674x progress instructions=6800000 compact=3900000 "
                    "ISTP=81416800 INTMUX3=00330000 timer_reload=ffffb1e0")
        self.assertTrue(dsp_started(progress))
        for field in progress.split()[1:]:
            self.assertFalse(dsp_started(progress.replace(field, "")))
        self.assertFalse(dsp_started(progress.replace("3900000", "0")))
        self.assertFalse(dsp_started(progress.replace("6800000", "6799999")))

    def test_sustained_dsp_traffic(self):
        evidence = """Mailbox A8 posted queue 0
Mailbox DSP received queue 0
Mailbox DSP posted queue 1
Mailbox A8 received queue 1
C674x native task=81a0dd58
M3-1 slice 22100 pc 8091aa5c
C674x service issued=128000000 IRQ=16000 RX=1200 TX=1199 switches=7400 reserved=7
M3-1 slice 23100 pc 8091aa5c
C674x service issued=136000000 IRQ=17000 RX=1300 TX=1299 switches=7900 reserved=7
""" + "C674x reserved bus read zero\n" * 7
        self.assertFalse(validate_dsp(evidence, 24000))
        for marker in ("RX=1300", "TX=1299", "IRQ=17000", "switches=7900"):
            self.assertTrue(validate_dsp(evidence.replace(marker, marker.split("=")[0] + "=1"), 24000))
        self.assertTrue(validate_dsp(evidence.replace("Mailbox A8 received", ""), 24000))
        self.assertTrue(validate_dsp(evidence + "C674x stop=memory access", 24000))
        self.assertTrue(validate_dsp(evidence + "C674x reserved bus discard", 24000))
        self.assertTrue(validate_dsp(evidence, 32000))
        # Two reports after M3 slice 608700 in the same 100-tick interval.
        # The five real service counters must still increase at each sample.
        shared = evidence + (
            "M3-1 slice 608700 pc 80924e1a\n"
            "C674x service issued=33336114378 IRQ=162094 RX=30673 TX=29826 switches=497481 reserved=7\n"
            "C674x service issued=33344120750 IRQ=162119 RX=30676 TX=29828 switches=497547 reserved=7\n")
        self.assertFalse(validate_dsp(shared, 608790))
        for before, after in (("30676","30673"), ("29828","29826"), ("162119","162094"),
                              ("33344120750","33336114378"), ("497547","497481"), ("30673","1300")):
            self.assertTrue(validate_dsp(shared.replace(before, after), 608790))
        self.assertTrue(validate_dsp(shared.replace("608700", "23000"), 24000))
        self.assertTrue(validate_dsp(evidence.replace("22100", "23100"), 24000))

    def test_m3_priority(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        import subprocess
        source = r"""
#include <assert.h>
#include "j5_priority.h"
#include "j5_m3_budget.h"
int main(void) {
    // MOVW, ADD and B. A continuation halfword is never a new opcode.
    uint8_t code[]={0x40,0xf2,9,0x01,1,0x30,0xfb,0xe7};
    assert(j5_thumb_count(code,8)==3);
    unsigned left=5;
    assert(j5_m3_charge(&left,code,0x80000000,8) && left==2);
    assert(!j5_m3_charge(&left,code,0x80000000,8) && left==2);
    assert(j5_m3_charge(&left,code,0x80000004,4) && left==0);
    assert(!j5_m3_charge(&left,code,0x80000000,0));
    left=J5_M3_BUDGET;
    assert(j5_m3_charge(&left,code,0x80000000,0) && !left);
    left=10;
    assert(j5_m3_charge(&left,code,0x8ffffffe,8) && left==6);
    assert(j5_m3_charge(&left,code,0xfffffffdu,2) && left==5);
    assert(j5_m3_charge(&left,code,0,3) && left==3);
    // Check each 32-bit prefix, even one followed by 0xffff.
    uint8_t wide[]={0,0xe8,0xff,0xff,0,0xf0,0,0,0,0xf8,0,0};
    assert(j5_thumb_count(wide,12)==3);

    // Replay the observed M30 priorities (SHPR3=ff100000) and M31 (ff450000).
    const unsigned x = J5_IRQ_INACTIVE;
    assert(j5_irq_choice(0, x, x, x, x) == 0);
    assert(j5_irq_choice(0, 16, 255, 255, 255) == 14);
    assert(j5_irq_choice(0, x, 255, 255, 255) == 15);
    assert(j5_irq_choice(0, x, x, 255, 255) == 19);
    assert(j5_irq_choice(0, x, x, x, 255) == 53);
    assert(j5_irq_choice(16, 16, 255, 255, 255) == 0);
    assert(j5_irq_choice(69, 69, 255, 255, x) == 0);
    assert(j5_irq_choice(70, 69, 255, 255, x) == 14);
    // A masked PendSV cannot preclude a higher priority mailbox or doorbell.
    assert(j5_irq_choice(16, 16, 17, 1, 0) == 53);
    assert(j5_irq_choice(16, 16, 17, 0, 1) == 19);
    assert(j5_irq_choice(16, 16, 0, 0, 0) == 15);
    assert(j5_irq_choice(0, 0, 0, 0, 0) == 14);
    return 0;
}
"""
        with TemporaryDirectory() as tmp:
            exe = Path(tmp) / "priorities"
            subprocess.run(["clang", "-std=c11", "-Wall", "-Werror", "-I",
                            Path(__file__).resolve().parent / "shims", "-x", "c",
                            "-", "-o", exe], input=source, text=True, check=True)
            subprocess.run([exe], check=True)

    def test_m3_resume(self):
        """A translated block that cannot fit the budget must run exactly once next time."""
        import subprocess
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from miblab import check_network
        uc = Path.home() / ".miblab-desktop/mprofile-env/lib/python3.13/site-packages/unicorn"
        library = uc / "lib/libunicorn.2.dylib"
        if not library.is_file():
            self.skipTest("Requires the desktop Cortex-M3 library")
        check_network()
        source = r"""
#include "j5_m3_budget.h"
#include <unicorn/unicorn.h>
#include <assert.h>
#include <stdlib.h>
#include <string.h>
static uint8_t *ddr;
static void limit(uc_engine *u, uint64_t pc, uint32_t size, void *budget) {
    if (!j5_m3_charge(budget,ddr,pc,size))
        assert(!uc_emu_stop(u));
}
int main(void) {
    uc_hook hook;
    uc_engine *u;
    // MOVW r1,#9 / ADDS r0,#1 / B back to MOVW.
    uint8_t code[]={0x40,0xf2,9,0x01,1,0x30,0xfb,0xe7};
    ddr=calloc(1,4096);
    assert(ddr);
    memcpy(ddr,code,sizeof code);
    assert(!uc_open(UC_ARCH_ARM,UC_MODE_THUMB | UC_MODE_MCLASS,&u));
    assert(!uc_ctl_set_cpu_model(u,UC_CPU_ARM_CORTEX_M3));
    unsigned pc=0x80000000, left=0, r0=0, r1=0;
    assert(!uc_mem_map_ptr(u,pc,4096,UC_PROT_ALL,ddr));
    // Switch from the initial instruction counter to UC_HOOK_BLOCK
    // after six full iterations, just as the board switches after boot.
    assert(!uc_emu_start(u,pc|1,0,0,18));
    assert(!uc_hook_add(u,&hook,UC_HOOK_BLOCK,limit,&left,1,0));
    assert(!uc_ctl_flush_tb(u));
    for (unsigned n=1;n<=100;n++) {
        left=J5_M3_BUDGET;
        assert(!uc_emu_start(u,pc|1,0,0,0));
        assert(!uc_reg_read(u,UC_ARM_REG_R0,&r0));
        assert(!uc_reg_read(u,UC_ARM_REG_R1,&r1));
        assert(!uc_reg_read(u,UC_ARM_REG_PC,&pc));
        assert(pc==0x80000000 && r0==6+n*(J5_M3_BUDGET/3) && r1==9);
        assert(left==J5_M3_BUDGET%3);
    }
    assert(!uc_close(u));
    free(ddr);
}
"""
        with TemporaryDirectory() as tmp:
            exe = Path(tmp) / "resume"
            subprocess.run(["clang", "-std=c11", "-O2", "-Wall", "-Werror",
                            "-I", Path(__file__).resolve().parent / "shims",
                            "-I", uc / "include", library, f"-Wl,-rpath,{uc}/lib",
                            "-x", "c", "-", "-o", exe], input=source, text=True, check=True)
            subprocess.run([exe], check=True, timeout=10)

    def test_uart_diagnostics(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        import subprocess
        source = r"""
#include "j5_uart.h"
int main(void) {
    const char *a = "J5e.", *b = "AudioMgr.ready\r\n";
    while (*a) j5_uart_put(*a++);
    fprintf(stderr, "EEPROM cmd=2 bytes=39 reads=162625 writes=16\n");
    while (*b) j5_uart_put(*b++);
    for (unsigned n = 0; n < 4100; n++) j5_uart_put(n);
    j5_uart_put(0);
    for (unsigned n = 0; n < 4100; n++) j5_uart_put('X');
    j5_uart_flush();
    j5_uart_flush();
    return 0;
}
"""
        with TemporaryDirectory() as tmp:
            exe = Path(tmp) / "uart"
            subprocess.run(["clang", "-std=c11", "-Wall", "-Werror", "-I",
                            Path(__file__).resolve().parent / "shims", "-x", "c",
                            "-", "-o", exe], input=source, text=True, check=True)
            output = subprocess.run([exe], capture_output=True, check=True).stderr
            self.assertEqual(output, b"EEPROM cmd=2 bytes=39 reads=162625 writes=16\n"
                             b"J5e.AudioMgr.ready\r\n" + bytes(n % 256 for n in range(4100))
                             + b"\0" + b"X"*4100)

    def test_spi_and_dsp(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        import subprocess

        source = r"""
#include "j5_eeprom.h"
#include "j5_dsp.h"
#include <unistd.h>
#include <stdlib.h>
enum {MAIL_IRQ, CAR_IN, CAR_OUT};
static unsigned storage[3], *events=storage;
static uint8_t *physical;
static void put(unsigned addr,unsigned v){memcpy(physical+addr,&v,4);}
#include "j5_mailbox.h"
#include "j5_dsp_mail.h"
#include <assert.h>
static uint8_t ram[0x1460000], data[65536];
static PqEeprom chip = {.data = data};
static void tx(unsigned v) { eeprom_transfer(&chip, v); }
static void begin(unsigned op) { eeprom_select(&chip, 1); tx(op); }
static void end(void) { eeprom_select(&chip, 0); }
int main(void) {
    begin(2); tx(0); tx(1); tx(9); end();
    assert(!chip.writes && !data[1]);
    begin(6); end();
    begin(5); assert(eeprom_transfer(&chip, 0) == 2); end();
    begin(2); tx(255); tx(254); tx(8); tx(7);
    assert(!data[65534]); end();
    assert(chip.writes == 1 && !chip.enabled);
    begin(3); tx(255); tx(254);
    assert(eeprom_transfer(&chip, 0) == 8);
    assert(eeprom_transfer(&chip, 0) == 7);
    assert(eeprom_transfer(&chip, 0) == 0);
    end();
    begin(6); end(); begin(2); tx(255); tx(255); tx(1); tx(2); end();
    assert(data[65535] == 7 && !data[0] && chip.writes == 1);
    uint32_t *entry = (uint32_t *)(ram + 0xc00000);
    entry[0] = 0x0780012a; // MVK 2,B15
    entry[1] = 0x07c0a06a; // MVKH 0x8140,B15
    entry[8] = 0x20120212; // MVK 0,A4 then MVK 1,A0
    entry[9] = 0xffffffff;
    entry[15] = 0xe0200000;
    dsp_boot(ram);
    assert(dsp.compact==2 && dsp.issued==10 && dsp.r[0][0]==1 && dsp.pc==0x80c00024);
    entry[0] = 0xffffffff;
    dsp_boot(ram);

    // TI Sbu8 uses bits 13..6 as an unsigned displacement.
    // Treating bit 12 as a sign bit loops back into the stock allocator.
    dsp = (Dsp){.ddr=ram,.pc=0x80c00000};
    entry[0]=0xd88a;
    entry[7]=0xe0208000;
    dsp_run(&dsp,1);
    assert(!dsp.stop && dsp.pc==0x80c000c4 && dsp.cycles==6);
    // Signed Sbs7 with zero additional slots must still delay the branch.
    dsp.pc=0x80c00000;
    entry[0]=0x180a;
    dsp_run(&dsp,1);
    assert(dsp.target==0x80bfffc0 && dsp.delay==5);
    // Parallel SPMASK L2 inhibits L2 on replay, but not S1.
    assert(dsp_mask_unit(0xc31ff05b,false)==1);
    assert(dsp_mask_unit(0x03a469a0,false)==2);
    assert(dsp_mask_unit(0xcc45,true)==5);

    // MainThread has no current task until BIOS starts scheduling.
    unsigned value=99;
    dsp=(Dsp){.ddr=ram,.pc=0x80c00000};
    assert(!dsp_mem(&dsp,8,4,false,&value));
    dsp.allow_reserved=true;
    assert(!dsp_mem(&dsp,0,4,false,&value));
    assert(!dsp_mem(&dsp,8,4,true,&value));
    unsigned offsets[]={8,40,8,20,64,8,12};
    for(unsigned i=0;i<7;i++){
        value=99;
        assert(dsp_mem(&dsp,offsets[i],4,i>=4,&value));
        assert(i>=4 || value==0);
    }
    assert(!dsp_mem(&dsp,8,4,false,&value) && dsp.reserved==7);
    dsp.reserved=0;
    value=0x81a0dd58;
    assert(dsp_mem(&dsp,0x8116db7c,4,true,&value));
    assert(dsp.task==value && dsp.switches==1 && !dsp_mem(&dsp,8,4,false,&value));

    // A nonidentity page must never be silently used as an identity page.
    value=2;
    assert(dsp_mem(&dsp,0x08010010,4,true,&value));
    assert(dsp_mem(&dsp,0x08010014,4,false,&value) && value==0);
    assert(dsp_mem(&dsp,0x08010014,4,false,&value) && value==1);
    value=0x80c0000c;
    assert(dsp_mem(&dsp,0x08010058,4,true,&value));
    value=1;
    assert(!dsp_mem(&dsp,0x08010054,4,true,&value));
    value=0x80c00000;
    assert(dsp_mem(&dsp,0x0801005c,4,true,&value));
    value=1;
    assert(dsp_mem(&dsp,0x08010054,4,true,&value) && dsp.tlb_valid==1);

    // Reproduce the clock callback copy at an unaligned address across TSCL wrap.
    dsp=(Dsp){.ddr=ram,.pc=0x80c00000,.cycles=0xfffffffbULL};
    uint32_t handle=0x81a19dac, copied=0;
    memcpy(ram+0x101,&handle,4);
    dsp.r[1][4]=0x80000101;
    dsp.r[0][5]=0x80000203;
    entry[0]=0x081037b4; // LDNW *B4++(4),A16
    entry[1]=0x6000;
    entry[2]=0x08143754; // STNW A16,*A5++(4)
    entry[7]=0;
    dsp_run(&dsp,3);
    memcpy(&copied,ram+0x203,4);
    assert(!dsp.stop && copied==handle && dsp.r[1][4]==0x80000105 && dsp.r[0][5]==0x80000207);
    // DSP task stacks move out of the bootstrap stack page.
    dsp.pc=0x80c00000;
    dsp.r[1][15]=0x81000100;
    dsp.r[1][3]=handle;
    entry[0]=0x31f7;
    entry[7]=0xe0200000;
    dsp_run(&dsp,1);
    memcpy(&copied,ram+0x1000100,4);
    assert(!dsp.stop && copied==handle && dsp.r[1][15]==0x810000f8);

    physical = calloc(1,0x88000000);
    assert(physical);
    dsp_io = dsp_mail_io;
    dsp = (Dsp){.ddr=ram,.pc=0x80c00000};
    memset(dsp.masks,255,sizeof dsp.masks);
    unsigned v=56;
    assert(dsp_mem(&dsp,0x01800104,4,true,&v));
    dsp.cr[5]=0x80c00400;
    dsp.cr[4]=0x12;
    mailbox(0x40,true,0x1234,"A8");
    v=1;
    physical[0x48140f29]=1;
    assert(dsp_mem(&dsp,0x080c8118,4,true,&v));
    assert(!dsp.cr[2]);
    physical[0x48140f29]=0;
    dsp_sync_mail();
    assert(!dsp_interrupt(&dsp,0) && dsp.cr[2]==16);
    // A pre-interrupt LDHU must finish before vector code reuses B0.
    value=1;
    assert(dsp_mem(&dsp,0x80000300,2,true,&value));
    assert(dsp_load(&dsp,0x80000300,2,1,0));
    assert(dsp.active_loads==1);
    dsp.cr[1]=1;
    assert(dsp_interrupt(&dsp,0) && dsp.pc==0x80c00480 && dsp.cr[6]==0x80c00000);
    assert(dsp.r[1][0]==1 && !dsp.loads[0].when && !dsp.active_loads);
    assert(dsp_mem(&dsp,0x080c80c0,4,false,&v) && v==1 && queues[0].count==1);
    assert(!dsp_mem(&dsp,0x080c8048,4,false,&v));

    // Synthetic ISR only in test RAM. The board never generates a reply.
    dsp.r[0][3]=0x080c8040;
    uint32_t *isr=entry+0x480/4;
    isr[0]=0x020c0264; // LDW *A3,A4
    isr[1]=0x6000;     // NOP 4
    isr[2]=0x020c2274; // STW A4,*+A3(4)
    isr[3]=0x001800e2; // B IRP
    isr[4]=0x8000;     // NOP 5
    dsp_run(&dsp,5);
    assert(dsp.received==1 && dsp.sent==1 && !queues[0].count);
    assert(!dsp.active_loads);
    assert(queues[1].count==1 && queues[1].words[0]==0x1234);
    assert(dsp.pc==0x80c00000 && (dsp.cr[1]&1));
    mailbox(0x44,false,0,"A8");
    assert(!queues[1].count);
    dsp.mux[2]=51u<<16;
    dsp.timer[14]=3;
    dsp.timer[16]=dsp.timer[15]=0xffffb1e0;
    dsp.timer[11]=2;
    dsp_timer_advance(&dsp,19999);
    assert(!dsp.cr[2]);
    dsp_timer_advance(&dsp,1);
    assert(dsp.cr[2]==(1u<<14) && dsp.timer[15]==dsp.timer[16]);
    v=2;
    assert(dsp_mem(&dsp,0x08042028,4,true,&v) && !dsp.timer_level);
    assert(!dsp_interrupt(&dsp,0)); // INT14 is still masked in IER
    dsp.cr[4]|=1u<<14;
    assert(dsp_interrupt(&dsp,0) && dsp.pc==0x80c005c0);
    for(unsigned i=0;i<4;i++) assert(dsp_mem(&dsp,0x080c8044,4,true,&v));
    assert(!dsp_mem(&dsp,0x080c8044,4,true,&v) && queues[1].count==4);
    // Two independent compact STB .D2T2 transfers. Check width and postincrement.
    Dsp bytes = {.pc=0x80c00000, .ddr=ram};
    entry[0]=0x1f451ec5;
    entry[7]=0xe0200000;
    bytes.r[1][4]=0x1234abcd;
    bytes.r[1][5]=0x81000001;
    bytes.r[1][6]=0x81000004;
    memset(ram+0x1000000,0x5a,8);
    dsp_run(&bytes,2);
    assert(!bytes.stop && bytes.pc==0x80c00004);
    assert(bytes.r[1][5]==0x81000002 && bytes.r[1][6]==0x81000005);
    for(unsigned i=0;i<8;i++)
        assert(ram[0x1000000+i] == ((i==1||i==4) ? 0xcd : 0x5a));
    // Preserve an IRQ during a counted kernel. Deliver it once, after SPKERNEL.
    Dsp irq = {.pc=0x80c00000, .ddr=ram, .loop=0x80c00000, .remaining=2};
    irq.cr[1]=1;
    irq.cr[4]=0x12;
    irq.cr[5]=0x80c00400;
    entry[0]=0x00034000;
    entry[7]=0;
    assert(!dsp_interrupt(&irq,16) && irq.cr[2]==16);
    dsp_run(&irq,2);
    assert(!irq.loop && !irq.stop && irq.cr[2]==16 && !irq.interrupts);
    assert(dsp_interrupt(&irq,0) && irq.pc==0x80c00480 && irq.cr[6]==0x80c00004);
    assert(irq.interrupts==1 && !irq.cr[2]);
    irq.loop=0x80c00000;
    irq.polling=1;
    irq.cr[1]=1;
    irq.pc=0x80c00004;
    irq.task=42;
    irq.r[1][15]=0x81000100;
    irq.repeated=irq.mask=1;
    assert(dsp_interrupt(&irq,16));
    assert(!irq.loop && !irq.polling && !irq.mask && irq.suspended_count==1);
    // The interrupted task must not block the observed Plus SPLOOPW 14.
    entry[0x480/4]=0xa683e000;
    irq.r[0][2]=1;
    dsp_run(&irq,1);
    assert(!irq.stop && irq.loop==0x80c00484);
    irq.loop=irq.polling=0;
    irq.pc=irq.cr[6];
    irq.task=43;
    dsp_resume_poll(&irq);
    assert(!irq.loop);
    irq.task=42;
    dsp_resume_poll(&irq);
    assert(irq.loop==0x80c00000 && irq.polling && irq.mask && irq.repeated);
    assert(!irq.suspended_count && irq.poll_resumes==1);
    // L2 MVK -1 must not clear the length accumulator on SPMASK replay.
    assert(dsp_mask_unit(0x018020bc,false)==5); // STB .D2T1
    assert(dsp_mask_unit(0xfe27,true)==1);
    dsp=(Dsp){.ddr=ram,.pc=0x80c00000,.audio=true,.polling=6,.repeated=1,.loop=0x80c00000};
    entry[0]=0xfe272ce6;
    entry[7]=0xe0200001;
    dsp.r[1][4]=9;
    dsp_run(&dsp,2);
    assert(!dsp.stop && dsp.r[1][4]==9);
    dsp=(Dsp){.ddr=ram,.pc=0x80c00000,.audio=true};
    entry[0]=0x6602;
    entry[7]=0xe0280000;
    dsp.r[0][20]=11;
    dsp_run(&dsp,1);
    assert(!dsp.stop && dsp.r[0][20]==88 && !dsp.r[0][4]);
    Dsp local_cpu={.audio=true,.ddr=ram,.pc=0x10800000};
    dsp_local=data;
    memcpy(data,entry,32);
    local_cpu.r[0][20]=4;
    dsp_run(&local_cpu,1);
    assert(!local_cpu.stop && local_cpu.r[0][20]==32);
    dsp_local=NULL;
    local_cpu.pc=0x81185048;
    local_cpu.task=1;
    local_cpu.allow_reserved=true;
    value=1;
    assert(!dsp_mem(&local_cpu,24,1,true,&value));
    value=0;
    assert(!dsp_mem(&local_cpu,24,1,false,&value));
    assert(dsp_mem(&local_cpu,24,1,true,&value));
    assert(!dsp_mem(&local_cpu,24,1,true,&value));
    // Audio pointer handoff at 81188898. With the header delay the next
    // packet sees both halves of the unaligned load. Without it A6 is stale.
    entry[0]=0x2b46647c;
    uint32_t pair_ptr[]={0x81234560,0x81234670};
    memcpy(ram+0x1003,pair_ptr,8);
    for(unsigned delayed=0;delayed<2;delayed++){
        Dsp handoff={.ddr=ram,.pc=0x80c00000,.audio=true};
        handoff.r[0][4]=0x80001000;
        handoff.r[0][3]=3;
        entry[7]=0xe0240000|(delayed<<20);
        dsp_run(&handoff,2);
        assert(!handoff.stop && handoff.r[0][17]==(delayed?pair_ptr[0]:0));
        if(delayed){
            assert(handoff.r[0][7]==pair_ptr[1]);
            // Execute the original consumer at 81188a38 as well.
            handoff.pc=0x81188a38;
            uint32_t consumer[]={0x0ac45724,0x00006000,0};
            uint32_t samples[]={0x11223344,0x55667788};
            memcpy(ram+0x1188a38,consumer,sizeof consumer);
            memcpy(ram+0x1234560,samples,sizeof samples);
            dsp_run(&handoff,3);
            assert(!handoff.stop && handoff.audio_buffer_seen && handoff.r[0][17]==pair_ptr[0]+16);
            assert(handoff.r[0][20]==samples[0] && handoff.r[0][21]==samples[1]);
        }else assert(handoff.active_loads);
    }
    // 8118864c INTDPU .L1 A3,A5:A4 must not sign-extend bit 31.
    Dsp convert={.ddr=ram,.pc=0x80c00000};
    convert.r[0][3]=0xffffffff;
    entry[0]=0x020c0778;
    entry[1]=0x00008000;
    entry[7]=0;
    dsp_run(&convert,2);
    double converted;
    memcpy(&converted,&convert.r[0][4],8);
    assert(!convert.stop && converted==4294967295.0);
    // The board tick must execute guest instructions, even without a timer IRQ.
    memset(entry,0,65536);
    dsp.pc=0x80c00000;
    dsp_tick();
    assert(!dsp.stop && dsp.issued>=8192);
    value=7;
    assert(dsp_mail_io(0x08039008,true,&value));
    value=0;
    assert(dsp_mail_io(0x08039008,false,&value) && value==7);
    assert(!dsp_mail_io(0x08039009,false,&value));
    value=0x1803;
    assert(dsp_mail_io(0x0a1a9008,true,&value));
    value=0;
    assert(dsp_mail_io(0x0a1a9008,false,&value) && value==0x1803);
    assert(dsp_mail_io(0x0900025c,false,&value));
    value|=1u<<29;
    assert(dsp_mail_io(0x0900025c,true,&value));
    value=0;
    assert(dsp_mail_io(0x0900025c,false,&value) && value==(1u<<29));
    assert(!dsp_mail_io(0x0a1a9009,false,&value));
    // McASP3 setup at 0x811b4c38. The TDM clocks must actually latch
    // before a GBLCTL poll sees the change. The debug aliases are immediate.
    {
        Dsp saved = dsp;
        dsp=(Dsp){.audio=true,.cycles=0xfffffff0};
        assert(dsp_mcasp_delay(3,0x180f0,0x111)==397);
        assert(dsp_mcasp_delay(2,0x180f0,0x111)==402);
        assert(!dsp_mcasp_delay(3,0x180f0,0));
        assert(!dsp_mcasp_delay(3,0,0x110));
        unsigned a=0x0a1a2000;
        #define MW(off,v) do {value=(v);assert(dsp_audio_io(a+(off),true,&value));} while(0)
        #define MR(off,v) do {assert(dsp_audio_io(a+(off),false,&value) && value==(v));} while(0)
        MW(0x68,0x180f0); MW(0x6c,0x111);
        MW(0xa8,0x180f0); MW(0xac,0x110);
        MW(0x44,0x202);
        MR(0x60,2); MR(0xa0,0x200);
        MR(0x44,0); MR(0x44,0);
        dsp.cycles+=396;
        MR(0x44,0); MW(0x44,0x202); // Same request does not postpone the edge.
        dsp.cycles++;
        MR(0x44,0x202);
        assert(dsp.mcasp_latches==2);
        MW(0x60,0x606); MR(0x60,6); MR(0xa0,0x200);
        dsp.cycles+=250;
        MW(0xa0,0x700); MR(0x44,0x202);
        dsp.cycles+=147;
        MR(0x44,0x206);
        dsp.cycles+=250;
        MR(0x44,0x706);
        MW(0x44,0); MR(0x44,0x706); MR(0x60,0); MR(0xa0,0);
        dsp.cycles+=397;
        MR(0x44,0);
        assert(!dsp.ch36_programmed && !dsp.ch36_frames && !dsp.audio_ipr);
        #undef MW
        #undef MR
        dsp=saved;
    }
    // Exercise the input ring past a full reload. For AB synchronization,
    // CIDX is relative to the frame start, not to the last element of the row.
    uint32_t *edma=(uint32_t *)(physical+0x49004000);
    unsigned params[][8]={
        {0x425004,0x46800000,0x10008,0x87b61f80,0x80000,0x10f20,0x80000,2},
        {0xc27004,0x87b61f8c,0x10004,0x87b61fa0,0,0x10f40,0x40000,1536},
        {0xc24004,0x87b61fa0,0x20004,0x87b61f90,0x80000,0x10f60,4,1536},
        {0x10d004,0x87b61f80,0x10010,0x81350b00,0x100000,0x10b80,0x100000,384}
    };
    unsigned channels[]={13,37,39,36};
    for (int i=0;i<4;i++){
        memcpy(edma+8*channels[i],params[i],32);
        memcpy(edma+(params[i][5]&65535)/4,params[i],32);
    }
    dsp_audio_tick();
    assert(edma[36*8+7]==384);
    value=1<<13;
    assert(dsp_mail_io(0x09002230,true,&value));
    // Repeated reads at one instant never move the channel.
    dsp_audio_tick();
    assert(edma[36*8+7]==384);
    dsp.cycles+=12500;
    assert(dsp_mail_io(0x0900449c,false,&value) && value==383);
    assert(dsp_mail_io(0x0900449c,false,&value) && value==383);
    dsp.cycles+=47*12500;
    dsp_audio_tick();
    for (int i=1;i<33;i++) {
        dsp.cycles+=600000;
        dsp_audio_tick();
    }
    value=1<<13;
    assert(edma[36*8+7]==336 && edma[39*8+3]==0x87b61f90);
    assert(dsp_mail_io(0x09002228,true,&value));
    dsp.cycles+=600000;
    dsp_audio_tick();
    assert(edma[36*8+7]==336);
    edma[36*8+3]=0x80c00000;
    assert(!dsp_audio_frame(36));
    // Bank 1 activates the two independent MOST streams. Disabling one
    // channel cannot stop the other, even across a low-bank enable write.
    unsigned tx56[]={0x138004,0x87b60780,0x10008,0x4a1a5000,4,0x10dc0,8,768};
    unsigned rx57[]={0x139000,0x4a1a5000,0x20004,0x87b63e80,0x40000,0x20e00,0,384};
    memcpy(edma+8*56,tx56,32);
    memcpy(edma+8*57,rx57,32);
    value=3<<24;
    assert(dsp_mail_io(0x09002234,true,&value));
    dsp.cycles+=12500;
    dsp_audio_tick();
    assert(edma[56*8+7]==766 && edma[57*8+7]==383);
    value=1<<24;
    assert(dsp_mail_io(0x0900222c,true,&value));
    value=~0u;
    assert(dsp_mail_io(0x09002228,true,&value));
    dsp.cycles+=12500;
    dsp_audio_tick();
    assert(edma[56*8+7]==766 && edma[57*8+7]==382);
    // Shadow region 1. TCINTEN and TCC are independent of channel ID.
    assert(!dsp.audio_irqs && !dsp.audio_ipr);
    dsp.edma_enabled=true;
    dsp.audio_ipr=0;
    dsp.audio_irqs=dsp.audio_clears=0;
    dsp.cr[2]=0;
    dsp.masks[0]=~0u;
    dsp.mux[0]=20u<<16;
    uint32_t bit=1u<<13;
    assert(dsp_mail_io(0x09002260,true,&bit));
    assert(dsp_mail_io(0x09002250,false,&value) && value==bit);
    memcpy(edma+8*36,params[3],32);
    edma[8*36+7]=2;
    assert(dsp_audio_frame(36) && !dsp.audio_ipr);
    assert(dsp_audio_frame(36) && dsp.audio_irqs==1 && (dsp.cr[2]&64));
    assert(dsp_mail_io(0x09002268,false,&value) && value==bit);
    assert(dsp_mail_io(0x09002268,false,&value) && value==bit);
    assert(dsp_mail_io(0x09002270,true,&bit) && dsp.audio_clears==1 && !dsp.audio_ipr);
    assert(dsp_mail_io(0x09002258,true,&bit));
    edma[8*36+7]=1;
    assert(dsp_audio_frame(36) && dsp.audio_ipr==bit && dsp.audio_irqs==1);
    bit=1u<<24;
    assert(dsp_mail_io(0x09002264,true,&bit));
    memcpy(edma+8*56,tx56,32);
    edma[8*56+7]=1;
    assert(dsp_audio_frame(56) && dsp.audio_irqs==2);
    assert(dsp_mail_io(0x0900226c,false,&value) && value==bit);
    assert(dsp_mail_io(0x09002274,true,&bit) && dsp.audio_ipr==(1u<<13));
    // A masked completion stays pending. Explicit region reevaluation
    // only signals enabled pending bits when the EVAL bit is asserted.
    bit=1u<<13;
    assert(dsp_mail_io(0x09002260,true,&bit));
    value=0;
    assert(dsp_mail_io(0x09002278,true,&value) && dsp.audio_irqs==2);
    value=1;
    assert(dsp_mail_io(0x09002278,true,&value) && dsp.audio_irqs==3);
    assert(dsp_mail_io(0x09002270,true,&bit) && !dsp.audio_ipr);
    assert(dsp_mail_io(0x09002278,true,&value) && dsp.audio_irqs==3);
    // The P0478T amplifier alternates two linked CH8 sets. If the next
    // reload wins the race with the worker it picks up CCNT=0. This
    // non-null descriptor still links and completes on its own event.
    unsigned amp[2][8]={
        {0x108004,0x81346300,0x180004,0x46000000,4,0x10a60,96,0},
        {0x108004,0x81348700,0x180004,0x46000000,4,0x10a40,96,96}
    };
    memcpy(edma+82*8,amp,sizeof amp);
    unsigned *active=edma+8*8;
    memcpy(active,amp[1],32);
    active[7]=1;
    bit=1u<<8;
    assert(dsp_mail_io(0x09002260,true,&bit));
    assert(dsp_audio_frame(8) && !memcmp(active,amp[0],32));
    assert(!dsp.audio_dummy && dsp.audio_ipr==bit);
    assert(dsp_mail_io(0x09002270,true,&bit));
    unsigned irq0=dsp.audio_irqs;
    assert(dsp_audio_frame(8) && !memcmp(active,amp[1],32));
    assert(dsp.audio_dummy==1 && dsp.audio_ipr==bit && dsp.audio_irqs==irq0+1);
    assert(dsp_mail_io(0x09002270,true,&bit));
    assert(dsp_audio_frame(8) && active[7]==95 && !dsp.audio_ipr);
    assert(!memcmp(edma+82*8,amp,sizeof amp));
    // Without TCINTEN the link is still followed, with no interrupt.
    memcpy(active,amp[0],32);
    active[0]&=~0x100000;
    assert(dsp_audio_frame(8) && !memcmp(active,amp[1],32));
    assert(dsp.audio_dummy==2 && !dsp.audio_ipr);
    // A static set stays put. A zero-byte input must not clear memory
    // or increment the CH36 sample count, even when its IPR bit is set.
    memcpy(edma+8*36,params[3],32);
    edma[8*36]|=8;
    edma[8*36+7]=0;
    physical[0x81350b00]=0xde;
    uint64_t frames0=dsp.ch36_frames;
    assert(dsp_audio_frame(36) && dsp.ch36_frames==frames0 && dsp.audio_dummy==3);
    assert(physical[0x81350b00]==0xde && edma[8*36+7]==0 && dsp.audio_ipr==(1u<<13));
    assert(dsp_audio_frame(36) && dsp.audio_irqs==irq0+2);
    bit=1u<<13;
    assert(dsp_mail_io(0x09002270,true,&bit));
    // Never infer a completion from an unconfigured or invalid set.
    memset(active,0,32);
    assert(!dsp_audio_frame(8) && !dsp.audio_ipr);
    memcpy(active,amp[0],32);
    active[5]=0xafff;
    assert(!dsp_audio_frame(8) && !dsp.audio_ipr);
    // CH51 receives 32 words per burst. Exercise both links, including
    // the half-buffer boundary and a repeated tick at the same timestamp.
    unsigned rx51[]={0x133004,0x4a1b1000,0x200004,0x8135b880,0x40000,0x10e60,0x800000,12};
    memcpy(edma+8*51,rx51,32);
    memcpy(edma+0xe40/4,rx51,32);
    rx51[3]+=1536;
    rx51[5]=0x10e40;
    memcpy(edma+0xe60/4,rx51,32);
    dsp.audio_enable=1ull<<51;
    dsp.audio_frames=64;
    dsp.cycles=64*12500;
    memset(physical+0x8135b880,0xff,3073);
    bit=1u<<19;
    assert(dsp_mail_io(0x09002264,true,&bit));
    dsp_audio_tick();
    assert(edma[51*8+7]==12 && physical[0x8135b880]==255);
    for(unsigned i=0;i<24;i++){
        dsp.cycles+=31*12500;
        dsp_audio_tick();
        assert(edma[51*8+7]==12-i%12);
        dsp.cycles+=12500;
        dsp_audio_tick();
        if(i%12==11){
            assert(dsp_mail_io(0x0900226c,false,&value) && value==bit);
            assert(dsp_mail_io(0x09002274,true,&bit));
        }
    }
    assert(edma[51*8+3]==0x8135b880 && !physical[0x8135c47f] && physical[0x8135c480]==255);
    // Replay a 1 ms delay in AudioAmpOut with DMA and the sample clock
    // still active. The last 94 words in flight, a zero-byte completion
    // and one word from the good buffer must fit into the first 48 frames.
    bit=1u<<8;
    dsp=(Dsp){.ddr=ram,.audio=true,.edma_enabled=true,.audio_enable=bit,.audio_ier=bit};
    memcpy(edma+82*8,amp,sizeof amp);
    memcpy(active,amp[1],32);
    active[7]=94;
    dsp.cycles=48*12500;
    dsp_audio_tick();
    assert(dsp.audio_ipr==bit && dsp.audio_irqs==1 && dsp.audio_dummy==1);
    assert(active[7]==95 && active[1]==amp[1][1]+96);
    // The worker services the pending bit and refills the inactive
    // slot. Both links must keep alternating through a full 15 ms wait.
    assert(dsp_mail_io(0x09002270,true,&bit));
    edma[82*8+7]=96;
    for (unsigned i=1;i<15;i++) {
        dsp.cycles+=48*12500;
        dsp_audio_tick();
        dsp_audio_tick();
        assert(dsp.audio_irqs==i+1 && dsp.audio_dummy==1 && dsp.audio_ipr==bit);
        assert(active[7]==95 && active[1]==amp[1-i%2][1]+96);
        assert(dsp_mail_io(0x09002270,true,&bit));
    }
    assert(dsp.audio_frames==720 && !dsp.audio_ipr);
    // A CH8 reload on the first sample must end idle catch-up there.
    // GIE remains clear until guest code restores it. Neither the next
    // three samples nor the suspended load can be retired prematurely.
    dsp=(Dsp){.ddr=ram,.audio=true,.edma_enabled=true,.audio_enable=bit,.audio_ier=bit,
              .advance_audio=dsp_audio_advance,.task=0x81170f58,.cycles=1000,.phase=10};
    dsp.cr[4]=0x4042;
    dsp.masks[0]=~0u;
    dsp.mux[0]=20u<<16;
    dsp.timer[14]=1;
    dsp.loads[0].when=1004;
    memcpy(active,amp[1],32);
    active[7]=2;
    dsp_finish_tick(&dsp,0);
    assert(dsp.cycles==12500 && dsp.audio_frames==1 && active[7]==96);
    assert(dsp.cr[2]==64 && !dsp.interrupts && dsp.audio_irqs==1 && !dsp.audio_dummy);
    assert(dsp.timer[15]==383 && dsp.phase==20 && dsp.loads[0].when==12504);
    dsp_finish_tick(&dsp,12500);
    assert(dsp.cycles==12500 && active[7]==96); // Pending at entry.
    dsp.cr[4]&=~64;
    dsp_finish_tick(&dsp,12500);
    dsp_audio_tick();
    assert(dsp.cycles==62500 && dsp.audio_frames==5 && active[7]==88);
    // Timer3 can interrupt between sample edges. Preserve its exact phase.
    dsp.timer[15]=0xfffffffe;
    dsp.timer[11]=2;
    dsp.mux[0]|=51;
    dsp.cr[4]|=16;
    dsp.phase=17;
    dsp_finish_tick(&dsp,62500);
    assert(dsp.cycles==62543 && dsp.phase==0 && !dsp.timer[15] && (dsp.cr[2]&16));
    assert(dsp.audio_frames==5 && active[7]==88 && dsp.loads[0].when==62547);
    // Streaming uses one clock for busy execution, CCNT and idle time.
    // One 50,000-cycle idle slice is exactly four audio frames.
    memset(entry,0,32);
    dsp=(Dsp){.pc=0x80c00000,.ddr=ram,.audio=true,.edma_enabled=true,.task=0x81b53c50};
    dsp.cr[4]=0x4000;
    dsp.timer[14]=1;
    dsp.audio_enable=1ull<<57;
    dsp_run(&dsp,1);
    dsp_finish_tick(&dsp,0);
    assert(dsp.cycles==1);
    dsp.audio_poll=true;
    dsp_run(&dsp,1);
    dsp_finish_tick(&dsp,1);
    assert(dsp.cycles==2 && !dsp.timer[15]);
    dsp.audio_poll=false;
    dsp.task=0x81170f58;
    dsp_run(&dsp,1);
    dsp.loads[0].when=7;
    dsp_finish_tick(&dsp,3);
    assert(dsp.cycles==50003 && dsp.timer[15]==1666 && dsp.phase==23);
    assert(dsp.loads[0].when==50007);
    dsp_audio_tick();
    assert(dsp.audio_frames==4);
    dsp.task=0x81b53c50;
    dsp_finish_tick(&dsp,50003);
    assert(dsp.cycles==50003 && dsp.loads[0].when==50007);
    dsp_finish_tick(&dsp,0);
    assert(dsp.cycles==50003);
    dsp.edma_enabled=false;
    dsp_finish_tick(&dsp,50003);
    assert(dsp.cycles==650003 && dsp.timer[15]==21666);
    // A frame edge inside an instruction slice must reach the PaRAM
    // device before the next guest packet. A same-cycle read consumes
    // no extra sample. A non-EDMA DSP has no bound sample callback.
    memcpy(edma+8*8,amp[1],32);
    memset(entry,0,32);
    dsp=(Dsp){.pc=0x80c00000,.ddr=ram,.audio=true,.edma_enabled=true,
              .audio_enable=1u<<8,.cycles=12499,.advance_audio=dsp_audio_advance};
    dsp_run(&dsp,3);
    assert(dsp.cycles==12502 && dsp.audio_frames==1 && edma[8*8+7]==94);
    assert(dsp_mail_io(0x0900411c,false,&value) && value==94);
    dsp.advance_audio=NULL;
    dsp.cycles=24999;
    dsp_run(&dsp,3);
    assert(dsp.audio_frames==1 && edma[8*8+7]==94);
    // A long burst can consume the same four frames as idle, but only
    // by executing instructions. Returning idle or disabling EDMA ends it.
    dsp=(Dsp){.audio=true,.edma_enabled=true,.task=0x81c12088,.audio_enable=1ull<<13};
    for (unsigned tick=0;tick<3;tick++) {
        assert(dsp_stream_slice(&dsp,8,18999));
        assert(!dsp_stream_slice(&dsp,8,19000) && !dsp_stream_slice(&dsp,9,15000));
        dsp_finish_tick(&dsp,0);
    }
    assert(dsp_stream_slice(&dsp,23,49999) && !dsp.cycles);
    assert(!dsp_stream_slice(&dsp,24,45000) && !dsp_stream_slice(&dsp,9,50000));
    dsp_finish_tick(&dsp,0);
    assert(dsp.busy_ticks==3 && !dsp.cycles);
    dsp.task=0x81170f58;
    assert(!dsp_stream_slice(&dsp,1,1));
    dsp_finish_tick(&dsp,0);
    assert(!dsp.busy_ticks);
    dsp.task=0x81c12088;
    dsp_finish_tick(&dsp,0);
    assert(dsp.busy_ticks==1);
    dsp.audio_enable=0;
    assert(!dsp_stream_slice(&dsp,1,1));
    dsp_finish_tick(&dsp,0);
    assert(!dsp.busy_ticks);
    dsp.audio_enable=1ull<<13;
    dsp.edma_enabled=false;
    assert(!dsp_stream_slice(&dsp,1,1));
    // A synthetic SPLOOPD 8. Six iterations load, multiply, and store.
    // Each input is loaded five cycles before use. The store lies in
    // the following stage, so the drain must include the final result.
    memset(entry,0,40*sizeof *entry);
    entry[0]=0x0c6e0fe7; // SPLOOPD 8, then NOP
    entry[1]=(2u<<23)|(1u<<18)|0x3664; // LDW *A1++,A2
    entry[6]=(3u<<23)|(4u<<18)|(2u<<13)|0xe00; // MPYSP A2,A4,A3
    entry[7]=0xe0200000;
    entry[13]=(3u<<23)|(1u<<18)|0x36f4; // STW A3,*B1++
    entry[22]=0x00434000; // SPKERNEL 0,1
    dsp=(Dsp){.pc=0x80c00000,.ddr=ram,.audio=true,.edma_enabled=true};
    dsp.cr[13]=5;
    dsp.r[0][1]=0x81310000;
    dsp.r[1][1]=0x81310100;
    dsp.r[0][4]=0x40000000;
    float samples[6]={-1,1,2,4,0.25f,0.5f}, output[6];
    memcpy(ram+0x1310000,samples,sizeof samples);
    dsp_run(&dsp,1);
    assert(!dsp.stop && !dsp.loop && dsp.loop8_runs==1 && !dsp.cr[13]);
    assert(dsp.pc==0x80c00090 && dsp.cycles==63 && dsp.phase==3);
    assert(dsp.r[0][1]==0x81310018 && dsp.r[1][1]==0x81310118);
    memcpy(output,ram+0x1310100,sizeof output);
    for(int i=0;i<6;i++) assert(output[i]==2*samples[i]);
    // SPMASK executes a fetched move only during loading. A later
    // SPMASK also suppresses a buffered move on the named unit.
    DspLoop body={0};
    DspPacket plan[46]={0};
    body.issue[0]=(DspPacket){.op={{.unit=0},{.unit=1}},.n=2,.once=1};
    body.issue[8].once=2;
    assert(dsp_schedule_loop8(&body,plan));
    assert(plan[0].n==2 && !plan[8].n && plan[16].n==1 && plan[16].op[0].unit==1);
    // An unsupported post-loop packet must fall back before the first
    // guest store, even if the rest of the body decoded successfully.
    dsp=(Dsp){.pc=0x80c00000,.ddr=ram,.audio=true,.edma_enabled=true};
    dsp.cr[13]=5;
    entry[34]=0xffffffff;
    dsp_run(&dsp,1);
    assert(!dsp.stop && dsp.pc==0x80c00002 && dsp.loop==dsp.pc && !dsp.loop8_runs);
    memset(entry,0,40*sizeof *entry);
    // Synthetic five-stage bit reduction. Compare every register with
    // scalar execution, with arbitrary masks (including multi-bit masks).
    // The loop should take II*n + 8 clocks including the two drain ops.
    entry[3]=0x00838001; // SPLOOP 2 || NOP
    entry[5]=0x4c6e0c0c; // LDW *A4++,A0 / NOP 3
    entry[6]=0x43462c67; // SPMASK L1 || MV A6,A2
    entry[7]=0xec001000;
    entry[8]=0x08264408; // AND, CMPEQ
    entry[9]=0x04272ce6; // SPMASK L2 || MVK 0,B0
    entry[10]=0x00843dda; // XOR 1,A1,B1
    entry[11]=0x24491c66; // SPKERNEL || XOR B1,B0,B0
    entry[12]=0xcc6ec14e; // MV A2,A6 / NOP 7
    entry[15]=0xe7600044;
    for (unsigned n=5;n<=32;n++) {
        dsp=(Dsp){.pc=0x80c0000c,.ddr=ram,.audio=true,.edma_enabled=true};
        dsp.cr[13]=n;
        dsp.r[0][4]=0x81310000;
        dsp.r[0][6]=n%3? (1u<<(n-1))|0x7u:0;
        dsp.r[1][0]=7;
        unsigned want=0;
        for(unsigned i=0;i<n;i++){
            unsigned m=(i*0x9e3779b9u)^(n<<3);
            memcpy(ram+0x1310000+4*i,&m,4);
            want^=!!(m&dsp.r[0][6]);
        }
        Dsp ref=dsp;
        ref.edma_enabled=false;
        for(unsigned k=0;k<1000 && ref.pc<0x80c00034 && !ref.stop;k++)dsp_run(&ref,1);
        assert(!ref.stop && ref.pc==0x80c00034 && ref.loop2_runs==0);
        dsp.timer[14]=3;
        dsp.timer[15]=0xffffffffu;
        dsp.timer[16]=0xffffb1e0;
        dsp.phase=23;
        dsp_run(&dsp,1);
        assert(!dsp.stop && dsp.pc==ref.pc && dsp.loop2_runs==1 && !dsp.loop && !dsp.active_loads);
        assert(!memcmp(ref.r,dsp.r,sizeof dsp.r) && dsp.r[1][0]==want);
        assert(dsp.cycles==2*n+9 && dsp.phase==(dsp.cycles+23)%30 && (dsp.timer[10]&2));
        assert(dsp.timer[15]==0xffffb1e0u+((dsp.cycles+23)/30)-1);
        assert(dsp.last_addr==0x81310000+4*(n-1));
    }
    dsp=(Dsp){.pc=0x80c0000c,.ddr=ram,.audio=true,.edma_enabled=true};
    dsp.cr[13]=11;
    dsp.r[0][4]=0x81310000;
    entry[12]^=0x20000000; // Unsupported drain length.
    dsp_run(&dsp,1);
    assert(!dsp.stop && dsp.loop==dsp.pc && dsp.pc==0x80c00014 && !dsp.loop2_runs);
    memset(entry,0,40*sizeof *entry);
    // The SPMASK in the AM setup loop masks L2, leaving ADD .S1 active.
    assert(dsp_mask_unit(0x224a,true)==2 && dsp_mask_unit(0x224b,true)==3);
    assert(dsp_mask_unit(0x16ba,true)==2);
    // Compact SHL immediate codes 0 and 7 encode 16 and 8.
    entry[0]=0xe63a16ba;
    entry[7]=0xe0200000;
    dsp=(Dsp){.pc=0x80c00000,.ddr=ram,.audio=true};
    dsp.r[1][5]=0x1234;
    dsp.r[0][4]=0xab;
    dsp_run(&dsp,1);
    assert(!dsp.stop && dsp.r[0][3]==0x12340000);
    dsp_run(&dsp,1);
    assert(!dsp.stop && dsp.r[0][3]==0xab00);
    // SPKERNEL 3,0 || STW must execute the parallel store on the last pass.
    entry[0]=0xc5b5dc66;
    entry[7]=0xe0200001;
    dsp=(Dsp){.pc=0x80c00000,.ddr=ram,.audio=true,.loop=0x80c00000,.remaining=3};
    dsp.r[1][7]=0x80002000;
    for(unsigned i=0;i<3;i++) {
        dsp.r[0][3]=(i+1)<<16;
        dsp.r[1][6]=i;
        dsp_run(&dsp,2);
        assert(!dsp.stop && dsp.remaining==2-i);
        assert(ram[0x2002+i*4]==i+1);
    }
    assert(!dsp.loop && dsp.pc==0x80c00004);
    // SPKERNEL 2,0 || STW .D2T1 A3,*B4++(4) at the end of the audio loop.
    entry[6]=0x0c355c66;
    entry[7]=0xe8001000;
    dsp=(Dsp){.pc=0x80c00018,.ddr=ram,.audio=true,.loop=0x80c00018,.remaining=3};
    dsp.r[1][4]=0x80002400;
    for(unsigned i=0;i<3;i++) {
        dsp.r[0][3]=0x11223300+i;
        dsp_run(&dsp,2);
        assert(!dsp.stop && dsp.remaining==2-i);
        assert(dsp.r[1][4]==0x80002404+4*i);
        assert(*(uint32_t*)(ram+0x2400+i*4)==0x11223300+i);
    }
    assert(!dsp.loop && dsp.pc==0x80c0001c);
    // SUB .S1 A3,A2,A3 followed by SHL .S1 A0,A2,A0 in AM packing.
    entry[0]=0x4462692e;
    entry[7]=0xe0200000;
    for(unsigned sh=28;sh<=32;sh+=4) {
        dsp=(Dsp){.pc=0x80c00000,.ddr=ram,.audio=true};
        dsp.r[0][0]=0xab;
        dsp.r[0][2]=sh;
        dsp.r[0][3]=32;
        dsp_run(&dsp,2);
        assert(!dsp.stop && dsp.r[0][3]==32-sh);
        assert(dsp.r[0][0]==(sh==32 ? 0 : 0xb0000000u));
    }
    // [A1] XOR .S1 A9,A0,A0 in the caller at 0x813d7c28.
    entry[0]=0x800122e0;
    entry[7]=0;
    for(unsigned pred=0;pred<=1;pred++) {
        dsp=(Dsp){.pc=0x80c00000,.ddr=ram,.audio=true};
        dsp.r[0][0]=1;
        dsp.r[0][1]=pred;
        dsp.r[0][9]=1023;
        dsp_run(&dsp,1);
        assert(!dsp.stop && dsp.r[0][0]==(pred ? 1022 : 1));
    }
    // Time stamp reset, enable, repeated write and high-half snapshot.
    dsp=(Dsp){.pc=0x80c00000,.ddr=ram,.cycles=111};
    entry[0]=0x022803e2; // MVC TSCL,B4
    entry[1]=0x051003a2; // MVC B4,TSCL
    entry[2]=entry[0];
    entry[3]=entry[1];
    entry[4]=entry[0];
    entry[5]=0x02ac03e2; // MVC TSCH,B5
    entry[6]=entry[0];
    entry[7]=entry[5];
    dsp_run(&dsp,1);
    assert(!dsp.tsc_start && !dsp.r[1][4]);
    dsp.r[1][4]=0xffffffffu;
    dsp_run(&dsp,2);
    assert(!dsp.stop && dsp.tsc_start==113 && !dsp.r[1][4]);
    dsp_run(&dsp,1);
    assert(dsp.tsc_start==113);
    dsp.cycles=dsp.tsc_start+0x1ffffffffULL;
    dsp_run(&dsp,2);
    assert(!dsp.stop && dsp.r[1][4]==0xffffffff && dsp.r[1][5]==1);
    dsp_run(&dsp,2);
    assert(!dsp.stop && dsp.r[1][4]==1 && dsp.r[1][5]==2);
    memset(entry,0,8*sizeof *entry);
    // A real masked poll sees the same unarmed PaRAM word throughout a
    // 600 MHz guest millisecond. An interruptible
    // load loop must keep the ordinary busy-task bound.
    entry[0]=0x020c0264; // LDW *A3,A4
    entry[1]=0x0000a120; // BNOP fetch packet base,5
    entry[7]=0;
    for (unsigned gie=0;gie<=1;gie++) {
        dsp=(Dsp){.pc=0x80c00000,.ddr=ram,.audio=true,.edma_enabled=true,.task=1};
        dsp.audio_enable=1ull<<14;
        dsp.r[0][3]=0x0900449c;
        dsp.cr[1]=gie;
        unsigned before;
        assert(dsp_audio_io(0x0900449c,false,&before));
        dsp_tick();
        assert(!dsp.stop && dsp.r[0][4]==before && !dsp.ch36_frames && !dsp.ccnt_timeouts);
        assert(gie ? dsp.issued==8192 : (dsp.cycles>=580000 && dsp.cycles<=610000));
    }
    memset(entry,0,8*sizeof *entry);
    // Count repeated timeout branches even when the guest suppresses prints.
    uint32_t timeout_word=0x020403e2;
    memcpy(ram+0x1212a10,&timeout_word,4);
    dsp=(Dsp){.ddr=ram,.audio=true,.edma_enabled=true};
    for(unsigned i=0;i<3;i++) {
        dsp.pc=0x81212a10;
        dsp.last_addr=i==2 ? 0x0900481c : 0x0900449c;
        dsp_run(&dsp,1);
        assert(!dsp.stop);
    }
    assert(dsp.ccnt_timeouts==2 && dsp.ccnt_channels==(1ull<<36));
    assert(dsp.ccnt_before_setup==2 && !dsp.ch36_programmed);
    value=384;
    assert(dsp_audio_io(0x0900449c,true,&value) && dsp.ch36_programmed);
    dsp.last_addr=0x0900449c;
    dsp.pc=0x81212a10;
    dsp_run(&dsp,1);
    assert(dsp.ccnt_timeouts==3 && dsp.ccnt_before_setup==2);
    // Count native 15 ms returns, ignoring polling, other tasks and
    // unrelated opcodes at the same addresses.
    dsp.task=1;
    dsp.r[1][3]=0x81182778;
    dsp.r[1][4]=0;
    dsp_observe_wait(&dsp,0x81257660,0x05bc54f5);
    assert(!dsp.waits[0].owner);
    dsp.r[1][4]=15;
    dsp_observe_wait(&dsp,0x81257660,0x05bc54f5);
    dsp.cycles+=9000000;
    dsp.task=2;
    dsp_observe_wait(&dsp,0x81182778,0x01900a58);
    dsp.task=1;
    dsp_observe_wait(&dsp,0x81182778,0);
    assert(!dsp.waits[0].completed && dsp.waits[0].owner==1);
    dsp.r[0][4]=0;
    dsp_observe_wait(&dsp,0x81182778,0x01900a58);
    assert(dsp.waits[0].misses==1 && dsp.waits[0].longest==9000000);
    dsp_observe_wait(&dsp,0x81257660,0x05bc54f5);
    dsp.r[0][4]=1;
    dsp_observe_wait(&dsp,0x81182778,0x01900a58);
    assert(dsp.waits[0].misses==1 && dsp.waits[0].completed==2);
    // MVK 0,B4 || STH B4,*+A6[A4] reads the old B4 and preserves adjacent bytes.
    entry[1]=0x97440213;
    entry[7]=0xefe21555;
    dsp=(Dsp){.pc=0x80c00004,.ddr=ram,.audio=true};
    dsp.r[0][6]=0x80001000;
    dsp.r[0][4]=166;
    dsp.r[1][4]=0xabcd1234;
    memset(ram+0x1000,0xff,512);
    dsp_run(&dsp,2);
    assert(!dsp.stop && !dsp.r[1][4]);
    assert(ram[0x114b]==255 && ram[0x114c]==0x34 && ram[0x114d]==0x12 && ram[0x114e]==255);
    dsp.audio=false;
    assert(!dsp_mail_io(0x08039008,false,&value));
    free(physical);
}
"""
        with TemporaryDirectory() as tmp:
            exe = Path(tmp) / "probe"
            subprocess.run(["clang", "-std=c11", "-Wall", "-Werror", "-I",
                            Path(__file__).resolve().parent / "shims", "-x", "c",
                            "-", "-o", exe], input=source, text=True, check=True)
            output = subprocess.run([exe], capture_output=True, text=True, check=True).stderr
            self.assertIn("predicate pc=80c00024 instructions=10 B15=81400002", output)
            self.assertIn("predicate pc=80c00000 instructions=0", output)


class DesktopIntegration(unittest.TestCase):
    def test_native_launcher(self):
        from technisat import HERE, native_launcher
        from unittest.mock import patch
        source = (HERE/'shims/guest/technisat.sh').read_bytes()
        with patch('time.time', return_value=1709210096):
            script = native_launcher(source)
        self.assertEqual(script.count(b'. /labfs/mount.sh'), 1)
        self.assertLess(script.index(b'. /labfs/mount.sh'), script.index(b'vault=/tsd/var/persistence'))
        self.assertLess(script.index(b'PQ-VAULT-RESTORED'), script.index(b'startup_qnet'))
        self.assertLess(script.index(b'startup_qnet'), script.index(b'PQ-RTC-SET'))
        self.assertLess(script.index(b'PQ-RTC-SET'), script.index(b'-main=10.200.1.2'))
        self.assertIn(b') &\n', script[script.index(b'PQ-RTC-SET'):script.index(b'-main=10.200.1.2')])
        self.assertNotIn(b'@STAMP@', script)
        self.assertNotIn(b'-standalone', script)
        self.assertNotIn(b'labj5.so', script)
        self.assertLess(script.index(b'startup_qnet'), script.index(b'-main=10.200.1.2'))
        self.assertLess(script.index(b'/labgl/labwait'), script.index(b'echo HMI-BEGIN'))
        with self.assertRaises(ValueError):
            native_launcher(script)

    def test_radio_startup(self):
        from j5 import DesktopBoard
        from pathlib import Path
        from tempfile import TemporaryDirectory
        for variant, mount, service in [('nav', b'MountJxe', b'AudioMgr'), ('plus', b'MountHMI', b'Radio')]:
            with self.subTest(variant=variant), TemporaryDirectory() as tmp:
                board = DesktopBoard.__new__(DesktopBoard)
                board.directory = Path(tmp)/'j5'
                board.directory.mkdir()
                board.events = bytearray(4096)
                board.events[12] = 2
                board.events[104] = 1
                flag = board.directory/'dsi.ready'
                log = Path(tmp)/'j5.log'
                console = b'iMX6.DSIStartup.ready iMX6.MCP.init.ready iMX6.' + mount + b'.end'
                board.update(console, variant)
                self.assertFalse(flag.exists())
                log.write_bytes(b'J5e.' + service + b'.start')
                board.update(console, variant)
                self.assertFalse(flag.exists())
                log.write_bytes(b'J5e.' + service + b'.ready')
                board.update(console, variant)
                if variant == 'plus':
                    self.assertFalse(flag.exists())
                    log.write_bytes(log.read_bytes() + b'\nPQ tuner 0x61 FM tune=10790')
                    board.update(console, variant)
                    self.assertFalse(flag.exists())
                    log.write_bytes(log.read_bytes() + b'\nPQ tuner 0x63 FM tune=10790')
                    board.update(console, variant)
                self.assertTrue(flag.exists())
                flag.unlink()
                log.unlink()
                board.ready = False
                board.audio_deadline = 0
                board.update(console, variant)
                self.assertTrue(flag.exists())

    def test_mount_gate(self):
        import tempfile
        from pathlib import Path
        from j5 import DesktopBoard
        for variant, mount in [('plus', b'MountHMI'), ('nav', b'MountJxe')]:
            with self.subTest(variant=variant), tempfile.TemporaryDirectory() as tmp:
                board = DesktopBoard.__new__(DesktopBoard)
                board.directory = Path(tmp)
                board.events = bytearray(4096)
                flag = board.directory/'dsi.ready'
                parts = [b'iMX6.DSIStartup.ready', b'iMX6.MCP.init.ready', b'iMX6.' + mount + b'.end']
                board.update(b' '.join(parts), variant)
                self.assertFalse(flag.exists())
                board.events[12] = 2
                for skip in parts:
                    board.update(b' '.join(p for p in parts if p != skip), variant)
                    self.assertFalse(flag.exists())
                board.update(b' '.join(parts), variant)
                self.assertTrue(flag.exists())
