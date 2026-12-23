# Delphi P0867D runtime tests

Both Plus and Nav boot the original QNX kernel, mount virtual storage and run the supplied ARM J9 under QEMU. The VW application starts managed bundles, initializes text layout and remains alive at the process snapshot. **No interactive display is available.** This is a bounded headless test.

## Run locally

Use Terminal in the MIBLab directory. The first command initializes a named disk. The second reuses it and checks the previous write.

    ./miblab boot plus j9 --disk lab
    ./miblab boot plus hmi --disk lab

Substitute nav for plus to use the navigation firmware. Disk names are scoped to the variant. Omit --disk for disposable storage. Use a fresh name for an independent test and avoid simultaneous writers to the same disk. There is no host directory mounted inside QNX.

    ./miblab boot plus hmi --display-test

The display test requires arm-none-eabi-gcc on PATH. It starts Screen before the HMI and waits another 170 guest seconds after the process snapshot. A zero exit code confirms the startup and capture checks. Rendering is a separate observation in summary.json. The VM terminates after each test. QEMU has a 10 second limit for J9, 20 for headless HMI and 95 for the display test. Build time is additional.

## Verified checkpoints

Use the local console.txt and summary.json in the directory printed by each boot. Logs, captures and generated reports are intentionally excluded from version control.

| Guest observation | Plus | Nav |
|---|---|---|
| QNX4 write, FAT16 mount, J9 version and timer wakeup | Passed | Passed |
| Managed bundles and live J9 | Passed | Passed |
| ROOT and EARLY_APPS fully operable | Passed | Passed |
| Offscreen fill and copy readback | Passed | Passed |
| VW application window | Missing | Missing |

Read PREVIOUS and READ together to distinguish a restored file from a fresh write. VERSION:0 records the exit status of the separate JVM version check. The launcher then invokes de.vw.mib.MIBMain. HMI-ALIVE identifies the process checked with kill -0 after pidin captured the process and thread lists. The harness checks this PID against the /ifs2/j9 command line. Serial output from different processes may interleave.

## Storage and startup

| Guest path | Source and behavior |
|---|---|
| /ramdisk and /ffs | One 16 MiB QNX4 volume on /dev/hd0t77, with /ffs as a test alias. The test writes through one name and reads through the other. This is not a copy of the original flash. |
| /assets | Read-only 128 MiB FAT16 volume on /dev/hd1. The original 115,280,188-byte images.mcf is linked into skin0. |
| /ifs1 and /ifs2 | Read-only contents of vwjxe.ifs and delphibin.ifs, including the JXE archives, J9 and native libraries. |
| /extbin/apps | Selected application files from EXTBIN_APPS and skin1 from EXTBIN_SKIN1, assembled into the boot filesystem. |

The original Downloads archive stays unchanged. The builder checks the measured SHA-256 of each input, adds files to a disposable image, redirects the first shell to the lab startup script and adapts two ARM instructions in board startup for QEMU's GICv2 register layout. The kernel, J9 executable, JXE files and runHMI.sh are unchanged. The test supplies the boot classpath and starts procman in name-server mode, ImageLoader and the original launcher in headless mode. It does not reproduce every factory startup service or /ffs/etc/rc.

Named volumes live in the local work/delphi-boots directory. The wrapper uses a private monitor pipe to snapshot the named disk and, when enabled, a separate 16 MiB capture volume after a completed test. A previous disk must provide the expected marker before replacement. This is a stopped-guest snapshot, not a clean filesystem shutdown. Keep unique test data elsewhere. Raw logs and intermediate firmware stay local. The wrapper checks socket denial before launch and uses no guest NIC. Continue using the wrapper for every boot.

## Delphi services in display mode

The [guest startup script](guest/hmi.sh) starts the name server and Screen, checks drawing, then launches the firmware's SysServices, PersistenceManager, PersistenceServices, DisplayManagement, CarServices, InfotainmentRecorder, AudioManager and PictureServices. ImageLoader and J9 follow. The builder includes libUtilities.so, needed by DisplayManagement and CarServices. Nav also needs SQLite and the ArchiveProxy and NavConfigProvider libraries from its own application volume. The guest still lacks the factory flash filesystem, persistence database, vehicle controllers and a working RTC.

| Domain | Interfaces required by Delphi domains.txt |
|---|---|
| ROOT | CarTimeUnitsLanguage, DisplayManagement, GeneralVehicleStates, InfotainmentRecorder, Persistence, PowerManagement |
| EARLY_APPS | BAP, CarParkingSystem, KeyPanel, HMIWatchDog |
| AUDIO | AudioManagement and Sound |

The display profile keeps domains.txt unchanged. The [builder](storage.py) moves ImageSPI from the preload list to the end of autostart before StartupManager, after JDSI and Log4MIB. The previous SAL_Connect(28, 0) error disappeared with this ordering. A successful image decode remains unverified. The missing de_DE-0.res path points to the supplied en_US-0.res in the disposable North American skin. This is an English fallback.

A temporary copy of runHMI.sh enables JDSI tracing and reduces the domain timeout from 120 to 30 seconds to expose later dependencies during a bounded run. The DSI request timeout stays at 20 seconds. The [QEMU plugin](uart.c) supplies the Jacinto TIMER3 counter pair used by libTSD. Its 20 MHz count advances at eight times host elapsed time to approximate the accelerated guest clock. This setup is unsuitable for timing benchmarks.

## Graphics diagnostic

The display test supplies PLL status and acknowledges LCD1 GO writes. It does not generate periodic vertical sync. The stock PowerVR path failed SGX initialization. The temporary graphics.conf omits GPU startup and PVR2D settings.

The [ARM software blitter](guest/screen_probe.c) implements solid fill and same-size copies with constant alpha for mapped 32-bit surfaces. Rotation, scaling, in-place copies and unsupported formats return errors. The module self-test uses private memory. A separate [ARM client](guest/pixmap.c) creates two 32 × 32 offscreen pixmaps through Delphi libscreen, fills them with distinct values, copies the first to the second, flushes and checks sample pixels. PIXMAP:0 indicates successful readback. Neither test creates a visible window. The link-time libc import stub stays on the host. The guest uses its original libc.

The guest copies the three root BMP exports to a separate scratch volume at 0x61000000. The [extractor](display.py) checks the expected Delphi BMP headers and contiguous sector layout. It writes root-1.bmp through root-3.bmp in the run directory printed by MIBLab. These are buffer slots from one snapshot. The summary reports domain readiness, failures and raw pixel checks separately. A zero exit code means the diagnostic checks passed. It cannot confirm a VW frame.

## Current limit

The VW application selects HMI_GRIDMENU for the menu and HMI_USER_PERCEIVED_OFF for the stage. The startup watchdog reports that the first screen was not shown. No application window appears at capture time and all three root buffers are zero. The J9 mapping snapshot shows DisplaySPI and ImageSPI. The Screen 2D operations tested here do not provide EGL or OpenGL ES for JSR-231.

The next evidence needed is a display request from J9, the corresponding power and layer state, and a Screen window owned by that process. AudioManager also waits on a missing platform service. The early DSI adaptor factory warning can occur before the root services finish connecting. Consult the later ready and timed_out lists together when interpreting a run.
