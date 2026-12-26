# Restore point: CVBS sync improvements (2026-12-26)

- Branch `feat/cvbs-sync` at `e12852a` (eleven commits on `origin/master` b2d1983: the CVBS-decode port and the CVBS sync work).
- `RESTOREPOINT_CVBS_SYNC_20261226.zip`: `git archive` of that commit, without `restorepoints/`.
- State: the user decoded with the launcher on the Decode PC from this branch
  and reported "It works fine". Tape profiles decode byte-identically to
  b2d1983 on four tapes; `cargo test` 11 passed. Details in
  `prompt_logs/CVBS_SYNC_IMPROVEMENTS_20261226.md`.
- Not covered by that report: the PAL burst steadying on a recorder's
  composite output, Windows and macOS builds.
- Restore: unzip, or `git checkout e12852a`.