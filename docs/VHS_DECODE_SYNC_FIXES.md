# Sync fixes to carry to vhs-decode (Python)

Notes for an upstream commit series against `oyvindln/vhs-decode`, branch
`vhs_decode`. Line numbers are those of commit `15e480ac` (2026-12-08). Each
section says what the Python code does today, the change to make, and the
measurement behind it.

None of the Python changes below has been written or run. The measurements
are from the Rust decoder, on the captures listed at the end.

The Rust work is on two branches. `feat/cvbs-sync` holds fixes 1, 2, 5 and 6
for baseband (CVBS) profiles only, with tape profiles decoding byte-identical
to before. `feat/tape-sync`, on top of it, gives tape fixes 1, 2 and 5 and
adds fixes 3 and 4.

| # | Fix | Rust branch | Python location | Python status |
|---|-----|-------------|-----------------|---------------|
| 1 | Per-line blanking and sync tip in the hsync refinement | cvbs-sync (CVBS), tape-sync (tape) | `vhsdecode/sync.pyx` `refine_linelocs_hsync` (1031-1043) | Mostly there; window is fixed at 8-9 us |
| 2 | Level percentiles over a sampling of the field | cvbs-sync (CVBS), tape-sync (tape) | `vhsdecode/field.py` `get_pulses` (1264-1268) | To do (speed only) |
| 3 | Closing vertical interval filed as the opening one | tape-sync | `vhsdecode/sync.pyx` `get_first_hsync_loc` (302-311) | To do |
| 4 | Interval found end before start votes on field order | tape-sync | `vhsdecode/sync.pyx` `get_first_hsync_loc` (after 331) | To do |
| 5 | `syncConf` judged on the picture lines, by time | cvbs-sync (CVBS), tape-sync (tape) | `lddecode/core.py` `compute_syncconf` (2944-2958) | To do |
| 6 | PAL lines steadied by the colour burst | cvbs-sync | `cvbsdecode/process.py` | To do (cvbs-decode only) |

## 1. Per-line blanking and sync tip in the hsync refinement

**Python today.** `refine_linelocs_hsync` already takes the blanking level as
`c_median(demod_05[zc + 8 us : zc + 9 us])` when the pulse area stays below
30 IRE, and the sync tip as a median over `zc + 1 us .. zc + 2.5 us`. The Rust
port had fallen behind: it used the previous line's porch (or the front porch)
and a mean for the sync tip, which an equalizing pulse (2.35 us) ending inside
the window dragged upwards.

**What is left to do in Python.**

- The 8 to 9 us window is fixed. It is clear of the active video on 525
  and 625 lines, but on the 405-line system (`formats.get_sys_params_405`,
  9 us sync pulse) it lies inside the sync pulse. Derive it from the system
  parameters instead:

  ```python
  porch_start = SysParams["hsyncPulseUS"] + 1.0
  porch_end = max(SysParams["activeVideoUS"][0] - 0.3, porch_start)
  ```

  The burst needs no avoiding: `demod_05` is low-passed far below it. Three
  windows were tried in Rust (this one; starting after the burst; ending
  1 us before the active video) and this one was best or equal on the
  captures.

- Reject a back porch reading that is not above `zc_threshold` (the half-sync
  level). Behind the start of a broad pulse the "porch" is still sync tip; the
  line then falls back to `prev_porch_level` as it does for a bright
  `hsync_area`.

**Measurement.** RMS departure of line starts from a straight line through
the field (input samples, lines 12 to end-12): PAL CVBS 40 MHz 0.892 -> 0.042,
NTSC CVBS 40 MHz 0.794 -> 0.054, PAL CVBS 17.9 MHz 0.066 -> 0.028; VHS
unchanged (tape timebase dominates). On hacktv's sample-exact PAL-M it is
0.000 before and 0.004 after: the per-line levels add that much noise to a
source with none.
The step of 2 to 4.4 samples at lines 5-8 and at the field end on 625-line
sources is gone.

## 2. Level percentiles over a sampling of the field

**Python today.** `FieldShared.get_pulses`:

```python
n = len(filtered_demod)
idx_5, idx_25 = int(n * 0.05), int(n * 0.25)
partitioned = np.partition(filtered_demod, (idx_5, idx_25))
```

over the whole field (800 thousand samples at 40 MHz).

**Change.** Partition an even sampling; the estimate only starts the slicing,
and the levels used afterwards are measured on the pulses it finds:

```python
sampled = filtered_demod[:: max(1, -(-n // 32768))]
m = len(sampled)
idx_5, idx_25 = int(m * 0.05), int(m * 0.25)
partitioned = np.partition(sampled, (idx_5, idx_25))
```

**Measurement.** In Rust the full selection was 19 % of the instructions of a
single-threaded PAL CVBS decode (callgrind). Field count, positions and order are unchanged on all test
captures; on the two CVBS captures and PAL VHS the picture is bit-identical,
on NTSC VHS SP one row of one field differs, on NTSC VHS LP 0.8 % of rows
differ (0.01 % by more than 256 codes). The gain in Python will be smaller in
proportion, as `np.partition` is a small part of its field time.

## 3. Closing vertical interval filed as the opening one

**Python today.** `get_first_hsync_loc`, lines 302-311:

```python
if (
    group == 0 and
    validpulses_start[i] > validpulses_start[0] + field_lines[0] * meanlinelen
):
    group = 4
    field_group = 2
```

A field following another is read from about its opening interval. When the
pulse train starts inside that interval, or the interval is not detected, the
closing interval starts a line or two short of a full field after the first
pulse and is written into the opening group's slots.

**Change.** For a field with a previous field (`prev_first_field != -1`), use
half a field as the boundary; keep the full field for a first field, which is
read from an arbitrary position:

```python
closing_from = (
    (field_lines[0] + field_lines[1]) / 4.0 if prev_first_field != -1 else field_lines[0]
) * meanlinelen
...
if group == 0 and validpulses_start[i] > validpulses_start[0] + closing_from:
```

Half a field unconditionally is wrong: decodes started mid-field then emit a
first field placed before the start of the data (seen at 5 or 6 of 24 start
offsets on each of four captures).

**Effect in Python.** Python flips `prev_first_field` without counting the
fields elapsed, so the misfiled interval does not flip the order directly as
it did in Rust. It still feeds `vblank_pulses[0..4]` with the closing
interval's positions and `field_order_lengths[0..2]` with the closing
interval's spacings, which are scored against the opening interval's expected
lengths (the opposite ones on 625 lines).

**Measurement (Rust).** NTSC VHS LP, 1046 fields: 6 skipped-field faults and 6
duplicated fields -> 0. PAL VHS SP with a tracking shift, 10811 fields:
clusters of false skipped-field faults 30 -> 3, faults 99 -> 43, duplicated
fields 82 -> 26.

## 4. Interval found end before start votes on field order

**Python today.** After the pulse loop (line 331) `field_order_lengths` goes
straight into the consensus count.

**Change.** An interval whose last equalizing pulse (`vblank_pulses[3 + g]`)
was found at or before its first (`vblank_pulses[0 + g]`) is two misread
fragments; drop both of its spacings:

```python
for g, fg in ((0, 0), (4, 2)):
    first, last = vblank_pulses[g], vblank_pulses[3 + g]
    if first != -1 and last != -1 and last <= first:
        field_order_lengths[fg] = -1
        field_order_lengths[1 + fg] = -1
```

**Measurement (Rust).** On the tracking-shift capture one field had both
intervals reversed and all four spacings matching the wrong order, which
overrode the cadence at confidence 100. Faults 43 -> 41, duplicated fields
26 -> 24; no change on the other captures.

## 5. `syncConf` judged on the picture lines, by time

**Python today.** `lddecode/core.py` `compute_syncconf`:

```python
lld = np.diff(self.linelocs[self.lineoffset : self.lineoffset + self.linecount])
lld2 = np.diff(lld)
lld2max = np.max(lld2)
if lld2max > 4:
    newconf = int(50 - (5 * np.sum(lld2max > 4)))
```

Three problems on tape: the head switch at the foot of every field and the
half lines of the vertical interval exceed 4 samples on nearly every field;
4 samples is 0.1 us at 40 MHz but 0.4 us at 10 MHz; and only a lengthening
counts (`np.max` of a signed value).

**Change.** This is ld-decode code shared with LaserDisc, so override it in
`vhsdecode` (`FieldShared`) rather than editing `lddecode/core.py`:

```python
def compute_syncconf(self):
    first = self.lineoffset + 12
    last = self.lineoffset + self.linecount - 12
    lld2 = np.diff(self.linelocs[first:last], n=2)
    step = np.max(np.abs(lld2)) if len(lld2) else 0
    newconf = 45 if step > 0.2 * self.rf.freq else 100
    self.sync_confidence = min(self.sync_confidence, newconf)
    return int(self.sync_confidence)
```

