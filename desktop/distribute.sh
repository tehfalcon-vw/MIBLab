#!/bin/bash
# Run on macOS against a new full build. No git or GitHub writes.
set -euo pipefail
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
if [[ $# != 2 || ! -d "$2/MIBLab.app" ]]; then
    echo "Usage: bash desktop/distribute.sh sign|notarize|package BUILD_DIRECTORY" >&2
    exit 2
fi
cd "$2"
app=MIBLab.app
res="$app/Contents/Resources"
version=$(plutil -extract CFBundleShortVersionString raw "$app/Contents/Info.plist")
[[ $version =~ ^[0-9]+\.[0-9]+(\.[0-9]+)?$ ]]
[[ $(plutil -extract CFBundleIdentifier raw "$app/Contents/Info.plist") == local.miblab.desktop ]]
label=MIBLab-$version-arm64
archives=("$res"/Firmware/*.7z)
[[ ${#archives[@]} == 4 ]]
for path in "${archives[@]}"; do [[ -s "$path" && ! -L "$path" ]]; done
for name in 7zz python3 qemu-system-arm; do
    path="$res/Runtime/bin/$name"
    [[ -x "$path" && ! -L "$path" ]]
    lipo -verify_arch arm64 "$path"
    if otool -L "$path" | grep -E '^[[:space:]]+/(opt/homebrew|usr/local|Users)/'; then
        echo "Build machine dependency in $name" >&2
        exit 1
    fi
done
case "$1" in
sign)
    : "${MIBLAB_IDENTITY:?Set MIBLAB_IDENTITY to your Developer ID Application identity}"
    tmp=$(mktemp -d)
    trap 'rm -rf "$tmp"' EXIT
    cat >"$tmp/jit.plist" <<'JIT'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict><key>com.apple.security.cs.allow-jit</key><true/></dict></plist>
JIT
    sign=(codesign --force --options runtime --timestamp --sign "$MIBLAB_IDENTITY")
    # Host code is in Resources. Leave every ARM ELF and Java class alone.
    find "$res" -type f \( -name '*.dylib' -o -name '*.so' -o -perm -100 \) -print0 >"$tmp/files"
    while IFS= read -r -d '' path; do
        [[ $(file -b "$path") == *Mach-O* ]] || continue
        extra=()
        if [[ "$path" == "$res/Runtime/bin/qemu-system-arm" ]]; then
            extra=(--entitlements "$tmp/jit.plist")
        fi
        "${sign[@]}" ${extra[@]+"${extra[@]}"} "$path"
    done <"$tmp/files"
    "${sign[@]}" "$app"
    codesign --verify --deep --strict "$app"
    ;;
notarize)
    : "${MIBLAB_NOTARY_PROFILE:?Set MIBLAB_NOTARY_PROFILE to a notarytool Keychain profile}"
    codesign --verify --deep --strict "$app"
    tmp=$(mktemp -d "$PWD/.notary.XXXXXXXX")
    trap 'rm -rf "$tmp"' EXIT
    ditto -c -k --keepParent "$app" "$tmp/$label.zip"
    xcrun notarytool submit "$tmp/$label.zip" --keychain-profile "$MIBLAB_NOTARY_PROFILE" \
        --wait --output-format json > "$label.notary.json"
    cat "$label.notary.json"
    [[ $(plutil -extract status raw "$label.notary.json") == Accepted ]]
    xcrun stapler staple "$app"
    xcrun stapler validate "$app"
    spctl --assess --type execute --verbose "$app"
    ;;
package)
    xcrun stapler validate "$app"
    codesign --verify --deep --strict "$app"
    spctl --assess --type execute --verbose "$app"
    team=$(codesign -dv "$app" 2>&1 | sed -n 's/^TeamIdentifier=//p')
    [[ "$team" =~ ^[A-Z0-9]{10}$ ]]
    mkdir upload
    COPYFILE_DISABLE=1 tar -cf - "$app" | split -b 1700000000 -a 2 - "upload/$label.tar.part-"
    cd upload
    parts=("$label".tar.part-*)
    [[ ${#parts[@]} == 3 ]]
    shasum -a 256 "${parts[@]}" > SHA256SUMS-full
    {
        cat <<'START'
#!/bin/bash
# Extract the complete Apple silicon build in the download directory.
set -euo pipefail
cd "$(dirname "$0")"
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
if [[ -e MIBLab.app || -L MIBLab.app ]]; then
    echo "Move these files to a folder without an existing MIBLab.app." >&2
    exit 1
fi
START
        echo "parts=($label.tar.part-{aa,ab,ac})"
        echo "team=$team"
        echo "shasum -a 256 --check <<'SUMS'"
        cat SHA256SUMS-full
        echo SUMS
        cat <<'END'
work=$(mktemp -d ./.MIBLab.XXXXXXXX)
trap 'rm -rf "$work"' EXIT
cat "${parts[@]}" | tar -xf - -C "$work"
app="$work/MIBLab.app"
codesign --verify --deep --strict "$app"
codesign --verify -R="anchor apple generic and identifier \"local.miblab.desktop\" and certificate leaf[subject.OU] = \"$team\"" "$app"
lipo -verify_arch arm64 "$app/Contents/Resources/Runtime/bin/7zz"
spctl --assess --type execute --verbose "$app"
mv "$app" MIBLab.app
echo "MIBLab.app is ready. Drag it to Applications."
END
    } > Extract-MIBLab.sh
    bash -n Extract-MIBLab.sh
    cat SHA256SUMS-full
    ;;
*) echo "Expected sign, notarize or package" >&2; exit 2 ;;
esac
