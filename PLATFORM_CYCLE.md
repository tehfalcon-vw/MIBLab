# TechniSat and Harman startup patch cycles

Run from the repository root with the same local firmware and tools used by the corresponding HMI probes. The launcher denies networking and each probe verifies the block before starting QEMU.

| Target | Complete baseline, patched and reset sequence |
| --- | --- |
| MST2 TechniSat Plus P0478T | `./scripts/lab technisat-cycle plus` |
| MST2 TechniSat Nav P0478T | `./scripts/lab technisat-cycle nav` |
| MHI2 Harman MMX P3659_2 | `./scripts/lab harman-cycle mmx` |

The example changes the banner printed when the factory launcher starts. A passing cycle demonstrates a reversible startup customization in the guest console. Add `--gl` to verify menu, radio and return captures on every boot. TechniSat HMI mode already defaults to GL. The cycle records visual_cycle separately from launcher checks. Hardware services such as the physical radio are outside these tests.

## How it works

Each stage boots a new guest built from hash-checked inputs. The platform probe calls `overlay(target, body)` once on the original launcher bytes during staging. It applies any runtime-specific adjustments separately. The callback returns unchanged bytes on baseline and reset. Only the patched stage changes a banner.

* TechniSat uses the opening echo immediately before the J9 command in `/tsd/hmi/runHMI.sh`. The identical closing separator remains intact. Keep the default software graphics bridge enabled. With the bridge disabled, the stock Vivante driver faulted in `gcoHAL_QueryChipCount`, J9 exited and the closing separator appeared in the console. The cycle rejected that run.
* Harman uses the normal boot echo in `/eso/hmi/lsd/lsd.sh`. All three stages source a disposable `/lab/lsd.sh` copy, or `/labgl/lsd.sh` with the platform graphics option. The QNX6 app image remains read-only.

Copy [ts-banner.json](patches/ts-banner.json) or [mmx-banner.json](patches/mmx-banner.json) within `patches/`. Keep the target and original banner. Change `after` to a distinct equal-length ASCII string using letters, digits, spaces or `._!=-`. Select the new filename without its extension using `--patch NAME`. This test only accepts plain banner text.

## Reading a result

Open `review.html` to inspect the three rows of captures and `cycle.json` under the printed cycle evidence directory. Each stage keeps `overlay.json`, `shims.json`, `console.txt` and `summary.json`. A pass requires exactly one matching banner per stage, all platform probe checks, unchanged original and launcher hashes, different patched launcher and guest hashes, and byte-identical baseline and reset launcher and guest hashes. Inspect `stages` for any failed check. A failed probe keeps the cycle red even when the banner was correct.

Run `python3 -B -m unittest test_platform_cycle` for synthetic tests without any firmware.
