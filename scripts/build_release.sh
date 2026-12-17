#!/usr/bin/env bash
# A release build that needs nothing from this repo (ADR-0034): VoxOS.app with its own Python and brain (no
# PyTorch/Laya), a DMG and SHA256SUMS in build/release/. Then run scripts/verify_release.sh.
#   VERSION=x.y.z (default 0.1.0)   VOXOS_SIGN_IDENTITY="Developer ID Application: ..." (default: as build_app.sh)
# NOT notarized: that needs an Apple Developer ID (see docs/RELEASE.md).
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export VERSION="${VERSION:-0.1.0}"
OUT="$REPO/build/release"
WORK="$REPO/build/release-work"
APP="$OUT/VoxOS.app"
DMG="$OUT/VoxOS-$VERSION-$(uname -m).dmg"
LOG="$REPO/build/logs/release-app.log"
rm -rf "${REPO:?}/build/release" "${REPO:?}/build/release-work"
mkdir -p "$OUT" "$WORK" "$(dirname "$LOG")"

# The Swift build and the brain don't depend on each other.
CONFIG=release APP="$APP" "$REPO/scripts/build_app.sh" >"$LOG" 2>&1 &
swift_pid=$!

cd "$REPO/brain"
# Exactly the versions in uv.lock, each checked against its hash; a standalone Python that runs from any folder.
uv export -q --no-header --frozen --no-dev --extra mcp --no-emit-project -o "$WORK/requirements.txt"
uv build -q --wheel -o "$WORK"
uv python install -q 3.12 --install-dir "$WORK/python" --no-bin
PY="$(echo "$WORK"/python/cpython-3.12.*)"
[[ -x "$PY/bin/python3.12" ]] || { echo "no standalone Python in $WORK/python" >&2; exit 1; }
pip=(uv pip install -q --python "$PY/bin/python3.12" --break-system-packages --link-mode copy --no-deps)
"${pip[@]}" --only-binary :all: --require-hashes -r "$WORK/requirements.txt"
"${pip[@]}" "$WORK"/*.whl
# Compiled now (the app is signed and starts Python with -B); unchecked: file times change when copied.
# -f: Python already cached some files while installing, with this folder in them.
"$PY/bin/python3.12" -I -m compileall -f -q -j 0 --invalidation-mode unchecked-hash -s "$PY" "$PY/lib/python3.12" \
  >/dev/null || true  # the standard library's own test files include invalid syntax on purpose

# This build folder (and so the builder's user name) must not ship: uv writes it into sysconfig, pip into
# direct_url.json. "/install" is what the standalone Python has there before uv rewrites it.
sed -i '' "s|${PY:?}|/install|g" "$PY"/lib/python3.12/_sysconfigdata_*.py
"$PY/bin/python3.12" -I -m compileall -f -q --invalidation-mode unchecked-hash -s "$PY" "$PY"/lib/python3.12/_sysconfigdata_*.py
find "$PY/lib/python3.12/site-packages" -name direct_url.json -delete
install_name_tool -id @rpath/libpython3.12.dylib "$PY/lib/libpython3.12.dylib" 2>/dev/null  # uv set it to this folder
# Copied without what isn't needed at run time (scripts in bin/ also hold this machine's paths).
mkdir -p "$WORK/brain/bin"
cp "$PY/bin/python3.12" "$WORK/brain/bin/python3.12"
rsync -a --exclude '/python3.12/test/' --exclude '/python3.12/idlelib/' --exclude '/python3.12/tkinter/' \
  --exclude '/python3.12/turtledemo/' --exclude '/python3.12/ensurepip/' --exclude '/python3.12/lib-dynload/_tkinter*' \
  --exclude '/python3.12/site-packages/pip*' --exclude '/tcl*' --exclude '/tk*' --exclude '/itcl*' --exclude '/thread*' \
  --exclude '/libtcl*' --exclude '/libtk*' --exclude '/pkgconfig/' "$PY/lib/" "$WORK/brain/lib/"
cp "$WORK/requirements.txt" "$WORK/brain/requirements.lock.txt"

wait "$swift_pid" || { tail -30 "$LOG" >&2; exit 1; }
ditto "$WORK/brain" "$APP/Contents/Resources/brain"
plutil -remove VoxOSBrainDir "$APP/Contents/Info.plist"  # a path on this machine
strip -S "$APP/Contents/MacOS/VoxOS"  # debug map entries name the build folders (the user name)

# Sign inside out: every program and library first, the app last.
if [[ -z "${VOXOS_SIGN_IDENTITY:-}" ]]; then
  VOXOS_SIGN_IDENTITY="-"
  if security find-identity -p codesigning 2>/dev/null | grep -q '"VoxOS Dev"'; then VOXOS_SIGN_IDENTITY="VoxOS Dev"; fi
fi
sign=(codesign --force --options runtime --sign "$VOXOS_SIGN_IDENTITY")
[[ "$VOXOS_SIGN_IDENTITY" != "Developer ID"* ]] || sign+=(--timestamp)
find "$APP/Contents/Resources/brain" -type f \( -perm -100 -o -name '*.so' -o -name '*.dylib' \) -print0 |
  xargs -0 file --no-pad --separator '|' | awk -F'|' '/Mach-O/ && !/for architecture/ {print $1}' >"$WORK/macho.txt"
echo "signing $(wc -l <"$WORK/macho.txt" | tr -d ' ') programs and libraries as $VOXOS_SIGN_IDENTITY"
tr '\n' '\0' <"$WORK/macho.txt" |
  xargs -0 "${sign[@]}" --entitlements "$REPO/apps/mac/VoxOS/Brain.entitlements" 2>"$WORK/sign.log" ||
  { tail -5 "$WORK/sign.log" >&2; exit 1; }
"${sign[@]}" --entitlements "$REPO/apps/mac/VoxOS/VoxOS.entitlements" "$APP"
codesign --verify --deep --strict "$APP"

mkdir "$WORK/dmg"
ditto "$APP" "$WORK/dmg/VoxOS.app"
ln -s /Applications "$WORK/dmg/Applications"
hdiutil create -quiet -volname VoxOS -srcfolder "$WORK/dmg" -format UDZO -ov "$DMG"
[[ "$VOXOS_SIGN_IDENTITY" == "-" ]] || codesign --force --sign "$VOXOS_SIGN_IDENTITY" "$DMG"
# What is inside: every Python package of the shipped brain (CycloneDX); the Swift app has no dependencies.
uvx -q --from "cyclonedx-bom==9.0.2" cyclonedx-py environment --of JSON --output-reproducible \
  -o "$OUT/VoxOS-$VERSION-sbom.cdx.json" "$APP/Contents/Resources/brain/bin/python3.12"
(cd "$OUT" && shasum -a 256 "$(basename "$DMG")" "VoxOS-$VERSION-sbom.cdx.json" >SHA256SUMS)
rm -rf "${REPO:?}/build/release-work"
du -sh "$APP" "$DMG"
cat "$OUT/SHA256SUMS"
