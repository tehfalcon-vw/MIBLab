# Booting Delphi P0867D in MIBLab

For writable storage and Java startup, see [the runtime guide](RUNTIME.md). This page describes the stock, probe and script modes.

The original Plus and Nav QNX kernels reached early userspace in QEMU 11.2.0 on macOS. The first shell can run short startup tests. These three modes omit the VW application stack.

For disposable display boots and patch testing use the [lab runbook](RUNBOOK.md). This page covers the low-level Delphi boot probes.

## Reproduce

From the MIBLab folder, run any one of these commands. Each starts a fresh, bounded guest. The console transcript prints after the run. No network or interactive serial connection is required.

    ./miblab boot plus stock
    ./miblab boot nav stock
    ./miblab boot plus probe
    ./miblab boot nav probe
    ./miblab boot plus script examples/inspect.sh

- **stock** loads the original startup and filesystem bytes from STDB.bin and checks the startup, kernel and shell entry addresses in the trace and the banner on UART. The guest reaches a prompt. Keyboard input is not wired up.
- **probe** changes the arguments and environment of the first ksh invocation in a temporary copy of the guest boot script. The kernel and shell executables stay unchanged. The guest runs uname, reports the shell version and lists processes with pidin.
- **script** uses the same temporary record to supply up to 140 bytes of shell text. Only the guest evaluates it. The exit check reflects the last command. Use the example to list /proc/boot. This minimal environment contains PATH, LD_LIBRARY_PATH, SYSNAME, TERM and SHELL. It does not reproduce the full startup environment.

The stock and probe checks passed for both variants, and the Plus example returned status 0. The matched images are from MST2_US_VW_P0867D_MU0867.7z in Downloads. The first run caches each STDB container locally and verifies it against the measured SHA-256 on every run. These hashes identify the inspected files and do not certify vendor provenance.

## Evidence

The launcher prints a local log directory. Inspect console.txt and summary.json there for each run. The [sample script](examples/inspect.sh) lists guest boot files. Logs and traces stay outside version control.

The armle guest reports QNX 6.5.0, TI-DRA74X-PG1.0 and PD KSH v5.2.14. The process list confirms procnto-smp-instr as PID 1. UART output from multiple processes can interleave. The exported transcripts remove non-printing bytes. Raw UART, sampled memory accesses, QEMU diagnostics and instruction traces remain in the local work/delphi-boots run directories.

## What the VM models

The launcher starts at the QNX startup entry 0x88000c40 using the boot image at 0x88000000, without executing the vehicle bootloader or update path. The trace reaches the procnto entry at 0xfe05bb84 and the ksh entry at 0x00104114. The single Cortex-A15 uses TCG, the virt board and 2048 MiB for Plus or 3072 MiB for Nav. These are guest address-map settings, not measurements of physical RAM.

QEMU has no native J6 model here. Memory-backed status values stand in for clocks, UART readiness, peripheral initialization and QSPI transfer completion. A minimal guest ROM returns from monitor calls without implementing the original services. A local QEMU plugin observes physical UART writes. This configuration has not validated hardware interrupts, timing or power management.

The low-level stock guest reports an invalid RTC year and fails to identify a flash chip. The missing flash filesystem prevents the normal /ffs/etc/rc sequence from completing. The separate j9 and hmi modes supply those application paths in a disposable guest image.

## Isolation and dependencies

Always use the supplied miblab wrapper. It applies the macOS network-denied sandbox before any firmware work. The launcher checks for explicit socket denial on loopback and a documentation address immediately before starting QEMU. The guest has no NIC, host drive, monitor, host filesystem export or serial socket. QEMU terminates after the early observations or a five-second timeout. The sandbox is a network boundary, not a full host filesystem sandbox.

The current setup uses Homebrew QEMU 11.2.0 and its plugin API, Python 3, 7zz, pkg-config, GLib headers and Apple Clang. The plugin is built locally for each boot. Earlier MIBLab tools and dependency tables are documented in [README.md](README.md).
