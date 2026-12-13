#!/bin/zsh
# Local build for Apple Silicon. Store only paths in the bundle, never the models.
set -eu
src="${0:A:h}"
out="${1:-$src/../build}"
app="$out/Voxora Live.app"
bin="$app/Contents/MacOS"
plist="$app/Contents/Info.plist"
engine="${VOXORA_LIVE:-$src/../.venv/bin/voxora-live}"
[[ -x "$engine" ]] || { echo "Missing engine: $engine" >&2; exit 1; }
languages=$("$engine" languages --json) || {
    echo "无法获取字幕语言，请更新 VOXORA_LIVE 所用环境中的 Voxora Core 和 Live。" >&2
    exit 1
}

mkdir -p "$bin" "$app/Contents/Resources"
print -r -- "$languages" > "$app/Contents/Resources/languages.json"
flags=(-target arm64-apple-macosx13.0 -swift-version 5 -O -parse-as-library)
swiftc "${flags[@]}" "$src/VoxoraMac.swift" -o "$bin/voxora-mac"
swiftc "${flags[@]}" "$src/ModelStore.swift" "$src/ModelSettings.swift" "$src/CaptionLanguages.swift" "$src/FileJob.swift" "$src/LiveSession.swift" "$src/LiveControl.swift" "$src/VoxoraLive.swift" -o "$bin/VoxoraLive"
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

if [[ -n "${VOXORA_MODELS:-}" ]]; then
    plutil -insert VoxoraPaths.VOXORA_MODELS -string "${VOXORA_MODELS:a}" "$plist"
fi

codesign --force --sign - "$bin/voxora-mac"
codesign --force --sign - "$app"
codesign --verify --deep --strict "$app"
echo "Built: ${app:a}"
