# TechniSat P0478T

## QNX6 system overlay

Plus and Nav use the three type-177 partitions measured in the US 478 eMMC image. Both use this geometry pending an independent Nav image. Each profile is an 8 GiB sparse SD image with unpartitioned padding for QEMU. This reconstructs the layout, not factory data. Stock files remain in the boot image. The swap key partition has no provisioned keys.

| Device | First sector | Sectors | Stock mount |
| --- | ---: | ---: | --- |
| hd0t177 | 32 | 7682016 | / (read-only) |
| hd0t177.1 | 7682048 | 2048 | /tsd/etc/swap_keys (read-only) |
| hd0t177.2 | 7684096 | 7520256 | /tsd/var (writable) |

* [pq_disk.py](shims/pq_disk.py) connects the stock SD driver to QEMU's USDHC4 at 0x0219c000 IRQ 57. Only new volumes run mkqnx6fs. A system patch stages through /mnt/pqroot before /sbin/mount_root applies stock mount options. /mnt/persist points to /tsd/var/miblab.
* Runs use a private disk copy. Saving requires evidence of all three mounts, clean unmount of the writable data volume, QMP stop, expected geometry and both superblock signatures per volume. A previous 64 MiB QNX4 or single-volume QNX6 profile imports read-only. The old disk remains as .qnx4 or .legacy.qnx6. Reset clears active disks and EEPROM. Archived .legacy.qnx6 files are never auto-loaded.
* Use a trusted install directory. Under system/ use tsd/, usr/, etc/, opt/ or j9/. For example system/tsd/etc/miblab-test appears as /tsd/etc/miblab-test. Existing apps/, startup.d/ and shutdown.d/ remain under /mnt/persist. Native sessions mount the overlay before Qnet starts. An already loaded IFS component will not be replaced in memory. Removable media have separate backing files.
* Run `python3 scripts/check-vw-profile.py technisat-plus` and repeat with `technisat-nav`. Each unique profile installs the system marker and boot counter once. The second boot must recover the marker and increment the counter. For desktop evidence look for `/dev/hd0t177 on / type qnx6`, `LABFS-CLOSED` and `Saved QNX6`. Earlier QNX4 measurements below describe historical tests.

For a finished desktop session, run the checker in the network-denied sandbox with the evidence directory printed by the launcher. The checkpoint must still exist locally.

```sh
python3 -B scripts/check-pq-desktop.py --factory --peripherals "$RUN"
```

## Native audio and radio

The macOS desktop launches the original J5 AudioMgr, C674x audio tasks and EDMA completion interrupts for P0478T Nav and Plus. The stock QNX and firmware files remain read-only. The hardware layer supplies silent McASP input and consumes output without driving a host speaker. A working radio display and tuner control path do not imply audible playback or a real RF spectrum.

### Which band plan applies

New or reset P0478T desktop profiles use North American FM and AM. On the US package, the missing vehicle diagnosis response made J9 fall back to the EU scale. A touch could request 99.8 MHz while both physical-device models rounded it to 99.9 MHz. The new profile supplies diagnosis record 28180695/1 through [TechnisatDsi](shims/guest/TechnisatDsi.java) and `/labmedia/pq-coding`. Byte 9 is `22` in hexadecimal. Bits 4 of byte 19 and 1 and 2 of byte 24 retain the previous RVC, SDS and navigation capabilities. The host keeps this default separate from `/labmedia/coding`, which belongs to the user. No guest executable, firmware package or persisted settings are edited.

[desktop.py](desktop.py) creates `desktop.tuner` with `NAR` in the locked profile directory on first use of the default board. The marker survives Restart. A pre-existing QNX4 or QNX6 volume, EEPROM or profile JSON without that marker retains the earlier region. Forcing the new region on a restored Nav volume caused the original ASL band-change handler to replace 1170 AM with 540 AM. The long coding editor displays defaults for the detected profile generation. Explicit user coding always takes priority. Restoring default coding preserves that generation. Changing a tuner region manually can reset station memory. Reset erases the selected profile and starts fresh, including the new band plan.

The release checker uses the ASL coding record for the AM channel spacing. In two Plus sessions a J9 diagnostic timestamp followed the last hex digit on the same console line. The checker separates the timestamp only after the full 25-byte default record and only with the complete diagnostic. It still verifies the stock FM region separately. Replaying 309 saved sessions recovered both records and preserved all 181 previously parsed records.

### Reproduce a cold boot and restart

From this checkout on macOS, use the application built from the same sources as the test. The runner creates a new private work directory below `~/.miblab-desktop`. It checks network denial before each launch. It never uses the app's existing profiles or any physical media.

```sh
APP="/Applications/MIBLab.app"
sandbox-exec -p '(version 1)(allow default)(deny network*)' /opt/homebrew/bin/python3 -B \
  scripts/test-pq-audio.py "$APP" --variant both --extended --band-cycle
```

