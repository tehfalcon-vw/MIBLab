"""P0478T isolated J5 boot investigation. Never implies service readiness."""
import secrets
import argparse
import array
import struct
import mmap
import hashlib
import re
from pathlib import Path
import subprocess as sp
import tempfile
import time

from miblab import check_network

ROOT = Path(__file__).resolve().parent
PACKAGE = "MST2_US_VW_PQ_P0478T_3G0919360JP"
# Stock metainfo2 Destination values and independently pinned file hashes.
PARTS = {
    0x000000: {
        "plus": ("mainplus/mainboot_sec/20/default/init_mibstd2plus_main_sec.dat",
                 "b2b353edcdc6592dc59d9b1e0e2f81ae5b8a3f60f4cd48c5b63b4bb0790b8cd1"),
        "nav": ("main/mainboot_sec/20/default/init_mibstd2_main_sec.dat",
                 "b2b353edcdc6592dc59d9b1e0e2f81ae5b8a3f60f4cd48c5b63b4bb0790b8cd1"),
    },
    0x010000: {
        "plus": ("mainplus/boottable/20/default/boottable.bin",
                 "c8dd5bbaeade7cf1d114caafc9989f387ab4726b4f225dd262380a748e36db46"),
        "nav": ("main/boottable/20/default/boottable.bin",
                 "c8dd5bbaeade7cf1d114caafc9989f387ab4726b4f225dd262380a748e36db46"),
    },
    0x014000: {
        "plus": ("mainplus/emergency_NAR_most0_stdPQ/20/default/mibstd2_main.boot",
                 "4ba72026a7bda0a59d7bd291d9e0450d39f991044b8d4078815951eeea01a150"),
        "nav": ("main/emergency_NAR_most0_stdPQ/20/default/mibstd2_main.boot",
                 "be77b93e6c1aaa744fb960f9c24969af61271bda76e0285e3756cb1da41fdfc0"),
    },
    0x3f0c50: {
        "plus": ("mainplus/carcom_NAR_most0_sec_stdPQ_stdPlus/20/default/tsd.mibstd2.carcom.m30.boot.signed",
                 "879146ed31f557920a162c8f976b3b47ffcf9e2b9b6fd44765c7415409baaca6"),
        "nav": ("main/carcom_NAR_most0_sec_stdNavi_stdPQ/20/default/tsd.mibstd2.carcom.m30.boot.signed",
                 "e9a7d57d8a5a9a2ca94a3211a813daa17677437399c5b0e84406d9afa21315c0"),
    },
    0x630000: {
        "plus": ("mainplus/diagnosis_most0_sec_stdPQ/20/default/tsd.mibstd2.carcom.m31.boot.signed",
                 "3d4e42fdb3ab4bfb8942b6986219189905308f2dd1a0c64779053561cd18b951"),
        "nav": ("main/diagnosis_most0_sec_stdPQ/20/default/tsd.mibstd2.carcom.m31.boot.signed",
                 "3d4e42fdb3ab4bfb8942b6986219189905308f2dd1a0c64779053561cd18b951"),
    },
    0x788000: {
        "plus": ("mainplus/mainimage_NAR_dab2_hwr0_sec_stdPQ_stdPlus_vw/20/default/mibstd2_main.boot",
                 "fa0dd8145736019b93d8f562f8d5b6b4f9163c4e8659d9ef3ad55eadcee404c9"),
        "nav": ("main/mainimage_NAR_dab2_hwr0_sec_stdNavi_stdPQ_vw/20/default/mibstd2_main.boot",
                 "1daeb7371ac36873db4e4635f0a6144e2aee12b17ab6779a4c59c213289a0d54"),
    },
}

# MP42 input bit 15 at 0x481ac138 is sampled by main.root at 0x11471c.
# UART reset and TX idle, reset status, McSPI reset and RX/TX ready.
STATUS = {0x481ac138: 0x8000, 0x481a0114: 1, 0x48200014: 1, 0x48180b10: 12, 0x481a4114: 1, 0x481a4158: 3,
          0x48020058: 1, 0x48020014: 0x60, 0x48180a04: 0x37,
          0x48180a14: 3, 0x48030114: 1, 0x48030130: 3}


