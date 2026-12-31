#!/bin/zsh
# Local build for Apple Silicon. Store only paths in the bundle, never the models.
set -eu
src="${0:A:h}"
out="${1:-$src/../build}"
destination="$out/Voxora Live.app"
identity=${VOXORA_SIGN_IDENTITY-"-"}
[[ -n "$identity" ]] || { echo "VOXORA_SIGN_IDENTITY 不能为空。" >&2; exit 1; }
if [[ "$identity" == "-" ]]; then
    echo "本地临时签名，原生程序更新后可能需要重新授权。" >&2
fi
engine="${VOXORA_LIVE:-$src/../.venv/bin/voxora-live}"
[[ -x "$engine" ]] || { echo "Missing engine: $engine" >&2; exit 1; }
languages=$("$engine" languages --json) || {
    echo "无法获取字幕语言，请更新 VOXORA_LIVE 所用环境中的 Voxora Core 和 Live。" >&2
    exit 1
}

# Finish signing and checking the candidate before touching an existing app.
mkdir -p "$out"
stage=$(mktemp -d "$out/.voxora-build.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
app="$stage/Voxora Live.app"
bin="$app/Contents/MacOS"
plist="$app/Contents/Info.plist"
mkdir -p "$bin" "$app/Contents/Resources"
print -r -- "$languages" > "$app/Contents/Resources/languages.json"
flags=(-target arm64-apple-macosx13.0 -swift-version 5 -O -parse-as-library)
overlay=("$src/CaptionAppearance.swift" "$src/SubtitlePanel.swift")
swiftc "${flags[@]}" "${overlay[@]}" "$src/VoxoraMac.swift" -o "$bin/voxora-mac"
swiftc "${flags[@]}" "${overlay[@]}" "$src/AppearanceSettings.swift" "$src/ModelStore.swift" "$src/ModelSettings.swift" "$src/CaptionLanguages.swift" "$src/FileJob.swift" "$src/LiveSession.swift" "$src/LiveControl.swift" "$src/VoxoraLive.swift" -o "$bin/VoxoraLive"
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

# Optional, pre-installed ASR trial. No model or Python package is copied.
if [[ -n "${VOXORA_TRIAL_QWEN:-}" ]]; then
    [[ -d "$VOXORA_TRIAL_QWEN" ]] || { echo "Missing Qwen directory" >&2; exit 1; }
    plutil -insert VoxoraPaths.VOXORA_TRIAL_QWEN -string "${VOXORA_TRIAL_QWEN:a}" "$plist"
    if [[ -n "${VOXORA_TRIAL_SITE:-}" ]]; then
        [[ -d "$VOXORA_TRIAL_SITE" ]] || { echo "Missing Qwen dependencies" >&2; exit 1; }
        plutil -insert VoxoraPaths.VOXORA_TRIAL_SITE -string "${VOXORA_TRIAL_SITE:a}" "$plist"
    fi
fi

codesign --force --sign "$identity" --identifier com.nikumatane.voxora.live.capture "$bin/voxora-mac"
codesign --force --sign "$identity" "$app"
codesign --verify --deep --strict "$app"
if [[ -e "$destination" ]]; then
    "$src/check-update.sh" "$destination" "$app"
    swift -e '
        import Foundation
        let urls = CommandLine.arguments.dropFirst().map { URL(fileURLWithPath: $0) }
        _ = try FileManager.default.replaceItemAt(urls[0], withItemAt: urls[1])
    ' "${destination:a}" "${app:a}"
else
    mv "$app" "$destination"
fi
echo "Built: ${destination:a}"
