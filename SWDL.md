# SWDL package inspection

In the desktop app, select **SD1**, **SD2** or **USB → Inspect or mount…**. Select the ZIP directly. Inspection reads the archive index and manifest locally. A failed inspection leaves the current VM running. Close the report to keep the current media, or choose **Mount** to publish the inventory to the running guest. **Eject** removes the slot without restarting. On a detail page, return to the source list to see the current choices. You can also mount before booting. A ZIP preview supplies metadata only and cannot install or run a toolbox.

Manifest file references are resolved relative to their component directory within the package index. Parent references may reach the directory containing metainfo2.txt. References outside that root and unsafe archive entry paths are rejected.

Launch from the repository root. Supply the mounted package folder, an archive, or a readable filesystem image. Shell paths with spaces need quotes.

    ./scripts/lab boot plus --window --sd1 "/Volumes/MIBSD"
    ./scripts/lab technisat-hmi nav --window --usb "/Volumes/UPDATE"
    ./scripts/lab harman mmx --window --sd1 "/Volumes/MIBSD" --usb "/Volumes/UPDATE"
    ./scripts/lab harman audi --window --sd2 "$HOME/Downloads/MHI2_US_AUG22_K3347_MU1439 (A4-A5-Q5-Q7).7z"

## Native screens

The original HMI handles selection and navigation. Start with **Service** after the normal menu appears. No GEM setup is required.

* On Delphi, TechniSat and VW Harman choose **Software update/versions → Update**. Choose the enabled **USB device** or **SD card**, then tap the release to inspect **Select device**. Unavailable slots stay gray. VW firmware may combine SD slots under one label. Use SD1 for a single VW card.
* On Audi choose **Engineering → Update** with OK. Select a source with the arrows and OK. Wait through **Reading version description** and **Loading meta info**. Choose **Standard** or **User defined** to see the component list.

Stop at the list and use Back. **N/A** and **[?]** mean the adapter has no installed vehicle inventory. The release comes from the manifest and can differ from the archive name. The adapter provides no consistency verdict, installation or update progress. Use the JSON report below to inspect file versions and lengths.

VW may display **Starting software update** until the original workshop service starts. Nav variants can take several minutes while waiting for navigation startup. If a late startup event returns you to Service mode, reselect **Software update/versions**. Look for `PREVIEW-READY` in the guest serial log, then `PREVIEW-REQUEST setMedium` (3 USB, 4 SD1, 5 SD2), `setRelease` and `getDevices`. Save live.png at each step for visual evidence. See [terminal controls](RUNBOOK.md#service-and-green-engineering-menus).

[The adapter](shims/guest/SwdlPreview.java) reads a compact startup inventory from /labmedia/native, then refreshes from /tmp/labmedia.native on desktop media changes. It supplies the missing selection, device information, progress and logging interfaces to the VW workshop target or Audi SwdlDSIManager. It only answers inspection requests and has no downstream updater. VW reports availability through property 1698. Delphi and TechniSat with media use a five-second domain timeout for unanswered startup requests. Audi starts the original SWDL bundles and initializes unknown model 392 to idle. See shims.json for the per-run record.

## Optional GEM viewer

Use [the GEM controls](RUNBOOK.md#service-and-green-engineering-menus) and select **swdl_lab** from the main list. Enable **User defined SWDL** and open **sd1**, **sd2** or **usb**. The release and file-size summary are always visible. Manual mode adds component counts and issues. On VW, tap near the top or bottom to highlight an item, then hold the center for at least half a second. On Audi use the arrows and OK.

The normal profile saves the choice on clean shutdown. Use `--fresh` for a volatile test. The optional GEM page and /labmedia files retain their startup snapshot. Use the native SWDL screen for live source changes. The standalone command line still accepts boot-time slots.

## What the viewer reads

The [media reader](shims/swdl.py) selects one release per slot from metainfo2.txt, using the matching Delphi Plus or Nav subtree. Select a narrower directory if the volume contains multiple packages. Source paths and lengths are compared against named file records. Harman filter suffixes describe conditions and are excluded from paths. Conditional variants are inventoried together. Directory aggregates, compatibility, integrity, signatures and installation eligibility are outside this check.

Open `swdl.json` in the evidence directory for relative filenames, versions, expected and actual sizes and missing entries. Delphi writes this under `baseline/`. A matching size does not establish that a payload is valid.

The OEM GEM renderer reads a lab ESD alongside the stock definitions. Harman uses a RAM copy of the definitions because app.img is read-only. The shim uses the stock preference from VW Engineering (namespace 0x01c100e7, key 503) or Harman Swdl_prod (30, 1966081) and supplies component rows through lab namespace 0x4c4142. The guest sees selected manifests and row data under /labmedia. The inspector has no install command. The native screens above use the same inventory independently of this GEM page.

## Desktop hot-plugging

The desktop app accepts one change at a time for SD1, SD2 or USB. The Swift session sends a request inside the active session directory. The [media bus](shims/hotplug.py) checks the selection and hands the guest a fixed operation through the QEMU input plugin. The guest shell receives no host paths or commands. The labkey client copies the bounded inventory and SwdlPreview accepts only completed generations, clears the previous selection and announces the new sources through the existing DSI callbacks. Startup can delay the workshop target. Wait for PREVIEW-READY on first use.

* Package mode transfers metadata. Installing or running an update is outside the preview.
* Entire-device mode uses QMP to add and remove a read-only USB storage reader backed by an image or eligible external partition. The SD slots use USB card readers too. QEMU virt uses a dedicated xHCI controller and SabreLite uses the built-in USB buses. The original HMI receives the selected slot number independently. Guest filesystem access depends on QNX drivers. A device without a recognized package has no SWDL entry.
* Writable mode uses a dedicated 16 MiB devb-ram disk per slot. See [writable media](DESKTOP.md#writable-media). Busy unmounts are errors. Keep the device connected until the slot clears.
* Inspect media-bus.json, swdl.json, swdl-blocks.json and the launch log. Delphi puts these files in baseline. To check a running guest, record the PID in live.ready, insert a package on SD1, open the source list, insert a USB package and eject SD1. Verify the source change, the unchanged PID and the PREVIEW-HOT log. At shutdown check for Saved QNX4.

## Optional QEMU block device

By default only package metadata crosses into the guest. For an entire raw image or a dedicated, externally mounted USB or SD data partition, also specify `--attach-media` for that slot.

    ./scripts/lab harman audi --window --usb "/Volumes/UPDATE" --attach-media usb
    ./scripts/lab boot nav --window --sd1 "/absolute/path/card.img" --attach-media sd1

Only attach a volume whose entire contents you intend the guest to read. The Mac must allow reading the partition. The optional physical path accepts an external USB or SD partition mounted directly under /Volumes, with a partition identifier from diskutil. It rejects whole drives and internal volumes. An archive or subfolder works for inspection alone. Physical partitions appear as read-only USB storage, including SD readers. Raw power-of-two SD images use a temporary QEMU overlay because the SD controller requires a writable device. Other raw images use read-only USB storage. Repeat the option for multiple devices.

Check `swdl-blocks.json` for the requested devices and `qemu.log` for startup errors. This attaches storage to QEMU. The lab inspector uses the host inventory independently of guest USB and SD drivers. These command-line examples configure startup devices. Desktop live insertion uses the separate QMP path above. No host USB controller or network device is forwarded.
