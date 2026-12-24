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
    if (len(rows) < 2 or rows[-1][0] < ticks - 1500
            or any(a >= b for a, b in zip(rows[-2][:-1], rows[-1][:-1]))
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


def board_args(directory, executable="qemu-system-arm"):
    # The cycle counter at 0x403004dc is X-LOADER + 0xdc, after CertISW.
    args = [executable, "-object", "memory-backend-file,id=boardram,size=3072M,mem-path=physical,share=on", "-M", "none,memory-backend=boardram", "-cpu", "cortex-a8", "-accel", "tcg",
            "-icount", "shift=0,sleep=off", "-m", "3072", "-display", "none", "-nodefaults", "-no-user-config",
            "-nic", "none", "-monitor", "none", "-plugin", str(directory / "board.dylib"),
            "-device", "loader,file=monitor,addr=8,force-raw=on",
            "-device", "loader,file=loader,addr=0x40300400,cpu-num=0,force-raw=on"]
    for addr, value in STATUS.items():
        args.extend(["-device", f"loader,addr={addr:#x},data={value:#x},data-len=4"])
    args.extend(["-qtest", "stdio", "-qtest-log", "/dev/null"])
    return args


def interrupts(directory, process, events, gpio_write):
    """One source of interrupt routing for finite probes and live sessions."""
    previous = last = m2 = 0
    armed = directory / "armed"
    def pulse(vector, prefix=b""):
        command = f"writel 0x48200040 {vector}\n".encode()
        process.stdin.write(prefix + command + irq + b"1\n")
        time.sleep(.0002)
        process.stdin.write(irq + b"0\n")

    irq = b"set_irq_in /machine/unattached/device[0] unnamed-gpio-in 0 "
    # The firmware selects IRQ 67. Never deliver ticks during ROM or PLL setup.
    while True:
        if armed.exists():
            if gpio_write is not None:
                dma, bell, _, link, _, _, mail, count, m0, m1, m2 = struct.unpack_from("<11I", events)
                if bell != last:
                    gpio = b"set_irq_in /machine/soc/gpio5 unnamed-gpio-in 5 "
                    gpio_write(gpio + b"1\n" + gpio + b"0\n")
                    last = bell

                if count != previous and link == 2 and not m1 & (1 << 31):
                    pulse(63, b"writel 0x481ae030 0x4000000\n")
                    previous = count
                if dma and not m0 & (1 << 12):
                    pulse(12)
                if mail and not m2 & (1 << 13):
                    pulse(77)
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


class DesktopBoard:
    """One J5 per live i.MX6. QMP stdio stays dedicated to disk checkpoints."""
    def __init__(self, stack, directory, variant, cmd):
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
        (directory/'eeprom').write_bytes(b'\xff' * 65536)
        if host_tools.bundled:
            for name in ('board.dylib', 'imx.dylib'):
                (directory/name).symlink_to(host_tools.runtime/'lib'/name)
            shutil.copyfile(host_tools.runtime/'monitor', directory/'monitor')
        else:
            build_plugins(directory)
        with (directory/'events').open('w+b') as f:
            f.truncate(4096)
            self.events = stack.enter_context(mmap.mmap(f.fileno(), 4096))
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

    def update(self, console, variant):
        if getattr(self, 'ready', False):
            return
        mount = b'MountHMI' if variant == 'plus' else b'MountJxe'
        if (b'iMX6.DSIStartup.ready' in console and b'iMX6.MCP.init.ready' in console
                and b'iMX6.' + mount + b'.end' in console and self.events[12] == 2):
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
        self.process = sp.Popen(board_args(self.directory, host_tools.qemu),
                                cwd=self.directory, stdin=sp.PIPE, bufsize=0,
                                stdout=sp.DEVNULL, stderr=log)
        self.done = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()
        self.stack.callback(self.close)

    def run(self):
        driver = interrupts(self.directory, self.process, self.events, self.gpio_write)
        try:
            while not self.done.is_set():
                if self.process.poll() is not None:
                    raise RuntimeError('J5 exited. See j5.log')
                next(driver)
                time.sleep(.0008)
        except Exception as exc:
            self.error = exc

    def close(self):
        self.done.set()
        self.thread.join(timeout=1)
        stop(self.process)
        self.thread.join()
        _, bell, incoming, link, tx, rx = struct.unpack_from('<6I', self.events)
        responses, accepted, received, sent = struct.unpack_from('<4I', self.events, 48)
        status = (f'PCIe link={link} TX={tx} RX={rx} GPIO={bell}/{incoming} '
                  f'watchdog responses={responses} accepted={accepted} CarCom={received}/{sent}')
        (self.directory.parent/'j5-status.txt').write_text(status+'\n')
        print(status, flush=True)
