# Delphi vehicle units

Start a live Plus guest from the repo root. Substitute `nav` to use the separate Nav disk.

```sh
scripts/lab boot plus --live --profile unitbench
```

Wait for the menu and `baseline/live.ready`. In a second terminal, set `run` to the directory printed after `Evidence`. Inspect `$run/baseline/live.png` after each input. Wait for the driving data page to replace the vehicle startup message before tapping Settings.

```sh
python3 manual_input.py "$run" car
# Settings, then Units, at 800 × 480
python3 manual_input.py "$run" tap 753 450
python3 manual_input.py "$run" tap 156 169
# Open Distance, then choose km
python3 manual_input.py "$run" tap 716 102
python3 manual_input.py "$run" tap 519 105
```

Confirm that Distance now shows km. Save a copy of `live.png`, send `python3 manual_input.py "$run" quit`, and wait for the boot process to exit. Repeat the same boot command. Use the new evidence directory, reopen Units and check km **before** making any changes. To revert, open Distance and tap `519 167` for mi. For a disposable defaults test, replace `--profile unitbench` with `--fresh`.

## What runs in the guest

Without a vehicle, the original Units page opened with an empty list. In live mode `shims/guest/DiagnosticBridge.java` starts `DelphiVehicle.java`. It locates the original `AslTargetSystemUnits` (5607), wraps its `dsiCarTimeUnits` reference and advertises six available fields via `updateUnitmasterViewOptions`. It responds to their DSI setters through the corresponding OEM update callbacks. Other methods pass through to the original service. The firmware supplies the pages, choices, touch handling and labels.

| OEM row | DSI property | Initial value |
| --- | --- | --- |
| Distance | DistanceUnit | mi |
| Speed | SpeedUnit | mph |
| Temperature | TemperatureUnit | °F |
| Volume | VolumeUnit | gal (US) |
| Fuel economy | ConsumptionPetrolUnit | mpg (US) |
| Pressure | PressureUnit | psi |

The bench unit master stores enum values in `/mnt/persist/delphi-units.properties` on the profile disk when `/mnt/persist/apps` exists. It uses `/tmp` otherwise. Search the UART log for `LAB-UNITS-READY` to check the selected path, `LAB-UNIT-SAVED` after a choice, and `LAB-UNIT` on restart to confirm the restored values. A temporary path cannot demonstrate reboot persistence. All changes stay in the shim layer and disposable or named profile. No firmware files are rewritten.

This models six vehicle units only. Time and date, other vehicle controls, hardware BAP communication and full OEM persistence remain outside this shim.

## Plus reboot check

A live Plus session changed all six fields by touch, then exited with `quit`. The second boot of the same named disk logged `resume True` and loaded the enum values 0, 0, 0, 4, 4 and 0 in the table's row order. The two Units screenshots (after changing the settings and after restarting) matched byte for byte. Both showed km, km/h, °C, gal (US), mpg (US) and bar. This check used an initial build with UK gallon defaults. The defaults now use US gallons, so change those two fields to liters and l/100km when testing all six from a new profile.

## Nav reboot check

On Nav the temperature selector was changed from °F to °C. The first boot logged `LAB-UNIT TemperatureUnit=0` and saved the profile. The second boot reopened the same QNX4 disk and displayed °C on the Units page before any new selection.
