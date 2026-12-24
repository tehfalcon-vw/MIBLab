# TechniSat P0478T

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
