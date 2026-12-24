# Harman MHI2 High on QEMU

See [Service and Green Engineering menus](RUNBOOK.md#service-and-green-engineering-menus) for entry and navigation in the live viewer.

## Audi MMI K3345

Run `./scripts/lab harman audi --window` from this directory. Keep `MHI2_US_AUG22_K3347_MU1439 (A4-A5-Q5-Q7).7z` in `firmware/` or `~/Downloads/`. The archive identifies itself internally as K3345 MU 1439. The profile verifies hashes for variant 50 stage one, stage two, EFS and the application volume. The original app image mounts read-only. Closing the viewer discards the virtual machine. Interactive sessions retain supported settings and a writable QNX4 disk in a local profile. Sessions have a 30-minute limit.

Wait for the 1024×480 carousel after the initial FM screen. A click uses the visible focus outline to estimate the rotary distance and press the knob. Drag left or up for one step forward, right or down for one step back. Click the bottom strip for Menu. Use the buttons under the display for direct access or when focus detection misses a list, animation or dialog. Wait for each transition before clicking again. The left tab in Radio opens the side menu. Choose Presets and click a frequency to select it.

### Persistent Audi filesystem

Interactive Audi boots keep the whole writable QNX4 filesystem at `/mnt/persist`. The kernel, IFS, stock QNX6 application volume and temporary paths such as `/tmp` retain their original boot behavior. Put custom programs, configuration and data under `/mnt/persist`. The OEM SQLite service uses `/mnt/persist/var/fw`. The separate JSON profile continues to hold simulated ECU settings.

To try the [counter application](patches/audi-counter), run these commands one at a time from MIBLab. Close the first viewer and wait for **Saved QNX4** before launching the second.

```sh
./scripts/lab harman audi --window --audi-profile demo-fs --install patches/audi-counter
./scripts/lab harman audi --window --audi-profile demo-fs
```

With a new profile the two `console.txt` files show `MIBLAB-APP-BOOT:1` and `MIBLAB-APP-BOOT:2`. The second boot uses only the saved disk. For unattended boots omit `--window` and keep the explicit profile name. Verify `filesystem.resumed`, `checks.qnx4` and `checks.checkpoint` in the second `summary.json`. Run `--fresh` without a named profile for a disposable baseline.

| Local package path | Guest behavior |
| --- | --- |
| `apps/` | Copies files to `/mnt/persist/apps/` and preserves the executable flag. Use ARM QNX binaries built for this runtime or scripts with a guest interpreter. |
| `startup.d/*.sh` | Runs in filename order via `/bin/ksh` after the persistence service starts and before J9. Use absolute paths. |
| `shutdown.d/*.sh` | Runs via `/bin/ksh` before the persistence service stops and the disk unmounts. Stop background apps and close open files here. |

`--install` copies the supplied regular files once per invocation, replacing matching files. It leaves other files alone. Use letters, digits, underscores, dots, plus signs and hyphens in names, beginning with a letter, digit or underscore. Symlinks are rejected. Hooks should return promptly with status zero. For a long-running app start it in the background and record its PID for the shutdown hook. Only install trusted code. The launcher checks network denial before starting QEMU.

The [disk adapter](shims/audi_disk.py) allocates a 64 MiB device at guest physical address `0xd0000000` beyond the stock app image. On first boot the guest formats it. Later boots verify the saved partition table and load the disk with `nodinit`. Closing the viewer or sending `quit` runs shutdown hooks, stops the SQLite service, syncs and unmounts the disk. QEMU then pauses and exports the device through a local monitor pipe. The host validates and atomically replaces `work/harman/profiles/K3345-50/<name>.qnx4`. Back up this file and its matching JSON while the profile is closed.

A forced exit loses changes since the last clean save. A failed hook or unmount leaves the previous disk in place. Check `LABFS-HOOK`, `LABFS-ERROR`, `LABFS-FAILED` and `LABFS-CLOSED` in the guest log. A malformed disk is rejected without reformatting. To reset without destroying any data, choose a new profile name.

### Audi service checks

Run `./scripts/lab harman audi --check-services` without a viewer. The [replay](shims/gl/audi_check.py) sends keys and taps through the viewer input file. It checks fresh guest events and reviewed framebuffer regions, then returns to Menu. Inspect `test-*.png`, `console.txt` and `service_replay` in `summary.json` under the printed evidence path. A timeout identifies the first screen that failed to match.

* **Vehicle → Central locking → Lock when driving** toggles the checkbox. The power listener and menu registry see ignition on and a stationary car. The bridge starts HMICar, SMCar and AppCar, advertises comfort functions and sends DSICarComfort updates. For a second manual check, toggle **Vehicle → Driver’s seat → Easy entry function** and look for `AUDI-REQUEST setEasyEntrySteeringColumn`. The Date & time row opens manual clock and date controls. Select a field, turn the controller with ◀ or ▶ and press OK through each remaining field to commit. Look for `AUDI-SAVE ClockDate` or `AUDI-SAVE ClockTime`.
* **Sound → Bass** opens the dial. Use ▶ to raise it one step. Look for `AUDI-SOUND Bass 1`. The simulated audio manager supplies a front FM connection, amplifier capabilities and DSISound ranges.
* **Radio → left tab → Presets** lists 88.3, 95.1 and 102.5 MHz. Select the second row and look for `AUDI-TUNED 95100 kHz`. The tuner uses synthetic stations in the OEM memory list.

### Audi profiles

The normal `--window` and `--live` commands share the **default** profile. Launch the same command again after closing the viewer. Use `--audi-profile demo` for an independent profile or `--fresh` to ignore profiles and discard all changes. Bare `--gl` and `--check-services` runs are disposable. An explicit `--audi-profile` enables a persistent unattended graphics run. Only one viewer may write a given profile at a time.

1. Start `./scripts/lab harman audi --window --audi-profile demo`. Choose a previously unused name to start from defaults.
2. Enable Lock when driving, raise Bass once and tune preset 2. Click empty slot 4, then **Store current station LAB 2**. Wait for the list to reappear and the fourth preset to show up before closing.
3. Relaunch with the same profile. Check the checkbox, dial and fourth preset. Inspect `AUDI-TUNED 95100 kHz` and `AUDI-SAVE Presets` in the guest log.

The [profile adapter](shims/audi_state.py) prints its local JSON path under `work/harman/profiles/K3345-50/`. It validates supported UART events and atomically saves comfort controls, sound levels, clock offset, selected FM frequency and occupied preset slots. The launch image receives a read-only properties file. The bridge reads the OEM memory list approximately every 300 ms of guest time. The simulated clock uses local host time plus a per-profile adjustment. Nothing changes the Mac clock, physical vehicle or stock image. This covers the simulated services only. Other files under the persistent mount use the disk described below. Unsupported ECU data remains unavailable.

With `--live` or the window open, use `python3 -B manual_input.py "$EVIDENCE" tap 547 131` for Sound on the initial carousel. Try `menu`, then `tap 612 196` for Radio. The `left`, `right`, `ok` and `return` commands operate the controller. The viewer maps the letterboxed image to guest pixels. The guest receives controller events through ATIPKbdServices because direct gesture injection did not move focus on this build.

K3345 requests a 25-byte coding record from the absent RCC. The fallback sets all model fields to zero and the widget layer reports `InvalidCarCodingException`. The [Audi startup shim](shims/guest/AudiStartup.java) supplies the B9 sedan values used by the firmware's own simulator (class 4, generation 9, derivative 1, supplement 0) when both model bytes are empty. It leaves the other 23 bytes and any existing model selection alone. Look for `AUDI-CAR-B9`, then check that the silver sedan appears on the left of the carousel and to the right of Vehicle settings. The first missing coding record warning still appears before the shim runs. The service replay checks the car in both views.

For an unattended boot run `./scripts/lab harman audi --gl`. Inspect menu.png, radio.png, return.png, calls.log, console.txt, shims.json and summary.json in the printed evidence directory. The verifier checks reviewed pixel regions after the guest logs its inputs. The automated sequence uses hardkeys. Mouse tests additionally record touch coordinates and controller actions in calls.log.

The [Audi profile](shims/harman.py) skips the hardware crash dumper and uses the MMX storage, clock and service adapters. [AudiStartup](shims/guest/AudiStartup.java) starts the OEM LSD application on J9 and supplies ignition. Kanzi renders the original scene through ANGLE. The temporary EAL library tolerates missing external video and selects GLSL. [Replacement shaders](shims/gl/audi_materials.h) handle built-in Tegra programs without GLSL. Colors, transparency and some labels can differ. The display-management timeout, default coding and missing IOC traffic are expected. The radio has no RF reception and the sound controls produce no audio.

## VW P3659_2

**Run `./scripts/lab harman mmx --window` to open the original VW Harman HMI**. Wait for the eight-tile menu, then choose RADIO and MENU. For an unattended check run `./scripts/lab harman mmx --gl`. Both profiles execute the stock HMI with an offline power, display and input adapter.

Use the macOS tools and ANGLE paths in [the runbook](RUNBOOK.md). Keep `MHI2_US_VWG13_P3659_2 MU1126.7z` read-only in `firmware/` or `~/Downloads/`. Run from the repository root.

| Command | What it exercises |
| --- | --- |
| `./scripts/lab harman mmx` | Variant 50, two IFS stages, stock application volume, service startup, J9 and HMI |
| `./scripts/lab harman mmx --gl` | Verify the rendered menu, FM presets and menu return |
| `./scripts/lab harman mmx --live` | Publish the latest frame in `live.png` and accept input through `key.txt` |
| `./scripts/lab harman mmx --window` | Launch the local viewer with physical button controls |
| `./scripts/lab harman-cycle mmx` | [Test a launcher banner and revert](PLATFORM_CYCLE.md) on three fresh guests. Add `--gl` for the visual checks on each boot |
| `MIBLAB_MMX_MINIMAL=1 ./scripts/lab harman mmx` | First-stage shell and one-second timer only |
| `./scripts/lab harman rcc` | Independent variant 21 RCC shell and process probe |

The launcher denies networking and verifies the sandbox before starting QEMU. Each run prints its private evidence directory. Read `summary.json` first. Check `runtime` before interpreting success, since missing stage-two inputs allow a shell-only probe. Use `console.txt` for guest output, `trace.log` for kernel execution, `mmio.log` for device access and `qemu.log` for host diagnostics. The GL profile adds `calls.log` and saves changed frames as compact `frame-*.png` files. It verifies each PNG against its raw RGBA rows before removing the temporary raw buffer. Frame slots are bounded, with the last slot reused for later changes. The three named proof images survive independently. A successful service probe alone says nothing about interactive rendering.

## Visual evidence and input

The GL profile requires Homebrew OpenJDK 21 to compile the small guest bridge. The viewer also needs Swift. A normal graphics session can take several minutes on a busy host. The unattended deadline is 300 seconds. Interactive sessions have an 1800-second limit. All commands start a new isolated session.

In `--window` mode click the RADIO tile and then the settings gear. In `--live` mode wait for the menu in `live.png`, then run `python3 -B manual_input.py "$EVIDENCE" tap 211 176` from the repository root. Use the printed evidence path for EVIDENCE. After the FM screen appears use `tap 1216 592` for settings. See [mouse controls and gesture replay](RUNBOOK.md#display-and-input).

The unattended verifier matches rows 78 through 535 of the rendered 1280×640 RGBA buffer against SHA-256 hashes from visually inspected frames. It records `menu.png`, `radio.png` and `return.png` only after the corresponding key events. The images contain the complete frame. `summary.json` records full-frame and comparison-region digests, observed input and live process IDs. `ui_verified` requires all three screens and successful runtime checks. Closing an interactive session on the initial menu leaves that field false. A deliberate change to the reference screen may need new reviewed expectations. Use a fresh unmodified run for comparison.

## Boot and reset

[The host launcher](harman.py) verifies SHA-256 identities for each input. It reuses matching, locally extracted images or extracts the required archive members into the local work cache. Each guest gets new RAM and a disposable boot image. The launcher stops QEMU after the guest finishes sampling or the host deadline expires. This is a disposable VM reset, without a simulated vehicle power-down sequence. Rerun the same command to reset the guest. Preserve the verified cache to avoid re-extracting the 1.44 GB application volume.

[The Harman profile](shims/harman.py) records exact binary names, addresses, configuration changes and reasons in each run's `shims.json`. [The conditional UART plugin](shims/uart.c) handles early serial output and device access. All alterations apply to the transient guest.

* The RCC probe supplies the Jacinto 5 CPU descriptor, RAM, console and reset acknowledgments. It skips the physical flash reader that faulted at 0x28000000. The RCC and MMX guests run independently.
* MMX starts the original Tegra3 kernel on an emulated Cortex-A15 with GICv2. Timer callouts use virtual timer interrupt 27. Guest `pidin syspage=qtime` reports 6.5 MHz and a 65,000-count tick. ClockCycles uses a host monotonic time source. Scheduling and elapsed times remain approximate.
* The second-stage files share the boot image filesystem. The stock application image is loaded at 0xa0000000 and mounted read-only as QNX6 on `/mnt/app`. MMX exposes `/eso` from that mount. The combined factory directory restores the hidden stage-two broker proxy. Missing it caused a service manager abort in `SystemReset.cxx:134`.
* The profile loads selected stock EFS configuration files. It starts the broker, trace server, message queues, I²C resource manager, OOC, service manager and persistence process. It skips physical startup-mode waits, disables hardware supervision and suppresses automatic unit jobs. Guest OOC reads a fixed simulated temperature. Missing physical IOC messages still generate timeout warnings.
* On VW MMX and disposable Audi boots, stock `persistenceTNG_mibhigh` uses a disposable 16 MiB QNX4 RAM disk. After ASIPersistence instance 1 timed out, the offline profile routed RCC-backed partitions to the default local SQLite backend. Guest writes, including the readback probe, disappear on reset.
* The stock `/eso/hmi/lsd/lsd.sh` starts IBM J9 2.3 and `/ifs/lsd.jxe`. The optional graphics profile uses a temporary launcher copy, prepends `/labgl` and shortens waits for unavailable vehicle services to 1.5 seconds per DSI and 10 seconds per domain. [The native window shim](shims/mmx_display.c) replaces the unavailable NVIDIA window setup. JOGL requested 1280×640 via `glViewport`, overriding the driver’s 800×480 fallback. A separate user overlay, when supplied by a test cycle, transforms the launcher bytes before graphics instrumentation. The original application volume stays unchanged.

## Graphics and middleware shims

The GL profile leaves the original JXE on the boot class path. [MmxStartup](shims/mmx_startup.java) calls its real `de.vw.mib.MIBMain` and runs a companion thread. An unassisted startup left `lastKnownPowerState` at −1 and the HMI's surface uniformly black. The companion delivers ignition ON to the startup listener and system power target (0x15e3). It reads each pending display context from the stock ASL target (0x111700) and supplies the absent display controller's completion callback. Panel 13 presses and releases go through the stock system key handler (0x15e1).

The original `libmibhighvwspi.so` and `libjogl.so` use the EGL and GLES bridge. The bridge provides the NVIDIA client registration hook required by `libKD.so`. The window shim returns opaque handles after the original NVIDIA initialization failed in `kdWindowCreate1`. The host renders the guest's own draws to a software surface. No captured image is supplied to the guest.

With shorter DSI waits the service manager tried launching extra physical-unit processes. The media launcher, explorer and media router faulted. Organizer failed to initialize its vehicle database. The graphics profile uses the service manager's `always_ack` option for the dependent launcher domains listed in `shims.json`. This permits the HMI to advance without those processes. A responsive FM screen verifies the HMI input path. Tuner reception, audio, navigation, media indexing, physical touch and vehicle bus behavior remain unverified.

## Evidence and limits

The unattended graphics run `mmx-hn5bz9ce` passed 19 checks. The menu showed RADIO, MEDIA, NAVIGATION, SOUND, TELEPHONE, VEHICLE, TRAFFIC and IMAGES. Key 15 opened FM 88.3 and key 78 restored a byte-identical menu PNG. The live session `mmx-n6ci3qes` independently accepted the same input sequence. Both recorded `ui_verified=true`. These identifiers refer to local evidence directories. No firmware or screenshots are distributed in this repository.

The reference non-GL run `mmx-r2p16yge` passed 15 checks. Seven service PIDs survived the observation window. J9 PID 221198 was present at 8 and 32 guest seconds. Logs showed the service manager entering `SYSTEM_UP_AND_RUNNING`, a real `startDomain(1 0x8)` request, DSIPersistence connected, and OOC's DSIPowerManagement entering OPERATIONAL. Physical vehicle states and time/language remained unavailable. Empty local persistence produces factory defaults for some coding requests.

Hardware limitations remain visible in these logs. For example, the unattended run listed 65 DSI interface names in timeout diagnostics. The physical IOC was absent, so its I²C resource manager still reported data timeouts and restarted a worker thread. The original process IDs remained stable during sampling. This probe cannot certify full ECU behavior or long-term stability.

A separate co-location experiment ran the RCC early application on local QNX IPC. It registered DSIGeneralVehicleStates and disconnected about 10 guest seconds later. That experiment is excluded from the standard profile. A longer unaccelerated run reached further waits for DSIKeyPanel, DSIHMIWatchDog and DSICarParkingSystem. Treat startup errors and unavailable DSI lists as unresolved even if the service checks pass.
