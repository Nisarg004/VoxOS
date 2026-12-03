# ADR-0001: One SwiftPM package + script-built app bundle

**Context.** PRD §2.3 shows an Xcode project with six Swift packages under `apps/mac/Packages/`. Xcode project files (`.pbxproj`) are hard to review and merge, need Xcode to edit, and `xcodegen` is not installed. Six separate packages add six manifests for modules that always ship together.

**Decision.** A single SwiftPM package at `apps/mac/Package.swift` with library targets VoxCore, VoxEar, VoxEyes, VoxHands, VoxGuard and VoxFace. Their sources stay at the PRD paths (`apps/mac/Packages/<Name>/Sources/<Name>`), so the layout matches §2.3. The app is an executable target `VoxOS` (`apps/mac/VoxOS/`). `scripts/build_app.sh` assembles `build/VoxOS.app` (Info.plist with `LSUIElement`, entitlements, outside the App Sandbox) and signs it with `$VOXOS_SIGN_IDENTITY` (stable identity, so TCC grants persist) or ad-hoc as a fallback.

**Consequences.** Everything builds and tests from the command line and in CI (`swift build`, `swift test`). The package still opens in Xcode. If Phase 10 notarization or Sparkle integration needs an Xcode project, generate one then and record a new ADR.
