#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
app="${1:-$HOME/Applications/MIBLab.app}"
if [[ -e "$app" ]]; then echo "Destination exists. Choose a new .app path." >&2; exit 1; fi
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources/Backend"
res="$app/Contents/Resources"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cp desktop/Info.plist "$app/Contents/"
sed '/^final class Viewer:/,$d' scripts/Viewer.swift >"$tmp/Touch.swift"
swiftc -swift-version 5 -O "$tmp/Touch.swift" desktop/{MIBLab,Coding,Session}.swift -o "$app/Contents/MacOS/MIBLab"
swift desktop/icon.swift "$tmp/AppIcon.iconset"
iconutil --convert icns "$tmp/AppIcon.iconset" --output "$res/AppIcon.icns"
offline() {
    /usr/bin/sandbox-exec -p '(version 1)(allow default)(deny network*)' /usr/bin/env PYTHONPATH="$PWD" /opt/homebrew/bin/python3 -B "$@"
}
mkdir -p "$res/Firmware"
offline - "$res/Firmware" <<'PYF'
from pathlib import Path
import os,sys,subprocess
from catalog import ARCHIVES
from miblab import check_network
check_network()
for name in ARCHIVES:
    source=Path(os.environ.get('MIBLAB_ARCHIVES',Path.home()/'Downloads'))/name
    destination=Path(sys.argv[1])/name
    subprocess.run(['/bin/cp','-c',source,destination], check=True)
    destination.chmod(0o444)
PYF
offline desktop/runtime.py "$res/Runtime"
offline desktop/plugins.py "$res"
offline desktop/prebuild.py "$res/Prebuilt"
cp boot.py catalog.py cycle.py desktop.py display.py review.py formats.py harman.py manual_input.py miblab.py storage.py j5.py technisat.py "$res/Backend/"
cp desktop/*.json "$res/"
swiftc -swift-version 5 desktop/{Check,Coding,Session}.swift -o "$tmp/Check"
cp desktop/*.json "$tmp/"
"$tmp/Check"
rsync -a --exclude '__pycache__' shims "$res/Backend/"
codesign --force --sign - "$app"
codesign --verify --strict "$app"
echo "$app"
