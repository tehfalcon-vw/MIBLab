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

    physical = calloc(1,0x48142000);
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
    dsp.cr[1]=1;
    assert(dsp_interrupt(&dsp,0) && dsp.pc==0x80c00480 && dsp.cr[6]==0x80c00000);
    assert(dsp.r[1][0]==1 && !dsp.loads[0].when);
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
        source = (HERE/'shims/guest/technisat.sh').read_bytes()
        script = native_launcher(source)
        self.assertNotIn(b'-standalone', script)
        self.assertNotIn(b'labj5.so', script)
        self.assertLess(script.index(b'startup_qnet'), script.index(b'-main=10.200.1.2'))
        self.assertLess(script.index(b'/labgl/labwait'), script.index(b'echo HMI-BEGIN'))
        with self.assertRaises(ValueError):
            native_launcher(script)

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
