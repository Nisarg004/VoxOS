# Releasing VoxOS

## Build and check (free, local)
```
make release           # build/release/: VoxOS.app, VoxOS-<version>-arm64.dmg, the SBOM, SHA256SUMS (~20 s after the first build)
make verify-release    # the DMG as a new user gets it: checksum, signature, no build paths, brain, Playwright, IPC
VERSION=1.2.3 VOXOS_SIGN_IDENTITY="Developer ID Application: …" scripts/build_release.sh
```
Without a Developer ID the app is signed with "VoxOS Dev" (or ad hoc) and **Gatekeeper rejects it**: a user has to
allow it in System Settings > Privacy & Security.

## Publish (needs a person)
1. `git tag v1.2.3 && git push origin v1.2.3`: CI builds, checks and makes a **draft** release.
2. Read the draft, then publish it. `scripts/install.sh` installs the latest published release.

## Still to set up (user decisions)
- **Notarization**: an Apple Developer ID (paid). Then: sign with it, `xcrun notarytool submit --wait`,
  `xcrun stapler staple` on the app and the DMG; CI needs the certificate and an App Store Connect API key as secrets.
- **Updates (Sparkle)**: an EdDSA key kept outside the repo, and a URL for the appcast.
