# SWDL package inspection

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

[The adapter](shims/guest/SwdlPreview.java) reads a compact boot inventory from /labmedia/native. It supplies the missing selection, device information, progress and logging interfaces to the VW workshop target or Audi SwdlDSIManager. It only answers inspection requests and has no downstream updater. VW reports availability through property 1698. Delphi and TechniSat with media use a five-second domain timeout for unanswered startup requests. Audi starts the original SWDL bundles and initializes unknown model 392 to idle. See shims.json for the per-run record.

## Optional GEM viewer

Use [the GEM controls](RUNBOOK.md#service-and-green-engineering-menus) and select **swdl_lab** from the main list. Enable **User defined SWDL** and open **sd1**, **sd2** or **usb**. The release and file-size summary are always visible. Manual mode adds component counts and issues. On VW, tap near the top or bottom to highlight an item, then hold the center for at least half a second. On Audi use the arrows and OK.

The normal profile saves the choice on clean shutdown. Use `--fresh` for a volatile test. Media selection is a boot-time snapshot. Restart after exchanging cards. Wait for QEMU to exit before ejecting media.

## What the viewer reads

The [media reader](shims/swdl.py) selects one release per slot from metainfo2.txt, using the matching Delphi Plus or Nav subtree. Select a narrower directory if the volume contains multiple packages. Source paths and lengths are compared against named file records. Harman filter suffixes describe conditions and are excluded from paths. Conditional variants are inventoried together. Directory aggregates, compatibility, integrity, signatures and installation eligibility are outside this check.

Open `swdl.json` in the evidence directory for relative filenames, versions, expected and actual sizes and missing entries. Delphi writes this under `baseline/`. A matching size does not establish that a payload is valid.

The OEM GEM renderer reads a lab ESD alongside the stock definitions. Harman uses a RAM copy of the definitions because app.img is read-only. The shim uses the stock preference from VW Engineering (namespace 0x01c100e7, key 503) or Harman Swdl_prod (30, 1966081) and supplies component rows through lab namespace 0x4c4142. The guest sees selected manifests and row data under /labmedia. The inspector has no install command. The native screens above use the same inventory independently of this GEM page.

## Optional QEMU block device

By default only package metadata crosses into the guest. For an entire raw image or a dedicated, externally mounted USB or SD data partition, also specify `--attach-media` for that slot.

    ./scripts/lab harman audi --window --usb "/Volumes/UPDATE" --attach-media usb
    ./scripts/lab boot nav --window --sd1 "/absolute/path/card.img" --attach-media sd1

Only attach a volume whose entire contents you intend the guest to read. The Mac must allow reading the partition. The optional physical path accepts an external USB or SD partition mounted directly under /Volumes, with a partition identifier from diskutil. It rejects whole drives and internal volumes. An archive or subfolder works for inspection alone. Physical partitions appear as read-only USB storage, including SD readers. Raw power-of-two SD images use a temporary QEMU overlay because the SD controller requires a writable device. Other raw images use read-only USB storage. Repeat the option for multiple devices.

Check `swdl-blocks.json` for the requested devices and `qemu.log` for startup errors. This attaches storage to QEMU. The lab inspector uses the host inventory independently of guest USB and SD drivers. QNX filesystem mounts, native hotplug and physical USB controller forwarding are unverified. No host USB controller or network device is forwarded.
