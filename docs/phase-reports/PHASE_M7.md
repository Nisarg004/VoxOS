# M7: Packaging: report

**Status: built, gate pending** (needs the user: a fresh macOS user account, and an Apple Developer ID for
notarization). Environment: Apple M4 Pro, macOS 27, 2026-12-18. ADR-0034.

## Gate (MIGRATE.md §6, M7)
| Criterion | Result | Evidence |
|---|---|---|
| clean install on a fresh macOS user account works end to end | **pending (user)**. Closest check done: the DMG copied to a temp folder with a space in its name, run with an empty environment (`env -i`, no PATH beyond /usr/bin:/bin, empty support folder, no keys): signature valid before and after, 147 brain modules import from the app only, no torch/laya, Playwright's driver starts, the app starts its own brain and IPC p95 0.27 ms | `scripts/verify_release.sh` |
| hardened runtime, Developer ID, notarization, stapling | hardened runtime on all 15 Mach-O files (14 in the brain + the app); Developer ID and notarization **pending** | `codesign -dvv` |
| Sparkle | **not built** (needs a key and a host) | ADR-0034 |
| DMG + install.sh + SHA256SUMS + cask | DMG 122–142 MB (app 263 MB); install.sh tested from a local URL: installs a valid app, refuses a wrong checksum; cask **not done** (no release yet) | below |
| release workflow with SBOM; supply-chain CI | `release.yml` (draft release on tag), CycloneDX SBOM (40 packages), `security.yml`; zizmor: no findings; pip-audit: no known vulnerabilities in the 41 shipped packages. **Not run on GitHub yet** (not pushed) | below |
| `docs/VERIFICATION_REPORT.md` (PRD §12.1) | **not written**: needs the paid suite runs | — |

## Found on the way
- The first release builds carried the build folder, including the user name: in compiled files Python cached
  while installing, in sysconfig, in `direct_url.json`, in libpython's install name and in the Swift binary's debug
  map. All removed, and `verify_release.sh` now fails on any of them.

## Times
`make release` 51 s from a cold Swift build, ~18 s after; `make verify-release` ~10 s.
