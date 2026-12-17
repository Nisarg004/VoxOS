#!/usr/bin/env bash
# Installs the latest VoxOS release for this Mac into /Applications, after checking its SHA-256.
#   curl -fsSLO https://raw.githubusercontent.com/Nisarg004/VoxOS/main/scripts/install.sh && bash install.sh
#   VOXOS_RELEASE_URL=<base url holding SHA256SUMS + the DMG>   VOXOS_INSTALL_DIR=<folder>
set -euo pipefail
BASE="${VOXOS_RELEASE_URL:-https://github.com/Nisarg004/VoxOS/releases/latest/download}"
DEST="${VOXOS_INSTALL_DIR:-/Applications}"
die() { echo "$*" >&2; exit 1; }
main() {
  [[ "$(uname -s)" == Darwin ]] || die "VoxOS needs macOS."
  local major arch name
  major="$(sw_vers -productVersion | cut -d. -f1)"
  ((major >= 14)) || die "VoxOS needs macOS 14 or newer."
  arch="$(uname -m)"
  T="$(mktemp -d)"
  trap 'hdiutil detach -quiet "$T/mnt" 2>/dev/null || true; rm -rf "${T:?}"' EXIT
  curl -fsSL -o "$T/SHA256SUMS" "$BASE/SHA256SUMS" || die "No release found at $BASE"
  name="$(awk '{print $2}' "$T/SHA256SUMS" | grep -E "^VoxOS-[0-9A-Za-z.]+-$arch[.]dmg$" | head -1)" || true
  [[ -n "$name" ]] || die "This release has no build for $arch."
  echo "Downloading $name"
  curl -fL --progress-bar -o "$T/$name" "$BASE/$name"
  (cd "$T" && grep -F "  $name" SHA256SUMS | shasum -a 256 -c - >/dev/null 2>&1) ||
    die "The checksum doesn't match: not installed."
  mkdir "$T/mnt"
  hdiutil attach -quiet -nobrowse -readonly -mountpoint "$T/mnt" "$T/$name"
  codesign --verify --deep --strict "$T/mnt/VoxOS.app" || die "The app's signature is broken: not installed."
  if pgrep -xq VoxOS; then die "VoxOS is running: quit it first, then run this again."; fi
  # The old version goes to the Trash only after the new one is copied in full.
  ditto "$T/mnt/VoxOS.app" "$DEST/.VoxOS-new.app"
  if [[ -e "$DEST/VoxOS.app" ]]; then
    mv "$DEST/VoxOS.app" "$HOME/.Trash/VoxOS $(date +%Y-%m-%d-%H%M%S).app"
  fi
  mv "$DEST/.VoxOS-new.app" "$DEST/VoxOS.app"
  echo "Installed $DEST/VoxOS.app. Open it from there; it will ask for the permissions it needs."
}
main
