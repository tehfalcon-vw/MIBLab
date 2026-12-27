# MIBLab offline runbook

Start in the repository root. **Use the window command for interactive testing.** Every graphics command starts the stock J9 HMI under an emulated QNX kernel. The visual test sends MENU, RADIO and MENU again. The patch cycle repeats that sequence in three fresh guests.

| Firmware | Interactive window | One visual test | Baseline, customization and reset |
|---|---|---|---|
| Delphi P0867D | `./scripts/lab boot plus --window` | `./scripts/lab boot plus --gl` | `./scripts/lab cycle plus --gl` |
| TechniSat P0478T | `./scripts/lab technisat-hmi plus --window` | `./scripts/lab technisat-hmi plus --gl` | `./scripts/lab technisat-cycle plus --gl` |
| Harman VW P3659_2 | `./scripts/lab harman mmx --window` | `./scripts/lab harman mmx --gl` | `./scripts/lab harman-cycle mmx --gl` |
| Harman Audi K3345 | `./scripts/lab harman audi --window` | `./scripts/lab harman audi --gl` | No Audi patch cycle yet |

**Audi MMI** uses MMX2 variant 50. Interactive boots save [Audi profiles](HARMAN.md#audi-profiles) and [apps and startup scripts](HARMAN.md#persistent-audi-filesystem) under `/mnt/persist`. Use `--fresh` for a disposable session. Wait for the carousel, then click Vehicle, Sound or Radio. Run `./scripts/lab harman audi --check-services` for the unattended [locking, bass and preset checks](HARMAN.md#audi-service-checks). Drag to turn the controller one step or use ◀, OK, ▶ and Back. The bottom strip opens Menu. See [Audi details and limitations](HARMAN.md#audi-mmi-k3345).

Substitute `nav` for `plus` on either standard platform. In a completed cycle open **review.html** in the printed evidence directory to compare screenshots, observed application values, logs and hashes. See [Delphi internals](RUNTIME.md), [TechniSat](TECHNISAT.md), [Harman](HARMAN.md), and [launcher patch examples](PLATFORM_CYCLE.md).

### VW vehicle settings and persistent storage

Interactive `--window` and `--live` boots use a profile called `default` unless you select `--fresh` or specify another name. Each firmware and hardware variant gets its own profile disk. A Delphi Plus profile cannot change a Nav or TechniSat disk with the same name. Close the viewer and wait for **Saved QNX6** on Technisat or **Saved QNX4** elsewhere before starting the same profile again. A forced exit discards guest changes since the last save.

| Firmware | Interactive example | Profile disk under the local work directory |
|---|---|---|
| Delphi | `./scripts/lab boot plus --window --profile demo` | `delphi/profiles/plus/demo.qnx4` |
| TechniSat | `./scripts/lab technisat-hmi plus --window --profile demo` | `technisat/profiles/plus/demo.qnx6` |
| VW Harman | `./scripts/lab harman mmx --window --profile demo` | `harman/profiles/P3659_2/demo.qnx4` |

Use `nav` instead of `plus` for either navigation variant. For the vehicle controls see [Delphi](DELPHI_SETTINGS.md), [TechniSat](TECHNISAT.md) and [VW Harman](VW_SETTINGS.md). The launchers simulate selected vehicle services. A setting controls only the guest. Other vehicle functions can remain unavailable without their ECUs.

For a repeatable two-boot check run `python3 scripts/check-vw-profile.py technisat-plus`. Other targets are `technisat-nav`, `delphi-plus`, `delphi-nav` and `vw-harman`. The test creates a unique profile, installs the example once, checks both guest summaries and verifies the startup counter and clean unmount on each boot. It retains the profile disk for inspection. This checks application persistence independently of the manual vehicle control tests.

On the macOS desktop, [Technisat-PQ native audio and radio](TECHNISAT.md#native-audio-and-radio) is enabled for both P0478T variants. Run the [AppKit restart test](TECHNISAT.md#restart-while-tuning) to exercise an unpatched station change. For long sessions, use the band-cycle run to verify the foreground tune, background sweeps, all three DSP waits, QNX6 overlay persistence and every watchdog reply.

Technisat also accepts a [QNX6 system overlay](TECHNISAT.md#qnx6-system-overlay). Its two-boot check verifies a file under /tsd/etc on each boot. The [desktop audio test](TECHNISAT.md#native-audio-and-radio) checks both receivers, saved station selection, native watchdog exchanges and DSP waits on isolated Nav and Plus profiles.

Use the same [package layout and hooks](HARMAN.md#persistent-audi-filesystem) as Audi. For example, use a new profile and run these commands in order to verify persistence without a viewer.

```sh
./scripts/lab boot plus --profile counter-test --install patches/audi-counter
./scripts/lab boot plus --profile counter-test
```

The shared example uses a QNX shell application. Look for `MIBLAB-APP-BOOT:1` and then `MIBLAB-APP-BOOT:2` in the printed evidence directories. For Delphi inspect the `baseline` subdirectory. Check `filesystem.resumed` and `filesystem.saved` in the second `summary.json`. Explicit named profiles enable graphics even without a viewer. Bare visual tests and patch cycles remain disposable.

* The profile stores all files under `/mnt/persist`. Stock firmware remains read-only. Delphi keeps its factory `/ffs`, `/persistence` and Screen capture disks separate and volatile. The Delphi boot shell uses a small [sync and unmount helper](shims/guest/labclose.c). Its installer uses the IFS executable mode for staged files because the boot shell lacks chmod.
* TechniSat uses the stock SD driver and [three QNX6 partitions](TECHNISAT.md#qnx6-system-overlay). Keep the matching Delphi package available for QNX4 media and legacy import.
* VW Harman mounts the profile at `/mnt/persist` and keeps its local SQLite files under `var/fw`. Its disk starts above the larger VW application image.
* The [disk adapter](shims/audi_disk.py) validates the partition before reuse, requests a guest unmount and saves the device through a private QEMU pipe. A failed hook or unmount leaves the last good disk in place. Installation is explicit. Use only trusted local software and keep the network sandbox enabled.

### Lower-level probes

| Command from this folder | Coverage |
|---|---|
| `./scripts/lab boot plus` | Delphi QNX, mounts, J9, DSI startup, process samples, MENU command and three Screen captures |
| `./scripts/lab boot nav --patch jdsi-pool` | Delphi Nav display boot with a temporary application change |
| `./scripts/lab cycle plus` or `./scripts/lab cycle nav` | Three fresh Delphi guests with baseline, overlay and reset checks |
| `./scripts/lab technisat plus` or `./scripts/lab technisat nav` | P0478T CPU Plus or CPU kernel, shell, timer and original J9 executing LabCheck |
| `./scripts/lab harman rcc` | P3659_2 RCC kernel, shell and process listing |
| `./scripts/lab harman mmx` | P3659_2 MMX2 variant 50, QNX6 mounts, broker, service manager, J9 and domain startup |

## Local setup

Use macOS with sandbox-exec, Apple Clang and Homebrew under /opt/homebrew. The tested QEMU plugin API is 11.2.0. The host needs Python 3.11 or later, 7zz, QEMU ARM, pkg-config, GLib, LZO and arm-none-eabi-gcc on PATH. The TechniSat diagnostic also uses Homebrew openjdk@21 to compile the small, straight-line Java probe for the older VM. No QNX SDK is used.

Graphics mode uses Homebrew openjdk@21, the ARM cross compiler and a matching local ANGLE distribution. Set `MIBLAB_ANGLE` to the directory containing libEGL.dylib, libGLESv2.dylib, libvk_swiftshader.dylib and vk_swiftshader_icd.json. The tested default is `/Applications/Arduino IDE.app/Contents/Frameworks/Electron Framework.framework/Versions/A/Libraries`. The viewer also needs /usr/bin/swiftc. No host graphics binaries are distributed.

Keep original archives in firmware/ or ~/Downloads under their exact names.

* MST2_US_VW_P0867D_MU0867.7z
* MST2_US_VW_PQ_P0478T_3G0919360JP.7z
* MHI2_US_VWG13_P3659_2 MU1126.7z

Always enter through scripts/lab or the existing miblab wrapper. macOS denies network access for the process tree. The launcher requires explicit socket denial on loopback and a documentation network before emulation. QEMU uses TCG, a single CPU, no network backend, no host folder export and no TCP monitor. The sandbox does allow host file access. Use trusted local scripts. Keep all firmware, cache files, logs and dumps local. Never flash a lab image to a unit.

Run the source tests inside the same boundary.

    /usr/bin/sandbox-exec -p '(version 1)(allow default)(deny network*)' /opt/homebrew/bin/python3 -B -m unittest -q

## Three layers

1. **Stock** stays read-only. Builders validate selected archive members with pinned SHA-256 digests and use local caches. No source archive is opened for writing. The static [inventory guide](README.md) covers other partitions and import candidates.
2. **Emulation** lives under shims/. The builders use transient image files, board profiles and RAM volumes. Each launch writes shims.json. See the target lists below for the precise code. The prepared Delphi image and read-only FAT payload are retained as immutable bytes during a cycle. All three boots get separate copies and fresh writable volumes.
3. **Customizations** live in patches/. Delphi applies these after assembling the emulation base. [Platform cycles](PLATFORM_CYCLE.md) use disposable launcher copies on TechniSat and Harman. The reset starts a fresh guest with the overlay disabled.

### Board profiles and baseline audit

* **Delphi** uses [profile.py](shims/profile.py), [guest scripts](shims/guest/) and [uart.c](shims/uart.c). The stock STDB path stalled at physical flash and /ffs/etc/rc. The virtual boot omits those waits and RTC sync. The profile records clock, GIC, UART, QSPI and LCD responses, ROM behavior, software blitter, launcher, bundle, translation and service changes. Original STDF utilities and trace configuration, EXTBIN_APPS, SKIN1, vwjxe.ifs and delphibin.ifs supply the runtime. RAM-backed QNX4 provides /ramdisk and /ffs on hd0t77, a read-only FAT volume supplies images.mcf on hd1, hd2t77 holds fresh /persistence with /media as a backup alias, and hd3t77 holds captures. Factory persistence contents and real DSP, VIP and vehicle hardware are absent. See [runtime notes](RUNTIME.md) and [stock probes](BOOT.md).
* **TechniSat** runs separate CPU and CPU Plus images. See the [TechniSat runbook](TECHNISAT.md) for the i.MX6 profile, J9 and virtual Screen changes. The QNX root buffers stay black. The separate 800×480 application swaps show the menu and FM controls.
* **Harman** runs RCC and MMX separately. See the [Harman runbook](HARMAN.md), [Harman boot code](harman.py) and [Harman shims](shims/harman.py). MMX combines matching stock factory directories for the broker proxy, uses the guest's 6.5 MHz clock and can reach SYSTEM_UP_AND_RUNNING and DSIStartup. The 1280×640 JOGL output shows the eight-tile menu and FM presets. Physical RCC communication remains unavailable.

## Display and input

Wait for **Live** and a settled picture. Click a tile, list row, checkbox or on-screen back arrow. Drag horizontally to page through presets or the menu carousel. Drag upward to scroll down a list. Each gesture is sent on mouse-up. The buttons below the image still simulate physical keys. Close the viewer to end the session. The host caps sessions at 30 minutes.

For a quick check, select Radio, wait for the FM presets, then click the bottom-right gear. Look for FM settings, then click the top-right back arrow. On Harman VW the 1280×640 image fits inside an 800×400 rectangle. Clicks in the margins are ignored. Delphi and TechniSat use 800×480. Coordinates below are native pixels measured from the top left of the image.

For a file-based session run `./scripts/lab boot plus --live`. Use a second terminal in this directory. Wait for `live.ready` and `live.png`, then run one command at a time, waiting for each screen to settle.

    python3 -B manual_input.py "$EVIDENCE" radio
    python3 -B manual_input.py "$EVIDENCE" tap 750 450
    python3 -B manual_input.py "$EVIDENCE" tap 750 30
    python3 -B manual_input.py "$EVIDENCE" drag 620 220 150 220
    python3 -B manual_input.py "$EVIDENCE" quit

On Harman VW use `tap 1216 592` for Settings and `tap 1212 41` for Back. The same CLI accepts gestures while a window is open.

### Service and Green Engineering menus

See [SWDL media inspection](SWDL.md) to connect SD or USB packages without installation. See [GEM persistence](GEM.md) for supported settings and the two-boot check.

Wait for the normal menu and enabled controls in a fresh window. Use a disposable session with `--fresh` for exploration.

* **VW Delphi and TechniSat Plus/Nav, Harman VW** — Press **Service** once and allow time for the simulated MENU hold. Choose **Testmode → Green Engineering Menu**. Wait for the list and green pointer. Tap near the bottom or top to move the pointer. Hold the center still for at least half a second and release to open the highlighted item. Use the upper-right Back area to go up or Menu to leave GEM.
* **Audi K3345** — **Service** opens red Engineering. Press **Service** again at its top level to exit. **GEM** opens the green menu directly from the carousel. Use ◀ and ▶ to move, OK to select, and Back to go up. In GEM, open **production** to see the debugging, MMX, RCC and version branches. Menu returns from GEM to the carousel.

For terminal input run `python3 -B manual_input.py "$EVIDENCE" service`. The `gem` command is a direct shortcut on Audi only. On VW it also requests Service mode. Wait for each new screen before sending another command.

| VW command after Service opens | Delphi and TechniSat | Harman VW |
|---|---|---|
| Testmode | `tap 150 303` | `tap 150 402` |
| Green Engineering Menu | `tap 150 100` | `tap 150 130` |
| Select highlighted entry | `hold 400 240` | `hold 640 320` |

The VW bridge supplies post-startup readiness (1681) and test mode availability (1701) on request. A stationary hold sends a 750 ms guest press. TechniSat mounts its own hash-checked esd_sec definitions. Production trees differ between releases. AudiStartup starts the original Engineering or Development bundles, signals readiness, supplies developer choice 112 for GEM and dispatches terminal 0 keys 24 or 25. These changes live in the emulation layer. No stock files or saved coding are edited to enable the menus.

Verify actual list navigation in `live.png`. The VW `Tg` view can still show “green menu starting...” while loading. Menu access does not establish that hardware diagnostics, updates or programming work. Audi Update is unavailable.

### Touch input path

The [viewer](scripts/Viewer.swift) publishes a single fixed-width record to `key.txt`. The [plugin](shims/gl/input.h) validates the four coordinates before returning two packed points to [labkey](shims/guest/labkey.c). The guest shell writes eight bytes to `/tmp/miblab.coords` and signals completion through `/tmp/miblab.touch`. It waits for the Java reader to remove the signal before reusing the buffer.

The [Audi input adapter](shims/gl/audi_input.h) uses the last rendered frame to locate the highlight. For taps it replaces the endpoint with a tagged rotary delta and key. [AudiStartup](shims/guest/AudiStartup.java) sends the corresponding native encoder and key events. Drags keep their endpoint and generate one step.

The live-only [TouchBridge](shims/guest/TouchBridge.java) runs from `/ifs1` on Delphi, `/j9` on TechniSat and `/labgl` on Harman VW. It supplies the missing single-touch device at the stock J9 gesture dispatcher. The firmware's TouchInputDeviceHandler.transmitEvent calls createAndSubmitTouchEvent with type, x, y, z delta, two gesture parameters and timestamp. The bridge reads the firmware's TouchEvent constants and submits press, click or interpolated drag, then release. Widgets in the running HMI handle hit testing. This path exercises UI behavior above the physical digitizer. It does not emulate multi-touch, pressure or continuous tracking while the mouse is down.

For debugging, correlate `touch x y endX endY` in calls.log with `LAB-TOUCH` in console.txt. Verify the resulting screen in live.png. An input log alone cannot establish that a widget responded. A disabled control may depend on an unavailable vehicle service.

Set EVIDENCE to the printed Evidence directory. Use `--live` instead of `--window` for each platform to send commands from the terminal. Each request must be consumed before the next. During a manual session live.png is in the active stage on Delphi or directly in the evidence directory on TechniSat and Harman. For unattended runs inspect frame-*.png and calls.log after each boot. The GL output is separate from the blank Screen root BMPs. Harman additionally retains menu.png, radio.png and return.png. PNG conversion verifies the exact uncompressed scanlines before discarding temporary RGBA files. See [runtime details](RUNTIME.md#graphics-diagnostic).

## Patch cycle and evidence

Use `./scripts/lab cycle plus --gl --patch jdsi-pool`. The [example](patches/jdsi-pool.json) changes one Java thread pool option. For another test, copy the manifest to patches/NAME.json. Choose a regular application file under /extbin/apps/hmi/ or /extbin/apps/cfg/. Specify one unique before string and a distinct after string of equal UTF-8 byte length. The launcher's effective file is /proc/boot/runDisplay.sh. Specify an exact application log line prefix in observe and distinct expected suffixes in baseline and patched. Choose an observation emitted once by the running application. Run `./scripts/lab cycle nav --patch NAME` or substitute plus. Larger replacements and arbitrary binary patches are unsupported.

Each invocation prints its local Evidence path. A checkout normally uses work/ under the project. The original workspace uses its existing sibling work tree. Check cycle.json for all three stages, hashes, PID changes, mount evidence and observations. A completed cycle can fail. Inspect checks_passed and the separate UI fields. Both Delphi variants have shown the JDSI PoolThreadCount sequence 3 → 4 → 3 with matching initial and reset hashes. Each leg has its own overlay.json, shims.json, console.txt, qemu.log and summary.json. The stock hash in cycle.json covers the boot image. Other container hashes are checked during assembly.

The Delphi process samples bracket the key sequence. The first MENU command must produce both ASL press and release events. In automated GL mode the guest waits 110 guest seconds, then polls for menu pixels every four seconds for up to 340 seconds. It sends RADIO 20 seconds later, polls for FM controls for roughly 150 seconds, waits 35 seconds, then sends MENU. The final sample follows 80 seconds later. Look for FRAME-READY or FRAME-TIMEOUT in console.txt. A timeout allows diagnostics to continue. Only captured frames can prove the visual round trip. The later key sends run at priority 25 to reduce release latency during rendering.

A Delphi graphics cycle requires both transitions in each stage. Look for `visual.round_trip`, the filenames in `visual.fm_presets`, and an empty list of unsupported GL calls. The checks correlate guest UART positions at each swap with separate input markers and ASL events. They compare hashes of reviewed menu tiles, the Images label, the frequency, and FM controls. This excludes the clock and animated highlights. Full RGBA hashes are also retained. A customization that changes those regions needs a new manual review before updating expected hashes in [capture.py](shims/gl/capture.py). Live mode leaves automated checks after the initial MENU to the operator.

The checks cover bounded liveness. A stable PID does not prove every service works. Missing car services, late bundle warnings and display context timeouts still occur. The standalone FM screen can render without a radio receiver. The Technisat-PQ desktop also verifies native tuning against an emulated receiver. Its DSP sample ports are silent. Delayed releases can produce Service Mode after the menu. Check summary.json, calls.log and console.txt for those effects. All firmware, captures and guest logs stay local.
