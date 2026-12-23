# MIBLab 0.5

**[Original Delphi J9 and HMI tests](RUNTIME.md)** · **[Delphi QNX boot guide and verified results](BOOT.md)**

The boot command runs the original P0867D Plus and Nav kernels offline under QEMU. The other commands remain read-only static tools. No QNX SDK is required.

The [graphics diagnostic](RUNTIME.md#graphics-diagnostic) runs the original Delphi DSI services and checks 2D drawing through QNX Screen on Plus and Nav. The VW application still times out before its first visible frame.

## Static dependency analysis

Start with **Delphi P0867D Plus**. The loader and all recorded direct and transitive imports of J9, ksh, on and waitfor have candidates in this variant. The same holds for Nav. Plus has fewer unrelated dependencies. A matching name does not prove that the dynamic linker will select the library or that every symbol is present.

Use Terminal in this folder. Firmware, reports, disks, logs and captures stay local. The repository contains only source, tests and guides. A fresh checkout needs the [local build](#rebuild-and-tests) before these catalog queries. Delphi boots can run directly with the original P0867D archive in Downloads.

```sh
./miblab trace reports Delphi-0867-Plus /j9
./miblab trace reports Delphi-0867-Plus /proc/boot/ksh
./miblab trace reports TS-0478-Nav /bin/j9
./miblab trace reports VW-3659-50 /ifs/jre/bin/j9
```

For a local ARM32 ELF or an edited copy of a launcher, substitute the actual local file paths below. The second command compares a whole-file hash and selected launch statements. It does no syntax checking, variable expansion or execution. Other edits may only change the hash.

```sh
./miblab check reports Delphi-0867-Plus /path/to/my-app
./miblab review reports Delphi-0867-Plus /extbin/apps.tmp/hmi/HMI/runHMI.sh /path/to/edited.sh
```

The check command considers direct imports only. Trace follows all matched candidates recursively and stops at cycles. Both return status 1 for unseen dependencies. An ELF with no recorded dynamic imports has nothing to compare. A zero exit status cannot validate the QNX ABI, architecture features or runtime behavior.

## Results

Counts include separate copies in nested filesystems. Library counts are distinct DT_NEEDED names per profile. The loader is tracked separately. Of 5,460 ARM ELF entries, 2,671 have distinct SHA-256 values. All visible ELF headers in the selected layers parsed successfully.

| Profile | ARM ELF | Library candidates / requested | Unseen names | J9 gaps including loader |
|---|---:|---:|---:|---:|
| Delphi-0867-Plus | 441 | 106 / 109 | 3 | 0 |
| Delphi-0867-Nav | 479 | 113 / 118 | 5 | 0 |
| TS-0478-Plus | 335 | 74 / 86 | 12 | 4 |
| TS-0478-Nav | 343 | 80 / 92 | 12 | 4 |
| VW-3659-50 | 969 | 166 / 187 | 21 | 4 |
| VW-3659-70 | 969 | 166 / 187 | 21 | 4 |
| Audi-3345-50 | 962 | 164 / 187 | 23 | 4 |
| Audi-3345-70 | 962 | 164 / 187 | 23 | 4 |

The four shared J9 gaps on TechniSat and Harman are `/usr/lib/ldqnx.so.2`, `libc.so.3`, `libm.so.2` and `libsocket.so.3`. Unseen means absent from matching providers in the selected layers. Other partitions or boot-time links may supply them. Never assume a provider from another train is interchangeable.

### Delphi MST2 US VW P0867D

Both Nav and Plus have a J6 Cortex-A15 startup banner in STDB.bin, which includes procnto-smp-instr, ksh, on and waitfor. The first record of /proc/boot/.script defines the loader link to /proc/boot/libc.so.3. The image also links /bin/sh to /proc/boot/ksh. The tool recognizes this particular loader record and records its source.

The EXTBIN_APPS.bin launcher at /extbin/apps.tmp/hmi/HMI/runHMI.sh uses /ifs2/j9 and waits for /ifs1/MIBHMI.jxe and /ifs1/delphi.jxe. The matching files occur in delphibin.ifs and vwjxe.ifs. Those image paths are relative to their own roots. Do not confuse /j9 inside delphibin.ifs with the separate, different J9 under /extbin/apps.tmp/J9/bin. The mount mapping is inferred from the script, pending runtime verification.

Plus and Nav both lack candidate names for libaoi.so.1 and libmd.so.1 requested by mss-ipodiap2.so, and libcrypto.so.1 requested by libssl.so.1. Nav adds libPropal-3.4.so and libSystemCommon-2.3.so in navigation components. None occurs in the recorded J9 executable dependency chain. JNI and libraries loaded later may still require them.

### TechniSat MST2 US VW PQ P0478T

Scanned 66 CPU and 55 CPU Plus tar packages separately, including nested IFS files. The launcher /tsd/tmp/hmi/runHMI.sh calls on -p 20 /j9/bin/j9 with de.vw.mib.MIBMain. The HMI image contains MIBHMI.jxe and tsd.mibstd2.hmi.v2.jxe. The BSP packages include i.MX6 drivers. EGL and GLES candidates are present. libscreen.so.1 remains unseen. Board boot images and separate main-controller packages were outside this scan.

### Harman MHI2 US VW P3659_2 and Audi K3345

Each MMX2 app.img was read as a QNX6 filesystem and paired only with its own mifs-stage2.img. The latter contains /ifs/jre/bin/j9 and /ifs/lsd.jxe. The /eso/bin/runHMI.sh launcher sources /eso/hmi/lsd/lsd.sh. VW uses /ifs/jre. Audi has conditional Java paths. NVIDIA resource and display dependencies remain unresolved. Stage one, RCC and other controllers were not mapped. The Audi archive filename says K3347 but its internal release is K3345, MU 1439.

## Reports

- Profile summary (reports/summary.csv) gives coverage and counts.
- Library matrix (reports/matrix.csv) compares each required name by profile. Blank cells mean no recorded request.
- Dependency edges (reports/dependencies.csv) lists each consumer, requirement, source and possible providers.
- Inventory (reports/inventory.csv) records paths, hashes, ELF metadata and links. An exclamation mark separates the container from its nested source. Paths are package-local. Link rows have no content hash.
- Launcher evidence (reports/launch.csv) gives selected non-comment lines and original line numbers. Conditional branches are included.

Matching uses little-endian ARM ELF32 shared-object names and SONAMEs within a profile, plus known absolute links. It does not simulate loader order, mounts, relative links, versioned symbols, dynamic loading, service readiness, graphics, IPC or hardware. Duplicate names may represent different builds. A reported candidate can still fail to load.

## Rebuild and tests

Use the supplied macOS wrapper. It launches the tool under sandbox-exec with network access denied and checks that socket attempts are denied before reading firmware. It uses the installed Homebrew Python, 7zz and liblzo2 on Apple Silicon. No SDK or internet access is required. The importer targets the four exact archive names in catalog.py and expects a new cache directory with about 6 GiB available. Keep reports and cache local. Only use a dedicated output directory because scan replaces its CSV files.

```sh
./miblab build "$HOME/Downloads" work/new-cache reports
./miblab scan work/new-cache work/rescan
/usr/bin/sandbox-exec -p '(version 1)(allow default)(deny network*)' /opt/homebrew/bin/python3 -B -m unittest -q
```

A clean import reproduced all five CSV reports byte for byte. GNU ARM readelf independently confirmed the six direct library imports of Delphi Plus /j9. Three catalog checks skip until reports are built locally. The tests cover counts, profile isolation, cycles, malformed ELF input and script comparison without execution.
