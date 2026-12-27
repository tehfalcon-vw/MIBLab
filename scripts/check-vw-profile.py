"""Verify one install and one cold restart with a new isolated profile disk."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import shutil
import tempfile
import uuid

ROOT = Path(__file__).resolve().parents[1]
TARGETS = {
    "delphi-plus": ("boot", "plus"),
    "delphi-nav": ("boot", "nav"),
    "technisat-plus": ("technisat-hmi", "plus"),
    "technisat-nav": ("technisat-hmi", "nav"),
    "vw-harman": ("harman", "mmx"),
}


def verify(folder, expected, system=False):
    if (folder / "baseline").is_dir():
        folder /= "baseline"
    summary = json.loads((folder / "summary.json").read_text())
    fs = summary["filesystem"]
    log = (folder / "console.txt").read_bytes()
    if system and (not fs['path'].endswith('.qnx6') or any(m not in log for m in (
            b'/dev/hd0t177 on / type qnx6', b'/dev/hd0t177.1 on /tsd/etc/swap_keys type qnx6',
            b'/dev/hd0t177.2 on /tsd/var type qnx6'))
                   or b'MIBLAB-QNX6-TEST' not in log):
        raise RuntimeError(f'Missing QNX6 root mount or saved system patch in {folder}')
    counts = re.findall(rb"MIBLAB-APP-BOOT:([0-9]+)", log)
    checks = summary.get("evidence", summary.get("checks"))
    if not checks or not all(checks.values()):
        raise RuntimeError(f"Guest checks failed in {folder}")
    if counts != [str(expected).encode()] or b"LABFS-CLOSED" not in log:
        raise RuntimeError(f"Expected boot {expected} and a clean unmount in {folder}")
    if not fs["saved"] or fs["resumed"] != (expected == 2):
        raise RuntimeError(f"Unexpected disk state in {folder}")
    return fs["path"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", choices=TARGETS)
    args = parser.parse_args()
    name = "counter-" + uuid.uuid4().hex[:12]
    command = ["./scripts/lab", *TARGETS[args.target], "--profile", name]
    print("Test profile", name, flush=True)
    disks = []
    system = args.target.startswith("technisat-")
    with tempfile.TemporaryDirectory() as temp:
        patch = ROOT/'patches/audi-counter'
        if system:
            patch = shutil.copytree(patch, Path(temp)/'patch')
            config = patch/'system/tsd/etc'
            config.mkdir(parents=True)
            (config/'miblab-test').write_text('MIBLAB-QNX6-TEST\n')
            (patch/'startup.d/probe.sh').write_text('cat /tsd/etc/miblab-test || exit 1\n')
        for count in (1, 2):
            install = ["--install", str(patch)] if count == 1 else []
            result = subprocess.run(command + install, cwd=ROOT, stdout=subprocess.PIPE, text=True)
            print(result.stdout, flush=True)
            result.check_returncode()
            evidence = next(line[9:] for line in result.stdout.splitlines() if line.startswith("Evidence "))
            disks.append(verify(Path(evidence), count, system))
    if disks[0] != disks[1]:
        raise RuntimeError("The two boots used different disks")
    print("Verified startup counter 1 → 2 on", disks[0])


if __name__ == "__main__":
    main()
