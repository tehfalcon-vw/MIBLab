# TechniSat P0478T

## Desktop board

Longer Nav sessions reached an M30 write at PC 0x80408184 to 0x41141084 after roughly 55,900 slices. The M3 memory adapter maps the existing J5 page at 0x41141000 read/write with no execute permission. The mapping shares bytes only and does not model further peripheral behavior.

The live desktop profile pairs the actual i.MX6 HMI with a second network-denied QEMU process running the matching stock J5 loader and QNX main root. J5 controls M30 and M31 via Unicorn and runs the C674x through the board interpreter. Pinned archive members supply the flash and DSP image. There is no heartbeat preload or CPU-root clock manager edit in this mode. Standalone probes below retain their own isolated configuration.

* `board.dylib` and `monitor` provide the missing board peripherals, monitor, M3 scheduling, DSP startup bus model and volatile EEPROM described below. `imx.dylib` connects PCIe memory and interrupts. The board and HMI share one private session directory. Qtest uses local pipes so QMP can still checkpoint the disk.
* The guest starts devn-tsd-imx6, GNS and Qnet, then runs the unmodified CPU root with `-main=10.200.1.2`. The existing labwait client and graphics plugin hold J9 until the PCIe link, DSIStartup, MCP and MountHMI or MountJxe have completed. The standalone five-second delay let J9 time out before DSI was available.
* The earlier RAM-only i.MX6 startup and GIC adjustments, reduced service configuration, software display, touch, ignition, vehicle and persistence adapters remain. CDA can time out and fall back to normal mode. DeviceInfo is unprovisioned, physical radio I/O can time out and some sound controls remain unavailable. Native CarCom traffic alone does not establish full vehicle functionality. See each session's shims.json.

For a sustained check, let both cores reach at least 24,000 slices in j5.log. Press MENU after the radio appears, inspect live.png, tap a tile, return to MENU and close normally. Run this from the checkout with the completed session folder.

    sandbox-exec -p '(version 1)(allow default)(deny network*)' /opt/homebrew/bin/python3 -B scripts/check-pq-desktop.py "$EVIDENCE"

The check reads summary.json, j5.log, console.txt and j5-status.txt. It requires a captured MENU event, saved QNX4 disk, BAP readiness, native watchdog exchanges, bidirectional CarCom and continued DSP scheduling and mailbox progress. Short sessions can save normally without qualifying. One simultaneous cold Nav run had CarCom traffic and a responsive menu but lacked the BAP ready marker. Keep that run flagged and compare a separate launch.

