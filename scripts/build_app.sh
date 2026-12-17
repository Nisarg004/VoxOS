#!/usr/bin/env bash
# Builds build/VoxOS.app from the SwiftPM package in apps/mac and signs it.
#   CONFIG=debug|release (default debug)
#   VOXOS_SIGN_IDENTITY="<identity>" for a stable identity (keeps TCC grants across builds). If unset and the
#   self-signed "VoxOS Dev" code-signing identity is in the keychain, that one is used. Otherwise: ad hoc.
#   APP=<path> where to build it (default build/VoxOS.app); VERSION=x.y.z (default 0.1.0)
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONFIG="${CONFIG:-debug}"
PACKAGE="$REPO/apps/mac"
ENTITLEMENTS="$PACKAGE/VoxOS/VoxOS.entitlements"
APP="${APP:-$REPO/build/VoxOS.app}"
VERSION="${VERSION:-0.1.0}"
[[ "$APP" == *.app ]] || { echo "APP must end in .app: $APP" >&2; exit 2; }  # it is replaced below

swift build -c "$CONFIG" --package-path "$PACKAGE" --product VoxOS
BIN_DIR="$(swift build -c "$CONFIG" --package-path "$PACKAGE" --show-bin-path)"

rm -rf "${APP:?}"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$BIN_DIR/VoxOS" "$APP/Contents/MacOS/VoxOS"
# Bundled fonts (OFL, with their licence files): VoxFace looks in Resources/Fonts first.
cp -R "$PACKAGE/Packages/VoxFace/Sources/VoxFace/Resources/Fonts" "$APP/Contents/Resources/Fonts"

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>CFBundleIdentifier</key>
	<string>com.voxos.app</string>
	<key>CFBundleName</key>
	<string>VoxOS</string>
	<key>CFBundleDisplayName</key>
	<string>VoxOS</string>
	<key>CFBundleExecutable</key>
	<string>VoxOS</string>
	<key>CFBundlePackageType</key>
	<string>APPL</string>
	<key>CFBundleShortVersionString</key>
	<string>$VERSION</string>
	<key>CFBundleVersion</key>
	<string>1</string>
	<key>CFBundleInfoDictionaryVersion</key>
	<string>6.0</string>
	<key>LSUIElement</key>
	<true/>
	<key>LSMinimumSystemVersion</key>
	<string>14.0</string>
	<key>NSMicrophoneUsageDescription</key>
	<string>VoxOS listens to your voice commands while you hold push-to-talk.</string>
	<key>NSAppleEventsUsageDescription</key>
	<string>VoxOS controls scriptable apps (like Finder or Mail) when you ask it to.</string>
	<key>NSContactsUsageDescription</key>
	<string>VoxOS finds the person you name in a message (for example "Ravi ko WhatsApp pe likho …") to open a draft to them. Nothing is sent without you.</string>
	<key>NSRemindersFullAccessUsageDescription</key>
	<string>VoxOS adds reminders when you ask it to, and reads back the one it added.</string>
	<key>NSCalendarsFullAccessUsageDescription</key>
	<string>VoxOS adds calendar events when you ask it to, and reads back the one it added.</string>
	<key>VoxOSBrainDir</key>
	<string>$REPO/brain</string>
</dict>
</plist>
PLIST
plutil -lint "$APP/Contents/Info.plist" >/dev/null

# The self-signed dev cert shows as CSSMERR_TP_NOT_TRUSTED (so not under -v), but codesign can use it and the
# designated requirement (certificate leaf hash) is stable, which is all TCC needs.
if [[ -z "${VOXOS_SIGN_IDENTITY:-}" ]] && security find-identity -p codesigning 2>/dev/null | grep -q '"VoxOS Dev"'; then
  VOXOS_SIGN_IDENTITY="VoxOS Dev"
fi
if [[ -n "${VOXOS_SIGN_IDENTITY:-}" ]]; then
  codesign --force --sign "$VOXOS_SIGN_IDENTITY" --options runtime --entitlements "$ENTITLEMENTS" "$APP"
else
  codesign --force --sign - --entitlements "$ENTITLEMENTS" "$APP"
  echo "WARNING: signed ad hoc (VOXOS_SIGN_IDENTITY not set). macOS privacy (TCC) grants are tied to the" >&2
  echo "         code signature, so permissions will reset on every rebuild. Set VOXOS_SIGN_IDENTITY to a" >&2
  echo "         stable identity (see 'security find-identity -v -p codesigning')." >&2
fi
codesign --verify --strict "$APP"

echo "$APP"
