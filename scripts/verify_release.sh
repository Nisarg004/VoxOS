#!/usr/bin/env bash
# Checks the DMG as a new user would get it: checksum, signature, and that the copy runs its own brain with no
# repo, no PATH and an empty support folder. Opens no window, uses no key, doesn't touch /Applications.
# Usage: scripts/verify_release.sh [file.dmg]
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DMG="${1:-$(ls "$REPO"/build/release/VoxOS-*.dmg)}"
T="$(mktemp -d /tmp/voxrel.XXXXXX)"
trap 'hdiutil detach -quiet "$T/mnt" 2>/dev/null || true; rm -rf "${T:?}"' EXIT
ok() { echo "ok   $*"; }
bad() { echo "FAIL $*" >&2; exit 1; }

(cd "$(dirname "$DMG")" && shasum -a 256 -c SHA256SUMS >/dev/null) || bad "checksum"
ok "checksum"
mkdir "$T/mnt" "$T/home" "$T/My Apps"
hdiutil attach -quiet -nobrowse -readonly -mountpoint "$T/mnt" "$DMG"
APP="$T/My Apps/VoxOS.app"  # a space in the path on purpose
ditto "$T/mnt/VoxOS.app" "$APP"
codesign --verify --deep --strict "$APP" || bad "signature"
ok "signature"
PY="$APP/Contents/Resources/brain/bin/python3.12"
clean=(env -i HOME="$T/home" PATH=/usr/bin:/bin VOXOS_HOME="$T/home/vox" VOXOS_ENV_FILE=/nonexistent)

if grep -rlaF -e "$REPO" -e "/Users/$(id -un)/" "$APP"; then bad "a path of this machine is in the app"; fi
ok "no path of this machine (or its user name) anywhere in the app"
(cd / && "${clean[@]}" "$PY" -I -B - "$APP" <<'PYEOF') || bad "brain imports"
import importlib.util as u, pathlib, pkgutil, sys
import voxos_brain
root = pathlib.Path(sys.argv[1]).resolve()
assert pathlib.Path(voxos_brain.__file__).resolve().is_relative_to(root), voxos_brain.__file__
outside = [p for p in sys.path if p and not pathlib.Path(p).resolve().is_relative_to(root)]
assert not outside, outside
assert u.find_spec("torch") is None and u.find_spec("laya") is None
names = [m.name for m in pkgutil.walk_packages(voxos_brain.__path__, "voxos_brain.") if not m.name.endswith("__main__")]
for n in names:
    __import__(n)
print(f"     {len(names)} brain modules import")
PYEOF
ok "brain imports from the app only"
(cd / && "${clean[@]}" "$PY" -I -B -c '
import asyncio
from playwright.async_api import async_playwright
async def main():
    async with async_playwright() as p:
        assert p.chromium.name == "chromium"
asyncio.run(main())') || bad "Playwright driver"
ok "Playwright driver starts"
(cd / && "${clean[@]}" "$APP/Contents/MacOS/VoxOS" --selftest-ipc) || bad "app + brain over IPC"
ok "app starts its brain, IPC p95 < 10 ms"
codesign --verify --deep --strict "$APP" || bad "running it changed the signed app"
ok "signature still valid after running"
echo "Gatekeeper: $(spctl --assess --type execute "$APP" 2>&1 | tr '\n' ' ' || true)(expected: rejected until notarized)"
