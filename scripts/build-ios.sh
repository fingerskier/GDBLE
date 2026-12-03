#!/usr/bin/env bash
# Package the iOS device and simulator dylibs as libgdble.ios.xcframework and validate it.
# Usage: scripts/build-ios.sh [--out addons/gdble]
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo_root"

out="addons/gdble"
while [ "$#" -gt 0 ]; do
    case "$1" in
        --out) out="${2:?--out needs a directory}"; shift 2 ;;
        *) echo "usage: $0 [--out DIR]" >&2; exit 2 ;;
    esac
done

version="$(python3 - <<'PY'
import re
print(re.search(r'^version\s*=\s*"([^"]+)"', open("Cargo.toml", encoding="utf-8").read(), re.M).group(1))
PY
)"
target_dir="${CARGO_TARGET_DIR:-target}"
# Slice -> Rust target, framework platform and minimum OS. rustc floors the arm64 simulator at 14.0.
slices=(
    "ios-arm64:aarch64-apple-ios:iPhoneOS:13.0"
    "ios-arm64-simulator:aarch64-apple-ios-sim:iPhoneSimulator:14.0"
)

export IPHONEOS_DEPLOYMENT_TARGET=13.0
for entry in "${slices[@]}"; do
    IFS=: read -r _ triple _ _ <<<"$entry"
    cargo build --locked --release --target "$triple"
done

stage="$(mktemp -d)"
trap 'rm -rf "$stage"' EXIT
for entry in "${slices[@]}"; do
    IFS=: read -r slice triple platform min_os <<<"$entry"
    framework="$stage/$slice/libgdble.framework"
    mkdir -p "$framework"
    cp "$target_dir/$triple/release/libgdble.dylib" "$framework/libgdble"
    install_name_tool -id @rpath/libgdble.framework/libgdble "$framework/libgdble"
    cat > "$framework/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleExecutable</key><string>libgdble</string>
    <key>CFBundleIdentifier</key><string>org.gdble.ios</string>
    <key>CFBundleName</key><string>libgdble</string>
    <key>CFBundlePackageType</key><string>FMWK</string>
    <key>CFBundleInfoDictionaryVersion</key><string>6.0</string>
    <key>CFBundleShortVersionString</key><string>$version</string>
    <key>CFBundleVersion</key><string>$version</string>
    <key>CFBundleSupportedPlatforms</key><array><string>$platform</string></array>
    <key>MinimumOSVersion</key><string>$min_os</string>
</dict>
</plist>
PLIST
    plutil -lint "$framework/Info.plist"
done

mkdir -p "$out"
rm -rf "$out/libgdble.ios.xcframework"
xcodebuild -create-xcframework \
    -framework "$stage/ios-arm64/libgdble.framework" \
    -framework "$stage/ios-arm64-simulator/libgdble.framework" \
    -output "$out/libgdble.ios.xcframework"

python3 "$repo_root/scripts/validate-ios-xcframework.py" "$out/libgdble.ios.xcframework" --version "$version"
