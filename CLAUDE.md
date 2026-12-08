# tape-decode development rules

## General practices (own development and deliberate divergences)

- `Result` is only for data-dependent failures (the signal, I/O). Anything
  that can only go wrong through an invalid or inconsistent `DecoderSpec` is
  an invariant: validate it once at spec construction, then
  `expect`/`assert!`/`unreachable!` with the invariant stated. No `Result`
  plumbing for invariants.
- The sample domain is f32. Use f64 only where precision demonstrably needs
  it (phase integrals over a field, least-squares normal equations, values
  above 2^24 such as sample rates), keep it in scalars or line-sized windows,
  and never materialize a field-sized f64 buffer: stream the computation.
  Construction-time filter design may be f64.
- Filters are SOS; no transfer-function (b, a) filters.
- Avoid interfield state. Decide from the current field where the
  information is there (e.g. odd/even line clustering instead of a
  flywheel). State that must persist lives in the decoder's explicit
  inter-field structs and must stay correct when multithreaded workers start
  fresh mid-tape; canonicalize at write time rather than letting output
  depend on a worker-local count.
- Hot kernels live in `optimized/`: explicit SIMD where the compiler bundles
  too narrowly, lookup tables sized to stay cache resident, bounds
  established by construction rather than per-sample checks.
- Vectorize by preference in this order: plain code the compiler
  vectorizes, then portable SIMD (`std::simd` under the nightly cfg with a
  plain fallback), then arch-specific intrinsics. A preference, not a rule:
  step down a level when the measured gap is too big.
- We assume x86-64-v3 as baseline target, v1/v2 performance is unimportant.
- Don't carry fields, parameters or options that nothing reads; delete
  machinery the moment it becomes dead.
- CLI is conventional clap: `--kebab-case`, value enums. Profiles express
  format differences; options express user choices.
- Code reads as the plain correct behaviour: no tombstones, no history, no
  remarks about what some other implementation does. That story belongs in
  the commit body.
- One commit per logical change.

## Tape format names (hard rule)

- The launcher's Format dropdown shows full tape format names, fixed in
  `decode_detect.FORMAT_LABELS`: VHS, S-VHS, Betamax (β), SuperBeta (β),
  Betacam (β), Video8, Hi8, U-matic, Video 2000, Philips VCR, EIAJ Type I,
  1" Type-B, 1" Type-C, 2" Quad, VHD (Video High Density).
- Do not alter them: no shortening, abbreviating, restyling or swapping in
  symbols. Change one only when the user explicitly asks for that change,
  and then change `FULL_FORMAT_NAMES` in `decode_selftest.py` with it; the
  self-test fails otherwise.
- A new format gets its full name added to both.

## Release naming (hard rule)

- Every GitHub release is titled `Tape Decode vX.Y.Z`, with its tag `vX.Y.Z`.
  `build.yml` sets the title when it creates or refreshes a release; a
  release made or edited by hand uses the same form. Never a bare tag or any
  other wording.

## Launcher screenshots and docs

- Screenshot examples of the launcher are dark mode: render them with
  `scripts/dev/render_launcher_screenshots.py`, which applies the launcher's
  own Fusion dark theme, never with Qt's light default. Re-render after a
  visible form change and attach them to the release.
- Session logs go in `prompt_logs/`, restore points (zips, git bundles and
  their notes) in `restorepoints/`; nothing of either at the repository root.