* Choose `--variant nav` or `--variant plus` for one profile. Omit `--extended` and `--band-cycle` for a shorter 110,000-tick check. Each extended boot runs for at least 305,000 J5 ticks, crosses two DSP timestamp wraps and must complete an FM pass and a subsequent AM scan with a return to FM. Use `--sweeps 3` to require three such pairs per boot.
* The background receiver at 0x61 scans FM and AM independently. Each pass must visit every expected channel. The test follows the guest when it interrupts FM for AM, briefly retunes to 107.9 MHz during the return, or starts the next pass before finishing the previous one. In one Nav trace it visited 106.7 MHz, scanned from 87.75 through 90.7, finished 106.9 through 107.9, then resumed at 90.9. Each command counts at most once. FM covers 87.75 MHz and 87.9 through 107.9 in 0.2 MHz steps. AM covers 530 through 1710 kHz in 10 kHz steps on NAR profiles. The earlier band plan covers 531 through 1593 kHz in 9 kHz steps. The checker selects the expected plan from the diagnosis record. The initial 1044 kHz setup command never fills a missing visit. For the first FM pass, the checker compares the complete channel list created by the guest against the commands sent to 0x61. For later passes a skipped channel requires an adjacent matching foreground tune on 0x63. A partial AM scan, a missing high frequency or a tune error still fails the run.
* The cold boot installs a harmless QNX6 marker and startup hook once. The test sends normal Menu, Radio and touchscreen events. It checks the screen and both foreground FM receivers on 88.3 MHz, the foreground AM receiver on 540 and 1170 kHz, and the return to Menu. The second boot must run the saved hook, select the saved station through J9 and reissue the native tune. It captures the restored screen before pressing a key. The runner sends no watchdog replies or radio service responses. It records the HMI selection, native dispatcher request and programmed tuner frequency independently.
* The extended cold boot normally waits for the initial scan to reach 88.5 MHz. With `--overlap` and the current board, it opens the band menu early and can select AM as soon as 0x61 tunes 87.75 MHz. This exercises the case where 88.3 FM was excluded from the scan while selected and the foreground switched to AM before the scanner reached 88.3. See [the channel list check](#why-the-scanner-can-omit-883-mhz).
* Add `--band-cycle` with `--extended` to switch back to 88.3 FM and then 1170 AM during each requested sweep on both boots. Each switch requires a matching live frame and a new foreground command issued after the touch. At least one additional background FM command must occur during the switches.
* Add `--overlap` with `--extended --band-cycle` to deliberately time touches against the background scan. Each boot makes eight extra AM → FM → AM round trips, with up to four more if required. It reads the virtual clock, observes the previous foreground and background mute times, and adjusts the next touch. Success requires at least one shared interval of one or more J5 ticks. Tuning services, DMA and the clock receive no test commands. The runner saves disjoint offsets into `j5.log` in `audio-overlap.json`. The report recomputes the intersections, checks all the extra tuner commands and reopens every paired image.
* Add `--hold-fm` with `--extended --band-cycle` to keep the original foreground tuner on 88.3 FM while the other receiver covers the FM band. This must follow a fresh DSI selection and matching command on 0x63. A different station request or foreground tune clears the observed channel set. Only 88.3 itself may be absent. The runner checks the live screen and the foreground command again before returning to 1170 AM on both boots.
* The runner prints the evidence directory. Each completed boot writes `audio-check.json` with errors, final counters, watchdog totals, requested frequencies, screenshot names and SHA-256 checksums. The parent directory holds `audio-build.json` and `audio-finished.json` with run settings and preflight and final checksums for the executable, resource seal, launcher, J5 driver, QEMU, paired board plugins and firmware. A timeout before the checks finish leaves the backend log and the available raw captures. The runner exits with a nonzero status on any failed boot. `audio-*.png` files are live frames. `audio-resumed.png` precedes any input. `audio-retained.png` follows the scan. Use `console.txt` for i.MX6, `j5.log` for native services and DSP counters, `qemu.log` for the i.MX6 watchdog timer, and `j5-status.txt` and `tuner-status.txt` for shutdown totals. `shims.json` describes the selected hardware adapters. Keep these files local.

After a successful extended run with `--band-cycle`, set `ROOT` to the printed evidence root. This command rechecks the logs, command order, saved counters and captured control regions. It writes a private, self-contained HTML report under `~/.miblab-desktop`. The report includes the two restored screens, peak waits and service rates. The latter divide the increase in channel 36 frames by the increase in completed waits after all three tasks start. If the two variants ran separately, supply both evidence roots. Use the same `--sweeps` value as the run. The report rejects mismatched builds or run settings. With `--app` it also compares the tested files against the current installation.

```sh
sandbox-exec -p '(version 1)(allow default)(deny network*)' /opt/homebrew/bin/python3 -B \
  scripts/report-pq-audio.py --app "$APP" "$ROOT"
```

To repeat the full desktop comparison, run the extended band-cycle command three times. For the endurance run add `--sweeps 8`, for the concurrent-tuning run add `--overlap` and for the fixed station run add `--hold-fm`. Use clean profiles for each, which the script creates automatically. Save the three printed paths as `ENDURANCE`, `OVERLAP` and `FIXED`. The report accepts split Nav and Plus roots in any order. It requires all twelve distinct sessions to pass with the same app, firmware and desktop defaults. If you change the endurance count, give the report the same `--sweeps` value.

```sh
sandbox-exec -p '(version 1)(allow default)(deny network*)' /opt/homebrew/bin/python3 -B \
  scripts/report-pq-audio.py --app "$APP" --all-tests "$ENDURANCE" "$OVERLAP" "$FIXED"
```

To include the [early Restart tests](#restart-while-tuning), first run the AM command and its `--fm` variant on both systems. Append `--appkit "$NAV_AM" "$PLUS_AM" "$NAV_FM" "$PLUS_FM"` with their four printed roots to the report command. It rechecks the app and firmware hashes, guest logs and view captures. The report presents those eight boots separately from the extended tests.

For an existing session, set `RUN` to the individual evidence directory while its profile is still present. The standalone extended native check uses the same channel and quality checks as the runner. Add `--sweeps 8` for eight full FM/AM pairs. Add `--expect-restored-am 1170` on a restart or `--radio-cycle --expect-am 1170` on a cold boot that followed the input sequence.

```sh
sandbox-exec -p '(version 1)(allow default)(deny network*)' /opt/homebrew/bin/python3 -B \
  scripts/check-pq-desktop.py --factory --extended --native-audio "$RUN"
```

### Restart while tuning

The [offscreen AppKit test](scripts/test-pq-appkit.py) compiles the same Swift Session and TouchView as the app. It uses a private home directory, no test patch and no audio overrides. It sends mouse events to a letterboxed 1060 × 580 view, compares the displayed radio controls against the 800 × 480 guest frame, requests Restart, then checks the selected station before sending another key. Run from this checkout with the matching build.

```sh
sandbox-exec -p '(version 1)(allow default)(deny network*)' /opt/homebrew/bin/python3 -B \
  scripts/test-pq-appkit.py "$APP" --variant both --early-restart
```

Add `--fm` to select 99.7 MHz on the North American scale. Both tuners 0x62 and 0x63 must accept 9970 in 10 kHz units following the DSI request for 99700 kHz. After Restart the firmware must issue the saved selection and drive both receivers again before input. Inspect `swift-fm-selected.png`, `swift-fm-restored.png` and `swift-fm-retained.png`. A station label alone cannot pass the test.

Add `--extended` to keep the restored station selected through at least one full background FM/AM sweep. The second boot then runs at least 305,000 J5 ticks. For a combined report, supply the four early restart roots (Nav and Plus on each band) to `scripts/report-pq-audio.py --appkit "$AM_NAV" "$AM_PLUS" "$FM_NAV" "$FM_PLUS"` alongside the extended test roots and matching `--app`. The report checks the application identity, both Swift launch logs, guest frames and AppKit captures again. It reports the early restarts separately from the extended band-change tests.

By default the early restart is issued directly from the 1170 AM screen as soon as the DSI request and 0x63 command match. The test requires both transitions of the desktop radio-save indicator. Omit `--early-restart` to exercise the normal Menu return and the 110,000-tick cutoff. Each profile prints a separate evidence root. Check `app.log` for mouse events, the wait indicator and both launch log paths. In each session directory, `swift-check.json` lists the control captures and their hashes. `swift-resumed.png` is the image from NSImageView before the first input on the second boot.

For the longer station-memory check, use a single disposable profile per variant.

```sh
sandbox-exec -p '(version 1)(allow default)(deny network*)' /opt/homebrew/bin/python3 -B \
  scripts/test-pq-appkit.py "$APP" --variant both --station-memory --extended
```

This check follows **five boots of the same profile**. The first two use the scale to select 99.7 MHz and 1170 kHz respectively. Boots three and four must bring back each station by touching Band alone. Boot five must restore 1170 AM before any input. Only this final boot uses the extended sweep. The test rejects a manual tuning command during recall, a factory frequency in place of a saved station, a missing receiver command or a stale frame. It validates each QNX6 save when the next launch begins, before that launch can replace the disk. Read `memory_boot` and `expected_khz` in each session's `swift-check.json`.

The selected FM station comes from namespace 5052 in the QNX6 vault. The older marker `PQ-RADIO-RESTORED` specifically reports `radio/LearnMemoryAm.bin`, which can be absent after an early FM-only shutdown. The FM test reads the incoming North American vault directly and requires the vault restore marker, a valid HD mode update, the native station request and matching 0x62 and 0x63 tune commands. If the verbose J9 `CurrentStation` trace is absent, two matching station requests at distinct J5 ticks are required. A conflicting trace fails the test. Both AppKit and guest controls must show 99.7 before the first button or touch.

On AM, the test reads 1170 kHz from the incoming disk and waits for a native selection before any user command. It accepts the chip's initial 1044 band transition and requires the foreground receiver to reach 1170 and stay there. In a Nav restart J9 emitted its availability and HD mode updates but omitted the verbose station line. In this case validation requires availability 2, the valid 0 to 1 HD mode change, the AM learning file, the vault, an unambiguous native request and matching pixels. `audio-preinput.json` records both log lengths and the SHA-256 digests of those prefixes and the guest frame so later tuning cannot substitute for restoration. Older evidence without these measurements still needs the J9 station line.

The five-boot test keeps read-only APFS clones named `checkpoint.qnx6` and `checkpoint.eeprom` in each of the first four session directories. Only the disposable harness does this. To recheck those four pairs and the final saved disk, add `--station-memory "$MEM_NAV" "$MEM_PLUS"` to the report command. Each argument is the evidence root for a complete five-boot sequence. The report validates the saved station against each individual checkpoint, checks the order of DSI requests and Band taps, and compares AppKit frames with the original guest captures. Keep the full evidence roots local for replay. The standalone HTML contains selected frames and measurements, without disk images or absolute paths.

An early Nav shutdown used to save the QNX6 volumes and EEPROM cleanly yet lose the AM selection. The HMI falls back to defaults if PersMaster has not received its first namespace 5052 write. The vault and radio directory can both exist by then. On Nav the late navigation startup fallback and other ASL domain timeouts can postpone that write until around J5 tick 120,000. Plus wrote its first batch near 62,000 in the diagnostic boots.

* [board.dylib](shims/j5_board.c) observes the stock `tsd.mibstd2.persistence.master` argument loads in `dispatch_writeBuffer` at Plus virtual addresses `0x157604` and `0x15760c`. It matches namespace 5052 and the active profile's AM/FM declaration key `0x101000000`. The grouped eMMC item load is at `0x13371c` and the flush result at `0x133b98`. Nav uses the same instructions four bytes earlier. Both address and opcode must match. The observer pairs the result with the stack frame of that item, since two callers can overlap. No firmware code, buffers or counters are written.
* Rapid band changes exposed a race in `tsd.mibstd2.persistence.master`. In a Plus trace, the vault copied 1170 AM at tick 437606, accepted the 88.3 FM write at 437640, then cleared the dirty flag at 437744. Six more flushes left AM on disk. [board.dylib](shims/j5_board.c) now observes the locked namespace 5052 snapshot at `fp-0xf4` and matches the result at `fp-0x8224` on the same stack. A second caller can overlap the first.
* [pqclock.so](shims/guest/pqclock.S) exposes a busy bit from [ts.dylib](shims/gl/bridge.h) to [TechnisatDsi](shims/guest/TechnisatDsi.java) on the paired audio board. ASL waits in 10 ms increments for an active copy or the edge of the five-second flush period, up to 800 ms. It then forwards the original 5011/200 and 5052/0x101000000 writes once, in order. The host supplies no frequency or record contents. Check for `TS-VAULT-CLOCK` and optional `TS-VAULT-WAIT`. Clock errors and timeouts fail the checker. If a write still overlaps an older snapshot, its result cannot certify the latest selection. The read-only QNX6 check below applies.
* [pq_save.h](shims/pq_save.h) disregards the initial station and repeats. Each changed selection invalidates older evidence. A matching write and successful flush must precede a successful follow-up after a quiet 5,000 J5 ticks. The original timer runs every 5,000 ticks. A second write around 4,000 ticks after the first can otherwise fall outside the checkpoint. Duplicate declarations need not produce a second dirty vault.
* ASL can write the final declaration **before** J5 sees `selectStation`. During rapid switching, Nav wrote at tick 164324 and got the selection at 165011. Plus wrote at 161496 and got the selection at 161683. Both active QNX6 copies restored 1170 AM on a new boot. An observer that only waited for a later write ran through the shutdown timeout. If the request has no subsequent write for 10,000 ticks and quit is waiting, [j5.py](j5.py) now checks the actual selection on disk. It requires two matching reads separated by a successful native flush at least 5,000 ticks after the first read. A new write or different request invalidates the proof. The observer cannot acknowledge a failed flush.
* [pq_disk.py](shims/pq_disk.py) reads `/tsd/var/persistence/.persistence.vault` from the latest CRC-checked superblock in the data volume. It rechecks the generation after reading. Namespace 5052 needs the version 1 layout at key 0, the common band plan at `0x1ff000000` and the active station at `0x101000000` in group 6402. The 284-byte `RadioAmFmSettingsSerializer` record gives the active band at byte 18, FM at 60 and AM at 165, all big-endian 32-bit fields in the inflated record. Early in one Nav save the group already contained 1170 AM but the layout was absent. After reboot J9 reported `Invalid data for NS=5052, key=0` and selected 88.3 FM. The reader rejects that intermediate state. It checks the NAR fields only on profiles using the board-supplied NAR coding. The host never edits a declaration.
* [ts.dylib](shims/gl/input.h) leaves the quit command queued while this work is pending. The ordinary guest poll continues running. When the flag clears, it accepts quit and the usual clean QNX6 unmount, reply drain and disk verification still apply. Only deferred quits get a 180-second host deadline instead of 90 seconds. The desktop retains the previous checkpoint on timeout. A delayed quit leaves `pq-radio-saving` and an entry in `calls.log`. Check the `PQ radio save` events in `j5.log` for pending, write, flushed and settled. The read-only recovery path uses quiet and verified. Its backend log gives the first matching read and successful later flush in J5 ticks.
* After unmount the host checks the last changed frequency again. The [checkpoint](shims/audi_disk.py) lets the paired board drain pending watchdog replies before QMP stop. If the sender issued a reply just before pausing, the board resumes i.MX6 for a native acceptance and retries the pause. A mismatch after three attempts fails the save. Neither counter is edited.

#### Saving after ten minutes

On both P0478T variants, PersMaster sets up 5,000 ms and 764,000 ms timers. In the Plus image, the short timer at `0x10de24` checks the cold-reset interval and motor state. The long timer jumps to the flush directly. The cold interval comparison at `0x10f83c` uses 599,999 ms. With no motor-running signal the short timer stopped triggering saves. A Plus run showed the last short flush at J5 tick 615065 and the next flush at 784388, well beyond the usual restart wait. Another run showed a 764-second gap between two successful saves.

On a deferred quit, [ts.dylib](shims/gl/input.h) waits for at least 12,000 ticks without a vault snapshot or timer result. If no copy is active, it asks [manual.sh](shims/guest/manual.sh) to deliver internal request 96 to [TechnisatDsi](shims/guest/TechnisatDsi.java). This request never reaches the key panel. J9 calls `DSIPersistence.flushSQLDatabase()` on the registered OSGi service. Using the ASL proxy on the input thread produced a DSIProxyException. The firmware's original wrapper at Plus `0x10dedc` flushes the eMMC vault and sends `ackFlush`. Nav has the same instructions four bytes earlier. No fake engine state, timer change or host-written station is involved.

The checker pairs each `PQ request DSI flush` in calls.log with `TS-VAULT-FLUSH` on i.MX6 and the original J5 dispatch at `0x11f90c` on Plus or `0x11f908` on Nav. At most four requests are allowed, each separated by 12,000 or more J5 ticks. Dispatch is only a request. The save still requires the native flush, the quiet interval and a matching station in the QNX6 vault after unmount. Use `--extended --band-cycle --sweeps 4` to cover the timer transition, shutdown and restart.

### McASP timing at cold start

The DSP main task (priority 6) posts a semaphore at `0x811d7724` through `0x811efdcc`. AudioMost (priority 12) preempts it and requests the McASP3 clocks at `0x811b4c38`. With immediate register readback, AudioMost skipped the stock sleep at `0x811b4c54`. It reached the task-order routine at `0x81212924` twice before main could program channel 36. Each call masked interrupts and waited 12 million cycles for an uninitialized count at `0x0900449c`. Both calls took the timeout branch at `0x81212a10`.

The [McASP model](shims/j5_dsp_mail.h) implements the distinction between requested and synchronized bits in the DM814x reference manual (SPRUGZ8G, sections 16.2.10.4 and 16.3.8). RGBLCTL and XGBLCTL expose the request immediately. GBLCTL reports active bits after two serial bit clocks plus two peripheral bus clocks. At 48 kHz with two 32-bit slots this takes 397 DSP cycles on McASP3 and 402 on McASP2. Each direction latches independently. Repeated reads at a fixed time cannot shorten the delay.

On the first poll the stock driver yields. Main resumes at `0x811d772c`, sets CCNT to 384 at `0x811b49d2` and enables channel 13 at `0x811b4a60`. The EDMA chain is live when AudioMost checks the count. The guest configures every descriptor and posts the semaphore. The hardware model follows its transfer and reload instructions. Check `j5.log` for `C674x first CH36` with `prior_timeouts=0` and the final `preconfig=0 total=0`. The strict check rejects any early or late timeout, including the original pair.

A paired DSP replay delayed initial instruction issue by 0 through 47 sample periods while the peripheral clock advanced. This covers the 48 sample positions in one millisecond. The same startup snapshot ran once per position with the request visible on the next poll and once with the clock synchronizer. Immediate readback produced exactly two preconfiguration CCNT timeouts at all 48 positions. The synchronized model produced zero at all 48. Every replay reached audio state 10 and recorded interrupts and guest clears. Checking readiness alone would have passed both versions.

### Output buffers and 15 ms waits

A Plus FM → AM stress run logged both AudioAmpOut and AudioOut returning failure from their 15 ms waits. The measured times were 14.22 and 14.24 ms in DSP time. The checker inspects the return code as well as the elapsed time. A timer can expire before the wait spans 15 whole milliseconds. The same session logged two amplifier buffer mismatches. All 52 watchdog responses were accepted, which would have missed this fault in a watchdog-only test.

The P0478T driver reads the EDMA channel 8 link at `0x09004114` at both ends of the amplifier task. At `0x811eb044` it selects which of the two reload sets has a frame count of 96 and clears the other count. The stock counts at `0x09004a5c` and `0x09004a7c` alternated between 0 and 96 on both guests. Loading the cleared set can occur if the task finishes late. Previously the first event on a cleared set returned failure and every later event stopped at the same point.

The [EDMA controller](shims/j5_dsp_mail.h) implements the zero-byte completion for the observed non-null descriptors with zero CCNT, nonzero ACNT and BCNT, and an aligned link. It transfers no sample, observes STATIC, reloads all eight words when requested and uses the original OPT bits for completion and chaining. See TI SPRUGZ8G, sections 8.3.3.4 and 8.3.5.3 and table 8-4. Invalid sets stay rejected. Replaying the two observed descriptors with a late refill serviced 0 of 1,440 events on the earlier controller and all 1,440 on the corrected controller. This is an isolated controller test. It does not show how often a real boot needs a zero-byte transfer.

In a separate DSP replay, both output tasks had finished 40 waits when the active count was 94 and the pending set was empty. Pausing instruction issue for 48 sample periods (1 ms) left the timer and DMA running. Rejecting the zero count caused both waits to fail, with peaks of 14.629 ms for AudioOut and 14.609 ms for AudioAmpOut. Restoring zero-byte completion serviced one such event. Over the next 500 slices both tasks kept running and their peaks were 1.649 and 2.017 ms.

A sweep from 0 through 48 sample periods held the DSP starting state, clock and DMA descriptors fixed. Only the handling of zero CCNT differed. Each case ran for 500 further slices.

| Instruction pause, in sample periods | Cases | Paired output failures when rejecting zero CCNT | Paired output failures with reload | Cases with any amplifier mismatch after the fix |
| --- | ---: | ---: | ---: | ---: |
| 0–25 | 26 | 0 | 0 | 0 |
| 26–46 | 21 | 21 | 0 | 21 |
| 47–48 | 2 | 2 | 0 | 0 |

The 26 shortest tests had identical counters in both models. The other 23 crossed a cleared buffer and used one zero-byte event each with the fix. Misses fell from 23 per output task to zero. The amplifier can still detect a late buffer during a forced stall. The checker rejects that warning independently in a live run. These are isolated timing experiments, separate from the desktop boot totals.

The [controller regression](test_j5.py) exercises the same 94-count boundary, coalesced interrupt, late refill and alternating links over the full 15 ms using synthetic buffers.

Each `C674x audio` record includes a cumulative `dummy` count and `amp_errors` at the beginning and end of processing. The latter count the driver's error paths at `0x811eafc0` and `0x811eb700`. A missing final sample, an amplifier mismatch or either semaphore failure rejects a run even if the other counters look healthy.

### Timing and hardware changes

* [j5_dsp_loop.h](shims/j5_dsp_loop.h) overlaps the decoded SPLOOPD 8 filter stages and SPLOOP 2 bit reductions. Serial execution of the filters delayed audio semaphores. Serial HD bit handling occupied a higher priority task long enough for the FM worker to exceed 200 ms. These paths match instruction encodings, compute from guest registers and buffers and fall back to the ordinary interpreter for unsupported shapes.
* [j5_dsp.h](shims/j5_dsp.h) and [j5_dsp_mail.h](shims/j5_dsp_mail.h) advance TSCL, Timer3 and the 48 kHz sample clock from one DSP cycle count. TSCL reads latch TSCH, avoiding a false heartbeat interval near 4.29 billion milliseconds when the low word wraps. The first execute packet after a 12,500-cycle sample boundary services any outstanding audio events. Previously a busy interpreter slice could delay several samples until the next A8 pass. While streaming, idle catch-up is capped at 50,000 cycles per J5 tick. It stops at the first enabled interrupt from a sample transfer or Timer3. The next pass lets the guest handle it before any further idle time is charged to a new buffer. Short jobs target 19,000 cycles in up to nine slices. After three consecutive busy ticks the budget rises to 50,000 cycles in up to 24 slices until the guest returns idle. This lets HD packing finish before it holds up the mailbox. Masked CCNT polling gets up to 40 slices, bounded near one DSP millisecond. DSP cycles, J5 ticks and host time advance at different rates.
* [j5_board.c](shims/j5_board.c) observes all three stock 15 ms wait returns, channel 36 transfers and AM/FM error actions even when the firmware rate-limits its logs. [imx_pcie.c](shims/imx_pcie.c) observes the original ten-second watchdog timer sets and expiry branch. Host intervals measure pacing. The guest remains responsible for every timer decision and reply.
* The J5 radio trace watches the argument load after `DSIAMFMTunerProxy` accepts the event. On Plus, `selectStation` loads the requested frequency at `0x21cff4`. Nav does this at `0x21d01c`. The frequency scale uses `selectFrequency` at `0x21cc48` or `0x21cc70`. DSI reports kHz for both bands. The radio command on 0x63 uses 10 kHz steps for FM. Compare 88300 to 8830 on FM and 1170 to 1170 on AM. The test requires the request before the matching command and checks the live control pixels separately.
* [j5_uart.h](shims/j5_uart.h) buffers the A8 and M3 UART at 0x48020000 through the newline, 4 KiB capacity or QEMU exit. Printing each byte separately let board diagnostics split a readiness marker and delay J9. An expired startup gate fails the test.
* [j5.py](j5.py) waits for the A8 to claim its IRQ vector, avoids overwriting the vector during synchronous DSP work and reserves startup time from DSP reset. On Nav, J9 waits for AudioMgr. On Plus, it waits for Radio and the foreground tuner's first FM command. Starting earlier could leave the HMI on 88.3 while the receiver stayed on 107.9.
* [j5_radio.h](shims/j5_radio.h) separates FM tune and mute handling from background AM requests. The controller services pending unmasked I²C and GPIO interrupts between ticks. Reusing the FM sleep for every AM request stretched a single 3,000-tick watchdog period to 12.84 host seconds. Background AM now gets its own bus polling window without extending that sleep.
* A rapid series of band changes put Nav in the background AM error handler at `0x49240c`. Another recording caught 770 kHz waiting 105 ticks between Mute_entry and its tuner command. The foreground 1170 AM request arrived inside that interval. [board.dylib](shims/j5_board.c) now follows receiver 0x61 through SetActTokenResponse at `0x477138` on Nav and `0x477070` on Plus. The interrupt loop polls the bus while that work is outstanding. After 65 ticks it allows the A8 up to 3.5 ms of host spacing between timer passes, ending on the response or the original 200-tick deadline. Pending bus interrupts and watchdog traffic retain priority. The checker rejects missing responses, deadlines reached and either native tune error.
* A foreground band change once kept the I²C bus occupied for 88 J5 ticks before the background FM command was sent. A high-priority packing task delayed service further, and the guest took its error branch after 215 ticks. After the first tune, [j5.py](j5.py) also checks outstanding transfers outside the 65-tick scan windows. It checks at most four times between timer edges, at 400 µs during FM and 180 µs otherwise, with no more than two transfers ahead of a ready GPIO. `PQ FM background` and `PQ FM foreground` give the unmodified worker timings from `Mute_entry` through `SetNewQuality`. The checker rejects intervals reaching 200 ticks and observes `SetTuneError` independently.
* [M3 scheduling](shims/j5_m3.h) uses the direct mapping for shared SRAM and the page at `0x41141000`. Dispatching an empty device handler for each read of `0x41141050` spent host time on a polling loop. After reset the two audio-profile M3s use [Thumb block accounting](shims/j5_m3_budget.h) to bound each pass to 10,000 instructions. A block that will not fit resumes from the same PC. This leaves more time for A8 interrupts without skipping guest code. Reset probes keep their original exact instruction counts. A mixed-width loop checked through 100 Unicorn resumes retired the expected 333,306 iterations.
* The [M3 interrupt dispatcher](shims/j5_nvic.h) compares SHPR3, the doorbell and mailbox priorities and BASEPRI. PendSV had priority 0x10 or 0x45 while SysTick, the inter-core interrupt and the mailbox all used 0xff. The lower vector number wins a tie. The audio board can resume immediately after exception return or the SYS/BIOS yield, bounded to four retries in a slice. Only the first pass can schedule a new SysTick. Previously each return cost a full tick and delayed HWINFO and AudioMgr requests. Check `NVIC M0` and `NVIC M1` for the new `resumed` count.
* The [DSP activity check](j5.py) compares the instruction, interrupt, RX, TX and task switch counters at every service report from the last distinct M3 timestamp to shutdown. M3 logs once per 100 ticks. Nav executed two service reports after tick 608700. Each of the five counters advanced, including RX from 30673 to 30676 and TX from 29826 to 29828. The original check treated the repeated timestamp as a stalled counter. The current check still rejects a missing earlier timestamp, a stale report and a stall at either sample.
* The host checker compares J9 process identities in two separate `pidin ar` snapshots. A P0478T J9 row can span three 1024-byte writes. One intact reference is required. The second copy must match the PID and all command bytes, allowing recognized logger records between writes. J9 declaration warnings can span two lines. The checker pairs them only when the namespace matches. It also recognizes the extra line ending when a persistence marker or a timestamped i.MX6 error interrupts that record. The raw console remains unchanged.

### Interrupt and service timing

The timer and tuner interrupts share one A8 interrupt controller. In a failing Nav run the i.MX6 watchdog expired at tick 125902 despite acceptance of all 35 previous replies. The A8 had stopped advancing IRQ 67. The snapshot contained repeated interrupt frames below the kernel stack and MIR2 was `ffffde7d` with timer bit 3 masked. Plus later printed `Shutdown[0,0]` with SP `e57e4f14` below kernel stack base `e57e6000`. Both stacks held the timer entry descriptor `e57ef490` and repeated return addresses `e57fe2cc` and `fe06afb8`. A separate MMIO trace showed the A8 reading IRQ 67 again after the mask write and before the matching unmask. It also showed the same pattern on tuner IRQs 30 and 33.

* [board.dylib](shims/j5_board.c) records each A8 read of `INTCPS_SIR_IRQ` at `0x48200040`. [qtest](j5.py) allows 36 polls of 18 µs for a new matching claim. It lowers the line before clearing SIR. Each subsequent assertion checks the current MIR and waits for the guest's `NEWIRQAGR` at `0x48200048`. The timer ISR reads SIR at `e57fe264`, sets the mask at `e57fe284`, acknowledges at `e57fe288` and clears the mask at `e57fe30c`. An acknowledgement does not unmask a source.
* The controller allows ten short host waits for release. If necessary it polls every 32 µs for up to another 8 ms of host time. [pq_intc.h](shims/pq_intc.h) then retires only the outstanding, already claimed vector using an atomic comparison on the emulated SIR. An unrelated vector cannot be cleared by the late acknowledgement. If the host has stalled with the external line still high, an invalid read yields 64 µs to the I/O thread. There are no writes to QNX code, stack or interrupt handlers.
* A later Nav restart still reported one masked claim out of 179,271. All 37 watchdog replies were accepted, so the watchdog alone would have missed it. The host could read an open mask just before the guest closed it. The native controller now posts a one-shot source number in word 41 of [pq_events.h](shims/pq_events.h). QEMU's interrupt callback on the A8 thread consumes the offer at IRQ entry and checks MIR and the in-service latch again. Only this callback publishes a valid vector. A withdrawn or blocked request presents the spurious value and leaves the device unacknowledged. No guest address or instruction replacement is required for this arbitration.
* The three `PQ INTC` lines distinguish valid claims, spurious reads, extended waits, stale vector retirement and requests blocked at IRQ entry. Any masked claim or reentry before acknowledgement fails verification. `DesktopBoard.stop_for_checkpoint` now stops J5 after pausing i.MX6 and checks for a guest crash, watchdog loss or missing final DSP report **before** replacing the active profile. The old Plus failure saved the disk before the paired shutdown had been checked.
* J5 AudioMgr sends a serialized AudioClient request at `0x25bb00` and reads the first response at `0x25bb74`. The plugin checks the ARM instruction and stack positions at FP − 684 and FP − 672. When a request is outstanding for 32 to 999 J5 ticks, the host leaves 1.55 ms between ordinary interrupt passes. The checker requires a first reply to every request in fewer than 1,000 ticks. A recovered retry fails the test.
* One Nav background tune of 89.9 MHz waited 414 J5 ticks for quality even though the guest reported no tuner interrupt timeout. The controller now follows the actual `Mute_entry` and `SetNewQuality` events for each worker independently, including queueing before the first I²C command and delays after the last transfer. A pending FM request can use the 3.5 ms host spacing until its own 200-tick limit. Once quality has arrived, the rest of the 65-tick I²C window uses 1.2 ms spacing. Bus work and watchdog replies take priority. The original timeouts, timer sources and error actions remain active.

### Reproduce a mask change between request and delivery

The [controller test](scripts/test-pq-intc.py) runs a small ARM loop assembled locally with `arm-none-eabi-as` and `arm-none-eabi-objcopy`. It uses the packaged QEMU and board plugin with blank flash. No vehicle firmware or user profile is needed.

```sh
sandbox-exec -p '(version 1)(allow default)(deny network*)' /opt/homebrew/bin/python3 -B \
  scripts/test-pq-intc.py "$APP" --pairs 1024
```

Each pair posts an offer for an unmasked source. On the first pass the ARM loop masks that source before allowing the IRQ. On the second pass it leaves the source unmasked. The test checks the returned SIR, claim sequence and next offer for eight sources across all three mask registers. The synthetic claim counter starts two counts below wrap to exercise the 24-bit rollover. In the original IRQ 67 comparison, direct host vector writes let through all 100 masked requests. Entry arbitration blocked 1,000 of 1,000 masked requests and delivered 1,000 of 1,000 valid ones. Twelve further runs of the eight-source test passed 12,288 masked and 12,288 unmasked offers with rollover. These are controller tests, separate from the firmware watchdog totals.

### Delayed interrupt release and early Restart

These earlier diagnostic builds used the same firmware as the desktop and predate the additional IRQ entry check. In disposable copies, the host delayed qtest line-down **after** A8 claim 999 and every 4,000 claims thereafter. The mixed schedule used 17 ms when the count modulo 40,000 was 8,999 and 6 ms otherwise. An MMIO observer recorded the last 65,536 INTC and timer events. The host ignored the namespace 5052 dispatch notification during this test so that Restart had to verify the QNX6 record. No guest requests, timers, watchdog counters or disk contents were injected. None of the delay, ring trace or notification suppression is in the desktop build.

Each row combines a cold selection and the following boot. The runs have slightly different durations, so the same delay schedule need not produce the same number of pauses.

| Variant and controller | Host pauses | Valid claims | Spurious reads | Masked / early reentry | Retired after slow wait | Replies |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Nav, first bounded wait, 6 ms | 90 | 355,572 | 577,342 | 0 / 0 | 119 | 76/76 |
| Nav, bounded retry, 6 ms | 89 | 350,073 | 102 | 0 / 0 | 15 | 74/74 |
| Nav, bounded retry, mixed | 89 | 356,657 | 1,291 | 0 / 0 | 27 | 76/76 |
| Plus, bounded retry, mixed | 78 | 308,401 | 1,051 | 0 / 0 | 21 | 59/59 |

The first controller failed the spurious-read check even though watchdog counts matched. The bounded retry with the 64 µs yield passed the six boots in the last three rows. On the mixed schedule, 18 of 167 pauses lasted 17 ms. Across both variants the DSP completed 61,328 waits with no misses, the slowest taking 8.503 DSP ms. There were no CCNT timeouts. Nav and Plus restored 1170 AM and 99.7 FM respectively. The Nav observer first found a complete snapshot at tick 133737 and saw a subsequent flush at 142087. The matching Plus ticks were 82928 and 92575.

### Retest with IRQ entry arbitration

The controller shipped in the local build was retested with the mixed 6 ms and 17 ms release schedule above. The only difference in the disposable diagnostic bundle was the pause code in `Backend/j5.py`. The board plugin, QEMU, firmware and all other files compared equal. This time the native persistence notifications remained enabled.

| Variant | Host pauses | Of which 17 ms | Valid claims | Spurious reads | Masked / early reentry | Retired after slow wait | Accepted replies |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Nav | 88 | 9 | 349,842 | 1,103 | 0 / 0 | 27 | 73/73 |
| Plus | 74 | 8 | 296,254 | 925 | 0 / 0 | 18 | 55/55 |

All 128 watchdog replies arrived. The four boots recorded 59,258 waits, a maximum of 8.482 DSP ms, zero missed deadlines, zero CCNT timeouts and zero radio error actions. The native guests reported 3,564 tuner waits. Nav restored 1170 AM and Plus restored 99.7 FM before input. The diagnostic boots are separate from the desktop totals below.

### Why the scanner can omit 88.3 MHz

Two separate diagnostic boots used an observer in a private copy of the board plugin. It read the selected frequency, the candidate loop and calls that append a station in the stock `action_FMHdSingleSM_ON_DigitalBandScan_Init`. The observer matched the ARM opcodes at Nav addresses `0x488428`, `0x48847c`, `0x4884a4`, `0x4884ec`, `0x488590` and `0x4885a0`. The corresponding Plus instructions are 0xc8 bytes earlier. The desktop plugin now records the first list and the selected station with the same six instruction checks. It records all 102 candidates in Hz, using `+` for an insertion and `-` for a rejection. The checker rejects an uncertain result, missing entry, extra skip, incorrect order or a later dispatch that differs from this list. A single exclusion requires the selected frequency and the last foreground FM command to match at list creation.

| Variant | List started at J5 tick | List complete | First AM request | Candidates | Added |
| --- | ---: | ---: | ---: | ---: | ---: |
| Nav | 63,843 | 63,959 | 65,013 | 102 | 101 |
| Plus | 64,560 | 64,719 | 65,892 | 102 | 101 |

Both selected 88,300,000 Hz. The firmware appended candidates 3 and 5 (88.1 and 88.5 MHz) and skipped candidate 4 (88.3). The touchscreen then requested 540 AM. The foreground receiver was already on AM when the background receiver issued the 88.1 and 88.5 commands. This explains how a genuine scan can omit 88.3 with no adjacent foreground tune. The test still rejects the earlier ambiguous Nav capture because the original session contains no observation of its list. The two diagnostic boots do not count toward desktop acceptance.

The extended checker pairs each FM tune command on 0x61 and 0x63 with its own `SetNewQuality` timing record before the next command on that receiver. The initial 107.9 MHz setup after reset or AM is separate. A 107.9 visit while scanning FM requires a result. A duplicate, an out-of-order result, an unconfirmed final tune or a missing result fails the check. The two receivers may tune concurrently. Elapsed time and ordering use the 32-bit J5 tick counter across wrap.

### AM scan history after Restart

On P0478T Plus, the first AM pass after a restart considered all 119 channels but sent only 72 to the background receiver. J5 Radio read the previous observations from `/tsd/var/radio/LearnMemoryAm.bin` on QNX6. Both boots started at midnight UTC on 1 January 2013. The first saved observation appeared to be just 1,788 ms old. The stock scan discarded 47 observations within its 120-second window.

The [desktop launch shim](shims/technisat.py) samples UTC once when preparing the guest. A background task in `/proc/boot/tsd.lab` waits for Qnet and sets J5 with the stock QNX `on -f J5 /bin/date`. When ClockManagerIMX6 receives its initial value, the task reads the current time from J5 and sets the i.MX6 clock. Each write is conditional on that clock showing the first two minutes of the 2013 fallback. A later clock is left alone. There is no recurring host correction or change to the saved radio records.

Check `shims.json` for the RTC entry and `console.txt` for `PQ-RTC-SET` followed by the boot, i.MX6 and J5 UTC seconds. `PQ-RTC-PRESERVED` means J5 already had a clock. The [desktop checker](scripts/check-pq-desktop.py) requires the two readbacks to agree within two seconds. On a seeded boot both must be within 30 seconds of the supplied UTC. Both logs are checked for a clock jump during a watchdog wait. Waiting for i.MX6 before setting J5 had caused five such warnings on each fresh profile.

For a regression test, use `--extended --band-cycle --hold-fm` on each variant. With 88.3 MHz selected, private diagnostic runs on Nav and Plus each matched 119 AM list entries to 119 driver requests and 119 tuner commands from 530 through 1710 kHz. The release checker still requires full channel coverage.

An experimental McSPI peer on the M3 delivered power-controller clock replies to J5. It also brought up PersMaster before the remote profile was ready. The test unit selected 540 instead of 1170 kHz and stopped renewing its watchdog. That peer is excluded from the desktop board.

### Verified desktop runs

The table records the earlier native-audio endurance baseline, before the additional AM timing and shutdown checks. Each row combines a cold boot and a restart of one P0478T variant with the desktop defaults, using fresh test profiles. Watchdog totals compare the J5 acceptance sequence with replies issued by i.MX6. Wait counts cover AudioOut, AudioAmpOut and AudioMost together. Each sweep is a pair of complete background FM and AM scans. Peak FM time covers only the background worker.

| Test | Variant | J5 ticks | Replies | Sweeps | DSP waits | Peak wait (ms) | Tuner waits | Peak FM (J5 ms) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Overlap | Nav | 614,677 | 195/195 | 2 | 92,508 | 8.552 | 9,956 | 97 |
| Overlap | Plus | 614,186 | 196/196 | 2 | 92,537 | 8.518 | 9,956 | 73 |
| Endurance | Nav | 3,192,254 | 1,054/1,054 | 16 | 498,891 | 8.503 | 14,688 | 128 |
| Endurance | Plus | 3,189,697 | 1,054/1,054 | 16 | 498,587 | 8.528 | 14,688 | 118 |
| Fixed FM | Nav | 658,829 | 209/209 | 2 | 98,918 | 8.508 | 3,460 | 51 |
| Fixed FM | Plus | 642,904 | 203/203 | 2 | 96,683 | 8.460 | 3,460 | 51 |
| **Total** | **Both** | **8,912,547** | **2,911/2,911** | **40** | **1,378,124** | **8.552** | **56,208** | **128** |

The combined report checked 220 live frames against the controls and the recorded image hashes. All six restarts restored 1170 AM before input, including the DSI request, 0x63 tune and screen. All twelve boots loaded the QNX6 marker and startup hook. No session used the J5 startup timeout to launch J9. There were no CCNT timeouts, missed 15 ms waits, amplifier mismatches, AudioClient retries, tune errors, tuner interrupt timeouts or watchdog expirations. The longest interval between i.MX6 watchdog timer sets was 7.161 host seconds.

* The four endurance sessions ran for about 42 host minutes each. Together they completed 32 full FM/AM sweeps and accepted 2,108 of 2,108 replies.
* All four `--hold-fm` sessions kept 88.3 MHz selected through visits to all 101 other frequencies. The test then switched to 1170 AM, checked the receiver and returned to Menu.
* The `--overlap` runs made 32 additional AM → FM → AM round trips. Eighteen had simultaneous foreground and background tuning, nine per variant. The longest intersection lasted 48 J5 ticks.
* Across all tests 5,566 background and 78 foreground FM tunes had matching quality results. The slowest took 128 and 95 J5 ms respectively. Removing, duplicating or misplacing quality records in memory caused all 154 negative controls to fail. The original logs were unchanged.

| DSP task | Waits | Longest wait (DSP ms) | CH36 frames per completed wait after startup |
| --- | ---: | ---: | ---: |
| AudioOut | 648,575 | 1.073 | 48.000 |
| AudioAmpOut | 648,571 | 1.606 | 47.999 |
| AudioMost | 80,978 | 8.552 | 384.005 |

The J5 clock averaged 0.621× real time. The DSP transferred 31,138,250 CH36 frames, equivalent to 648.7 seconds of samples at 48 kHz. The sessions consumed 239.0 host minutes in aggregate, counting concurrent guests separately. The 15 ms deadline measures DSP time. The board runs slower than a physical audio stream.

### Scope of validation

The checks exercise the native sample scheduler, audio IPC, tuning, station persistence and controls. The raw J5 logs still include a `getSwdlMode timeout` in mcproot near second four and duplicate serializer registration messages. In the captured sessions each AudioMgr process subsequently reached ready once and stayed up. The audio timings below the 15 ms limit do not certify the update manager or other vehicle services. The board has no analog signal source or speaker sink. A native launch can still log an initial HWINFO status 42 retry, unavailable audio personalization data or an invalid preset position. On Plus and Nav the AudioMgr constructor initialized the two preset slots to 2 and 1 at `0x1a239c` and `0x1a2484`. The type 6 reader at `0x1a0de4` and `0x1a0dec` loaded zeros from bytes 30 and 31 of the stock 55-byte `/tsd/etc/audio/soundcurves/configuration.bin`. The non-Arkamys branch compared these values at `0x1a0060` and `0x1a0070`. This warning concerns a sound curve and is independent of the radio preset store. Both live J5 images at `0x82019110` contained the standard 1,330-byte VW `soundparams0.bin`. Neither had the additional VW `cabrio0.bin` requested by AudioMgr. The model leaves that read failure visible and supplies no replacement curve. The test does not establish Cabriolet equalization or per-user sound calibration.

## Earlier QNX6 bring-up measurements

These notes describe prior builds, including tests that informed the current defaults.

On Nav an unhandled compact SPKERNEL 2,0 at 0x81184e58 stopped the C674x and audio sends timed out. The interpreter now dispatches it with its parallel store. The regression test in test_j5.py checks the store and loop behavior.

The earlier HMI sometimes remembered a station while the foreground tuner remained on FM. For native tests with an existing 1089 AM checkpoint, use `--factory --native-audio --expect-restored-am 1089`. Check the live Radio screen as well. All desktop checks now reject missed watchdog sequences, including when neither audio nor endurance checks are requested.

Rejected timing trials included a 165-tick scan window with extra mailbox interrupts (Nav missed sequence 11), and synchronizing all idle and busy catch-up to five and two samples respectively (failed sends and additional counter timeouts). These trials ran on private copies of the same profiles.

### Three-volume validation

Both variants passed the two-boot marker and startup counter test. During simultaneous standard and EDMA trials the standard Nav missed two replies and Plus missed one. The standard board now keeps startup spacing until 50000 ticks. Audio retains the 25000-tick transition. The paired standard rerun reached about 69000 ticks per guest and passed the factory and peripheral checks with Nav 21/21 and Plus 20/20 replies. Each had 854 tuner waits without a timeout. Nav's saved UART needed the 11-digit timestamp parser to verify all nine buffers. This shorter rerun did not reproduce the original four-guest load or meet the 300000-tick endurance criterion.

A subsequent clean paired run of the packaged backend exercised SD1, SD2 and USB and repeated Menu → Radio → Menu after 300000 ticks, with both original live session IDs. Direct screenshots showed 88.3 FM while 0x63 last requested 10790. Both saved their profile and vault. The extended peripheral check failed on both because the clean FM-only session did not produce LearnMemoryAm.bin. Radio reported HWINFO status 42 followed by status 5.

| Standard fresh profile | Nav | Plus |
| --- | ---: | ---: |
| M3 ticks | 352636 | 351562 |
| Guest time / wall time | 0.781 | 0.782 |
| Native replies | 110/110 | 110/110 |
| Tuner interrupt timeouts / waits | 0/1250 | 0/1250 |
| FMHdSingle errors | 0 | 0 |

On the previously saved AM profiles both standard screens displayed 1089 AM while the foreground tuner last selected 10790 FM. With native audio, both foreground tuners reached 1089 AM. Only Plus had the expected initial station selection log. Both had 937 tuner waits without an interrupt timeout. Remaining errors in the native run follow.

| Measurement | Nav | Plus |
| --- | ---: | ---: |
| Watchdog accepted / sent | 42/42 | 35/35 |
| CCNT before readiness / additional | 2/0 | 2/0 |
| AudioMost / AudioOut deadline messages | 24/16 | 12/15 |
| FMHdSingle errors | 14 | 12 |

### 1170 AM verification on the three-volume profiles

Booting copies of the two endurance profiles with both audio flags restored the vault. The screen and foreground tuner agreed on 88.3 FM, then 540 AM and finally 1170 AM after touching the scale. Both sessions produced the radio file and saved it, accepting 40/40 Nav and 34/34 Plus watchdog replies. Cold boots with no tuning input restored the vault and radio markers and both the screen and foreground tuner showed 1170 AM. Nav accepted 31/31 replies, Plus 24/24. The strict startup selection log was missing on Plus. Both reported two startup CCNT timeouts with no later increase, and zero timeouts in 937 tuner waits each. Nav reported 36 audio deadline messages and six background FM errors. Plus reported 25 and three respectively. These are still failures in the native audio checks.

## Desktop board

Longer Nav sessions reached an M30 write at PC 0x80408184 to 0x41141084 after roughly 55,900 slices. The M3 memory adapter maps the existing J5 page at 0x41141000 read/write with no execute permission. The mapping shares bytes only and does not model further peripheral behavior.

The live desktop profile pairs the actual i.MX6 HMI with a second network-denied QEMU process running the matching stock J5 loader and QNX main root. J5 controls M30 and M31 via Unicorn and runs the C674x through the board interpreter. Pinned archive members supply the flash and DSP image. There is no heartbeat preload or CPU-root clock manager edit in this mode. Standalone probes below retain their own isolated configuration.

* `board.dylib` and `monitor` provide the missing board peripherals, monitor, M3 scheduling, DSP startup bus model and per-profile EEPROM described below. `imx.dylib` connects PCIe memory and interrupts. The board and HMI share one private session directory. Qtest uses local pipes so QMP can still checkpoint the disk.
* The guest starts devn-tsd-imx6, GNS and Qnet, then runs the unmodified CPU root with `-main=10.200.1.2`. The existing labwait client and graphics plugin hold J9 until the PCIe link, DSIStartup, MCP and MountHMI or MountJxe have completed. The standalone five-second delay let J9 time out before DSI was available.
* The earlier RAM-only i.MX6 startup and GIC adjustments, reduced service configuration, software display, touch, ignition, vehicle and persistence adapters remain. CDA can time out and fall back to normal mode. DeviceInfo is unprovisioned, physical radio I/O can time out and some sound controls remain unavailable. Native CarCom traffic alone does not establish full vehicle functionality. See each session's shims.json.

For a sustained check, let both cores reach at least 24,000 slices in j5.log. Press MENU after the radio appears, inspect live.png, tap a tile, return to MENU and close normally. Run this from the checkout with the completed session folder.

    sandbox-exec -p '(version 1)(allow default)(deny network*)' /opt/homebrew/bin/python3 -B scripts/check-pq-desktop.py "$EVIDENCE"

The check reads summary.json, j5.log, console.txt and j5-status.txt. It requires a captured MENU event, saved QNX6 disk, BAP readiness, native watchdog exchanges, bidirectional CarCom and continued DSP scheduling and mailbox progress. Short sessions can save normally without qualifying. One simultaneous cold Nav run had CarCom traffic and a responsive menu but lacked the BAP ready marker. Keep that run flagged and compare a separate launch.

## Extended Technisat-PQ watchdog check

The P0478T Nav communications queue stalled on event `0x7050014`. The J5 service consumed most of the CPU while repeatedly reading the AES control register at `0x411a1050`. The runtime was waiting for input-ready bit 1. The bootloader uses SRAM DMA, whereas the running OS feeds the peripheral through four data registers. Plus reaches this path later. The previous 24,000-slice test could finish before either variant reported a timeout.

[The J5 register model](shims/j5_aes.h) implements the observed aligned AES-128-CBC transfers through OpenSSL EVP. It reports input readiness after the length is programmed, publishes output once all four words arrive, and advances the handshake after all output words have been read. The board logs the first completed transaction without recording data. This is a host peripheral change. The stock watchdog policy, guest checks, SPI contents, QNX and firmware files are unchanged. The model only covers observed modes. Missing DeviceInfo provisioning and SPI errors remain separate limitations.

The next failure appeared on both variants around 280 guest seconds. The C674x interpreter stopped at `0x8129d114` with compact opcode `0x1f45` and DSP mailbox progress ceased. [The decoder](shims/j5_dsp.h) now handles the B6 form of the existing B5 postincrement byte store. It stores the low byte of B4, then increments the selected pointer on success. The regression in `test_j5.py` checks both pointer choices and adjacent memory. The full test must cross this second failure point and show continued DSP traffic.

A second class of DSP stops hit already-supported SPLOOPW and SPLOOP instructions while the interpreter still owned an earlier loop. An injected IRQ during a counted copy loop reproduced the nested-loop failure in isolation. The interpreter retains the interrupt pending bit until the counted kernel drains, then vectors normally. Polling loops remain interruptible. In a Plus run the DSP stopped on SPLOOPW 14 (0xa683e000 at 0x81279a40) and the guest recorded a DSP watchdog timeout around 169 seconds. The host now saves active polling state on interrupt entry. A delayed branch back to the same task, B15 stack pointer and return PC restores the loop. The emulator stops explicitly on overflow of 32 suspended contexts. The regression test interrupts a polling loop and executes the observed second SPLOOPW before resuming the first. This is a scheduling approximation and does not model hardware context stacking for arbitrary nested loops.

### Desktop EEPROM, radio and timing

The desktop creates a private 65,536-byte SPI image for each Plus and Nav session. [pq_nv.py](shims/pq_nv.py) loads the matching profile’s `desktop.eeprom` alongside `desktop.qnx6`. On clean quit the backend waits for LABFS-CLOSED, allows up to five seconds for an outstanding native watchdog response before pausing the CPUs, checkpoints QNX6, stops the J5 writer and atomically replaces the EEPROM under the same profile lock. The two files commit separately. A forced exit can lose pending writes. Reset deletes both files for the selected profile. An invalid image stops startup so it can be recovered before reset. Keep profile files local.

First boot uses erased bytes except for these P0478T namespace 0x80000008 records. Their CRC-32/MPEG-2 is stored little endian. The descriptors start at offset 0x242990 in the extracted M30 image. Each entry occupies 20 bytes.

| Key | SPI address | Initial data | Evidence |
| --- | --- | --- | --- |
| 1 | 0xc4, 0x99c4, 0xf344 | 1a | Three guest-written copies, checksum bytes 12 b2 93 2d |
| 500 | 0x3bfa | 16 | Independent guest write with a separate record descriptor |
| 300 | 0x44f8 | Four zero bytes | Synthetic neutral value. The LastStateMode load error stopped after this record was provisioned. |

DeviceInfo, HWINFO and ISO-TP records still lack verified data. A zero-filled HWINFO trial did not resolve PersClient status 42. No unit identity, calibration or vehicle credentials are supplied. The eMMC disk image cannot serve as a raw SPI seed. The standalone probe below retains its separate blank-or-explicit-seed behavior.

[The tuner model](shims/j5_radio.h) supplies reset completion at 0x4819c000, 0x4819e000 and 0x4802a000. The stock i2c-omap35xx-j5 unit 1 driver uses IRQ 30 on the first controller. It reads FIFO counts and data, then acknowledges XDR/RDR and ARDY. Unsupported addresses and transfers above 63 bytes receive NACK. The other two controllers only implement reset. J5e.Radio sends PART_INFO to 0x61, 0x62 and 0x63. The driver checks the part bitmap and ROM range at 0x531008–0x531054 in the J5 main binary. The model reports Si4761 A41 ROM 6, maintains per-chip property and frequency state and models tuning completion. It acknowledges opaque eight-byte download records without running tuner microcode. Other unmodeled commands only get ready status. RF reception, seek results, RDS, HD and audio are unavailable. A tune request in j5.log proves native bus traffic. Verify any HMI frequency separately.

### Si476x command completion and desktop pacing

J5e.Radio configures GPIO2 inputs and rising edges at 0x481ac134 and 0x481ac14c, enables mask 0x1c0000 at 0x481ac038 and attaches IRQ 33. Its ISR reads status at 0x481ac030, dispatches one tuner and writes back the status. The emulator queues a completion after three M3 ticks for each command, presents one enabled pin at a time and retains other pending pins across acknowledgements. Three ticks model chip latency. The physical latency has not been measured. The visible pin stays latched until acknowledged, with rotating priority for concurrent completions. The host normally services IRQ 30 first and limits GPIO deferral to two iterations so a stream of bus transfers cannot block an earlier completion.

| I²C address | GPIO2 pin | Status bit |
| --- | ---: | --- |
| 0x63 | 18 | 0x40000 |
| 0x62 | 19 | 0x80000 |
| 0x61 | 20 | 0x100000 |

The two outer addresses have reversed pin order. Assigning 0x63 to pin 20 caused repeated timeouts on both builds even though the ISR cleared that bit. The middle tuner worked in both trials. In the no-IRQ control every observed initial wait failed.

The board plugin observes the stock wait result at 0x52cd1c (Plus) or 0x52cde4 (Nav), and counts the timeout path eight bytes later. The hooks verify ARM instruction words before registration and only increment host counters. Inspect `tuner-status.txt` after closing. GPIO acknowledgements include commands for which the guest does not wait. `omap3_wait` followed by `OMAP3 SPI: XFER Timeout` is a separate McSPI transfer at 0x48030xxx. The McSPI model below handles this path.

The paired desktop runs QEMU TCG without instruction counting. Standalone probes retain their instruction clock. The desktop waits 0.9 ms between ordinary IRQ passes during the first 25,000 ticks with native audio or 50,000 ticks on the earlier board path. A pending reply takes 1.3 ms during startup and 1.2 ms thereafter. The native EDMA startup window reserves 1.55 ms for 10,000 ticks beginning at DSP reset. A normal EDMA pass later uses 0.45 ms. The backend prints the observed M3 tick rate at close. This measures board pacing only.

Use normal desktop quit after the radio screen and menu have both rendered. Before resetting the profile, run the following check from the repository. The extra flag verifies all three part requests, at least one native tune request and a changed 64 KiB checkpoint. It requires nonzero observed tuner waits and GPIO acknowledgements, zero native wait failures, and no known part, ROM or LastStateMode failures. Older evidence without tuner-status.txt lacks these measurements. Inspect `j5.log` for DeviceInfo, HWINFO, ISO-TP and controller timeouts independently.

    sandbox-exec -p '(version 1)(allow default)(deny network*)' /opt/homebrew/bin/python3 -B scripts/check-pq-desktop.py --extended --peripherals "$NAV_EVIDENCE" "$PLUS_EVIDENCE"

To verify reload, retain a local copy of each saved EEPROM. Relaunch the same profile and compare its private temporary file named `eeprom` under the new evidence directory with that copy before the guest makes more writes. Never edit the running guest’s copy.

Use a build containing the new board plugin. Start each profile with networking denied. Press MENU, RADIO and MENU again. Keep the desktop running until `M3-1 slice` in `j5.log` exceeds 330000 (roughly five and a half guest minutes). Repeat the radio/menu interaction near the end, inspect the live frames and quit through the app so the QNX6 checkpoint and summaries are written. Repeat on saved profiles when diagnosing startup differences. Run from the repository root with the two completed evidence paths.

    sandbox-exec -p '(version 1)(allow default)(deny network*)' /opt/homebrew/bin/python3 -B scripts/check-pq-desktop.py --extended "$NAV_EVIDENCE" "$PLUS_EVIDENCE"

The extended check requires the native service and register transfer markers, two-way traffic, matching watchdog totals, sequential replies without gaps over 10000 slices, a recent reply, verified Menu and Tuner interaction and the existing desktop checks. A short run still uses the original command above. Use `test_j5_aes.py` for the SP 800-38A CBC vectors and `test_j5_endurance.py` for negative evidence cases.

### J5 flash reads and FM completion

[McSPI0](shims/j5_spi.h) handles the QNX spi-dm816x.so channel 0 transfer after both M3 releases. The original boot path returned only the latest byte. The driver's ISR at offset 0x183c reads 16 bytes per RX interrupt, acknowledges status by writing ones and handles the end of the transfer separately. XFERLEVEL 0x0aa90f0f requests 2729 bytes. IRQ 65 carries the enabled status bits 0x4 and 0x20000. The final nine bytes remain available after IRQ acknowledgement. Each completed read is logged only once the guest drains RX. This board model covers 8-bit transfers with 16-byte thresholds and the observed FAST_READ opcode. It reads the existing flash image and leaves boot DMA and the M30 EEPROM separate.

Search j5.log for `PQ SPI command=0b000200 bytes=2729`. The stock J5e.Police service can reject the returned data with `authenticity check of root key failed` and retry. Its subsequent generic read failure is distinct from a driver timeout. No authentication check or flash content was changed.

The Si4761 control model returns an emulated valid flag on FM RSQ for a completed tune within 87.50–108.00 MHz. INTACK consumes the completion. This is a simulation assumption for the P0478T FM state machine. An in-band channel does not imply a real station. The peripheral checker now rejects missing completed reads, SPI wait failures and FMHdSingle SetTuneError messages. For a manual check, select Radio, tap the FM scale, compare the displayed MHz with the native 0x62 or 0x63 tune value divided by 100 and then try AM. The background 0x61 scan alone cannot prove manual input.

The C674x emulator tracks occupied delayed-write slots with a bit mask. It retires only occupied slots in ascending slot order, clears the mask on interrupt drain and preserves guest cycle counts. Watchdog replies still originate from the i.MX6 guest and count only at the stock J5 acceptance branch.

### Desktop J5 eMMC persistence

P0478T J5e.PersMaster opens `/net/imx6/tsd/var/persistence/.persistence.vault`. The J5 image also maps `/cpu` to `/net/imx6`. The radio service uses `/cpu/tsd/var/radio/` for learned station data. The previous launcher mounted the profile near HMI startup, after the remote services had started. Creating a late absolute link still produced flush errors.

The desktop overlay in [technisat.py](technisat.py) now mounts the existing per-profile i.MX6 QNX6 disk before Qnet discovery. The stock data mount now holds `/tsd/var/persistence` and `/tsd/var/radio` directly. Legacy import copies these directories from the old profile. Startup hooks keep their usual position before HMI launch. The guest creates its own files. No vault is copied from another unit, and the raw firmware, J5 image, QNX components, timer intervals, watchdog logic and radio driver are unchanged. This maps the services' storage paths. It does not emulate a physical eMMC controller or provision missing factory HWINFO.

To check a new profile, let the radio scan for at least two guest minutes, select FM via Band, tap the scale and switch between Radio and Menu. Close normally and keep the saved disk. Reopen the same profile. Check that the selected band and frequency survive, then repeat the interaction. Run the following against the completed second sessions after 300000 M3 ticks.

    sandbox-exec -p '(version 1)(allow default)(deny network*)' /opt/homebrew/bin/python3 -B scripts/check-pq-desktop.py --extended --require-vault-restore "$NAV_EVIDENCE" "$PLUS_EVIDENCE"

The restore flag includes peripheral checks. It requires a resumed disk and a nonempty vault before Qnet starts. On a first boot use `--peripherals` instead. A pre-existing disk without these files can populate them on the first normal run. Check `console.txt` for `PQ-VAULT-RESTORED` and `PQ-RADIO-RESTORED` at boot, then `PQ-VAULT-PRESENT`, `PQ-RADIO-PRESENT` and `LABFS-CLOSED` at shutdown. The radio markers refer to LearnMemoryAm.bin. The validator rejects flush errors, missing files at shutdown and FM scan errors. It separates complete paired M3 trace lines with matching tick numbers from interleaved UART messages before evaluating them, retaining the original logs.

### PQ HWINFO and audio controls

On the two P0478T desktop profiles, both switches default to 1. Set `MIBLAB_PQ_NATIVE_AUDIO=0` for the prior board path. Set `MIBLAB_PQ_EDMA_IRQ=0` alone to study the native audio path without completion interrupts. This control run is expected to fail the interrupt check. The standalone probes retain their prior defaults. Disabling audio does not clear existing EEPROM or radio data. Use a separate working directory for experiments.

To launch an isolated backend directly, replace the app path below and select `ts-nav` or `ts-plus`.

    export APP="/path/to/MIBLab.app"
    export MIBLAB_DESKTOP_WORK="$(mktemp -d)"
    cd "$APP/Contents/Resources/Backend"
    export MIBLAB_ANGLE="$PWD/../Angle" MIBLAB_PREBUILT="$PWD/../Prebuilt"
    sandbox-exec -p '(version 1)(allow default)(deny network*)' /bin/sh -ec '
        ../Runtime/bin/python3 -B -E -S -c "from miblab import check_network; check_network()"
        exec ../Runtime/bin/python3 -B -E -S -u desktop.py ts-nav
    '

Use the same work directory for the restart. Use manual_input.py with the evidence path to send radio, tap, menu and quit. Wait for the saved QNX6 message before restarting.

* The M30 descriptor at file offset 0x242990 + 5 × 20 identifies namespace 0x80000001 key 4. The host provisions VW NAR bytes 00 00 01 02 plus little-endian CRC-32/MPEG-2 at 0x80, 0x9980 and 0xf300. All three slots must be erased. These values correspond to the brand and market fields decoded by AudioMgr. This is a synthetic board description. DeviceInfo can still report invalid data. No VIN, keys or component-protection state are supplied.
* The main root and M30 read GPIO 0x48422138. The host sets 0x1402 for Nav and 0x0a22 for Plus based on AudioMgr variant table entries 10 and 5. Bit 5 mirrors bit 9. Without the board identity, AudioMgr failed the nonempty brand assertion. Main root reads DATAIN bits 4 through 0 separately at 0x116268. With zero there, J5e.Radio logged an unsupported hardware revision. Its 6110-0500 PQ Std branch at 0x13d69c tests mask 0xf3ffc. Revision 2 is the lowest supported value that selects the existing AM/FM I²C1 and DAB I²C2 routing. It is a synthetic revision. DAB reception remains unmodeled.
* The generated cpu.lab keeps the stock J5e.AudioMgr proxy as the dependency of dsi.audio. The local proxy is iMX6.AudioMgr on Nav and iMX6.audio on Plus. The source cpu.conf stays intact.
* The board plugin models the observed I2C unit 0 register transfers at 0x4819e000 on IRQ 31 for addresses 0x18, 0x19 and 0x68 through 0x6a. Codec software reset clears register state. The six-bit FIFO count needs another transmit interrupt after each 63 bytes of long writes. This covers the 96 and 126 byte transfers. There is no physical audio output.
* The host delay with native audio and completion interrupts is 450 microseconds after startup outside scan windows and pending replies. The control without completion interrupts uses 150 microseconds after 65,000 ticks.

Run the following checks from the checkout after selecting FM and AM, closing normally and restarting with the same profile. Change 1287 to the station under test. Capture live.png before closing and after restart. The last foreground command check cannot establish what the display shows.

    sandbox-exec -p '(version 1)(allow default)(deny network*)' /opt/homebrew/bin/python3 -B scripts/check-pq-desktop.py --native-audio --radio-cycle --expect-am 1287 "$FIRST"
    sandbox-exec -p '(version 1)(allow default)(deny network*)' /opt/homebrew/bin/python3 -B scripts/check-pq-desktop.py --native-audio --require-vault-restore --expect-am 1287 "$RESTART"

#### Native DSP audio on P0478T Nav and Plus

The native audio switch also enables a host-side C674x peripheral model. Use the matching board plugin and backend from the same build. Each experiment uses a copy of a profile. Keep its EEPROM and QNX6 image together for the restart. Check the last foreground 0x63 tune against the selected AM frequency on both boots. A saved screen label or a background 0x61 tune alone is insufficient.

* [j5_dsp.h](shims/j5_dsp.h) decodes the compact L2 immediate in the masked startup loop as an L2 operation. Replaying the immediate on every iteration cleared the accumulator. The interpreter also fetches the guest's local L2 code and handles the observed packet, loop, branch, multiply and conversion operations. Floating-point reciprocal estimates are approximate.
* The DSP writes 1, 2 and 10 at 0x87f20000. The logger records these guest stores with their PCs. The A8 reads this byte at 0x155fe8 and compares it with 10. A one-shot bus exception discards a zero-byte store to address 24 at 0x81185048 before binding the object. It logs the discard and leaves the rest of the null page unmapped.
* [j5_dsp_mail.h](shims/j5_dsp_mail.h) models the observed GPIO, PLL lock, McASP status and EDMA PaRAM accesses. CH13 chains through 37, 39 and 36. CH10 feeds 38. CH8, 11, 14, 15, 51, 56 and 57 also advance. Only the observed audio buffer ranges accept DMA writes. Receive ports supply silence and transmit ports discard samples. The model covers the observed audio paths only. It produces no audible playback.
* At 0x81212a06 the DSP polls CCNT. The check at 0x81212748 allows ten frames of skew. Advancing all counters once per millisecond allowed 48 frames of skew, and repeated resets exhausted the task stack. Each frame now takes 12,500 emulated cycles. Repeated reads at a fixed time have no effect.
* The strict desktop check requires the three stores in order, the first successful eight-byte load at 0x81188a38, increases in both final EDMA counters and consecutive native watchdog acceptances. It rejects CCNT timeouts, failed AudioMgr sends and Radio audio-interface timeouts. The mailbox counters include traffic from other services. The host never writes the DSP ready state, posts an acknowledgement or forces a watchdog response.

#### EDMA completion and DSP load timing

Both interrupt banks are active in ordinary desktop sessions. See the audio controls above for isolated control runs.

* At 0x81188898 the compact doubleword load has a packet header delay. The next instruction at 0x8118889a previously copied stale A6 into A17 before writeback. The interpreter now schedules the load delay so the access at 0x81188a38 can use the guest buffer. The regression replays the same pair with and without the header bit and checks both destination registers of the consumer. No pointer is supplied by the host.
* The guest registers 0x811b1b60 at 0x811b2d80 and selects event 20 on INT6. Region 1 tracks both banks of completion codes. PaRAM interrupt bits determine intermediate and final events. IESR and IECR control enables, reads of 0x09002268 and 0x0900226c leave pending bits intact and ICR clears the selected bits. IEVAL can signal an enabled pending completion again. CH8 consumes two requests per frame.
* CH51 is enabled in both EER and IER on the sampled Plus board. Its linked descriptors at 0xe40 and 0xe60 read 32 words from 0x4a1b1000 per burst and request 12 bursts per 1,536-byte buffer. The shim assumes one such burst per 32 audio frames. Writes stay in the range from 0x8135b880 up to, but excluding, 0x8135c480.
* Busy instructions and bounded idle catch-up now advance the same sample clock. Earlier separate clock floors let the semaphore clock outrun EDMA. See the current scheduling limits under [Timing and hardware changes](#timing-and-hardware-changes).
* The service line in j5.log counts EDMA event signals and guest writes that cleared at least one pending bit. Multiple completions can share one clear. These counters cannot establish that a particular AudioMgr command succeeded. Check both processors for watchdog failures and check the last foreground tune on each boot.

#### Historical P0478T verification notes

On isolated copies of restored Nav and Plus profiles, both guests progressed through states 1, 2 and 10 and loaded eight bytes from 0x81b659e8 at PC 0x81188a38. That address is an observation from these boots. The emulator does not select or substitute it.

The no-interrupt control accepted 38/38 native responses on Nav and 39/39 on Plus. Both had CCNT timeouts. Some interrupt runs had no CCNT timeouts. Nav logged three on another boot. DSP service lines showed repeated RX and TX values as EDMA clears continued increasing. In a local Plus snapshot tskAudioOut at 0x81b53c50 sometimes retired over a million instructions between task switches. Inspect the scheduling of audio and mailbox work together. A task switch count alone cannot establish that the mailbox is serviced.

A timing experiment that paused the i.MX6 with QMP had gaps in watchdog acceptance and is excluded from the backend. A separate run with early radio input accepted 42/44 on Nav and 52/52 on Plus. The control and experimental runs all used the firmware's original watchdog comparisons. These observations prompted further input and timing tests.

With input after 72,000 ticks and the original timer pacing, Nav accepted 44/44 replies and Plus 43/43. Both saved QNX4. Both screens showed 1287 AM, yet both foreground receivers remained on 10790 FM. When earlier input reproduced gaps, a test with 450 microseconds between ordinary J5 IRQ passes after boot accepted 42/42 on each variant. This pacing applies only when EDMA and native audio are enabled. The existing delay for a pending native reply still takes precedence.

In a Plus snapshot, the task control blocks had names at offset 0x44 and priorities at offset 8. tskAudioOut (13) and tskAudioAmpOut (14) run above tskMailboxServer (9), tskQueuedMsgSender (8) and tskMsgReceiver (6). Across 3,000 replay ticks the first two ran repeatedly and the mailbox server did not run. Limiting the silent source to idle execution and CCNT polling let the mailbox server run four times and the queued sender 17 times in the same replay. This is a host model of backpressure. It leaves guest priorities and scheduling decisions intact. The replay supplies no new A8 requests. Only live two-way traffic and actual tuner commands can establish whether this helps the receiver.

The first live test of this pacing exposed INTDPU at 0x8118864c on both variants. The interpreter converts unsigned A3 into a double in A5:A4. The regression checks 0xffffffff as 4294967295.0.

#### Paired run with backpressure and INTDPU

Restored two isolated P0478T profiles, selected Radio and used the manual scale to request 1287 AM. The guest logs recorded both touches. Both QNX4 images and EEPROMs saved on shutdown. The normal desktop and restored-vault checks passed. The strict audio and AM checks failed on both.

| Observation | Nav | Plus |
| --- | ---: | ---: |
| J5 ticks | 98,853 | 99,252 |
| J5 speed relative to real time | 0.605× | 0.611× |
| Native watchdog replies accepted | 30/30 | 30/30 |
| EDMA signals / guest clears at last sample | 2,858 / 2,858 | 2,895 / 2,890 |
| DSP mailbox RX / TX at last sample | 1,009 / 1,006 | 1,080 / 1,071 |
| AudioMgr failed sends | 0 | 0 |
| CCNT timeouts | 5 | 5 |
| Last foreground tune | 107.9 FM | 107.9 FM |

Both AudioMgr processes reached readiness. Both screens showed 1287 AM. The audio tasks reported semaphore waits exceeding 15 ms and Si476x handler 2 logged `waitForInitAudioInterfaceComplete TIMEOUT`. Neither receiver issued the corresponding AM tune. The profile save confirms filesystem persistence only. Recheck the foreground receiver before and after restart once the audio interface initializes. No native acknowledgement or watchdog reply was synthesized.

A separate overlay trial bound dsi.tuner to the stock iMX6.ProxyTuner proxy for J5e.Radio on both variants. DSIAMFMTuner and DSIRadioData still missed the profile-ready deadline, the radio still timed out, and the foreground tune was unchanged. That dependency change is excluded. Investigate the AudioOut and AudioMost semaphore deadlines and the task-order reset at CCNT synchronization before drawing conclusions from the DSI profile errors.

During shutdown of the proxy trial, Plus stopped at 0x811b314c and logged a DSP watchdog timeout and invalid i.MX responses. In that snapshot the guest wrote 0x1803 to McASP control offset 0x1008 at 0x0a1a9008. After this write it read 0x0900025c at 0x811b2f3c and set bit 29 in EDMA DRAEH3. Both words now use the shared register backing. Replaying 3,000 service ticks from the fault reached state 10 with continuing EDMA clears. Register readback does not implement the entire stream or prove recovery of the other processors.

#### Follow-up with the late stream registers

The longer run used the standard emulation overlay without the experimental ProxyTuner dependency. Both boards loaded eight bytes from 0x81b659e8 and reached AudioMgr readiness. No failed AudioMgr sends or DSP interpreter stops were logged. All 33 Nav and 32 Plus i.MX6 replies were accepted in sequence. Both saved QNX4 and EEPROM. The stricter end-of-run check still flagged unchanged mailbox counts between the two final samples, even though the guest was executing and clearing interrupts.

| P0478T | EDMA signals / clears | DSP RX / TX | Last foreground AM commands | Approximate J5 tick |
| --- | ---: | ---: | --- | ---: |
| Nav | 3,150 / 3,150 | 1,132 / 1,124 | 1044 kHz | 106,200 |
| Plus | 3,092 / 3,092 | 1,000 / 993 | 1044 then 1290 kHz | 98,800 then 99,900 |

Both started on 107.9 FM. Plus needed an explicit Band → AM selection after the first radio input opened FM. The test requested 1287 kHz from the scale. The receiver commands are recorded directly from the firmware's I2C writes. The host does not round them. Five CCNT timeouts on each board, semaphore deadline misses and the Radio interface timeout remain. Observe beyond 110,000 ticks before concluding that the receiver stayed on FM.

On restart the cloned QNX4 and EEPROM files compared byte for byte with the saved pairs before shutdown wrote any new state. The guests logged PQ-VAULT-RESTORED and PQ-RADIO-RESTORED. Radio was opened at about 104,000 ticks without tuning input. Nav displayed 1287 AM and Plus displayed 88.3 FM. Both foreground receivers stayed on 107.9 FM through shutdown after 125,000 ticks. Both accepted 39/39 watchdog responses and had zero failed AudioMgr sends. The final mailbox sample stalled on Nav. Frequency retention remains unverified at the receiver.

#### DSP task synchronization and AM tests

The timing experiment requires both `MIBLAB_PQ_NATIVE_AUDIO=1` and `MIBLAB_PQ_EDMA_IRQ=1`. It changes only the host board model. A full millisecond of synthetic time can advance a 48 kHz source by 48 samples while the guest is trying to align a 36-frame transfer. The new busy limit of 60,000 cycles at 600 MHz is empirical. Timer3 and TSCL can fall behind J5 under load. The model preserves pending load latencies, firmware priorities and native watchdog handling.

* The P0478T timeout branch at 0x81212a10 follows a PaRAM read. The board reports the first timeout on each observed channel and accumulates `ccnt_timeouts` on the DSP service line. Use that total even if the guest suppresses repeated messages. The strict checker still fails on any timeout.
* In a local replay starting during stream setup, AudioMost waited on 0x0900449c with interrupts masked. Both 20 ms waits ended before the first write of 384 to channel 36 at PC 0x811b49d2 and the enable of channel 13 at 0x811b4a60. The chain runs from 13 through 37 and 39 to 36. The emulator leaves the unconfigured channel alone.
* The AM initialization routine needs indexed STH at 0x813d3146 and correct classification of the parallel S1 ADD at 0x813d31b4 during SPMASK. A local replay from 0x813d3144 reached the return address after 4,279 instructions.
* A separate audio loop uses SPKERNEL 3,0 at 0x811858b2 with a parallel store. SPMASK must leave the S1 shift active on subsequent passes. Compact SHL encodes shifts of 16 and 8 as 0 and 7. A three-sample replay wrote 0x00010000, 0x00020000 and 0x00030000 in order.

* At 0x813d7b08 and 0x813d7b9a the bit-packing routine requires compact register SUB and SHL. A local replay of 0x813d7ae0 tested widths 1 through 32 at starting offsets 0 through 32. All 1,056 results matched the expected pair of words, including preservation of unrelated bits. The replay used a nonzero starting pattern and a masked test value.
* The native audio checker reports a null pointer in SatPresetModel from console.txt separately from an AudioMgr startup failure on J5. Check both logs whenever the Radio screen stalls.

For a repeatable AM check use 1170 kHz, which lies on both the 9 and 10 kHz grids. At 800 × 480 open Radio, select Band → AM, open Tune and tap near (449, 440). Wait for the foreground 0x63 command to settle. Close normally, copy the saved profile to the restart work directory and open Radio without tuning. Compare the live screen and the last foreground receiver command on both boots. Use `--expect-am 1170` on each evidence directory. A 1134 display with a 1130 receiver was also observed. The host leaves the requested frequencies unchanged.

During a baseline run, direct tracing found 601 channel 57 timeout branches on Nav and 598 on Plus over about 117,000 and 116,000 J5 ticks. In a paired timing trial of about 120,000 ticks per unit, only the two channel 36 waits remained on each. Both foreground receivers reached 1170 AM, both profiles saved, and both boards accepted all 37 watchdog responses. Restarting copies of those profiles restored the radio files but left both receivers at 107.9 FM. Nav stalled in SatPresetModel and Plus displayed 88.3 FM. Neither J5 logged AudioMgr readiness during that restart.

##### Paired run after the XOR fix

Both HMI captures showed 1170 AM. The J5 foreground receivers at 0x63 issued 10790 FM, 1044 AM and then 1170 AM. Both audio managers reached readiness. The DSPs continued servicing EDMA and mailbox messages after tuning and both units saved QNX4 and EEPROM. The strict checks failed on two startup CCNT timeouts per DSP, semaphore waits over 15 ms and FM HD tuning errors. No tuner IRQ wait timed out in 937 waits per variant.

| Measurement | Nav | Plus |
| --- | ---: | ---: |
| J5 ticks | 125,998 | 128,085 |
| Relative speed | 0.647× | 0.646× |
| Native watchdog replies accepted | 39/39 | 40/40 |
| EDMA signals / guest clears at last sample | 2,028 / 2,027 | 2,042 / 2,041 |
| CCNT timeouts at last sample | 2 | 2 |

The same board library then booted byte-identical copies of both saved QNX4 images and EEPROMs. Both guests logged PQ-VAULT-RESTORED and PQ-RADIO-RESTORED and reached AudioMgr readiness. Opening Radio without tuning displayed 1170 AM on both screens. Each 0x63 trace contained only the initial 10790 FM command through shutdown. Nav ran for 122,228 ticks and accepted 38/38 watchdog responses. Plus ran for 118,500 ticks and accepted 37/37. Both still had two channel 36 timeouts. No subsequent counter timeout was observed.

The i.MX6 persistence logs show DSIAMFMTuner and DSIRadioData missing the profile-ready deadline at 29.91 s on Nav and 27.59 s on Plus. Trace the radio profile notification and subsequent tune request across i.MX6 and J5 next. This observation does not prove which service failed to issue or deliver it. The host does not inject a saved station or an acknowledgement.

##### Native station restoration on P0478T

With a live J5, the J9 persistence proxy forwards AM/FM namespace 5052 to PersMaster and lets its reply stand. Previously it also sent INVALID_KEY for the same request. Standalone runs retain the missing-key fallback. In this earlier EDMA session the host waited for J5e.AudioMgr.ready on Nav and J5e.Radio.ready on Plus after the normal DSI, MCP, link and mount checks. A missing marker releases the extra gate after 65 host seconds and prints a warning. Waiting for Radio alone on Nav sometimes delivered the HD mode update before the radio screen initialized. Waiting for AudioMgr on Plus produced a SatPresetModel initialization failure in a trial.

Both units resumed 1170 AM, selected it in the stock HD mode callback and issued the foreground 0x63 tune before the Radio key. Nav accepted 36/36 watchdog replies and Plus 29/29. On separate copies we selected 1089 AM using Tune at (310, 440) and the scale near (408, 440), then closed the guests normally. Both resumed 1089 AM on screen and at 0x63 without manual tuning. The host supplies neither a frequency nor a watchdog response.

| 1089 AM restart | Nav | Plus |
| --- | ---: | ---: |
| Native watchdog accepted / sent | 35/35 | 28/28 |
| EDMA signals / clears at last sample | 1824/1824 | 1523/1523 |
| CCNT timeouts before AudioMgr readiness / later increase | 2/0 | 2/0 |
| AudioMost / AudioOut deadline misses | 24/24 | 19/18 |
| FMHdSingle tune errors | 10 | 4 |

Two additional experiments stayed out of the build. Suppressing background RSQ and RDS status edges on 0x61 still left FMHdSingle errors. Removing busy-task catch-up and limiting idle catch-up to 12,500 cycles triggered the DSP watchdog on both guests.

To repeat, close normally after tuning, restart with the same profile and open Radio without touching the scale. Save the live frame and check each run directory after shutdown.

```sh
python3 scripts/check-pq-desktop.py --native-audio --expect-restored-am 1089 "$NAV_RUN" "$PLUS_RUN"
```

This requires a resumed filesystem, vault and radio markers, a matching stock selection before the first logged key and a matching last foreground command. It deliberately fails if early selection evidence is missing even when the receiver later tunes correctly. Background scan errors, missed semaphore deadlines and CCNT timeouts still fail the full check.

The EDMA host loop checks pending unmasked IRQ 30 and 33 up to four extra times at 400 µs intervals during the 65-tick FM tune window. This gives the A8 scan worker time for RSQ and RDS transfers. Both 1170 runs had zero tuner wait timeouts across 937 waits each, but FMHdSingle still reported errors.

In a startup trace the initialization task posts semaphore 0x81ad30c0 via 0x811efdcc. AudioMost preempts it and calls 0x81212924 twice from 0x811ee770 and 0x811ee780. PaRAM CCNT at 0x0900449c is still zero. Channel 36 setup at 0x811b49d2 and channel 13 enable at 0x811b4a60 follow the waits. There is no programmed transfer to complete at those first two deadlines. Forcing a completion would conceal the ordering issue. Raising the interpreter budget and accelerating the silent source caused late timeouts or missed watchdog traffic in trials. Those changes remain excluded.

#### Earlier runs without completion interrupts

During the initial paired test with an unconditional extra masked slice, the Nav watchdog accepted 42/42 responses. Plus missed sequence 37 and accepted 40/41. Both live interfaces showed 1287 AM. The foreground receivers had switched from 10790 FM to 1044 AM by shutdown. Both copies saved QNX4 and displayed 1287 AM on restart before manual tuning. This is evidence for HMI label retention only. The revised scheduler limits extra execution to ticks that actually read EDMA counters.

After restarting these profiles, both accepted 37/37 native watchdog replies. The foreground receiver in each case still reported 10790 FM at shutdown. Retesting requires reading the receiver log, even when the HMI label matches.

With extra DSP slices restricted to actual counter reads, Nav and Plus completed about 152,000 J5 ticks each. Both reached state 10 and AudioMgr readiness, had sustained DSP traffic, and accepted native watchdog sequences 1 through 48 without a gap. Both logged failed sends starting with message IDs 16 and 14 and a Radio audio-interface initialization timeout. Nav had two CCNT timeout lines and Plus had three. Plus also logged an AudioMgr application watchdog timeout. The final foreground tune was 1044 AM on both while both HMIs showed 1287 AM. The strict audio and frequency checks remain red. This configuration was superseded by the [desktop defaults](#native-audio-and-radio).

#### Earlier HWINFO-only test

The paired debug build had the same enabled audio behavior before adding the off-switch guard on the unit 0 bus. Both boards completed six removable-media operations, the QNX4 checkpoint and a second boot. Initial HWINFO retries with status 42 cleared and both logged Audio Manager started and J5e.AudioMgr.ready. The strict checks still fail. The first run had no background FM sweep during the observation window. Component protection appeared during exploratory boots and remains intact.

| Profile | Initial rate | J5 replies accepted | Tuner IRQ timeouts | Failed audio sends | Display after restart |
| --- | ---: | ---: | ---: | ---: | --- |
| Nav | 0.780× | 50/50 | 0/547 | 41 | 88.3 FM, then 540 after selecting AM |
| Plus | 0.781× | 50/50 | 0/547 | 45 | 1287 AM |

The initial runs lasted about 203 seconds each. The shorter pacing trial did not demonstrate a speedup over the longer Radio baseline. Both showed the previous FM frequency in AM units during switching. Both issued 1044 AM on 0x63. A later tap at (502, 440) showed 1287 on both displays without a corresponding foreground command before shutdown.

The audio event handler exceeded its application watchdog on Plus and on both restart runs. The Radio handlers reported waitForInitAudioInterfaceComplete TIMEOUT. An instrumented Plus run showed the C674x writing 1 at 0x87f20000 and the A8 reading 1. The AudioMgr startup path at 0x155fe8 checks for 10. Native mailbox traffic alone does not establish successful DSP audio initialization. No ready flag, watchdog acceptance or frequency is injected.

Both restarts read the earlier radio files and accepted 32/32 native replies. The only 0x63 command logged during either restart was 10790 FM. Plus restored the 1287 label only. Nav failed to unmount /mnt/persist on the second shutdown with Resource busy, so the previous good profile remained on disk. Experimental labfs/close.sh now allows five one-second retries of the normal unmount. It never forces an unmount or reruns shutdown hooks. A sixth failed attempt emits LABFS-FAILED and prevents checkpointing.

A further paired restart from the same checkpoints with the final guard and bounded close passed both ordinary desktop checks. Nav accepted 33/33 and Plus 32/32. Both saved QNX4, with one retry on Plus. A 30-second sample after 65,000 ticks measured 0.809× and 0.812×. Whole-session rates including startup were 0.762× and 0.760×. Neither board passed the native audio or 1287 AM command check. This test used the earlier HWINFO-only path.

### PQ Radio paired validation

The P0478T Nav and Plus desktop boards share the following changes. The firmware and QNX files match the PQ Vault build. These are host emulation settings. There are no new guest service overrides or user patches.

* In [j5_radio.h](shims/j5_radio.h), the emulated Si476x foreground tuners at 0x62 and 0x63 still return their status over I2C. In the observed normal reception mode (property 0 set to 0x0404), reading RSQ or RDS with no pending tune no longer creates another GPIO2 ready edge. This models a poll with no new data. The trace showed repeated 0x32 and 0x35 reads while the foreground tuner was active. Applying the same rule across the whole command set had disrupted initialization. This narrower rule leaves setup, background tuner 0x61 and existing pending edges alone.
* [j5.py](j5.py) reads the latest FM request tick from [pq_events.h](shims/pq_events.h) word 23. For up to 65 guest ticks after an FM tune, the host allows 3.5 ms between passes when both the I2C and GPIO lines are idle. This gives J5e.Radio CPU time to process overlapping foreground and background requests. A second tune renews the window. The ordinary delay after 65,000 ticks drops from 180 to 160 microseconds. Startup before 25,000 ticks and pending watchdog exchanges keep their previous pacing. A 130 microsecond trial starting at 25,000 ticks lost sequence 13 on Plus. No guest timer, watchdog comparison or acceptance counter was changed.

The local signed app ran the two boards concurrently from separate clones of the PQ Vault profiles. Each run included six removable media changes, repeated Menu and Radio presses, touchscreen FM selection, AM band selection, manual AM tuning and a normal disk checkpoint.

| Board | Ticks | Wall seconds | Rate | Watchdog accepted | 0x61 FM requests logged | FMHdSingle errors | Tuner timeouts |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Nav | 320528 | 402.353 | 0.797× | 104/104 | 121 | 0 | 0/1324 |
| Plus | 319826 | 401.241 | 0.797× | 104/104 | 120 | 0 | 0/1324 |

The log counts changes of frequency. These results cover one extended run per board. Scheduling remains host dependent. The earlier PQ Vault runs below had three and two scan errors at 0.741×. This model covers the tuner control path without RF reception, RDS content or audio.

To repeat the radio check, restore a saved profile and let the background sweep start. In Radio select Band and FM, tap Tune at (310, 430), then tap (481, 440) on Nav or (403, 440) on Plus. Check for 101.1 or 97.9 MHz on the display and requests for 10110 or 9790 on both 0x62 and 0x63. Return to the presets screen, switch to AM, open Tune and tap (389, 440). Check for a new 0x63 AM request in j5.log. Keep the session open for the extended check described above. Close normally and run the following command from the checkout.

    sandbox-exec -p '(version 1)(allow default)(deny network*)' /opt/homebrew/bin/python3 -B scripts/check-pq-desktop.py --extended --require-vault-restore --radio-cycle "$EVIDENCE"

The optional radio check requires at least two different background FM requests, matching foreground FM commands and a subsequent in-band AM command on 0x63. It also runs the existing peripheral checks. Review the live frames separately. The command checks ordering and does not enforce a latency limit.

**AM limitation.** The Radio button initially produced 101100 AM or 97900 AM. Both displays later showed 1040 AM while only 0x61 had started scanning AM. The 0x63 commands arrived after an additional manual selection at about 285,000 ticks. A separate attempt to start the stock J5e.AudioMgr encountered missing HWINFO (namespace 2147483649, key 4) and an empty brand assertion on Nav. That experimental startup configuration was discarded. The role of AudioMgr in the delay remains unconfirmed.

In the shorter follow-up, start on the FM presets screen, press Radio once to select AM, wait three seconds, tap Tune, wait two seconds and tap (389, 440). Both screens showed 1044 AM three seconds after that tap. Sampling j5.log about every 120 ms from the Radio request gave the following timings.

| Board | First 0x63 command for 1044 | Following 0x63 command for 1040 |
| --- | ---: | ---: |
| Nav | 16.97 s | 18.31 s |
| Plus | 16.01 s | 17.12 s |

At 25 seconds after the tap both screens showed 1040 AM, matching the later command. Both shorter runs passed the radio check with 51/51 replies, zero FM scan errors and zero timeouts in 928 tuner waits each. Both sessions still logged AMHdSingle HDMode Undefined. The manual path starts foreground tuning more predictably in these trials. Automatic band switching and retention of the selected AM frequency remain unresolved. The app never injects a station selection on behalf of the user.

### PQ Vault paired validation

Both P0478T variants booted from isolated copies of the previously saved test disks. They performed SD and USB hotplug, repeated Menu and Radio input, FM selection and an AM transition, then shut down normally. Both recorded the four vault and radio markers. Each saved disk had a 130919-byte LearnMemoryAm.bin and a 65697-byte LearnMemoryFm.bin. The vault sizes were 3878 bytes on Nav and 3307 bytes on Plus.

| Variant | Guest ticks | Wall seconds | Rate | Native replies | eMMC flush errors | Tuner interrupt timeouts | FMHdSingle errors |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Nav | 319027 | 430.439 | 0.741× | 104/104 | 0 | 0/1324 | 3 |
| Plus | 319037 | 430.334 | 0.741× | 104/104 | 0 | 0/1324 | 2 |

The extended peripheral check still fails on FMHdSingle scan errors. The HMI restored 101.1 FM on Nav and 97.9 FM on Plus and both native tuners subsequently requested the corresponding values. The switch back to AM temporarily displayed the FM value with the AM label before the native tune arrived. The post-run matcher now recognizes these two observed FM screen variants on restored profiles. Other frequencies may still require manual frame inspection. The original reports are retained.

The earlier PQ SPI baseline was 0.698× in the same paired workflow. Host load and profile state affect these measurements. The local build keeps the original CPU scheduling, tuner signaling and watchdog logic. Alternative M3 accounting, timer pacing, interrupt priority and tuner interrupt mask trials did not improve speed and scan reliability together. Reducing GPIO notifications in particular increased scan errors despite clean native interrupt waits. The model does not emulate RF reception.

### Earlier PQ SPI local test build

This signed test build uses 0.18 ms steady pacing and 1.2 ms while a watchdog reply is outstanding. Both P0478T variants ran concurrently with cloned profiles, six SD/USB changes, Menu and Radio key cycles, FM touchscreen selection, AM display and normal shutdown. Both passed the extended watchdog checks. Only Plus passed the stricter peripheral check.

| Unit | Ticks / host seconds | Rate | Accepted | SPI timeouts | FM scan errors | Display / chip request |
| --- | --- | --- | --- | --- | --- | --- |
| Nav | 319253 / 457.679 | 0.698× | 103/103 | 0 | 2 | 101.1 MHz / 10110 |
| Plus | 319497 / 457.612 | 0.698× | 103/103 | 0 | 0 | 97.9 MHz / 9790 |

Each guest drained four 2729-byte reads, logged four root-key authenticity failures and recorded zero interrupt timeouts across 1250 tuner waits. Nav logged FMHdSingle errors near ticks 192600 and 278100 while 0x61 scanned. Both variants still report PersMaster eMMC flush errors. Several scan errors occurred close to these bursts, but causation is unresolved. The earlier CDA startup timeout also remains. Manual tuning is a separate observation from automated scanning.

The previous paired run was faster at 0.780× and 0.787×. A DSP-only comparison with 6559647 instructions per trial reduced median CPU time from 0.1409 to 0.1195 seconds across three samples with matching final PC and RAM checksum. This improvement did not carry through to the complete board. A trial with a 64-tick FM service window reached 0.680× on both units with two Nav and one Plus scan errors. Adding UART batching and burst pacing reached 0.687× and 0.691× with three Nav errors and none on Plus. Neither trial is enabled. A separate aggressive timing probe skipped watchdog sequence 11 and was discarded.

### Earlier tuner interrupt and pacing validation

The signed local PQ Tuner build ran both P0478T variants simultaneously in the network-denied sandbox, starting from the saved test profiles. Both passed the extended peripheral check after live SD and USB changes, FM touch input, AM selection, repeated Menu and Radio keys and clean quit. The firmware matched the local release byte for byte.

| Variant | M3 ticks | Wall seconds | Rate | Watchdog accepted | INT timeouts / waits | GPIO acknowledgements |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Nav | 320376 | 410.842 | 0.780× | 104/104 | 0/925 | 9097 |
| Plus | 320702 | 407.270 | 0.787× | 104/104 | 0/925 | 8584 |

For a repeat, start the native desktop profiles and use the same FM touch coordinates as in the earlier validation below. Around 96000 ticks the live screens matched the requests to both 0x62 and 0x63 at 101.1 MHz on Nav and 97.9 MHz on Plus. Press Radio again while on FM to switch bands. Both screens showed 540 AM, and the background tuner at 0x61 began AM scanning. Inspect the saved frames and compare against the native bus log. Use the extended command above after normal quit.

The accelerated startup trial had one Nav satellite preset initialization exception and a stuck radio screen. The final build retains conservative startup pacing and passed on both saved profiles. Earlier cold-profile trials also had intermittent process-list or frame evidence failures. The measured rate is specific to this host and workload. Separate OMAP SPI wait errors (Nav 4, Plus 2) and FMHdSingle SetTuneError events (Nav 6, Plus 5) remain in the final logs. The interrupt counters measure command delivery only. They do not establish RF lock or audio output.

### Previous desktop peripheral validation

The signed local backend passed fresh profile checks with 13/13 native replies per unit. Both resumed runs started with an exact copy of the corresponding saved SPI file and passed the extended and peripheral checks together. The shared firmware package matched the previous local bundle byte for byte. Each run used SD1, SD2, writable USB, repeated radio/menu keys and a manual touch on the FM scale.

| Variant | M3 ticks | Wall seconds | Accepted replies | SPI writes | HMI / native FM |
| --- | ---: | ---: | ---: | ---: | --- |
| Nav | 317318 | 550.377 | 103/103 | 61 | 101.1 MHz / 10110 |
| Plus | 317443 | 550.284 | 103/103 | 31 | 97.9 MHz / 9790 |

Both boards averaged 0.577× real time. In the 800 by 480 display, open Radio, tap Tune at (310, 430), then tap (481, 440) for Nav or (403, 440) for Plus. At about 280000 ticks both 0x62 and 0x63 received the matching FM requests. Earlier trials with 95.2, 96.8 and 100.0 MHz on the display produced requests 0.1 MHz higher. The model logs the requested frequency without adjusting it. In the final runs the Si476x send/receive failures cleared, but OMAP wait timeouts remained (four Nav, three Plus). Guest writes changed 2018 bytes relative to fresh defaults per variant, all within checksummed records. These tests cover the control path only.

### Earlier fixed-delay validation results

The network-denied signed desktop backend ran both variants together. Each received six Radio/Menu cycles, live media changes and a clean quit. The runs used temporary profiles. A second pair resumed saved QNX4 profiles.

| Profile | M3-1 slices | Accepted replies | Resumed run |
| --- | ---: | ---: | ---: |
| Nav | 384900 | 126/126 | 33/33 |
| Plus | 383300 | 125/125 | 33/33 |

Both sustained sessions passed the extended checker. Both resumed sessions passed the standard checker. The 375000-slice interaction occurred about 11.5 host minutes after the input test began. This covers about six guest minutes of runtime. Longer sessions remain unverified.

The checker preserves the original summary and logs. If a timestamped HMI message interrupts the initial process listing, it can verify the earlier PID and full command against an intact final row. It also handles messages between 1024-byte writes. It prints a notice on recovery. The sustained Plus run needed this for MIBMain, and resumed Nav needed it for MIBMain and CPU root.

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

The frame collector shares the serial console with J9. On Nav a startup-domain exception followed the last hex digit of a full 128-byte BMP row on the same line. [The collector](technisat.py) now separates that suffix only when the next line starts a VW Java stack trace. It still requires a complete zlib stream, its checksum, a valid bitmap layout and the closing marker. A replay across 288 local consoles preserved the hashes of all 1,744 previously decoded images and recovered two missing Screen buffers. This host check leaves the console unchanged.

The [ts-banner patch](patches/ts-banner.json) changes one launcher message before the RAM-only startup wrapper is added. The cycle checks its output and the original, patched and reset image digests. A customization which intentionally changes the checked menu or FM regions requires reviewing its frames and providing corresponding test expectations.

## Limitations of the earlier standalone runs

The [desktop board](#desktop-board) pairs the HMI with a live J5. These earlier measurements used short standalone guest runs. Driverless loopback, an empty virtual J5 database and simulated service readiness let the stock interface start. Clock channels and the power packet from J5 remain absent. CPU root logs a CDA timeout and enters normal mode. Profiles and diagnosis reads fall back to defaults. Absent radio, audio, file browser and vehicle backends can still report timeouts or handled exceptions. The FM presets page demonstrates rendering and input only. Navigation maps, real tuning, audio, vehicle I/O and general J5 persistence have not been validated. The PQ vehicle computer requests `0200000000/CarImages/Car/Bordcomputer/Car.png`, absent from P0478T. Interactive boots use [car_images.py](shims/car_images.py) to append 34 missing default vehicle entries from the matching local Delphi P0867D package to the guest skin0 image map and MCF container. Compressed pixels are copied intact. Original TechniSat IDs take priority. This includes the Golf on the driving data page, visible at the bottom left above the road. Other vehicle data still needs sensors. With no local Delphi package a disposable boot retains the stock incomplete skin and prints a warning. No images are stored in the repository.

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

The [EEPROM model](shims/j5_eeprom.h) handles M30 McSPI transactions on channel 2. The stock guest toggles 0x481a415c and uses TX/RX at 0x481a4160/164. At 0x80447ac6 it transmits command 03, two address bytes and dummy bytes. Reads from 0x0092, 0x9992 and 0xf312 previously saw a fixed zero. Commands 06, 02 and 05 enable writes, program data and poll status. The model commits on deselect and completes writes immediately. Page wrap, write latency and block protection are unmodeled. Desktop initialization is described above.

The standalone probe defaults to 65536 erased bytes per variant. The launcher copies seeds into private temporary files. Snapshots include guest writes even on a watchdog failure. Use a new destination each time. Keep the resulting unit data outside the repository and local to this machine.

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
