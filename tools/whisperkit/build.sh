#!/bin/zsh
# Use a local checkout of argmaxinc/argmax-oss-swift v1.2.0. No SwiftPM downloads.
set -eu
[[ $# == 2 ]] || { echo "usage: $0 ARGMAX_SOURCE_ROOT BUILD_DIRECTORY" >&2; exit 2; }
src="${1:A}/Sources"
out="${2:A}"
here="${0:A:h}"
mkdir -p "$out"
export CLANG_MODULE_CACHE_PATH="$out/ModuleCache"
export SWIFT_MODULECACHE_PATH="$out/ModuleCache"
flags=(-parse-as-library -package-name argmaxoss -swift-version 5
       -target arm64-apple-macosx14.0 -O -whole-module-optimization -I "$out")
swiftc "${flags[@]}" -module-name ArgmaxCore -emit-module -emit-module-path "$out/ArgmaxCore.swiftmodule" \
    -emit-library -static "$src"/ArgmaxCore/**/*.swift -o "$out/libArgmaxCore.a"
swiftc "${flags[@]}" -module-name WhisperKit "$src"/WhisperKit/**/*.swift "$here/Runner.swift" \
    -L "$out" -lArgmaxCore -o "$out/runner"
