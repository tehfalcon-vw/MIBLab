# Green Engineering Menu persistence

Use a named profile or the default interactive profile. Each firmware variant has a separate QNX4 disk. A disposable `--fresh` session loses changes at shutdown. Close the window or send `quit` and wait for **Saved QNX4** before reopening. Killing QEMU discards changes made after its last checkpoint.

## Reproduce a change

Pick one command and use the same command twice. Choose a new profile name to avoid altering your usual settings.

    ./scripts/lab boot plus --window --profile gem-check
    ./scripts/lab boot nav --window --profile gem-check
    ./scripts/lab technisat-hmi plus --window --profile gem-check
    ./scripts/lab technisat-hmi nav --window --profile gem-check
    ./scripts/lab harman mmx --window --profile gem-check
    ./scripts/lab harman audi --window --audi-profile gem-check

1. Follow the [menu controls](RUNBOOK.md#service-and-green-engineering-menus). On VW Harman, if GEM closes during late startup, reopen it from Testmode. Check the highlighted item before selecting.
2. On Delphi or TechniSat choose **analogtuner_asia → tuner_setup → tune_frequency → Backgroundscan**. On Harman choose **production → rcc_prod → audio_prod → delaylines_prod** and use the first **DelayOnOff** under MainUnit. Leave the Update button alone.
3. Copy the active stage's `live.png` to `before.png` in that directory. On Delphi the stage is `baseline/` under the printed evidence directory. Toggle the checkbox once, wait for it to settle and copy `live.png` to `after.png`. Close cleanly.
4. Boot again, open the same page and save `live.png` as `restored.png` in the new stage **before editing anything**. Close cleanly. Run `python3 -B verify_gem.py "$FIRST_EVIDENCE" "$SECOND_EVIDENCE"` with the two printed evidence directories.
5. To undo the change, boot again, toggle the same control back and close cleanly.

The verifier checks the same profile resumed, clean disk shutdown, the guest write and restore events, the page heading and checkbox pixels. It expects the original viewer captures from these firmware versions. A different skin or page layout may require updating the reference regions.

## Scope

The live [GemStore shim](shims/guest/GemStore.java) attaches to GEM's EngineeringInfoService. It responds to selected DSIPersistence integer reads and writes through the original GEM listener. Other requests go to the previous provider when available. The stock archives, ordinary system persistence and user patch layer are unchanged.

The local records use `/mnt/persist/var/fw/gem/<hex namespace>-<hex key>` with a four-byte big-endian signed integer per setting. Profile-free boots use volatile memory. The shim closes and renames a temporary file before reporting success. Only committed profile disks survive a VM restart. Look for `GEM-WRITE` and `GEM-RESTORE` in console.txt.

| Menu group | Local preference support |
|---|---|
| Standard tuner | Backgroundscan, phase diversity, AF switch, audible tuner and AGC threshold |
| Harman audio | Main unit, amplifier and wireless headphone delay sliders and switches |
| Additional definitions where present | MLP and ESO trace levels, selected map display and proximity options, announcement filters and GNLog destination |

The reboot checks cover Backgroundscan and MainUnit DelayOnOff. Other mapped keys have narrower test coverage. Missing values start at zero except audible tuner (3) and AGC threshold (73). These are emulator defaults. Stored GEM preferences do not supply missing radio, navigation, DSP or RCC hardware. One-shot commands, scripts, programming actions and arbitrary GEM controls have no persistence guarantee.
