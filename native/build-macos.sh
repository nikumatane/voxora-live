#!/bin/zsh
# Local build for Apple Silicon. Store only paths in the bundle, never the models.
set -eu
src="${0:A:h}"
out="${1:-$src/../build}"
app="$out/Voxora Live.app"
bin="$app/Contents/MacOS"
plist="$app/Contents/Info.plist"
engine="${VOXORA_LIVE:-$src/../.venv/bin/voxora-live}"
: "${VOXORA_ASR:?Set VOXORA_ASR to a local Whisper directory}"
: "${VOXORA_MT:?Set VOXORA_MT to a local GGUF file}"
[[ -x "$engine" ]] || { echo "Missing engine: $engine" >&2; exit 1; }
[[ -d "$VOXORA_ASR" && -f "$VOXORA_MT" ]] || { echo "Check VOXORA_ASR and VOXORA_MT" >&2; exit 1; }

mkdir -p "$bin" "$app/Contents/Resources"
flags=(-target arm64-apple-macosx13.0 -swift-version 5 -O -parse-as-library)
swiftc "${flags[@]}" "$src/VoxoraMac.swift" -o "$bin/voxora-mac"
swiftc "${flags[@]}" "$src/LiveSession.swift" "$src/LiveControl.swift" "$src/VoxoraLive.swift" -o "$bin/VoxoraLive"
swift "$src/Icon.swift" "$app/Contents/Resources/AppIcon.icns"

plutil -create xml1 "$plist"
plutil -insert CFBundleIdentifier -string "com.nikumatane.voxora.live" "$plist"
plutil -insert CFBundleName -string "Voxora Live" "$plist"
plutil -insert CFBundleExecutable -string VoxoraLive "$plist"
plutil -insert CFBundleIconFile -string AppIcon "$plist"
plutil -insert CFBundlePackageType -string APPL "$plist"
plutil -insert CFBundleVersion -string 1 "$plist"
plutil -insert CFBundleShortVersionString -string 0.1.0 "$plist"
plutil -insert LSMinimumSystemVersion -string 13.0 "$plist"
plutil -insert NSAudioCaptureUsageDescription -string "采集所选应用的声音，在本机生成字幕。" "$plist"
plutil -insert NSScreenCaptureUsageDescription -string "仅使用所选应用的音频流生成字幕。" "$plist"
plutil -insert VoxoraPaths -dictionary "$plist"
plutil -insert VoxoraPaths.VOXORA_LIVE -string "${engine:a}" "$plist"
plutil -insert VoxoraPaths.VOXORA_ASR -string "${VOXORA_ASR:a}" "$plist"
plutil -insert VoxoraPaths.VOXORA_MT -string "${VOXORA_MT:a}" "$plist"

codesign --force --sign - "$bin/voxora-mac"
codesign --force --sign - "$app"
codesign --verify --deep --strict "$app"
echo "Built: ${app:a}"
