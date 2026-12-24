#!/bin/bash
# Run from the unpacked release. Keep all archives local.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
src="$here/MIBLab.app"
archives="${1:-$HOME/Downloads}"
dest="${2:-$HOME/Applications/MIBLab.app}"
if [[ -e "$dest" || -L "$dest" ]]; then
    echo "Already installed at $dest. Choose another destination." >&2
    exit 1
fi
/usr/bin/codesign --verify --deep --strict "$src"
mkdir -p "$(dirname "$dest")"
tmp="$(mktemp -d "$(dirname "$dest")/.miblab.XXXXXXXX")"
trap 'rm -rf "$tmp"' EXIT
/bin/cp -R "$src" "$tmp/"
out="$tmp/MIBLab.app"
fw="$out/Contents/Resources/Firmware"
mkdir -p "$fw"
for file in "MHI2_US_AUG22_K3347_MU1439 (A4-A5-Q5-Q7).7z" "MHI2_US_VWG13_P3659_2 MU1126.7z" "MST2_US_VW_P0867D_MU0867.7z" "MST2_US_VW_PQ_P0478T_3G0919360JP.7z"; do
    [[ -f "$archives/$file" ]] || { echo "Missing $archives/$file" >&2; exit 1; }
    /bin/cp -c "$archives/$file" "$fw/$file" || /bin/cp "$archives/$file" "$fw/$file"
    chmod 444 "$fw/$file"
done
/usr/bin/codesign --force --sign - "$out"
/usr/bin/codesign --verify --deep --strict "$out"
mv "$out" "$dest"
echo "Installed $dest"
