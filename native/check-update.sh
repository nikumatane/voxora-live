#!/bin/zsh
# Read-only check against the previously installed code's designated requirements.
set -euo pipefail
if (( $# != 2 )); then
    echo "Usage: $0 <installed.app> <candidate.app>" >&2
    exit 2
fi
for app in "$1" "$2"; do
    [[ ! -L "$app" && "$(plutil -extract CFBundleIdentifier raw -o - "$app/Contents/Info.plist")" == com.nikumatane.voxora.live ]] || {
        echo "需要 Voxora Live 应用包：$app" >&2
        exit 1
    }
    codesign --verify --deep --strict "$app"
done

for part in '' '/Contents/MacOS/voxora-mac'; do
    requirement=$(codesign --display -r- "$1$part" | sed -nE 's/^(# )?designated => //p')
    if [[ -z "$requirement" ]] || ! codesign --verify --strict -R="$requirement" "$2$part"; then
        echo "新版与原签名要求不兼容：$1$part。已保留旧版。若要切换签名，请改用新的输出目录并重新授权。" >&2
        exit 1
    fi
done
echo "新版满足原应用和音频辅助程序的签名要求。"