def prepare(directory, variant):
    flash = bytearray(b"\xff") * (1 << 24)
    end = 0
    for offset, profiles in PARTS.items():
        name, expected = profiles[variant]
        data = (directory / PACKAGE / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError(f"Unexpected stock file {name}")
        if not end <= offset < offset + len(data) <= len(flash):
            raise ValueError(name)
        end = offset + len(data)
        flash[offset:end] = data
    (directory / "flash.bin").write_bytes(flash)
    # X-LOADER at 0x2600, CertISW header length 0x400, body 0x91c4.
    loader = array.array("I", flash[0x2a00:0xbbc4])
    loader.byteswap()
    (directory / "loader").write_bytes(loader.tobytes())


def dsp_started(output):
    """Check P0478T initialization independently of any later interpreter fault."""
    progress = re.search(
        r"C674x progress instructions=(\d+) compact=(\d+) "
        r"ISTP=81416800 INTMUX3=00330000 timer_reload=ffffb1e0", output)
    return bool(progress and int(progress[1]) >= 6800000 and int(progress[2]) >= 3800000)


def validate_dsp(output, ticks):
    """Demand live DSP activity near the end of the requested observation window."""
    errors = []
    for marker in ("Mailbox A8 posted queue 0", "Mailbox DSP received queue 0",
                   "Mailbox DSP posted queue 1", "Mailbox A8 received queue 1",
                   "C674x native task="):
        if marker not in output:
            errors.append(marker)
    if "C674x stop=" in output or "C674x memory fault" in output:
        errors.append("DSP interpreter stopped")
    # A short burst of startup traffic can precede a stalled scheduler.
    # Compare counters after the old 18.1 s watchdog deadline.
    rows = []
    current = 0
    for match in re.finditer(
            r"M3-1 slice (\d+) pc |C674x service issued=(\d+) IRQ=(\d+) "
            r"RX=(\d+) TX=(\d+) switches=(\d+) reserved=(\d+)", output):
        if match[1]:
            current = int(match[1])
        elif current >= 20000:
            rows.append((current, *map(int, match.groups()[1:])))
    # M3 logs once per 100 slices. Two 8M-instruction DSP reports can land
    # after the same marker while processing a busy burst. Require a prior
    # distinct marker and progress at *each* DSP report through the last one.
    start = len(rows) - 2
    while start >= 0 and rows[start][0] == rows[-1][0]:
        start -= 1
    if (start < 0 or rows[start][0] >= rows[-1][0] or rows[-1][0] < ticks - 1500
            or any(a >= b for prev, cur in zip(rows[start:], rows[start+1:])
                   for a, b in zip(prev[1:-1], cur[1:-1]))
            or rows[-1][-1] != 7):
        errors.append("no sustained DSP scheduler and two-way mailbox traffic")
    if output.count("C674x reserved bus ") != 7:
        errors.append("unexpected reserved bus access count")
    return errors


def build_plugins(tmp, dsp_startup=True, paired=True):
    home = Path.home()
    sp.run(["arm-none-eabi-as", "-mcpu=cortex-a8", ROOT/"shims/j5_monitor.S", "-o", "monitor.o"], cwd=tmp, check=True)
    sp.run(["arm-none-eabi-objcopy", "-O", "binary", "monitor.o", "monitor"], cwd=tmp, check=True)
    flags = sp.check_output(["pkg-config", "--cflags", "--libs", "glib-2.0", "libcrypto"], text=True).split()
    uc = home / ".miblab-desktop/mprofile-env/lib/python3.13/site-packages/unicorn"
    if not (uc / "lib/libunicorn.2.dylib").is_file():
        raise SystemExit("Install the Cortex-M3 dependency as documented in TECHNISAT.md")
    flags.extend([f"-I{uc}/include", str(uc/"lib/libunicorn.2.dylib"), f"-Wl,-rpath,{uc}/lib"])
    dsp_flags = ["-DJ5_DSP_STARTUP"] if dsp_startup else []
    sp.run(["clang", "-O2", "-dynamiclib", "-undefined", "dynamic_lookup",
            "-I/opt/homebrew/opt/qemu/include", *flags, *dsp_flags, ROOT / "shims/j5_board.c",
            "-o", "board.dylib"], cwd=tmp, check=True)
    if paired:
        sp.run(["clang", "-O2", "-dynamiclib", "-undefined", "dynamic_lookup",
                "-I/opt/homebrew/opt/qemu/include", *flags, ROOT/"shims/imx_pcie.c",
                "-o", "imx.dylib"], cwd=tmp, check=True)


def board_args(directory, executable="qemu-system-arm", *, desktop=False):
    # The cycle counter at 0x403004dc is X-LOADER + 0xdc, after CertISW.
    args = [executable, "-object", "memory-backend-file,id=boardram,size=3072M,mem-path=physical,share=on", "-M", "none,memory-backend=boardram", "-cpu", "cortex-a8", "-accel", "tcg",
            "-icount", "shift=0,sleep=off", "-m", "3072", "-display", "none", "-nodefaults", "-no-user-config",
            "-nic", "none", "-monitor", "none", "-plugin", str(directory / "board.dylib"),
            "-device", "loader,file=monitor,addr=8,force-raw=on",
            "-device", "loader,file=loader,addr=0x40300400,cpu-num=0,force-raw=on"]
    # The paired desktop drives peripheral time through the guest timer
    # acknowledgement. Keep instruction counting for standalone probes.
    if desktop:
        pos = args.index("-icount")
        del args[pos:pos + 2]
    for addr, value in STATUS.items():
        args.extend(["-device", f"loader,addr={addr:#x},data={value:#x},data-len=4"])
    args.extend(["-qtest", "stdio", "-qtest-log", "/dev/null"])
    return args


def pq_straps(variant):
    # Main root reads GPIO at 0x48422138. DeviceInfo uses bits 10..15
    # plus input 5 as the LSB. Mirror the LSB on input 9 for the raw read.
    code = {'nav': 10, 'plus': 5}[variant]
    # MAIN root 0x116268 and GPIO_SERVER read DATAIN[4:0] separately.
    # J5e.Radio 0x13d69c accepts mask 0xf3ffc for the existing AM/FM
    # I2C1 and DAB I2C2 route. Use its lowest supported version. Zero
    # sends the driver down the unsupported-hardware branch on both.
    revision = 2
    return (code << 9) | ((code & 1) << 5) | revision


def scan_active(events, ticks, *, am=False):
    # Words 23 and 30 in pq_events.h. Keep the two windows independent.
    start = struct.unpack_from('<I', events, 120 if am else 92)[0]
    if start and ((ticks - start) & 0xffffffff) < 65:
        return True
    if not events[104]:
        return False
    if am:
        mute = struct.unpack_from('<I', events, 176)[0]
        return bool(mute and ((ticks - mute) & 0xffffffff) < 200)
    # Words 34 and 35 span FM Mute_entry through SetNewQuality. This
    # includes time queued before I2C and after the final transfer.
    # Never keep the host in scan pacing after a missed 200 ms deadline.
    background, foreground = struct.unpack_from('<II', events, 136)
    return any(t and ((ticks - t) & 0xffffffff) < 200 for t in (background, foreground))


def desktop_delay(events, ticks, pending, *, audio=False):
    """Host sleep after an IRQ pass. Keep startup and watchdog pacing independent."""
    # The default board lost native watchdog replies during the first
    # radio initialization around ticks 37000-46000 under host load.
    # Preserve the separately measured AudioMgr startup schedule.
    # The DSP is on the A8 thread. Without this window Nav's Radio.ready
    # arrives after Logging.start and MCP can skip AudioMgr altogether.
    # Initial QNX6 setup can move DSP reset from tick 6400 to 15500.
    # Anchor the startup window to imageloader asserting DSP reset.
    if audio and events[104]:
        reset = struct.unpack_from('<I', events, 116)[0]
        if reset and 0 <= ticks - reset < 10000:
            return .00155
    if ticks < (25000 if audio else 50000):
        return .0013 if pending else .0009
    if pending:
        return .0012
    # A background AM request took 105 ticks to reach the bus during
    # an AM/FM switch. Let the A8 finish an overdue request, but keep
    # the normal short spacing for back-to-back 30-45 tick AM visits.
    if audio and events[104] and not (events[64] or events[65] or events[74]):
        mute = struct.unpack_from('<I', events, 176)[0]
        if mute and 65 <= ((ticks - mute) & 0xffffffff) < 200:
            return .0035
    # Leave the A8 time for its scan worker between bus interrupts.
    # Bound the window even if the guest never sends RDS status.
    if scan_active(events, ticks) and not (events[64] or events[65] or events[74]):
        # Keep polling the bus for 65 ticks, but release the long
        # delay once both FM workers have delivered their quality.
        if audio and events[104] and not any(struct.unpack_from('<II', events, 136)):
            return .0012
        return .0035
    # Word 26 enables guest EDMA completions. Audio work runs on the
    # A8 thread. Short spacing lost watchdog replies during radio input.
    if audio and events[104]:
        # Word 33 covers only the first 1000 ms AudioClient call. The A8
        # can be starved by synchronous DSP work while waiting for its own
        # event handler. Give it the reset-stage spacing on a slow request.
        query = struct.unpack_from('<I', events, 132)[0]
        if query and 32 <= ((ticks - query) & 0xffffffff) < 1000:
            return .00155
        return .00045
    # Keep the original pacing through radio initialization. The short
    # delay on Plus lost an acceptance before the first background sweep.
    return .00018 if ticks < 65000 else (.00015 if audio else .00016)


def interrupts(directory, process, events, gpio_write):
    """One source of interrupt routing for finite probes and live sessions."""
    previous = last = m2 = deferred_gpio = 0
    armed = directory / "armed"
    def pulse(vector, prefix=b""):
        command = f"writel 0x48200040 {vector}\n".encode()
        native = events is not None and events[104]
        if native:
            # A previous SIR_IRQ read alone is not permission to issue
            # another vector. QNX writes MIR_SET and then NEWIRQAGR.
            # Recheck the live mask, which can change within this pass.
            for _ in range(12):
                if not events[160]:
                    break
                time.sleep(.000018)
            if events[160] or events[32 + vector // 8] & (1 << (vector % 8)):
                return False
            previous_claim = struct.unpack_from('<I', events, 112)[0]
            # The pin can be taken long after the host MIR check. Word 41
            # offers the source once. The A8 samples live MIR at IRQ entry
            # before presenting SIR_IRQ. qtest only clears that register.
            struct.pack_into('<I', events, 164, vector + 1)
            command = b""
        process.stdin.write(prefix + command + irq + b"1\n")
        if native:
            # Holding IRQ for a fixed host interval can either miss a busy
            # CPU or generate hundreds of spurious INTC acknowledgements.
            # Word 28 records the guest's last SIR_IRQ read and sequence.
            for _ in range(36):
                claimed = struct.unpack_from('<I', events, 112)[0]
                if claimed != previous_claim and claimed & 255 == vector:
                    break
                time.sleep(.000018)
        else:
            time.sleep(.0002)
        # In EDMA mode the controller owns SIR_IRQ. Retire it after
        # lowering the line so the A8 can safely leave the handler.
        # An EOI from that handler must never erase the next vector.
        clear = b"writel 0x48200040 0xffffffff\n" if native else b""
        process.stdin.write(irq + b"0\n" + clear)
        if native:
            struct.pack_into('<I', events, 164, 0)
        return not native or (claimed != previous_claim and claimed & 255 == vector)

    def service_radio():
        # Read the masks after the preceding handler has run. Allow
        # at most two I2C transfers ahead of a pending tuner GPIO edge.
        nonlocal deferred_gpio
        mask0, mask1 = struct.unpack_from('<II', events, 32)
        ready = events[74] and not mask1 & 2
        bus = (events[64] or events[65]) and not mask0 & (1 << 30)
        if bus and (not ready or deferred_gpio < 2):
            pulse(30)
            deferred_gpio = deferred_gpio + 1 if ready else 0
            return True
        deferred_gpio = 0
        if ready:
            pulse(33)
            return True
        return False

    irq = b"set_irq_in /machine/unattached/device[0] unnamed-gpio-in 0 "
    # The firmware selects IRQ 67. Never deliver ticks during ROM or PLL setup.
    while True:
        if armed.exists():
            if gpio_write is not None:
                # Word 27 is set while a synchronous DSP slice occupies
                # the A8. Avoid overwriting the interrupt vector during
                # that interval. Never wait indefinitely on a stopped peer.
                delayed = events[108]
                for _ in range(48):
                    if not events[108]:
                        break
                    time.sleep(.00008)
                if delayed:
                    # The normal inter-pulse delay overlapped the synchronous
                    # DSP slice. Allow the A8 to return from its timer ISR.
                    time.sleep(.00028)
                dma, bell, _, link, _, _, mail, count, m0, m1, m2 = struct.unpack_from("<11I", events)
                if bell != last:
                    gpio = b"set_irq_in /machine/soc/gpio5 unnamed-gpio-in 5 "
                    gpio_write(gpio + b"1\n" + gpio + b"0\n")
                    last = bell

                if count != previous and link == 2 and not m1 & (1 << 31):
                    if pulse(63, b"writel 0x481ae030 0x4000000\n"):
                        previous = count
                service_radio()
                if struct.unpack_from("<I", events, 88)[0] and not m2 & 2:
                    pulse(65)
                if (events[96] or events[97]) and not m0 & (1 << 31):
                    pulse(31)
                if dma and not m0 & (1 << 12):
                    pulse(12)
                if mail and not m2 & (1 << 13):
                    pulse(77)
                if events[104]:
                    # 0x61 can be waiting behind a foreground band change
                    # before its own mute or tune command reaches the bus.
                    # Once Radio has tuned, service outstanding transfers
                    # between timer edges even outside the scan windows.
                    ticks = struct.unpack_from('<I', events, 68)[0]
                    am_scan = scan_active(events, ticks, am=True)
                    fm_scan = scan_active(events, ticks)
                    in_flight = (events[64] or events[65]) and struct.unpack_from('<I', events, 92)[0]
                    if am_scan or fm_scan or in_flight:
                        delay = .00018 if am_scan or not fm_scan else .0004
                        for _ in range(4):
                            time.sleep(delay)
                            if not service_radio():
                                break
            if not gpio_write or not (m2 & 8):
                pulse(67)
            yield True
        else:
            yield False


def probe(directory, variant, ticks, imx=None, events=None, token=None, mode=None, dsp_startup=False):
    print("Booting", variant, flush=True)
    prepare(directory, variant)
    if mode != "services":
        (directory / "eeprom").write_bytes(b"\xff" * 65536)
    (directory / "physical").unlink(missing_ok=True)
    args = board_args(directory)
    serial = directory / "serial"
    (directory / "armed").unlink(missing_ok=True)
    check_network()
    with serial.open("wb") as log, sp.Popen(
        args, cwd=directory, bufsize=0, stdin=sp.PIPE, stdout=sp.DEVNULL, stderr=log
    ) as process:
        deadline = time.monotonic() + (24 if imx else 15) + ticks / 80
        finished = False
        try:
            driver = interrupts(directory, process, events, imx.stdin.write if imx else None)
            pulses = 0
            while process.poll() is None and time.monotonic() < deadline:
                if imx and imx.poll() is not None:
                    break
                if next(driver):
                    pulses += 1
                    if pulses % 25 == 0:
                        output = serial.read_text(errors="replace")
                        if f"M3-1 slice {ticks} pc " in output and "QNX user SVC x100" in output:
                            if not imx or paired_ready(directory, events, token, mode):
                                finished = True
                                break
                        if "Shutdown[" in output:
                            break
                time.sleep(.0008 if mode == "services" else .0005)
        except BrokenPipeError:
            pass
        finally:
            stop(process)
    output = serial.read_text(errors="replace")
    errors = validate(output, ticks)
    if imx:
        log = (directory / "imxlog").read_text(errors="replace")
        print(log)
        if mode == "services":
            responses, matches, received, sent = struct.unpack_from("<4I", events, 48)
            print(f"{variant} watchdog responses={responses} accepted={matches} "
                  f"CarCom received={received} A8 received={sent}")
            errors.extend(validate_services(output, log, responses, matches, received, sent))
        else:
            errors.extend(validate_ipc(output, log, token, mode == "files"))
    print("".join(c for c in output if c.isprintable() or c in "\n\t"))
    if mode == "services":
        if re.search(r"DeviceInfo is (?:still )?NOT valid", output):
            print(variant, "diagnostics DeviceInfo invalid, EEPROM provisioning unresolved")
        if "C674x stop=" in output:
            print(variant, "DSP execution incomplete, watchdog remains active")
        if "Get Powerstate failed" in output + log:
            print(variant, "CDA power state unavailable, stock normal-mode fallback")
        if not re.search(r"EEPROM reads=[1-9]\d* writes=", output):
            errors.append("no EEPROM read evidence")
        if "defective EEPROM" in output or "persist: (p1:p2) store failed" in output:
            errors.append("EEPROM transport failure")
        if dsp_startup:
            errors.extend(validate_dsp(output, ticks))
        if not dsp_started(output):
            errors.append("C674x startup boundary")
    if not finished or errors or process.returncode != 0:
        print(variant, "incomplete boot", process.returncode, errors)
        return 1
    print(variant, "verified J5 kernel, user SVCs and both M3 startup paths")
    return 0


def paired_ready(directory, events, token, mode):
    if mode == "services":
        return struct.unpack_from("<I", events, 52)[0] >= 3
    return f"MIBLAB-QNET-{token}" in (directory / "imxlog").read_text(errors="replace").splitlines()


def validate_endurance(board, ticks):
    """Check continued native responses, including the end of a five-minute run."""
    errors = []
    if ticks < 300000:
        errors.append("less than 300000 M3-1 slices")
    for marker in ("J5 AES register transfer complete", "J5e.Police.ready"):
        if marker not in board:
            errors.append(marker)
    for marker in ("watchdog overrun", "CommunicationClient watchdog", "J5 AES unsupported"):
        if marker.lower() in board.lower():
            errors.append(marker)
    # QNX takes time to start. Once responses begin, allow up to ten seconds
    # between samples (normally about three), including the final quiet period.
    last_tick = last_reply = last_seq = 0
    for m in re.finditer(r"M3-1 slice (\d+) pc |Native watchdog accepted sequence=(\d+) response=", board):
        if m[1]:
            last_tick = int(m[1])
            continue
        seq = int(m[2])
        if ((last_seq and (seq != last_seq + 1 or last_tick - last_reply > 10000))
                or (not last_seq and (seq != 1 or last_tick > 60000))):
            errors.append("gap in native watchdog responses")
            break
        last_seq, last_reply = seq, last_tick
    if not last_seq or ticks - last_reply > 10000:
        errors.append("no recent native watchdog response")
    return errors


def validate_services(board, imx, responses, matches, received, sent):
    errors = []
    for marker in ("J5e.QNX.init.ready", "J5e.MCP.init.ready", "J5e.Bap.ready"):
        if marker not in board:
            errors.append(marker)
    if "iMX6.MCP.init.ready" not in imx:
        errors.append("i.MX6 root startup")
    for core in (0, 1):
        samples = re.findall(rf"NVIC M{core} SysTick=(\d+) PendSV=(\d+) intercore=(\d+) ack=(\d+) mailbox=(\d+)", board)
        if not samples or min(map(int, samples[-1][:4])) < 2:
            errors.append(f"M3-{core} interrupt returns and acknowledgments")
        if not core and (not samples or int(samples[-1][4]) < 2):
            errors.append("CarCom mailbox ISR")
    if min(received, sent) < 2:
        errors.append("bidirectional CarCom")
    replies = re.findall(r"Native watchdog accepted sequence=(\d+) response=(\d+)", board)
    if not 3 <= matches <= responses or len({n for n, _ in replies}) < 3 or len({v for _, v in replies}) < 2:
        errors.append("three native watchdog exchanges")
    for marker in ("Watchdog triggered", "About to reset", "Reset requested!", "Shutdown[",
                   "Invalid i.MX watchdog response", "MIBLAB-J5 heartbeat", "Assertion failed"):
        if marker.lower() in (imx + board).lower():
            errors.append(marker)
    return errors


def validate_ipc(output, log, token, files=False):
    errors = []
    board = ["PCIe BAR ", "Mailbox M3-0 posted queue 3 word 00000001"]
    guest = [f"MIBLAB-QNET-{token}"]
    if files:
        guest.append("mount -Tio-pkt -orx_threshold=0,tx_threshold=0 devn-tsd-j5.so")
    else:
        board.append("Mailbox A8 received queue 3 word 00000001")
        board.append("Mailbox A8 posted queue 2 word 00000001")
        guest.append("80600000 : 80600000")
    for marker in board:
        if marker not in output:
            errors.append(marker)
    for marker in guest:
        if marker not in log.splitlines():
            errors.append(marker)
    if "gns_client" not in log.split():
        errors.append("J5 GNS client")
    if "Shutdown[" in log or "panic" in log.lower():
        errors.append("i.MX6 stopped")
    return errors


def validate(output, ticks):
    errors = []
    for label in ("Negative signature test passed", "RSA-SHA256 header verified",
                  "Payload digest verified"):
        if output.count(label) != 3:
            errors.append(label)
    for label in ("J5e.M30.LoadImage.ready", "J5e.M31.LoadImage.ready",
                  "J5e.QNX.LoadImage.ready", "Loading IFS...done", "cpu_startnext:",
                  "Welcome to QNX Neutrino", "QNX user SVC x100",
                  "M3-1 DDR 00000000 -> 80600000"):
        if label not in output:
            errors.append(label)
    for core in (0, 1):
        if f"M3-{core} shared reset 1 -> 0" not in output:
            errors.append(f"M3-{core} shared reset")
        if f"M3-{core} reset acknowledged" not in output:
            errors.append(f"M3-{core} reset")
        pcs = dict(re.findall(rf"M3-{core} slice (\d+) pc ([0-9a-f]+)", output))
        if str(ticks) not in pcs or len(set(pcs.values())) < 3:
            errors.append(f"M3-{core} execution")
    for marker in ("Shutdown[", "crashed", "Boot stopped", "Image error", "unmapped",
                   "terminating execution", "Unicorn:", "panic", "rejected"):
        if marker.lower() in output.lower():
            errors.append(marker)
    return errors



CPU = {
    "plus": "cpuplus/cpuimage_sec_stdPlus/20/default/mibstd2plus_cpu.boot",
    "nav": "cpu/cpuimage_sec_stdNavi/20/default/mibstd2_cpu.boot",
}


def pinned(path, expected):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"Unexpected stock file {path.name}")
    return data


DSP_HASH = {
    "nav": "dabae6f36240ab66d15192cb483334387d8da869a3060e8fa9f4dad6578f5ef7",
    "plus": "536e5811ae321bb75ed98e45e7ec857ab39e2b901e2722e2018fbc701ad37fc8",
}


def support_files(variant, services):
    platform = CPU[variant].split("/")[0]
    packages = ("systemimage_hwr0_sec_stdPlus",) if variant == "plus" else ("common", "cpuroot_sec")
    for name in ("config_NAR_sec_stdPQ", "cpubspfs", "dsp_NAR_stdPQ", *packages):
        if not services and name != "config_NAR_sec_stdPQ":
            continue
        yield name, f"{platform}/{name}/20/default/{platform}_{name}_20_default.tar.gz"


def launch_imx(directory, variant, token, mode):
    from technisat import HASHES, SUPPORT, decode
    from shims.technisat import prepare as imx_prepare
    from miblab import members
    from formats import ifs

    package = directory / PACKAGE
    raw = decode(pinned(package / CPU[variant], HASHES[variant][0]))
    if hashlib.sha256(raw).hexdigest() != HASHES[variant][1]:
        raise ValueError("Unexpected i.MX6 boot image")
    items = []
    paths = {n for n, _, _ in ifs(bytes(504) + raw)}
    for kind, member in support_files(variant, mode == "services"):
        config = package / member
        pinned(config, DSP_HASH[variant] if kind == "dsp_NAR_stdPQ" else SUPPORT[variant][kind])
        for name, data, target in members(config):
            for path, body, link in (ifs(data) if name.endswith(".ifs") else [(name, data, target)]):
                if mode != "services" and path != "/tsd/bin/system/startup":
                    continue
                if path not in paths and path.startswith(("/tsd/bin/system/startup", "/tsd/bin/root/", "/tsd/dsp/", "/tsd/etc/system/", "/tsd/lib/common/", "/lib/", "/usr/lib/", "/bin/pidin")):
                    paths.add(path)
                    items.append((path[1:], body, link))
    if mode == "services":
        cpu_conf = next(data for name, data, _ in items if name == "tsd/etc/system/cpu.conf")
        # Load the stock root and watchdog policy without requesting absent HMI apps.
        header, separator, _ = cpu_conf.partition(b"\nservice ")
        if not separator or b"application_watchdog" not in header:
            raise ValueError("Unexpected service configuration")
        items.append(("proc/boot/cpu.ipc", header, ""))
    items.append(("tsd/var/root", b"", "/tmp"))
    command = f"""exec 2>&1
export LD_LIBRARY_PATH=/proc/boot:/lib:/usr/lib:/lib/dll
echo 1 >/tmp/main-startup-no
/sbin/io-pkt-v6-hc -ptcpip stacksize=65535,enmap
waitfor /dev/socket 4
mount -Tio-pkt devn-tsd-imx6.so
/usr/sbin/gns -s
/bin/ksh /sbin/startup_qnet
{"" if mode == "services" else "sleep 3"}
ls /net
"""
    if mode == "services":
        command += """export LD_LIBRARY_PATH=$LD_LIBRARY_PATH:/tsd/lib/common
export TSD_LOGCHANNEL=iMX6 TSD_COMMON_CONFIG=/tsd/etc/system/tsd.mibstd2.cpu.root.conf
cd /tsd/bin/root
on -p25 /tsd/bin/root/tsd.mibstd2.cpu.root -main=10.200.1.2 -swdlfile=/tsd/etc/system/swdl/cpu_swdl.conf -file=/proc/boot/cpu.ipc -reset=/tmp/reset.count.cpu &
sleep 7
ls /net/J5/dev/name
"""
    elif mode == "files":
        command += f"""cat /net/J5/sbin/startup_qnet &&
ls /net/J5/dev/name &&
f=/net/J5/tmp/miblab-{token} &&
echo {token} > "$f" && read reply < "$f" && [ "$reply" = {token} ] &&
rm "$f" && [ ! -e "$f" ] && echo MIBLAB-QNET-$reply
"""
    else:
        command += f"""until on -f J5 /bin/in32 0x80600000; do sleep 1; done
ls /net/J5/dev/name && echo MIBLAB-QNET-{token}
"""
    command = (command + "sleep 120").encode()
    (directory / "imx").write_bytes(imx_prepare(raw, items, ipc_command=command))
    entry = struct.unpack_from("<I", raw, 20)[0]
    for name in ("imxram", "bar", "imxlog"):
        (directory / name).unlink(missing_ok=True)
    args = ["qemu-system-arm", "-M", "sabrelite,memory-backend=imxram", "-object",
            "memory-backend-file,id=imxram,size=1024M,mem-path=imxram,share=on",
            "-m", "1024", "-smp", "1", "-accel", "tcg", "-nodefaults", "-no-user-config",
            "-no-reboot", "-display", "none", "-nic", "none", "-monitor", "none",
            "-device", "loader,file=imx,addr=0x10800000,force-raw=on",
            "-device", f"loader,addr={entry:#x},cpu-num=0", "-serial", "file:imxlog",
            "-plugin", str(directory / "imx.dylib"), "-qtest", "stdio", "-qtest-log", "/dev/null"]
    check_network()
    return sp.Popen(args, cwd=directory, stdin=sp.PIPE, stdout=sp.DEVNULL, bufsize=0)


def pair(directory, variant, ticks, mode, dsp_startup=False):
    label = {"files": "Qnet file round trip", "memory": "M30 mailbox and M31 DDR over Qnet",
             "services": "native CarCom, inter-core interrupts and CPU/J5 watchdog"}[mode]
    if dsp_startup:
        label += ", DSP scheduler and bidirectional DSP mailbox"
    print("Testing", label, flush=True)
    token = secrets.token_hex(12)
    with (directory / "events").open("w+b") as f:
        f.truncate(4096)
        with mmap.mmap(f.fileno(), 4096) as events:
            imx = launch_imx(directory, variant, token, mode)
            try:
                result = probe(directory, variant, ticks, imx, events, token, mode, dsp_startup)
                _, bell, incoming, link, tx, rx = struct.unpack_from("<6I", events)
                print(f"{variant} PCIe link={link} J5 TX={tx} RX={rx} GPIO={bell}/{incoming}")
                if imx.poll() is not None or link != 2 or not min(tx, rx, bell, incoming):
                    return 1
                if not result:
                    print(variant, "verified", label)
                return result
            finally:
                stop(imx)


def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=3)
        except sp.TimeoutExpired:
            process.kill()
            process.wait()
    process.stdin.close()


