# Release rebuild log: v2.0.0 force-rebuild from current master

Date: 2026-07-11
Operator: Oz agent
Repo: harrypm/tape-decode-rust (fork), branch master @ 236724f
Host: Linux Mint, glibc 2.35 (Ubuntu 22.04 base), x86-64, X11

## Problem (verified with hard data)
- Published release `v2.0.0` tag points at `8e993d1` (macOS runner fix).
- The glibc-portability fix commits are on master but NOT in the v2.0.0 tag:
  - `a995144` fix(ci): build AppImage on ubuntu-22.04 for glibc portability
  - `2ff83a3` fix(ci): keep arm64 AppImage on ubuntu-24.04-arm
  - confirmed: `a995144 NOT in v2.0.0 (release predates fix)`
- Release `v2.0.0` x86_64 AppImage was built on ubuntu-latest (24.04, glibc 2.39) and bundles
  `libpython3.12.so.1.0` requiring `GLIBC_2.38`.
- On this glibc 2.35 host, the release AppImage fails:
  `[PYI-...:ERROR] Failed to load Python shared library '.../libpython3.12.so.1.0':
   /lib/x86_64-linux-gnu/libm.so.6: version GLIBC_2.38 not found`  exit=255, 0 profiles.
- Master CI artifact `decode-rust-gui-linux_2.0.0-2-g2ff83a3_x86_64.AppImage` (ubuntu-22.04 build)
  runs cleanly on this host: `list-profiles` exit=0, 64 profiles; GUI window opens (user-confirmed).

## Approach (user-selected)
Force-move `v2.0.0` tag to master and rebuild (rewrites a published tag).

## Workflow constraints (from .github/workflows/build.yml)
- `release` job runs ONLY on `workflow_dispatch` with `inputs.create_release == true`
  (plain `push: tags v*` only runs build jobs, not the release job).
- `softprops/action-gh-release@v2` is used with `draft: true` and NO `allow_overwrite`.
  => the existing release must be deleted first or the upload fails on duplicate asset names.
- x86_64 AppImage matrix runner = ubuntu-22.04 (glibc portable). arm64 = ubuntu-24.04-arm
  (still needs glibc 2.39; unfixable upstream PyQt6 aarch64 wheel constraint).

## Execution sequence
1. Delete published v2.0.0 release (keep tag).
2. Force-move v2.0.0 tag to master (236724f) and force-push to fork.
3. Dispatch build.yml on master with create_release=true, release_tag=v2.0.0; monitor to success.
4. Publish the draft release (gh release edit v2.0.0 --draft=false).
5. Download new v2.0.0 x86_64 AppImage; verify on this host (smoke + GUI).
6. If confirmed working: write restore-point .md + zip the verified AppImage.

## Commands and results

### Step 1 - delete published v2.0.0 release (keep tag)
- `gh release delete v2.0.0 --repo harrypm/tape-decode-rust --yes`
- Result: Deleted release v2.0.0; tag retained. (First attempt with `--cleanup-tag false` failed: that flag takes no value in this gh version.)

### Step 2 - force-move v2.0.0 tag to master and force-push
- `git tag -f v2.0.0 master`; `git push fork -f refs/tags/v2.0.0`
- Tag moved 8e993d1 -> 236724f. Remote tag sha verified = 236724f = master HEAD.
- Side effect: tag push triggered build_linux_decode.yml run 29139051722 (push:tags)
  whose release job created a published release with _v2.0.0_ Linux zips (no 'v'
  strip in its version logic). build.yml tag-push run 29139051724 cancelled.

### Step 3 - dispatch build.yml (workflow_dispatch, create_release=true, release_tag=v2.0.0)
- CI run 29139112903: all 6 jobs succeeded (Windows exe, Linux x86_64/arm64 AppImage,
  macOS x86_64/arm64 DMG, Create GitHub release). x86_64 AppImage built on ubuntu-22.04.

### Step 4 - publish draft
- N/A: release was already published (isDraft=false). build_linux_decode.yml's
  softprops v3 (no draft flag) published it before build.yml's softprops v2 (draft:true)
  added the canonical _2.0.0_ assets to the same release.

### Step 5 - verify new v2.0.0 x86_64 AppImage on this host (glibc 2.35)
- Downloaded decode-rust-gui-linux_2.0.0_x86_64.zip from release.
- Smoke `list-profiles`: exit 0, 64 profiles, no stderr, PAL_VHS present. No GLIBC_2.38 error.
- GUI launch: window opened, user double-checked and confirmed "Yes, it works correctly."

### Step 6 - cleanup duplicate assets + workflow fix + restore point
- Deleted 6 duplicate _v2.0.0_ assets via REST DELETE (numeric IDs). Release now has
  exactly 5 canonical _2.0.0_ assets matching the release body.
- Committed ac091cc: gated build_linux_decode.yml release job to workflow_dispatch only
  (was: startsWith(github.ref,'refs/tags/') || ...). Pushed to fork master.
- Restore point: RESTOREPOINT_V2.0.0_REBUILD_20260711.{md,zip}
  (AppImage sha256 a06bc1ad09e1c3e57be0a041b8eea0d6b2871e37c56fbdfbf99583a9c7a2c3af).

## Known limitation
arm64 AppImage still requires glibc 2.39 (upstream PyQt6 aarch64 wheel). Not fixable in workflow.
