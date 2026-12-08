# Restore Point: v2.0.0 release rebuild (force-tag to current master)

Date: 2026-07-11
User confirmation: "Yes, it works correctly" (rebuilt v2.0.0 GUI, double-checked)
Verified artifact: decode-rust-gui-linux_2.0.0_x86_64.AppImage
Restore zip: RESTOREPOINT_V2.0.0_REBUILD_20260711.zip
AppImage sha256: a06bc1ad09e1c3e57be0a041b8eea0d6b2871e37c56fbdfbf99583a9c7a2c3af

## Problem
Published release `v2.0.0` (tag at 8e993d1) shipped AppImages built on ubuntu-latest
(24.04, glibc 2.39) bundling libpython3.12 requiring GLIBC_2.38. Failed on this
glibc 2.35 host with `GLIBC_2.38 not found`, exit 255. The glibc-portability fix
(a995144 ubuntu-22.04 runner; 2ff83a3 arm64 split) existed only on master, not in
the released tag.

## What was done
1. Deleted published v2.0.0 release (kept tag).
2. Force-moved v2.0.0 tag: 8e993d1 -> 236724f (master), force-pushed to fork.
3. Dispatched build.yml (workflow_dispatch, create_release=true, release_tag=v2.0.0),
   CI run 29139112903 — all 6 jobs succeeded.
4. Cleaned up 6 duplicate _v2.0.0_ assets (created by build_linux_decode.yml's
   tag-push release job); release now has exactly 5 canonical _2.0.0_ assets.
5. Committed ac091cc: gated build_linux_decode.yml release job to workflow_dispatch
   only to prevent future duplicate-release collisions on tag push.

## Verification (hard data, this host: Linux Mint, glibc 2.35, X11)
- Smoke `list-profiles` (APPIMAGE_EXTRACT_AND_RUN=1, MICROARCH=x86-64-v1): exit 0,
  64 profiles, no stderr, PAL_VHS present (12 matches).
- GUI launch: window opened, user double-checked and confirmed "Yes, it works
  correctly." stderr only benign Qt warnings (icc profile size sanity, Adwaita-Dark
  style override ignored) — identical to known-working master build.
- Tag remote sha verified = 236724f = master HEAD at build time.
- Release assets after cleanup (5): decode-rust-gui-{linux_2.0.0_{arm64,x86_64}.zip,
  macos_2.0.0_{arm64,x86_64}.dmg, windows_2.0.0_x86_64.exe}.

## Build provenance
- CI run: https://github.com/harrypm/tape-decode-rust/actions/runs/29139112903
- Release: https://github.com/harrypm/tape-decode-rust/releases/tag/v2.0.0
- Tag v2.0.0 -> 236724f (glibc-portable x86_64 build on ubuntu-22.04)
- Master after this work: ac091cc (workflow gating fix; does not affect built artifacts)

## Known limitation
arm64 AppImage still requires glibc 2.39 (upstream PyQt6 aarch64 wheel is
manylinux_2_39 only; no portable arm64 wheel exists). Not fixable in workflow config.

## Restore instructions
To return to this known-good state:
1. `git reset --hard 236724f` on master (or keep ac091cc; the workflow fix is safe).
2. Unzip RESTOREPOINT_V2.0.0_REBUILD_20260711.zip to recover the verified AppImage.
3. Verify on a glibc 2.35 host:
   `APPIMAGE_EXTRACT_AND_RUN=1 ./decode-rust-gui-linux_2.0.0_x86_64.AppImage list-profiles`
   (expect exit 0, 64 profiles) and launch the GUI (expect window opens in ~3s).
