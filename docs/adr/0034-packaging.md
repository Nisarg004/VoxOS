# ADR-0034: A release build that carries its own brain

- Status: Proposed (M7, 2026-12-18). Built and checked locally; notarization, Sparkle and a published release wait
  for the Apple Developer ID and a hosting decision.
- Source: MIGRATE A10, §6 M7; PRD Phase 10. ADR-0033 made Laya optional, so the shipped brain has no PyTorch.

## Decisions
1. **The brain ships inside the app** (`Contents/Resources/brain`): a standalone CPython 3.12 from uv's
   python-build-standalone, the brain's wheel, and the packages in `uv.lock` without `dev` and `laya`, each checked
   against its hash (`--require-hashes`, wheels only). The app starts it with `-I -B -u`: none of the user's Python
   settings get in, no `.pyc` is written into the signed app (they are compiled at build time, `unchecked-hash`),
   and the READY line is not buffered. A development app (`VoxOSBrainDir`) and `VOXOS_BRAIN_PYTHON` still work.
2. **Nothing of the build machine ships.** Debug-map entries are stripped from the Swift binary. The build folder is
   removed from sysconfig, `direct_url.json` and libpython's install name. `verify_release.sh` fails on any path of
   the machine or its user name anywhere in the app.
3. **Signing inside out with the hardened runtime.** Python and Playwright's Node get `Brain.entitlements` (JIT for
   Node; library validation off, because extensions without an Apple Team ID aren't "same team"). The app keeps its
   own entitlements. Identity: `VOXOS_SIGN_IDENTITY`, else "VoxOS Dev", else ad hoc (CI). With a Developer ID,
   `--timestamp` is added; notarization and stapling are the next steps (docs/RELEASE.md).
4. **Distribution:** DMG + CycloneDX SBOM + SHA256SUMS. `scripts/install.sh` checks the checksum and the signature,
   refuses while VoxOS runs, copies the new app in full before moving the old one to the Trash, and never removes
   quarantine. A `v*` tag makes a **draft** GitHub release; a person publishes it.
5. **Supply chain:** every GitHub Action pinned to a commit; `contents: read` by default; checkout without stored
   credentials; `security.yml` runs pip-audit on what ships, zizmor on the workflows and CodeQL (Python) weekly and on
   every push. gitleaks and cargo-deny are not added: no licence needed for the first is decided, and there is no
   Rust yet (M5).

## Not done
- Notarization and stapling (Apple Developer ID; the user has to get one). Until then Gatekeeper rejects the app,
  and users must allow it in System Settings.
- Sparkle updates (needs an EdDSA key kept off this repo and a place to host the appcast: user decisions).
- Intel Macs (arm64 build only), a Homebrew cask (needs a published release), Laya as a download from Settings.
- A clean install on a fresh macOS user account (the M7 gate): needs the user, since it means logging in as another
  user.
