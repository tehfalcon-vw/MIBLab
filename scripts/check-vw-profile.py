"""Verify one install and one cold restart with a new isolated QNX4 disk."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import uuid

ROOT = Path(__file__).resolve().parents[1]
TARGETS = {
    "delphi-plus": ("boot", "plus"),
    "delphi-nav": ("boot", "nav"),
    "technisat-plus": ("technisat-hmi", "plus"),
    "technisat-nav": ("technisat-hmi", "nav"),
    "vw-harman": ("harman", "mmx"),
}


def verify(folder, expected):
    if (folder / "baseline").is_dir():
        folder /= "baseline"
    summary = json.loads((folder / "summary.json").read_text())
    fs = summary["filesystem"]
    log = (folder / "console.txt").read_bytes()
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
    for count in (1, 2):
        install = ["--install", "patches/audi-counter"] if count == 1 else []
        result = subprocess.run(command + install, cwd=ROOT, stdout=subprocess.PIPE, text=True)
        print(result.stdout, flush=True)
        result.check_returncode()
        evidence = next(line[9:] for line in result.stdout.splitlines() if line.startswith("Evidence "))
        disks.append(verify(Path(evidence), count))
    if disks[0] != disks[1]:
        raise RuntimeError("The two boots used different disks")
    print("Verified startup counter 1 → 2 on", disks[0])


if __name__ == "__main__":
    main()
