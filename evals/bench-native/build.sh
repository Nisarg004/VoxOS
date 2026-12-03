#!/usr/bin/env bash
# Builds build/VoxBench.app (VoxOS Test Bench) from evals/bench-native and signs it ad hoc.
#   CONFIG=debug|release (default debug)
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
CONFIG="${CONFIG:-debug}"
APP="$REPO/build/VoxBench.app"

swift build -c "$CONFIG" --package-path "$HERE" --product VoxBench
BIN_DIR="$(swift build -c "$CONFIG" --package-path "$HERE" --show-bin-path)"

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$BIN_DIR/VoxBench" "$APP/Contents/MacOS/VoxBench"

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>CFBundleIdentifier</key>
	<string>com.voxos.bench</string>
	<key>CFBundleName</key>
	<string>VoxOS Test Bench</string>
	<key>CFBundleDisplayName</key>
	<string>VoxOS Test Bench</string>
	<key>CFBundleExecutable</key>
	<string>VoxBench</string>
	<key>CFBundlePackageType</key>
	<string>APPL</string>
	<key>CFBundleShortVersionString</key>
	<string>0.1.0</string>
	<key>CFBundleVersion</key>
	<string>1</string>
	<key>CFBundleInfoDictionaryVersion</key>
	<string>6.0</string>
	<key>LSMinimumSystemVersion</key>
	<string>14.0</string>
	<key>NSPrincipalClass</key>
	<string>NSApplication</string>
	<key>NSHighResolutionCapable</key>
	<true/>
</dict>
</plist>
PLIST
plutil -lint "$APP/Contents/Info.plist" >/dev/null

codesign --force --sign - "$APP"
codesign --verify --strict "$APP"

echo "$APP"