def eeprom_image(folder, variant):
    if folder is None:
        return b"\xff" * 65536
    path = folder / (variant + ".bin")
    if not path.is_file() or path.stat().st_size != 65536:
        raise ValueError(f"Expected 65536 bytes in {path}")
    data = path.read_bytes()
    if len(data) != 65536:
        raise ValueError("EEPROM changed during read")
    return data


def service_run(directory, variant, options):
    seed = eeprom_image(options.eeprom_dir, variant)
    working = directory / "eeprom"
    working.write_bytes(seed)
    minimum = 24000 if options.dsp_startup else 12000
    result = pair(directory, variant, max(minimum, options.ticks), "services", options.dsp_startup)
    state = working.read_bytes()
    print(variant, "EEPROM changed bytes", sum(a != b for a, b in zip(seed, state)))
    if options.save_eeprom:
        out = options.save_eeprom / (variant + ".bin")
        with out.open("xb") as f:
            out.chmod(0o600)
            f.write(state)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("variant", choices=["plus", "nav", "both"], default="both", nargs="?")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--services", action="store_true", help="run paired stock roots and require three accepted watchdog responses")
    group.add_argument("--ipc", action="store_true", help="pair with i.MX6 and verify native Qnet")
    parser.add_argument("--dsp-startup", action="store_true",
                        help="enable the logged P0478T pre-scheduler reserved bus model with --services")
    parser.add_argument("--ticks", type=int, default=500,
                        help="minimum timer acknowledgments per boot, multiple of 100")
    parser.add_argument("--eeprom-dir", type=Path, help="read local plus.bin/nav.bin EEPROM seeds")
    parser.add_argument("--save-eeprom", type=Path, help="create a new directory of post-run snapshots")
    options = parser.parse_args()
    if options.dsp_startup and not options.services:
        parser.error("--dsp-startup requires --services")
    if (options.eeprom_dir or options.save_eeprom) and not options.services:
        parser.error("EEPROM options require --services")
    if options.ticks < 300 or options.ticks % 100:
        parser.error("--ticks must be a multiple of 100 and at least 300")
    variant = options.variant
    check_network()
    home = Path.home()
    folders = [ROOT / "firmware", home / "Downloads",
               home / "Applications/MIBLab.app/Contents/Resources/Firmware"]
    archive = next((p for d in folders if (p := d / (PACKAGE + ".7z")).is_file()), None)
    if archive is None:
        raise SystemExit(f"Missing {PACKAGE}.7z")
    variants = ["plus", "nav"] if variant == "both" else [variant]
    if options.save_eeprom:
        options.save_eeprom.mkdir(mode=0o700)
    with tempfile.TemporaryDirectory(prefix="j5-") as tmp:
        directory = Path(tmp)
        files = [PACKAGE + "/" + part[v][0] for part in PARTS.values() for v in variants]
        if options.ipc or options.services:
            for v in variants:
                files.append(PACKAGE + "/" + CPU[v])
                files.extend(PACKAGE + "/" + member for _, member in support_files(v, options.services))
        sp.run(["7zz", "x", "-y", str(archive), *files], cwd=tmp,
               stdout=sp.DEVNULL, check=True)
        build_plugins(tmp, options.dsp_startup, options.ipc or options.services)
        if options.ipc or options.services:
            if options.services:
                return max(service_run(directory, v, options) for v in variants)
            # Leave destructive mailbox reads exclusively to main.root.
            return max(pair(directory, v, options.ticks, mode)
                       for v in variants for mode in ("memory", "files"))
        return max(probe(directory, v, options.ticks) for v in variants)


