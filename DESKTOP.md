# MIBLab on macOS

Open MIBLab.app in your Applications folder. The Apple silicon build includes QEMU ARM, Python, 7-Zip, ANGLE, SwiftShader and precompiled guest shims. It runs the backend under macOS network denial and checks the block before loading firmware. The 1.5.0 release includes four read-only firmware archives under Contents/Resources/Firmware. The installed app does not use Downloads.

| System | Archive |
|---|---|
| VW Technisat-PQ Plus or Nav | MST2_US_VW_PQ_P0478T_3G0919360JP.7z |
| VW Delphi Plus or Nav | MST2_US_VW_P0867D_MU0867.7z |
| VW Harman MU1126 | MHI2_US_VWG13_P3659_2 MU1126.7z |
| Audi Harman | MHI2_US_AUG22_K3347_MU1439 (A4-A5-Q5-Q7).7z |

TechniSat also uses the Delphi package for QNX4 removable media, legacy import and vehicle artwork. The Audi archive identifies its release as K3345. Cached, hash-checked components are reused on subsequent launches. Other firmware trains need separate backend support.

## Installing the compiled release

Download `Extract-MIBLab.sh` and the three parts `MIBLab-1.5.0-arm64.tar.part-aa`, `.part-ab` and `.part-ac` from the [1.5.0 release](https://github.com/tehfalcon-vw/MIBLab/releases/tag/v1.5.0). Save them in the same empty directory and keep the original names. Allow 5 GB for extraction in addition to the downloads. From Terminal in that directory, run

    bash Extract-MIBLab.sh

The script checks all three SHA-256 digests, extracts the bundle, verifies its Developer ID signature and runs a Gatekeeper assessment. Drag the resulting MIBLab.app to Applications. The full release includes the four firmware archives and Apple's notarization ticket. Keep the bundle intact. Re-signing it or changing its contents can invalidate the notarization.

The hardened runtime requires an absolute path for QEMU's plugin. All three launchers resolve the temporary session directory before passing the signed plugin to QEMU.

## Technisat-PQ native board

Starting with 1.5.0, native audio processing is enabled by default for both Technisat-PQ variants. Quit any earlier instance before upgrading. The app reuses the profiles in `~/.miblab-desktop/work`. Back up that folder before testing a different release or resetting a profile. The [test runner](TECHNISAT.md#native-audio-and-radio) uses private disposable profiles.

Select VW Technisat-PQ and choose Plus or Nav as usual. Each launch now pairs the HMI guest with its matching J5, both M3 cores and the C674x. Allow extra time for Qnet and the stock services to start. Restart rebuilds the emulated board and resumes the [QNX6 profile](TECHNISAT.md#qnx6-system-overlay) and its saved EEPROM. Reset still clears the desktop profile.

New and reset P0478T profiles use the North American FM and AM scales. Existing profiles retain their band plan so the firmware does not clear saved stations during an upgrade. Explicit **FM tuner region** and **AM tuner region** values in Long Coding take priority. A deliberate region change can clear saved frequencies. See [how the default is selected](TECHNISAT.md#which-band-plan-applies).

If you restart or close just after changing stations, the app shows **Waiting for the radio to save your station**. Leave it open. The first Nav save can take around two minutes while the firmware finishes starting its services. Rapid band changes can also require another guest flush while the app verifies the saved band and frequency. After ten minutes, the stock persistence service can stop its frequent saves. When necessary, closing or restarting asks that service to finish writing. If the pending save exceeds three minutes, the previous checkpoint stays in place. See [restart verification](TECHNISAT.md#restart-while-tuning).

Use **… → Show session files** for the J5 console and final traffic counters. See [verification and remaining hardware adapters](TECHNISAT.md#desktop-board). The original standalone CLI profile remains available for comparison.

Native AudioMgr and DSP completion interrupts start automatically on these two profiles. The emulated tuner and DSP run with silent sample ports. There is no host speaker output. The checker verifies channel 36 transfers, amplifier buffer alternation, all three 15 ms waits, foreground and background tuning, and native watchdog replies. Add `--overlap` to the extended band-cycle test to trigger concurrent tunes using the touchscreen. Use `--hold-fm` to stay on 88.3 FM during background scanning. See the [radio test and timing notes](TECHNISAT.md#native-audio-and-radio).

For comparison, quit the app and start the installed build with the earlier board path. An ordinary relaunch restores the defaults. This switch leaves saved EEPROM and radio state in place.

```sh
MIBLAB_PQ_NATIVE_AUDIO=0 "/Applications/MIBLab.app/Contents/MacOS/MIBLab"
```

## Sessions and media

Choose a radio, choose Plus or Nav where available, then click Boot. Allow several minutes on a first boot. Click and drag on the display. Audi also uses the arrow, OK and Back buttons. The top left arrow saves and returns to system selection. Closing the app waits for the VM to save.

* **Restart** shuts down QNX, waits for the profile checkpoint, then reopens the same profile.
* **Reset** asks for confirmation and deletes that variant’s desktop disk, settings and diagnostic overrides. It detaches media and boots fresh. Original firmware, installation sources, other variants, CLI profiles and historical logs remain intact.
* **… → Install apps or startup scripts** accepts the same trusted directory layout as [the CLI](RUNBOOK.md#vw-vehicle-settings-and-persistent-storage). Installation runs once. Startup scripts run on future boots until removed. Test with patches/audi-counter.
* **SD1**, **SD2** and **USB** accept a mounted package folder, archive or readable image. Choose **Inspect or mount…** to preview a package without interrupting the current session. **Close** leaves the VM and existing media unchanged. **Mount** and **Eject** update the running VM. Wait for the toolbar to finish the change before disconnecting a device. Eject a writable disk or whole device before replacing it. The normal option supplies a read-only inventory to [native SWDL](SWDL.md). The separate entire-device option also exposes the contents of an eligible external partition or raw image to QEMU with source writes disabled. Filesystem support depends on the guest. No native hotplug or installation is provided. Eject in the app before removing a drive. If the volume fails, eject it in the toolbar before retrying.

## Diagnostic settings

**Long coding** and **Adaptations** open a shared editor. Switch among Long coding, Adaptations and Vehicle menus without losing pending edits. Search by name, OEM identifier where available, or location such as “byte 11”. The list reports the requested value. Choose a row to inspect its default and bit range. The switches, dropdowns, stepper and highlighted bits edit the same hex record. You can paste the whole record. Leading zeroes matter.

**Changed** filters the current record to fields differing from the lab default. **Revert field**, **Restore this record** and **Restore all defaults** stage edits. **Apply and restart** commits all pending records to this variant. **Cancel** discards drafts. Use Restore all defaults after invalid coding to keep apps and other settings. A failed startup permits recovery after the boot timeout.

| Firmware | Long coding | Adaptations | Vehicle menu flags |
|---|---:|---:|---:|
| [TechniSat](desktop/ts.json) | 114 | 80 | 290 |
| [Delphi](desktop/delphi.json) | 114 | 80 | 290 |
| [VW Harman](desktop/vw.json) | 114 | 105 | 290 |
| [Audi Harman](desktop/audi.json) | 105 | 77 | 280 |

Counts are labeled controls, including individual bytes of some multi-byte fields. Labels come from the corresponding J9 coding, adaptation and CarFuncAdap definitions. A field can depend on a vehicle ECU, service, equipment, skin or feature flag. The firmware can mask values. Raw hex input validates length and syntax only. The editor does not program a real vehicle. Audi uses the 52-byte ANP record. The VW profiles use the supplied 50-byte adaptation layout. The optional extended Harman layout is outside this build.

The guest reads separate 25-byte coding, 50/52-byte adaptation and 60-byte menu records under /labmedia. Delphi responds to OEM diagnosis reads in DiagnosticBridge. TechniSat supplies missing persistence callbacks in TechnisatDsi. VW Harman initializes the diagnosis cache in MmxStartup. VW coding uses namespace 28180695 key 1, adaptations use namespace 28442848 keys 100 and 101. AudiStartup fills CodingImpl, the ANP reader and CarFuncAdapImpl in memory because the RCC is absent. The existing comfort shim couples Audi’s wiper display flag to the Driver’s seat row.

## Writable media

Select **SD1**, **SD2** or **USB → Mount writable QNX4 disk…**. Choose a directory on the mounted volume. A local folder works for testing. Each slot uses its own 16 MiB disk named `MIBLab-sd1.qnx4`, `MIBLab-sd2.qnx4` or `MIBLab-usb.qnx4`. The same directory and slot can carry a disk between firmware families. Guest programs see **/mnt/sd1**, **/mnt/sd2** and **/mnt/usb** when mounted. Mount before boot if a startup script needs the disk immediately. Files live inside the disk. Other files on the host volume are outside it.

To check both directions, mount a disk on USB and install a trusted directory containing this `startup.d/test.sh` on a disposable profile.

```sh
if test -d /mnt/usb; then
    if test -f /mnt/usb/check; then echo READ-USB; fi
    echo lab > /mnt/usb/check || exit 1
    echo WRITE-USB
fi
```

Restart, then look for READ-USB and WRITE-USB in the second session's console.txt. During a session, close guest files, choose **Eject** in MIBLab and wait until the slot clears before ejecting in Finder. The launch log reports **Saved removable** per slot and **Saved QNX4** at completion. The bridge uses devb-ram above the profile disk, syncs and unmounts, then reads the isolated card range directly on live eject or through QMP at shutdown. Each disk is validated and replaced separately. If saving fails after unmount, keep the recovery file named in the alert. A crash before checkpoint can lose new writes. Leave the small lock files in place. Keep enough space for a temporary copy. Reset detaches these disks and preserves their contents.

Use **Inspect or mount…** for SWDL inspection. The QNX4 disk is independent of the package inventory. Whole mounted FAT/exFAT partitions remain protected against concurrent guest writes. Use the toolbar to insert and eject media. Physical insertion in macOS does not select a volume automatically. There is no update installation or automatic import of host files into the QNX4 disk.

## Writing ODIS datasets

1. Boot a unit. Choose **Load Dataset → Write ODIS XML…** and select the 5F XML. Review the byte count, requested locales and storage-only records. Select **Write and restart** to commit. This affects only this VM variant.
2. Look at the actual menu after startup. The three US locales are en_US, es_MX and fr_CA. The firmware can reject a visible list containing incompatible entries. It does not treat fr_FR as fr_CA or en_GB as en_US. Existing HMI preferences may also take precedence.
3. Use **… → Show session files**. Inspect odis.json for the requested addresses and the guest paths. On VW look in console.txt for LAB-LANGUAGES, LAB-FURTHER or MIBLAB-LANGUAGES and the language strategy. On Audi look for AUDI-ODIS-READY, AUDI-LANGUAGES, AUDI-FURTHER and Fw.Language.Manager. Receipt of bytes does not guarantee acceptance.
4. Use **Load Dataset → Remove dataset…** to remove all 5F parameter overrides on this variant. Reset also removes those records. Coding, adaptations and datasets are independent.

The local 5F store merges records by hexadecimal START_ADDRESS. The importer accepts UTF-8 XML containing PARAMETER_DATA for DIAGNOSTIC_ADDRESS 0x005F with comma-separated hexadecimal bytes. It preserves payloads, discards login metadata and refuses malformed or overlapping ranges. Limits are 8 MiB XML, 1 MiB payload and 128 blocks. A later import replaces only matching start addresses. This is a lab memory overlay. It never connects to an external ECU.

The bridge exposes each block at /labmedia/odis/ followed by a zero-padded six-digit lowercase hexadecimal address. It delivers 0x000280 (22 bytes, language defaults) and 0x002D00 (389 bytes, visible list) to the native services using namespace 52166966 keys 202 and 201. On VW these pass through the diagnosis provider or the missing persistence callback. AudiStartup forwards other DSI storage calls while responding to those two reads. All remaining records, including 0x003000 audio parameters, are stored and accessible to guest apps. The lab has no DSP model that applies that tuning. See the [MIB2 address reference](https://mibwiki.latealways.dev/General%20information/Parameterization%20Study).

## CAN input

Use **Connect Can-Bus** in the status bar before boot or during a session. The switch takes effect without rebooting. Turn it off before unplugging. The lab listens on a single recognized [CANable 2](https://github.com/normaldotcom/canable2-fw) USB serial device (16d0:117e) on an isolated bench. The [RH-02 PRO vendor](https://jhoinrch.net/index.php?a=index&aid=125&c=View&m=home) lists CANable SLCAN firmware. Other firmware revisions or USB identifiers may not match. Check the actual adapter for M1 silent mode support. Hardware operation has not been verified.

The bridge tries 500, 100, 125 and 250 kbit/s in silent mode and stays at the first rate with a valid frame. It reports RX activity and translates selected [PQ steering-wheel codes](https://www.scribd.com/document/980131229/BAP-reverse-engineering-volkswagen-PQ-Electronics-Notes) on 0x5C1 into the existing key panel. Supported inputs include previous/next, phone, back, mute and voice depending on wheel variant and firmware. Volume and conflicting button codes are omitted. Only mapped inputs reach QNX. The switch does not provide raw CAN, bus transmission or programming of a physical unit.

## Vehicle controller checks

These are specific bench behaviors. Other label entries still go through the original diagnosis services and may need additional ECUs, application logic, licensing or a different skin. The editor's changed value alone does not establish an HMI change.

1. On VW, under Vehicle menus enable **Mirrors · Menu display** and **Wipers · Menu display**. Apply and restart. Wait for VW-COMFORT-READY in the guest log, open CAR → Settings or Setup → Mirrors and wipers, then change Fold in when locking. Restart and verify the checkmark. The shared VwComfort shim waits for HsmTargetCarMirror and HsmTargetCarWipers, publishes view options and answers five DSICarComfort setters. TechniSat and Delphi require menu flags. VW Harman keeps both groups available when no menu override is supplied. An explicit menu record supplies both enable bits.
2. Set long coding byte 3 to Japan (6) and adaptation byte 14 to USA (3) as an independent clock test. Compare with North America (2) and None (0). Look at CAR → Time and date on VW or Vehicle → Date & time on Audi. The test intentionally combines independent settings. Audi supplies ClockConfig and ClockViewOptions to its settings application. Existing Audi date and time preferences take precedence. The simulated clock does not calculate calendar transitions.
3. VW uses DelphiVehicle on all three trains. It updates the six unit enums on target 5607 and the ASL time, date and summer-time model values because the unit target ignores clock notifications. The bench presets for Japan (6), Australia (8) and North America (2) use separate saved choices. Other codes retain the original lab unit profile. VW also publishes the WLAN equipment flag when both coding byte 24 bit 3 and adaptation byte 16 enable it. The VM has no network access. The SD availability flags describe attached bench disks and do not implement media playback.
4. Check the actual page after each restart. Use Restore all defaults to remove the diagnostic overrides. Use Reset on a disposable profile to remove preferences as well.

## Evidence and rebuilding

Use **… → Show session files** to inspect live.png, diagnostic-overrides.json when present, swdl.json, shims.json and the completed console.txt. The desktop workspace lives at ~/.miblab-desktop. Local caches and past evidence can take several GB. CLI workspaces remain independent. Delphi logs MIBLAB-…-RESPONSE, VW Harman and TechniSat log LAB-…-APPLIED, and Audi logs AUDI-CODING, AUDI-ADAPTATION and AUDI-MENU. Confirm the intended behavior on screen as well as in logs.

To rebuild with the [local build tools](RUNBOOK.md#local-setup), put the four archives named above in Downloads or set `MIBLAB_ARCHIVES` to their folder at build time. Install the [J5 build dependencies](TECHNISAT.md#j5-cortex-a8-and-m3-boot-probe), including Unicorn, ARM binutils and libcrypto. The app bundles the resulting plugins and dependencies. Choose a new destination outside synced folders.

    ./desktop/build.sh "$HOME/Applications/MIBLab-local.app"

The build checks runtime dependencies, verifies the signed executables, compiles guest artifacts, tests each labeled field for reversible editing and ad-hoc signs the app. This ad-hoc build is for local testing.

### Signing and packaging a release

Start from a new, private directory named by `OUT`. Build the app there and use your Developer ID Application identity and an existing notarytool Keychain profile. The notarize step sends the full app, including the four bundled archives, to Apple. Run it only with permission to submit those files.

```sh
mkdir -p "$HOME/.miblab-desktop"
OUT=$(mktemp -d "$HOME/.miblab-desktop/release.XXXXXXXX")
./desktop/build.sh "$OUT/MIBLab.app"
MIBLAB_IDENTITY="Developer ID Application: Your Name (TEAMID)" bash desktop/distribute.sh sign "$OUT"
MIBLAB_NOTARY_PROFILE="your-keychain-profile" bash desktop/distribute.sh notarize "$OUT"
bash desktop/distribute.sh package "$OUT"
```

The [distribution script](desktop/distribute.sh) signs each bundled host executable and library with hardened runtime, grants JIT only to QEMU, signs the app and verifies the seal. After Apple accepts the submission, it staples the ticket and checks Gatekeeper. The packaging step writes the three parts, an extractor with embedded SHA-256 digests and a separate checksum file under `$OUT/upload`. Test extraction in an empty directory and launch the extracted build against disposable profiles. Keep session files, logs, work directories and personal disk images out of the release.

For a trusted release, run the [offline checker](scripts/check-release.py) from the matching source tag with the input archive folder as the second argument. Repeat on the extracted app. This rechecks signatures, JIT permissions, the native arm64 tools and all four firmware hashes. It starts the bundled Python, QEMU version command and 7-Zip with a system-only search path. Use `--adhoc` for a local test build with an ad-hoc signature.

```sh
/usr/bin/sandbox-exec -p '(version 1)(allow default)(deny network*)' \
    /opt/homebrew/bin/python3 -B scripts/check-release.py "$OUT/MIBLab.app" "${MIBLAB_ARCHIVES:-$HOME/Downloads}"
```

## Display and QEMU performance

The app follows the QEMU host plugin’s complete RGBA files at up to 60 polls per second. It skips old frames and uses the framebuffer dimensions for mouse input, including on Retina displays. The PNG screenshot can trail the display. To check a click, open the session files and look for a `touch x y x y` record in `calls.log` and a subsequent menu change.

The four graphics plugins cache OpenGL function addresses and reuse transfer buffers on the single emulated CPU. In live mode the Delphi and Harman plugins limit memory callbacks to the startup, serial, clock and display paths observed on the bundled builds. Recheck those paths before changing firmware revisions. The app restricts instruction traces to boot evidence pages on Delphi and Harman and omits the unused Technisat-PQ trace. Use the command-line diagnostic boots for full tracing. Firmware, QNX binaries and guest timing are unchanged by these host optimizations.

### Version 1.3

The Harman desktop builds request Metal through ANGLE and fall back to SwiftShader if context creation fails. The host batches scanline writes. Inspect the renderer line in calls.log. Both backends share the same input path. QEMU still translates ARM instructions, and the HMI may wait on simulated vehicle services. Timing tests showed variable response times across menus.

The original 1.3 standalone configuration simulated the missing J5 heartbeat. See [Technisat-PQ](TECHNISAT.md#j5-heartbeat) for the validation procedure.