(`self.rf.freq` is the sample rate in MHz, so `0.2 * freq` is 0.2 us.)

**Measurement (Rust).** Fields at 45: PAL VHS 20 MHz 279 of 519 -> 11; NTSC
VHS 20 MHz 712 of 759 -> 1; NTSC VHS LP 40 MHz 1038 of 1042 -> 905 of 1046.
On simulated wobbling CVBS (below) the old rule marks every field; the new
one 4 to 6 of about 300 with 38 dB of noise. Picture data unchanged. The limit of 0.2 us and the 12-line margins are
choices made on these captures, not derived values.

## 6. PAL lines steadied by the colour burst (cvbs-decode)

**Python today.** cvbs-decode times PAL lines by their sync edge alone
(`refine_linelocs_burst` is overridden to do nothing; ld-decode's PAL path
uses the LaserDisc pilot burst, which a composite source has none of).

**Change.** After the hsync refinement, for each line with a burst:

1. Resample the field to 4fsc and measure the burst phase `p` against a
   subcarrier whose cosine peaks on the line's first output sample (I/Q sums
   over the burst gate with the DC removed).
2. Form `d = 2 * (p + slip * row)` degrees, where `slip = 360 * (fsc *
   line_period - outlinelen / 4)` is 0.576 on 625 lines and 0 on PAL-M.
   Doubling removes the burst's line-by-line swing, the slip term the 25 Hz
   offset.
3. The line's departure is `wrap(d - trend)`, the trend being the median of
   the 33 lines around it taken about their circular mean.
4. Leave the field alone if the mean resultant length of the departures is
   under 0.5; skip lines whose departure is more than 5 MADs beyond the
   field's median; move the others by `departure / 180` output samples.

A local trend rather than one phase per field keeps a subcarrier that
wanders against the sync, or steps at a recorder's head switch, out of the
line timing.

**Measurement (Rust).** Simulated sources, picture RMS error against the
decode of the undistorted source (IRE, median field): 38 dB noise with head
switch steps 2.12 -> 1.06; 24 dB with dropouts 10.77 -> 6.24; no noise
0.126 -> 0.145. Captures, scatter of decoded lines about their 33-line
trend (burst degrees, sync edge output samples): PAL HackDAC 1.040, 0.0174
-> 0.557, 0.0147; PAL 17.9 MHz 2.277, 0.0292 -> 0.664, 0.0183.

**Limits.** The simulation warps burst and sync together. A recorder's
composite output regenerates colour on its own crystal, so its burst does
not time its lines; no such capture was available and that case is
untested. The burst-scatter figure is what the correction minimizes; the
sync edge figure is the independent one.

## Not carried over

- **Counting elapsed fields for the cadence.** Rust derives the expected
  order from the number of fields elapsed since the previous one; Python
  flips. Not part of this series.
- **Remaining faults.** 41 faults remain on the tracking-shift capture, nearly
  all in one stretch (163 to 172 s) where the line length swings between
  1271 and 1286 samples and fully detected vertical intervals contradict the
  cadence. They were left as reported.

## Captures used

| Capture | Profile | Rate |
|---------|---------|------|
| CVBS PAL, HackDAC into MISRC | `PAL_CVBS` | 40 MHz |
| CVBS NTSC, HackDAC into MISRC V1.5 | `NTSC_CVBS` | 40 MHz |
| `VHS_PAL_India_2026.07.19` | `PAL_VHS` | 20 MHz |
| `VHS_NTSC_Spiderman_2026.07.17` | `NTSC_VHS` | 20 MHz |
| `VHS_NTSC_LP_TV_Example-2026-02-20` | `NTSC_VHS_LP` | 40 MHz |
| `630B-Tomas-Test_2_2026.07.09_00.43.25` | `PAL_VHS` | 40 MHz |
| `VHS_PAL_SP_Tape_03_2026.08.10` (tracking shift) | `PAL_VHS` | 20 MHz |
| CVBS PAL `testing_capture_2026.05.11` | `PAL_CVBS` | 17.9 MHz |
| hacktv PAL-M (synthetic) | `MPAL_CVBS` | 40.5 MHz |
| hacktv PAL and NTSC colour bars, clean and time-warped by `scripts/dev/simulate_unstable_cvbs.py` (synthetic) | `PAL_CVBS`, `NTSC_CVBS` | 40, 40.5 MHz |