if __name__ == "__main__":
    raise SystemExit(main())


def checkpoint_problem(board, sender, sent, accepted, *, edma):
    """Never publish a snapshot taken across a failed paired board."""
    for marker in (b'Shutdown[', b'Watchdog triggered', b'watchdog overrun',
                   b'Invalid i.MX watchdog response', b'Assertion failed', b'Kernel panic'):
        if marker in board or marker in sender:
            return marker.decode()
    if not sent or sent != accepted:
        return 'unconfirmed watchdog response'
    if b'PQ iMX watchdog expired' in sender:
        return 'i.MX6 J5 watchdog expired'
    if edma and not re.search(rb'C674x audio CH36_frames=\d+ [^\r\n]* final=1 GBLCTL=', board):
        return 'incomplete DSP shutdown'
    return None


class DesktopBoard:
    """One J5 per live i.MX6. QMP stdio stays dedicated to disk checkpoints."""
    def __init__(self, stack, directory, variant, cmd, profile=None, *, nar=False):
        import os
        import shutil
        from shims import host_tools
        self.directory = directory
        self.stack = stack
        self.error = None
        check_network()
        archive = host_tools.firmware(PACKAGE + '.7z')
        files = [PACKAGE + '/' + part[variant][0] for part in PARTS.values()]
        sp.run([host_tools.seven, 'x', '-y', archive, *files], cwd=directory,
               stdout=sp.DEVNULL, check=True)
        prepare(directory, variant)
        from shims import pq_nv
        self.profile = profile
        self.nar = nar
        self.closed = False
        self.straps = pq_straps(variant) if pq_nv.native_audio() else None
        pq_nv.prepare(directory, profile, hwinfo=self.straps is not None)
        if host_tools.bundled:
            for name in ('board.dylib', 'imx.dylib'):
                (directory/name).symlink_to(host_tools.runtime/'lib'/name)
            shutil.copyfile(host_tools.runtime/'monitor', directory/'monitor')
        else:
            build_plugins(directory)
        with (directory/'events').open('w+b') as f:
            f.truncate(4096)
            self.events = stack.enter_context(mmap.mmap(f.fileno(), 4096))
            # AUDIO_ENABLED is word 25. Publish it before starting QEMU.
            struct.pack_into('<I', self.events, 100, int(self.straps is not None))
            # EDMA_ENABLED is word 26.
            struct.pack_into('<I', self.events, 104, int(pq_nv.edma_enabled()))
            # Word 31 enables the station-save observer only when the
            # paired desktop actually has a persistent native profile.
            struct.pack_into('<I', self.events, 124,
                             int(profile is not None and self.straps is not None and self.events[104]))
        for suffix in ('in', 'out'):
            path = directory/('irq.'+suffix)
            os.mkfifo(path, 0o600)
            fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
            stack.callback(os.close, fd)
            if suffix == 'in':
                self.request = fd
            else:
                self.reply = fd
        cmd[cmd.index('sabrelite')] = 'sabrelite,memory-backend=imxram'
        cmd.extend(['-object','memory-backend-file,id=imxram,size=1024M,mem-path=imxram,share=on',
                    '-plugin', str(directory/'imx.dylib'), '-qtest','pipe:irq','-qtest-log','/dev/null'])

    def check_station(self):
        # A fast band change can finish writing before selectStation.
        # Only use this read-only path if quit is pending and no write
        # followed the request for two full PersFlushTimer intervals.
        khz, quiet, verified, flush = struct.unpack_from('<IIII', self.events, 144)
        if not quiet or quiet == verified or not (self.directory.parent/'pq-radio-saving').is_file():
            return
        proof = getattr(self, 'station_proof', None)
        if proof and proof[:2] == (khz, quiet):
            # Require another successful native flush at least 5 s after
            # the first matching read. A stale event cannot count here.
            if not 5000 <= (flush - proof[2]) % 2**32 < 2**31:
                return
        else:
            proof = None
        now = time.monotonic()
        if now < getattr(self, 'next_station_read', 0):
            return
        self.next_station_read = now + 2
        from shims.pq_disk import saved_radio
        if (saved_radio(self.directory/'snapshot.raw', nar=self.nar) != khz or
                (khz, quiet) != struct.unpack_from('<II', self.events, 144)):
            self.station_proof = None
            return
        if proof is None:
            tick = struct.unpack_from('<I', self.events, 68)[0]
            self.station_proof = khz, quiet, tick
            return
        struct.pack_into('<I', self.events, 152, quiet)
        print(f'QNX6 radio selection verified kHz={khz} quiet={quiet} '
              f'first={proof[2]} flush={flush}', flush=True)

    def update(self, console, variant):
        if self.events[124] and self.events[128]:
            self.check_station()
        if getattr(self, 'ready', False):
            return
        mount = b'MountHMI' if variant == 'plus' else b'MountJxe'
        if (b'iMX6.DSIStartup.ready' in console and b'iMX6.MCP.init.ready' in console
                and b'iMX6.' + mount + b'.end' in console and self.events[12] == 2):
            # The early i.MX6 readiness messages precede the J5 tuner.
            # Wait for the observed dependency, leaving time for normal
            # startup inside the 90-second labwait timeout if it never starts.
            if self.events[104]:
                if not hasattr(self, 'audio_deadline'):
                    self.audio_deadline = time.monotonic() + 65
                marker = b'J5e.AudioMgr.ready' if variant == 'nav' else b'J5e.Radio.ready'
                log = self.directory.parent/'j5.log'
                board = log.read_bytes() if log.exists() else b''
                # Plus can report Radio.ready while the foreground
                # Si476x is still offline. The first HD notification then
                # misses the HMI selection, leaving the receiver on 10790.
                if variant == 'plus' and marker in board:
                    marker = b'PQ tuner 0x63 FM tune='
                if marker not in board:
                    if time.monotonic() < self.audio_deadline:
                        return
                    print('J5 startup fallback, missing', marker.decode(), flush=True)
            (self.directory/'dsi.ready').touch()
            self.ready = True

    def gpio_write(self, data):
        import os
        try:
            while os.read(self.reply, 4096):
                pass
        except BlockingIOError:
            pass
        if os.write(self.request, data) != len(data):
            raise RuntimeError('Incomplete GPIO delivery')

    def start(self):
        import threading
        from shims import host_tools
        log = self.stack.enter_context((self.directory.parent/'j5.log').open('wb'))
        check_network()
        args = board_args(self.directory, host_tools.qemu, desktop=True)
        if self.straps is not None:
            args.extend(['-device', f'loader,addr=0x48422138,data={self.straps:#x},data-len=4'])
        self.process = sp.Popen(args,
                                cwd=self.directory, stdin=sp.PIPE, bufsize=0,
                                stdout=sp.DEVNULL, stderr=log)
        self.done = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()
        self.stack.callback(self.close)

    def run(self):
        start = None
        driver = interrupts(self.directory, self.process, self.events, self.gpio_write)
        try:
            while not self.done.is_set():
                if self.process.poll() is not None:
                    raise RuntimeError('J5 exited. See j5.log')
                next(driver)
                # Leave time for the A8 to run between interrupts, especially
                # while a native i.MX6 response is still in flight.
                ticks = struct.unpack_from('<I', self.events, 68)[0]
                now = time.monotonic()
                if not ticks:
                    time.sleep(.001)
                    continue
                if start is None:
                    start, first = now, ticks
                sent, accepted = struct.unpack_from('<II', self.events, 48)
                time.sleep(desktop_delay(self.events, ticks, sent != accepted, audio=self.straps is not None))
        except Exception as exc:
            self.error = exc
        finally:
            if start is not None:
                duration = time.monotonic() - start
                print(f'J5 M3 ticks={ticks-first} wall={duration:.3f}s rate={(ticks-first)/1000/duration:.3f}x', flush=True)

    def drain_reply(self, timeout=5.0):
        # On normal close or abort, keep both CPUs running until an already
        # issued reply reaches J5. Never synthesize or discard a response.
        deadline = time.monotonic() + timeout
        while self.error is None:
            sent, accepted = struct.unpack_from('<II', self.events, 48)
            if sent == accepted:
                return True
            if time.monotonic() >= deadline:
                print(f'J5 pending at close: {sent} sent, {accepted} accepted', flush=True)
                break
            time.sleep(.01)
        return False

    def pause_for_checkpoint(self, control):
        # A new watchdog response can be sent between drain_reply and QMP
        # stop. Check again with the sending i.MX6 stopped. Resume both
        # guests for a real acknowledgement if the last send raced us.
        for _ in range(3):
            if not self.drain_reply():
                break
            control('stop')
            sent, accepted = struct.unpack_from('<II', self.events, 48)
            if sent == accepted and not self.error:
                return
            control('cont')
        raise RuntimeError('Pending J5 watchdog reply. Retaining previous profile.')

    def stop_for_checkpoint(self, control):
        # Stop both CPUs before replacing the disk. A QNX shutdown while
        # the HMI was unmounting previously left a false "Saved QNX6".
        from shims import pq_nv
        self.pause_for_checkpoint(control)
        self.close()
        if self.error:
            raise self.error
        run = self.directory.parent
        sent, accepted = struct.unpack_from('<II', self.events, 48)
        problem = checkpoint_problem((run/'j5.log').read_bytes(),
                                     (run/'qemu.log').read_bytes() + (run/'console.txt').read_bytes(),
                                     sent, accepted, edma=bool(self.events[104]))
        if problem:
            raise RuntimeError(f'J5 checkpoint failed ({problem}). Retaining previous profile.')
        if self.profile:
            pq_nv.read(self.directory/'eeprom')

    def checkpoint(self):
        from shims import pq_nv
        if not self.closed or self.error:
            raise RuntimeError('Cannot save EEPROM before paired shutdown')
        if self.profile:
            pq_nv.save(self.directory, self.profile)
            print('Saved PQ EEPROM', self.profile, flush=True)

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.done.set()
        self.thread.join(timeout=1)
        stop(self.process)
        self.thread.join()
        _, bell, incoming, link, tx, rx = struct.unpack_from('<6I', self.events)
        responses, accepted, received, sent = struct.unpack_from('<4I', self.events, 48)
        waits, failures, acks = struct.unpack_from('<3I', self.events, 76)
        tuner = f'PQ tuner waits={waits} timeouts={failures} GPIO acknowledgements={acks}'
        (self.directory.parent/'tuner-status.txt').write_text(tuner+'\n')
        print(tuner, flush=True)
        status = (f'PCIe link={link} TX={tx} RX={rx} GPIO={bell}/{incoming} '
                  f'watchdog responses={responses} accepted={accepted} CarCom={received}/{sent}')
        (self.directory.parent/'j5-status.txt').write_text(status+'\n')
        print(status, flush=True)