See [Service and Green Engineering menus](RUNBOOK.md#service-and-green-engineering-menus) for entry and navigation in the live viewer.

Run from the repository root on macOS after setting up the [lab prerequisites](RUNBOOK.md). The probes use the read-only MST2_US_VW_PQ_P0478T_3G0919360JP.7z archive in firmware/ or Downloads/. The launcher checks the host network block before starting QEMU. Each command builds a fresh RAM image from hash-checked inputs. Cached archives and results stay local under work/technisat in the lab workspace.

| Command | Target | What a zero exit means |
| --- | --- | --- |
| `./scripts/lab technisat plus` | CPU Plus | QNX, shell, timer and J9 probe passed |
| `./scripts/lab technisat nav` | CPU | Same checks on the navigation build |
| `./scripts/lab technisat-hmi plus` | CPU Plus | Guest menu, FM radio and menu again, with image verification |
| `./scripts/lab technisat-hmi nav` | CPU | Same visual checks with the navigation build's own menu |
| `./scripts/lab technisat-hmi plus --window` | CPU Plus | Live viewer and guest button handler, with a 30 minute limit |
| `./scripts/lab technisat-cycle nav --patch ts-banner` | CPU | Baseline, launcher banner overlay, then fresh baseline |

Substitute `nav` or `plus` in any command. For a headless interactive run, use `--live` in place of `--window`. Wait for `TS-KEY-READY` in the printed evidence folder's console.txt. In a second terminal, run `python3 -B manual_input.py "$EVIDENCE" menu` using that folder as EVIDENCE. Use `radio`, `menu` and `quit` to switch screens and end the session. The automated probe sends these menu, radio and menu button events itself.

## Vehicle settings and persistence

Start `./scripts/lab technisat-hmi plus --live --profile ts-car-units`. In another terminal set `EVIDENCE` to the printed directory. Wait for `TS-KEY-READY` and `LAB-UNITS-READY` in console.txt. Check live.png after each command and wait for the corresponding screen before sending the next input.

| Command | Expected screen or result |
| --- | --- |
| `python3 -B manual_input.py "$EVIDENCE" car` | Vehicle computer (Cmc). The gear is at bottom right. |
| `python3 -B manual_input.py "$EVIDENCE" tap 750 452` | Vehicle settings (Csm_2FE0) with Time and date and Units |
| `python3 -B manual_input.py "$EVIDENCE" tap 120 165` | Unit settings (Ssu) with six rows |
| `python3 -B manual_input.py "$EVIDENCE" tap 712 100` | Distance selector |
| `python3 -B manual_input.py "$EVIDENCE" tap 485 100` | Distance changes to km. Check for `LAB-UNIT-SAVED`. |
| `python3 -B manual_input.py "$EVIDENCE" quit` | Guest shuts down and saves the QNX4 profile. |

Wait for `Saved QNX4` and the process exit. Relaunch with the same variant and profile, update `EVIDENCE`, and repeat the first three steps. Confirm `LAB-UNIT DistanceUnit=0` during boot and **km** on screen. To restore miles, open Distance again, tap `485 165` and quit. A fresh profile starts with US units. Nav also restored °C on two cold boots after changing Temperature from °F. The restored Units pages matched the saved screenshot byte for byte.

## Evidence

Read summary.json and follow the filenames under `events`. For each input, the lab checks that MIBMain logged the expected ContextChangeEvent after that input and that a subsequent EGL swap before the next input contains the expected menu tiles or FM controls. These checks compare SHA-256 digests of regions from reviewed 800 × 480 frames. They omit the changing clock. Both menu transitions and the radio transition are required in automated runs. The original guest draws the frames. The QEMU plugin sends GLES calls to ANGLE and SwiftShader on the host and records the readback as `frame-*.png`. No reference pixels are sent to the renderer. Compact storage keeps each PNG and releases its temporary RGBA file only after checking that the saved PNG decompresses to the exact original rows.

Inspect console.txt for logs, calls.log for EGL swaps and UART byte offsets, and shims.json for the changes used in this run. The `win-*.bmp` files are separate QNX Screen server buffers. They stay black because the HMI uses the software GL surface. The TechnisatFrame class in shims/guest/LabCheck.java reads them via /dev/screen and transfers zlib data over UART. Neither process listings nor these server buffers establish visual success.

The [ts-banner patch](patches/ts-banner.json) changes one launcher message before the RAM-only startup wrapper is added. The cycle checks its output and the original, patched and reset image digests. A customization which intentionally changes the checked menu or FM regions requires reviewing its frames and providing corresponding test expectations.

## Current limitations

These are short guest runs. Driverless loopback, an empty virtual J5 database and simulated service readiness let the stock interface start. Clock channels and the power packet from J5 remain absent. CPU root logs a CDA timeout and enters normal mode. Profiles and diagnosis reads fall back to defaults. Absent radio, audio, file browser and vehicle backends can still report timeouts or handled exceptions. The FM presets page demonstrates rendering and input only. Navigation maps, real tuning, audio, vehicle I/O and general J5 persistence have not been validated. The PQ vehicle computer requests `0200000000/CarImages/Car/Bordcomputer/Car.png`, absent from P0478T. Interactive boots use [car_images.py](shims/car_images.py) to append 34 missing default vehicle entries from the matching local Delphi P0867D package to the guest skin0 image map and MCF container. Compressed pixels are copied intact. Original TechniSat IDs take priority. This includes the Golf on the driving data page, visible at the bottom left above the road. Other vehicle data still needs sensors. With no local Delphi package a disposable boot retains the stock incomplete skin and prints a warning. No images are stored in the repository.

## Changes limited to the emulation layer

* [Board and image](shims/technisat.py) supplies the A9 private base 0xa00000 and 1 GiB RAM size because sabrelite leaves the private base unresolved and MMDC sizing reads as 16 MiB. Nav uses -P1 for the single CPU. The base probe relocates five early files for directory space. The HMI probe instead moves the directory behind the boot files so the kernel and original file data remain at their expected offsets. The console script skips SD and Qnet services.
* J9 runs LabCheck, which prints the VM name and exits 37 to distinguish execution from the shell fallback. Separate labj9 and framej9 copies preserve the original J9 launch path after the boot filesystem consumes an executable. The HMI tree links the missing initial de_DE-0.res translation to en_US-0.res.
* [Guest startup](shims/guest/technisat.sh) uses driverless io-pkt with guest loopback for ComMgr. QEMU has no NIC. The standalone CPU root uses a reduced cpu.conf with the HMI mount and no navigation volume. A guarded in-memory edit skips the clock thread start at 0x111bcc on Plus and 0x111bc8 on Nav. ClockManagerIMX6.cpp line 120 otherwise asserts when J5 clock channels are absent.
* /sbin/screen uses the original software blitter and compositor. The guest graphics.conf omits Galcore because EGL stalls, sets blit-config and usage to sw to avoid a missing draw callback, disables LVDS and selects virtual WFD port 5. Physical IPU_DISP_GEN read back zero after writing 0x00400000. Virtual port 5 has no hardware layers, so the framebuffer class drops pipeline 2. The Screen software compositor does not implement the HMI's GLES calls.

* The reduced cpu.conf maps dsi.root to the HMI mount and starts dsi.early_apps, dsi.audio and dsi.tuner through that root. The media domain supplies the picture store dependency. Without these local declarations StartDomainsOperation returned 80 instead of 8 on domains 1, 9, 2 and 23. The launcher waits five guest seconds for CPU root to complete the four-second power timeout.
* [TechnisatDsi.java](shims/guest/TechnisatDsi.java) invokes the original de.vw.mib.MIBMain, supplies ignition ON to the ASL startup listener and reports a flash medium through the stock OSGi persistence listener. Missing J5e.PersMaster would leave early reads for namespaces 5000 and 5050 outstanding. The readBuffer and readInt bridge forwards requests and replies INVALID_KEY so ASL can load defaults. WORKUNIT_BAP_PQ otherwise waits for namespace 5012, key 2000, preventing the address book, phone, smartphone integration and car work units from starting. After the HMI ready timer, the bridge broadcasts ON and last-on to the registered power subscribers. Otherwise the first desktop stays black. It sends key presses and releases via DSIKeyPanelListener.updateKey2. Manual mode consumes one decimal key from /tmp/miblab.key at a time.
* The standalone service declarations for dsi.address, dsi.phone, dsi.blue, dsi.mirrorlink, dsi.smartphone and dsi.car let those work units register without the organizer, phone, smartphone and vehicle controllers. Missing address book and smartphone domains returned state 80 instead of 8. These declarations supply startup readiness only.
* In manual mode TechnisatDsi supplies the missing CarEarly last PQ view through the stock ASL property LAST_CAR_PQ_VIEW_PERSISTENCE (10895, OFFROAD value 2). The CarActivity guard otherwise waits in Gdna when both last view and menu selection are undefined, even after CAR_DOMAIN_AVAILABLE (1650) reaches 1.
* [DelphiVehicle.java](shims/guest/DelphiVehicle.java) also serves the TechniSat AslTargetSystemUnits target 5607. It provides Unitmaster view options and DSI updates for distance, speed, temperature, volume, consumption and pressure. It stores the selected values in `/mnt/persist/delphi-units.properties` on the variant's own QNX4 profile or in temporary storage when no profile is mounted. It leaves the stock HMI responsible for menu rendering and selection.
* The physical display manager asserts on PersClient.cpp line 129 without its J5 connection. Once the virtual port is present, the guest supplies /tmp/displaymanager_screen_ready and /tmp/displaymanager_ready to release the native window waits. The HMI process alone receives /labgl/libEGL.so.1 and /labgl/libGLESv2.so.1. With the stock Vivante driver QEMU faults in gcoHAL_QueryChipCount.

Run `python3 -B -m unittest test_technisat` to test evidence parsing with synthetic snapshots and bitmaps. Run a probe again for a clean guest. No state is persisted to an original image.

## J5 heartbeat

In a standalone interactive boot the absent J5 previously caused CPU root to log a watchdog timeout around 45.5 guest seconds. The [J5 shim](shims/guest/j5.c) observes the P0478T CPU root subscription for semaphore event 4. The hook checks the subscription call site and forwards the original constructor. A worker posts to the same IPC channel every four seconds. The native consumer renews its own ten-second timer. The shim leaves the firmware and QNX files unchanged. It emulates only this heartbeat. Other J5 services such as the initial CDA power packet remain missing.

Check console.txt for MIBLAB-J5 online and repeated MIBLAB-J5 heartbeat messages. Exercise Menu, Radio and Menu after the guest clock passes 60 seconds. Save and inspect summary.json for stable CPU root and HMI process IDs, no_crash and checkpoint. Plus and Nav both passed this test. A timeout or missing CPU root still fails the run.

## J5 Cortex-A8 and M3 boot probe

Run `./scripts/j5 both` from the repository root on Apple Silicon. Select `plus` or `nav` for one variant. For a longer test with local evidence, run

```sh
mkdir -p "$HOME/.miblab-desktop/j5lab"
./scripts/j5 both --ticks 3000 > "$HOME/.miblab-desktop/j5lab/extended.log"
```

The default test stops after at least 500 timer acknowledgments. A zero exit requires both selected boot paths to pass, including all three header and payload checks per variant, a negative signature test per header, actual M3 reset acknowledgments and multiple sampled PCs per core, the QNX IFS and kernel handoff, the Neutrino banner and 100 executed SVC instructions in the user address range. The host then terminates the disposable VM. A missing milestone, timeout, observed crash or early exit fails the run. The timer count measures scheduling progress and has no fixed relationship to wall time.

Use Homebrew QEMU 11.2 with its matching plugin headers, glib, pkg-config, OpenSSL libcrypto, 7zz, ARM GNU binutils, clang and Python. The Cortex-M3 engine uses the C library and headers from a local Unicorn installation. Provision these once before running the isolated launcher on a new Mac.

```sh
/opt/homebrew/bin/python3.13 -I -m venv "$HOME/.miblab-desktop/mprofile-env"
"$HOME/.miblab-desktop/mprofile-env/bin/python" -I -m pip --isolated install --only-binary=:all: unicorn==2.1.4
```

[The launcher](scripts/j5) denies networking and [j5.py](j5.py) checks that block before extraction and each QEMU run. It selects the P0478T package from firmware/, Downloads/ or the installed app in that order. Plus uses mainplus and Nav uses main. Each run checks SHA-256 pins for all six components and creates a temporary 16 MiB SPI image at the manifest destinations. No stock file or guest executable is edited. The desktop HMI runs separately.

| Flash offset | Stock component |
| --- | --- |
| 0x000000 | mainboot_sec |
| 0x010000 | boottable |
| 0x014000 | emergency |
| 0x3f0c50 | M3-0 CarCom |
| 0x630000 | M3-1 diagnostics |
| 0x788000 | J5 mainimage |

### Board model and shim inventory

The model starts the original TechniBoot X-LOADER after converting the package word order. Its 0x400-byte CertISW prefix places the executable at 0x40300400. Starting it at 0x40300000 made the initial cycle counter store at 0x403004dc overwrite an instruction, which corrupted stack allocation. At the corrected address that store lands in the reserved word at offset 0xdc. The DMA header buffer starts at 0x403251c0. No stack fixup is used.

| Component | Emulation and observed reason |
| --- | --- |
| TechniBoot monitor | [ARM vector](shims/j5_monitor.S) at 0x08 handles ACTLR writes and dispatches SMC requests through a private mailbox. Without it the CPU falls into empty vector memory. Service 0x0c verifies the 40-byte header and 256-byte signature via OpenSSL using CertPK from the pinned loader package. Each run also rejects a modified host copy. Calls 0x2e and 0x2c return failure, which this loader tolerates. Silicon ROM, fused trust and PRIMAPP initialization remain outside the model. |
| TechniBoot clocks and UART | [Board plugin](shims/j5_board.c) and STATUS in j5.py supply UART0 reset and transmit readiness, clock activity and reset status for the 0x4818 and 0x481c register blocks. The loader and QNX otherwise spin waiting for PLL bypass, lock and module activity. UART bytes go to the local trace. |
| TechniBoot SPI and EDMA | McSPI0 serves command 03 reads with 24-bit addresses. EDMA transfers words into SRAM and clears the completion count. Channel disable verifies the last transfer. The unmodeled board previously returned an empty table or stalled at EDMA completion. |
| J5 image accelerators | The loader programs the AES, SHA and DMA blocks at 0x411a1000, 0x41101000 and 0x411e0000. OpenSSL processes the guest-configured transfers. The board checks the computed SHA-256 digest against each signed header before handoff. |
| Ducati reset | Reset control 0x48180b10 starts with both cores held. A zero value skipped CarCom and diagnostics entirely. [M3 emulation](shims/j5_m3.h) starts two Unicorn Cortex-M3 engines from TechniBoot's SRAM vectors. Each executes the reset trampoline, clears its own acknowledgment word and branches to the supplied entry. Only then is reset completion reported to the A8. |
| M3 startup | Core ID at 0xe00fffe0 prevents the SYS/BIOS ID mismatch on M3-1. Local access completion at 0x40000ca8, SysTick countdown, reset status for 0x55082010, 0x48442054 and McSPI, and UART capture cover early hardware polls. Both engines map the A8 file directly for DDR at 0x80000000–0x8fffffff, upper SRAM at 0x4033f000 and the low 64 KiB Ducati alias at 0x55020000. Each reset must clear 0x55020110 from one to zero without host copying. The harness also checks the diagnostics core initializes 0x80600000 during its first slice. Most other peripheral pages still use private copies. |
| QNX interrupt controller and timer | Reset status 0x48200014, USB reset completion and the 0x4802e03c counter let QNX finish startup and calibrate delays. Once the kernel arms the timer, the host pulses IRQ 67 via QEMU qtest on standard I/O. End-of-interrupt clears the active vector. Each timer acknowledgment schedules up to 10,000 instructions per M3 after an initial 1.5 million instruction budget. |

### Boot evidence

On both P0478T variants the stock loader reports M30, M31 and QNX image readiness. QNX prints its Neutrino banner and runs user code. The banner identifies the same MIBSTD2NAV_MAIN board on both variants. The pinned mainimage and CarCom files distinguish the packages.

### Paired processor test

Run the following from the repository root. The launcher verifies macOS network denial before either emulator starts. Qnet runs entirely between the two guests over a private file mapping. The host has no Qnet mount. Both QEMU instances have external networking disabled.

```sh
mkdir -p "$HOME/.miblab-desktop/j5lab"
./scripts/j5 both --ipc > "$HOME/.miblab-desktop/j5lab/ipc.log" 2>&1
```

Use `plus` or `nav` in place of `both` for one pair. Each boot allocates new sparse backing files for 3 GiB of J5 physical space and 1 GiB of i.MX6 RAM. The temporary directory is deleted on exit. Archive members and decoded i.MX6 images are checked against the existing P0478T hashes.

| Hardware or service | Emulation and evidence |
| --- | --- |
| i.MX6 startup | The disposable [boot overlay](shims/technisat.py) retains the existing MMDC, private base and single CPU startup accommodations. Its test shell loads stock io-pkt-v6-hc, devn-tsd-imx6.so, GNS and startup_qnet in place of desktop startup. The i.MX6 startup file comes from the matching config package. A temporary startup number and root path supply the paths requested by J5. |
| PCIe | [i.MX6 plugin](shims/imx_pcie.c) observes the actual inbound translation programmed by devn-tsd-imx6.so. [J5 transport](shims/j5_pcie.h) exposes the 256 KiB window at 0x20000000 and link state at 0x51001728 for devn-tsd-j5.so. The board refreshes the inbound window on timer acknowledgments, forwards outbound stores immediately and copies packet payloads directly from the active DMA source. This models the driver protocol without full cache coherence. |
| EDMA and GPIO | The guest chains byte transfers through PaRAM at 0x49007800 and 0x49007c00. The emulator checks bounds, signals completion codes 54 and 55 via IRQ 12 and handles guest clears. [Event words](shims/pq_events.h) drive J5 GPIO IRQ 63 and i.MX6 GPIO5 pin 5 over local qtest pipes. Both directions must carry traffic. |
| Ducati mailbox | [Mailbox model](shims/j5_mailbox.h) serves the four queues used by the main.root table at 0x1f9b58. The ISR at 0x11f07c checks count at offset 0xc0 and reads data at 0x40 plus four times the queue index. The model exposes pending data to the A8 through IRQ 77 when enabled. The probe uses a polling read. It does not exercise the service ISR or M3 NVIC. |

The launcher runs two fresh paired boots per selected variant in sequence. Avoid competing QEMU sessions during this timing-sensitive test. Both boots require the J5 kernel and M3 milestones, a live i.MX6, link state 2, traffic in both directions and a remote GNS client.

The first boot uses stock QNX `on -f J5` to run J5’s `/bin/in32` from i.MX6. The i.MX6 serial output must contain `80600000 : 80600000`, the remote GNS client and the current run marker. The J5 trace must independently show the M3-0 post and A8 dequeue of word 1 on queue 3, the A8 post of word 1 on queue 2, the M3-1 DDR initialization, and bidirectional DMA and GPIO counts. A status of zero applies only to these bounded checks.

Both probes leave the mailbox to the firmware because reading 0x480c804c consumes a message and races main.root. The second boot checks file operations. It reads J5’s startup_qnet script via /net/J5 and checks the devn-tsd-j5.so mount line. It then writes a unique value under /net/J5/tmp, checks the value returned over Qnet, removes the file and checks that it has disappeared. The launcher requires the exact run marker and returns a failure if either boot fails. Run `python3 -B -m unittest test_j5` for host-only evidence checks.

The separate service probe below lets the firmware read its own queues.

### Native roots and M3 interrupts

Run the bounded service test without the desktop process, any user patches or the heartbeat library.

```sh
mkdir -p "$HOME/.miblab-desktop/j5lab"
./scripts/j5 both --services > "$HOME/.miblab-desktop/j5lab/services.log" 2>&1
```

Use `plus` or `nav` to select one variant. The launcher checks the network block before each guest starts. Each pair gets fresh storage unless you supply a private EEPROM seed. It runs for at least 12,000 J5 timer acknowledgments and waits for three accepted watchdog exchanges. For the full DSP test, run `./scripts/j5 both --services --dsp-startup --ticks 32000`. The default short probe retains strict memory faults for comparison. Keep the log even on a nonzero exit.

| Component | What happens and why |
| --- | --- |
| [Cortex-M3 exceptions](shims/j5_nvic.h) | SYS/BIOS programs VTOR at 0x400 and 0x800. The emulator stacks thread state on PSP, sets the active vector in ICSR, dispatches the guest vector on MSP and restores the actual return frame, which SYS/BIOS may replace. The model handles thread-mode interrupts only. SysTick is sampled every ten slices when enabled. PendSV runs at the firmware trampoline boundary. Timing is approximate and nested exceptions are outside the model. |
| [M30 and M31](shims/j5_m3.h) | The guest writes 16-bit notifications at 0x40001000 and 0x40001002. Both cores install vector 19. Acknowledgments count only when the target ISR clears a pending notification. CarCom also registers mailbox vector 53, confirmed by the table at 0x80564d30 on Plus. Its ISR consumes queue 2 and sends on queue 3. |
| [J5 board](shims/j5_board.c) | The stock spi-dm816x.so loop at offset 0x27f0 waited indefinitely for McSPI reset completion at 0x48030110. The runtime also sends a fast-read command 0x0b with a dummy byte. MP42 at 0x481ac138 bit 15 must be high for main.root to proceed. The interrupt controller tracks mask set and clear writes so QEMU avoids redelivering masked interrupts while the kernel services them. |
| [i.MX6 boot](j5.py) | The file overlay adds pinned stock BSP libraries, root executable, configuration and DSP package. The command uses the stock startup argument `-main=10.200.1.2`. Omitting it selected an unreachable default server. The separate `/proc/boot/cpu.ipc` configuration retains the CPU control and watchdog directives before the first application service. Launching the entire manifest without its applications triggered Picserver and J9 failures. Neither root executable is edited. The desktop ClockManager change and fake heartbeat are absent. |
| [Watchdog observations](shims/imx_pcie.c) | The observer records the response store in CpuWatchdogController for event 0x07020102. The A8 plugin observes the received value for event 0x07020101 and the successful comparison branch in MainWatchdogController. Both probes check instruction encodings at the Plus and Nav offsets. They never send replies. The counters require distinct sequences and changing values. |

Read the `NVIC` lines for guest interrupt returns and doorbell acknowledgments. Check `J5e.MCP.init.ready`, `iMX6.MCP.init.ready`, `J5e.Bap.ready`, the paired mailbox counts and `Native watchdog accepted`. A reset, watchdog trigger, injected desktop heartbeat, invalid response or missing exchange fails the service check.

### SPI EEPROM and DSP startup

The [EEPROM model](shims/j5_eeprom.h) handles M30 McSPI transactions on channel 2. The stock guest toggles 0x481a415c and uses TX/RX at 0x481a4160/164. At 0x80447ac6 it transmits command 03, two address bytes and dummy bytes. Reads from 0x0092, 0x9992 and 0xf312 previously saw a fixed zero. Commands 06, 02 and 05 enable writes, program data and poll status. The model commits on deselect and completes writes immediately. Page wrap, write latency and block protection are unmodeled. No guest identity or precomputed provisioning records are injected.

The default image is 65536 erased bytes per variant. The launcher copies seeds into private temporary files. Snapshots include guest writes even on a watchdog failure. Use a new destination each time. Keep the resulting unit data outside the repository and local to this machine.

```sh
lab="$HOME/.miblab-desktop/j5lab"
run=$(mktemp -d "$lab/reboot.XXXXXX")
./scripts/j5 both --services --save-eeprom "$run/initial" > "$run/cold.log" 2>&1
./scripts/j5 both --services --eeprom-dir "$run/initial" --save-eeprom "$run/reboot" > "$run/warm.log" 2>&1
cmp "$run/initial/plus.bin" "$run/reboot/plus.bin"
cmp "$run/initial/nav.bin" "$run/reboot/nav.bin"
```

For existing images, point `--eeprom-dir` at a directory containing the corresponding raw `plus.bin` or `nav.bin`. Keep each unit paired with its own variant. The first blank boot wrote five bytes at each of 0x00c4, 0x3bfa, 0x99c4 and 0xf344. An unchanged comparison alone does not establish successful provisioning. Look for nonzero EEPROM read counts, guest write counts, diagnostic status and any ISO-TP errors.

The [J5 board](shims/j5_board.c) models reset control at 0x48180a10 and write-one-to-clear status at 0x48180a14 after M3 release. The stock imageloader clears status at +0x1704 and polls for 2 at +0x17f4 and 3 at +0x1908. Previously the constant 3 blocked loading. The guest now copies its own DSP program from the i.MX6 package. Reset release starts the [bounded DSP interpreter](shims/j5_dsp.h) at the common boot stream entry 0x80c00000 in shared RAM.

The P0478T disk image examined locally has three QNX6 partitions. Neither directory snapshot contained an identifiable standalone 65,536-byte SPI EEPROM file. The DSP boot stream matches both stock packages. Keep disk images separate from EEPROM seeds. Never truncate an eMMC image to obtain a seed.

### Bounded C674x service probe

This work runs in the standalone J5 probe. It leaves the desktop runtime, watchdog policy, stock firmware and QNX unchanged. For instruction encodings and timing see the [TI C674x CPU guide](https://www.ti.com/lit/ug/sprufe8b/sprufe8b.pdf), especially Figures F-17 through F-21 and H-8. Interrupt routing follows the [Megamodule guide](https://www.ti.com/lit/ug/sprufk5a/sprufk5a.pdf) and the [DM814x reference manual](https://www.ti.com/lit/ug/sprugz8a/sprugz8a.pdf).

| Emulator component | Stock dependency and modeled behavior |
| --- | --- |
| [J5 scheduler](shims/j5_board.c) | The image loader releases the DSP before sending the initial mailbox message. Preserve CPU state after 4,096 startup instructions and issue up to 8,192 more per J5 timer acknowledgement, finishing the current packet. |
| [C674x core](shims/j5_dsp.h) | The stock DSP stream mixes 16-bit and 32-bit instructions. Decode packet headers, read parallel operands from the previous state, defer loads and branches, and model a subset of software pipelines and functional unit masks. Sbu8 encoding 0xd88a at 0x811e1d70 branches forward to 0x811e1e24. Decoding it as signed sent execution back through the allocator until the heap was exhausted. |
| Memory and timer | The DSP shares DDR with J5 and uses local memory aliases. Cache and MAR register shadows support startup on coherent host RAM. Timer3 at 0x08042000 advances one tick per 30 modeled DSP cycles. The guest sets reload 0xffffb1e0 and maps event 51 to INT14. Timing, cache behavior, MMU coverage and software pipelining remain partial. |
| Interrupt controller | Pending events use guest INTMUX, event masks, IER and CSR. Dispatch between packets through ISTP and save the return address in IRP. Event combining and interrupt return timing have limited coverage. |
| [DSP mailbox](shims/j5_dsp_mail.h) | The DSP table at 0x8137d68c points to 0x080c8000. Translate that alias to the shared J5 mailbox at 0x480c8000. J5 posts queue 0 and expects queue 1. Status reads preserve data. Route user 1 to event 56 only when enabled with the modeled SoC selection. No generated replies or watchdog acknowledgements. |

### Native DSP communication on Plus and Nav

Run the last command below for the paired DSP test. It boots both P0478T variants from fresh temporary storage with the original J5 and DSP code. It takes several minutes on the development Mac. Keep logs local.

```sh
lab="$HOME/.miblab-desktop/j5lab"
mkdir -p "$lab"
python3 -B -m unittest test_j5 test_technisat
./scripts/j5 both
./scripts/j5 both --ipc
./scripts/j5 both --services > "$lab/short.log" 2>&1
./scripts/j5 both --services --dsp-startup --ticks 32000 > "$lab/dsp32.log" 2>&1
```

The `--dsp-startup` option selects a host-side model for the seven pre-scheduler bus accesses below and enforces at least 24,000 timer acknowledgments. The ordinary `--services` probe runs for at least 12,000 and does not require a running DSP. To reproduce the original failure, omit `--dsp-startup` and set `--ticks 24000`. The strict interpreter faults at 0x812635ec and J5 previously requested reset around 18.1 seconds.

**Why the startup model is needed**

The stock `MainThread` initializer reads 0x8116db7c through 0x812a79cc before SYS/BIOS schedules its first task. It stores that zero handle at 0x811e1bc4. The instruction at 0x811e22a4 passes it to a priority routine that accesses the task object. TI marks the resulting low addresses reserved in [DM814x Table 2-5](https://www.ti.com/lit/ds/symlink/tms320dm8148.pdf#page=27). The precise bus response on physical TechniSat hardware is unverified.

* [DSP memory access](shims/j5_dsp.h) logs four zero reads at offsets 8, 40, 8 and 20, followed by three discarded stores at offsets 64, 8 and 12. Only those ordered 32-bit accesses are accepted before scheduling with interrupt vectors masked. Any unexpected access still fails. No host code assigns a guest task pointer. Guest code at 0x8127e600 later installs the first real handle, followed by task switches at 0x8127c1dc.
* [DSP core and board](shims/j5_board.c) allow task stacks in mapped RAM. The timer callback copy uses LDNW and STNW with four-byte steps. The previous one-byte step dropped three bytes of the handle and left 0xac. The corrected copy preserves the clock callback and wakes the waiting task every 100 ticks in the trace.
* [System MMU and cache registers](shims/j5_dsp.h) model the observed reset transition, locked identity TLB entries, three pad register shadows and synchronous maintenance on coherent RAM. The MMU model rejects nonidentity TLB inserts. It does not enforce page permissions or implement a table walker. See [TI SPRUGZ8G section 1.5.5](https://www.ti.com/lit/ug/sprugz8a/sprugz8a.pdf) and the [C674x cache registers](https://www.ti.com/lit/ug/sprufk5a/sprufk5a.pdf).
* Pending register writes finish before an interrupt vector reuses the registers. The larger pending-write queue supports paired doubleword loads during context restore. The guest programs INT7 for mailbox event 56 and INT14 for Timer3. Once INT14 is enabled, the emulator advances the timer and timestamp counter to a modeled millisecond per J5 service tick. Instruction throughput, floating-point operations and pipeline timing remain approximate.

**Reading the evidence**

Look for `C674x native task`, both sides of the queue 0 and queue 1 transfers, and recurring `C674x service` lines. RX and TX count DSP mailbox reads and writes. The launcher requires advancing instruction, interrupt, task-switch and two-way mailbox counters after 20,000 ticks, including a sample within 1,500 ticks of the end. A stopped interpreter or a watchdog/reset marker fails the run. The separate `Native watchdog accepted` lines count CPU/J5 exchanges. The host-only test ISR is never installed in a firmware run. The DSP sends its own replies, and the J5 watchdog remains enabled.

**Scope and remaining failures**

* The diagnostics core runs and acknowledges inter-core notifications. The defective EEPROM and failed-store alerts cleared on blank storage. DeviceInfo remains invalid and ISO-TP reports missing or corrupt data. No valid diagnostic identity or end-to-end diagnostic request has been established. The launcher does not invent provisioning data.
* Both stock roots fall back to normal mode after the CDA power-state request times out. A passing transport test does not certify vehicle state, persistence or CAN behavior.
* The DSP test covers a bounded paired boot. It does not validate physical reserved-bus behavior, radio hardware, audio fidelity, or indefinite uptime. The standalone desktop app and its compatibility shims are unchanged.
