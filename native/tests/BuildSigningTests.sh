#!/bin/zsh
# Run on Apple Silicon. Use temporary ad hoc builds only, never a personal identity.
set -eu
native="${0:A:h:h}"
root=$(mktemp -d "${TMPDIR:-/tmp}/voxora-signing.XXXXXXXX")
trap 'rm -rf -- "$root"' EXIT
export VOXORA_SIGN_IDENTITY=-
export VOXORA_MODELS="$root/models"
out="$root/build with spaces"
app="$out/Voxora Live.app"

"$native/build-macos.sh" "$out"
ditto "$app" "$root/reference.app"
codesign --verify --strict -R='identifier "com.nikumatane.voxora.live.capture"' "$app/Contents/MacOS/voxora-mac"
"$native/build-macos.sh" "$out"
"$native/check-update.sh" "$root/reference.app" "$app"

# A different embedded path changes the ad hoc app's code identity.
export VOXORA_MODELS="$root/other"
if "$native/build-macos.sh" "$out" >"$root/check.log" 2>&1; then
    echo "Unexpectedly replaced an incompatible app" >&2
    exit 1
fi
grep -q '签名要求不兼容' "$root/check.log" || { cat "$root/check.log"; exit 1; }
"$native/check-update.sh" "$root/reference.app" "$app"
diff -qr "$root/reference.app" "$app"
echo "Build signing tests passed"
