# VW Harman vehicle settings

Use the stock P3659_2 **CAR → Setup → Mirrors and wipers** page to test five comfort options in a VW Harman MMX interactive session.

```sh
./scripts/lab harman mmx --window --profile mirror-test
```

Wait for the VW menu, then select CAR. When the vehicle overview appears, choose Setup in the bottom right. The car services register after the main menu. If you only see Time and date and Units, wait for `VW-COMFORT-READY-` in the UART output and reopen Setup. Select **Mirrors and wipers** and check **Fold away after parking**. Scroll up through the list to see the rear wiper option.

Close the viewer normally. Wait for `Saved QNX4` before repeating the command with the same profile. Reopen the page and confirm the tick is still visible. Tap it again and close normally to undo the change. Use distinct profile names for independent tests.

## Replay from a terminal

Start `./scripts/lab harman mmx --live --profile mirror-test`. Set `EVIDENCE` in a second terminal to the evidence directory printed by this run. Wait for `menu.png` before sending CAR. Sending CAR during startup can skip the required menu capture and fail the run. Wait for each screen to settle in `live.png` before sending the next input. These positions assume the English 1280×640 screen at the top of each list.

```sh
python3 -B manual_input.py "$EVIDENCE" car
python3 -B manual_input.py "$EVIDENCE" tap 1220 574
python3 -B manual_input.py "$EVIDENCE" tap 370 124
cp "$EVIDENCE/live.png" "$EVIDENCE/vw-before.png"
python3 -B manual_input.py "$EVIDENCE" tap 78 404
# Wait for the visible tick before capturing.
cp "$EVIDENCE/live.png" "$EVIDENCE/vw-after.png"
python3 -B manual_input.py "$EVIDENCE" quit
```

On a new profile, check the completed run's `console.txt` for `VW-COMFORT-READY-0!`, `VW-COMFORT-setMirrorFolding-ON` and `VW-COMFORT-SAVED-4!`. Check `summary.json` for successful `qnx4` and `checkpoint` checks. Relaunch, update `EVIDENCE` to the new directory and repeat the first three inputs. Confirm the tick before touching any checkbox and check for `VW-COMFORT-READY-4!`. The checkbox state and the disk checkpoint are separate checks.

## Emulated comfort ECU

Without the vehicle, the VW setup list omits Mirrors and wipers. [MmxStartup](shims/mmx_startup.java) waits for the stock J9 targets `HsmTargetCarMirror` (0x124f8d) and `HsmTargetCarWipers` (0x124f8f). It supplies available view options through `ComfortViewOptionServiceImpl`, clearing the missing-device reason for these two groups. A proxy on each target handles the five `DSICarComfort` setters below and delegates unrelated calls to the original service. Matching `dsiCarComfortUpdate…` callbacks return the stored values to the stock target and HMI.

| OEM control | Setter | Bit value |
| --- | --- | ---: |
| Synchronized mirror adjustment | `setMirrorSyncAdjust` | 1 |
| Lowering in reverse | `setMirrorLowering` | 2 |
| Fold away after parking | `setMirrorFolding` | 4 |
| Automatic wiping during rain | `setWiperRainSensorOnOff` | 8 |
| Wipe rear window in reverse | `setWiperRearWiping` | 16 |

The guest writes a two-byte record to `/mnt/persist/var/fw/vwcomfort.dat` on the writable QNX4 volume. Byte one is version 1. Byte two is the sum of the checked values. A missing record starts unchecked. An invalid record stops this adapter and logs `VW-COMFORT-ERROR`. A failed write logs `VW-COMFORT-WRITE-FAILED` and reports the previous value to the HMI.

This emulates the ECU side of the five toggles only. Factory reset, other vehicle controls, physical actuation and real ECU storage are outside this test. The adapter is confined to interactive VW Harman sessions and leaves the JXE and stock firmware images intact.
