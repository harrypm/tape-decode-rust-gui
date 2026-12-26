# Restore point: tape sync merged (2026-12-26)

- `master` at `e468761` (`origin/master` on GitHub): the CVBS-decode port, the CVBS sync work and the tape sync work.
- `RESTOREPOINT_TAPE_SYNC_20261226.zip`: `git archive` of that commit, without `restorepoints/`.
- State: the user reported "This is good merge". Serial and 6-thread output
  byte-identical on four tapes; `cargo test` 11 passed. Tape output differs
  from v4.4.1 (per-line levels at the line start, syncConf rule, fewer false
  skipped-field faults). Details in `prompt_logs/CVBS_SYNC_IMPROVEMENTS_20261226.md`.
- Not built: Windows, macOS. Not pushed to Forgejo: its server was down
  (Docker stopped on Numbers-Server, cache drive full).
- Restore: unzip, or `git checkout e468761`.