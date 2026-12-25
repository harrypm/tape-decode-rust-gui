# Restore point: CVBS-decode port (2026-12-25)

- Branch `feat/cvbs-decode` at `053fac5` (five commits on `origin/master` b2d1983), not pushed.
- `RESTOREPOINT_CVBS_DECODE_20261225.zip`: `git archive` of that commit.
- State: the user ran the launcher on the Decode PC and reported "looks good";
  the form's CVBS swap, the sidecar `medium` and the PAL-M test came after that
  and are in the zip.
  NTSC, PAL and SECAM CVBS captures decode in correct colour; tape profiles
  decode byte-identically to b2d1983. Details in
  `prompt_logs/CVBS_DECODE_PORT_20261225.md`.
- Restore: unzip, or `git checkout 053fac5` while the branch exists.
