use sci_rs::signal::filter::design::Sos;
use sci_rs::signal::filter::sosfiltfilt_dyn;

const SOSFILTFILT_STACK_MAX_SECTIONS: usize = 22;

/// Narrow a designed SOS cascade to the representation used by the filter
/// runtime here. Only the coefficients are carried; the steady-state delay
/// values are re-derived at filter-run time.
pub(crate) fn narrow_sos(sos: &[Sos<f64>]) -> Vec<Sos<f32>> {
    sos.iter()
        .map(|section| {
            Sos::new(
                [
                    section.b[0] as f32,
                    section.b[1] as f32,
                    section.b[2] as f32,
                ],
                [
                    section.a[0] as f32,
                    section.a[1] as f32,
                    section.a[2] as f32,
                ],
            )
        })
        .collect()
}

pub(crate) fn sosfiltfilt_f32(sos: &[Sos<f32>], input_array: &[f32]) -> Vec<f32> {
    #[cfg(nightly_portable_simd)]
    if sos.len() == 1 && sos[0].b[2] == 0.0 && sos[0].a[2] == 0.0 {
        return sosfiltfilt_order1_scan_f32(&sos[0], input_array);
    }
    #[cfg(nightly_portable_simd)]
    if sos.len() == 22 {
        return sosfiltfilt_wavefront::<22, 3>(sos, input_array);
    }
    sosfiltfilt(sos, input_array)
}

/// Samples of the result that [`sosfiltfilt_f32_pieces`] hands out at a time.
#[cfg(nightly_portable_simd)]
const PIECE: usize = 4096;

/// Memory of [`sosfiltfilt_f32_pieces`], which a caller filtering signal
/// after signal keeps between them.
#[derive(Default)]
pub(crate) struct FilterWork {
    /// The forward pass over the padded signal, then a piece of the result.
    memory: Vec<f32>,
}

/// [`sosfiltfilt_f32`] with the result handed to `take` in pieces, from the
/// last to the first, instead of stored: the backward pass makes it in that
/// order, and what reads it once then finds it in the cache.
///
/// `take(first, samples, fresh)` gets the result from sample `first` on. The
/// first `fresh` samples are new; after them come up to `lookahead` of those
/// the piece before started with, fewer only at the end of the signal.
pub(crate) fn sosfiltfilt_f32_pieces(
    sos: &[Sos<f32>],
    input_array: &[f32],
    lookahead: usize,
    work: &mut FilterWork,
    mut take: impl FnMut(usize, &[f32], usize),
) {
    #[cfg(nightly_portable_simd)]
    if sos.len() == 22 && wavefront_pieces::<22, 3>(sos, input_array, lookahead, work, &mut take) {
        return;
    }
    let _ = lookahead;
    work.memory = sosfiltfilt_f32(sos, input_array);
    take(0, &work.memory, work.memory.len());
}
#[inline]
fn sosfiltfilt(sos: &[Sos<f32>], input_array: &[f32]) -> Vec<f32> {
    match sos.len() {
        1 if sos[0].b[2] == 0.0 && sos[0].a[2] == 0.0 => sosfiltfilt_order1(&sos[0], input_array),
        1 => sosfiltfilt_stack::<1>(sos, input_array),
        2 => sosfiltfilt_stack::<2>(sos, input_array),
        3 => sosfiltfilt_stack::<3>(sos, input_array),
        4 => sosfiltfilt_stack::<4>(sos, input_array),
        5 => sosfiltfilt_stack::<5>(sos, input_array),
        6 => sosfiltfilt_stack::<6>(sos, input_array),
        7 => sosfiltfilt_stack::<7>(sos, input_array),
        8 => sosfiltfilt_stack::<8>(sos, input_array),
        9 => sosfiltfilt_stack::<9>(sos, input_array),
        10 => sosfiltfilt_stack::<10>(sos, input_array),
        11 => sosfiltfilt_stack::<11>(sos, input_array),
        12 => sosfiltfilt_stack::<12>(sos, input_array),
        22 => sosfiltfilt_stack::<22>(sos, input_array),
        _ => sosfiltfilt_dyn(input_array.iter().copied(), sos),
    }
}

/// A biquad section rewritten for a shorter loop-carried recurrence. The stored
/// transposed-DF2 step computes `out = b0*x + zi0` and then feeds `out` back into
/// both delay updates, so each new delay sits three FMAs downstream of the
/// previous one. Substituting `out` out of the updates,
///
/// ```text
///   out     = b0*x + zi0
///   zi0[t]  = (b1 - a1*b0)*x - a1*zi0[t-1] + zi1[t-1]
///   zi1[t]  = (b2 - a2*b0)*x - a2*zi0[t-1]
/// ```
///
/// leaves the feed-forward terms (`bff1*x`, `bff2*x`) off the carried path, so
/// `zi0[t]` is one FMA past `zi0[t-1]` and `out` is a parallel tap. Same section
/// difference equation; the precomputed `bff` coefficients and regrouping move
/// the result a few ULP.
#[derive(Clone, Copy, Default)]
struct ReducedBiquad {
    b0: f32,
    neg_a1: f32,
    neg_a2: f32,
    bff1: f32,
    bff2: f32,
    zi0: f32,
    zi1: f32,
}

impl ReducedBiquad {
    #[inline]
    fn from_sos(section: &Sos<f32>) -> Self {
        ReducedBiquad {
            b0: section.b[0],
            neg_a1: -section.a[1],
            neg_a2: -section.a[2],
            bff1: section.b[1] - section.a[1] * section.b[0],
            bff2: section.b[2] - section.a[2] * section.b[0],
            zi0: section.zi0,
            zi1: section.zi1,
        }
    }
}

#[inline(always)]
fn reduced_step(section: &mut ReducedBiquad, sample: f32) -> f32 {
    let zi0 = section.zi0;
    let output = section.b0.mul_add(sample, zi0);
    let feed = section.bff1.mul_add(sample, section.zi1);
    section.zi0 = section.neg_a1.mul_add(zi0, feed);
    section.zi1 = section.neg_a2.mul_add(zi0, section.bff2 * sample);
    output
}

#[inline(always)]
fn reduced_sample_stack<const SECTIONS: usize>(
    mut sample: f32,
    sections: &mut [ReducedBiquad; SECTIONS],
) -> f32 {
    let mut index = 0;
    while index < SECTIONS {
        sample = reduced_step(&mut sections[index], sample);
        index += 1;
    }
    sample
}

#[inline]
fn scale_reduced_state<const SECTIONS: usize>(
    sections: &mut [ReducedBiquad; SECTIONS],
    scale: f32,
) {
    for section in sections.iter_mut() {
        section.zi0 *= scale;
        section.zi1 *= scale;
    }
}

/// The padding either side of the input of a zero-phase run, in samples, and
/// the cascade seeded with its unit-step steady state, as reduced biquads.
#[inline]
fn seeded_cascade<const SECTIONS: usize>(sos: &[Sos<f32>]) -> (usize, [ReducedBiquad; SECTIONS]) {
    debug_assert!(SECTIONS > 0);
    debug_assert!(SECTIONS <= SOSFILTFILT_STACK_MAX_SECTIONS);
    debug_assert_eq!(sos.len(), SECTIONS);

    let ntaps = sosfiltfilt_ntaps(sos);
    let edge = ntaps * 3;

    // Seed the per-section steady-state initial conditions. The solve runs at
    // double precision internally (it is sensitive to coefficient rounding) and
    // the sections carry the narrowed state for the per-sample recurrence. The
    // input is DC-centered to ~[-1, 1] at the source, which keeps that
    // recurrence well-conditioned.
    let mut init_sections = [Sos::<f32>::default(); SECTIONS];
    init_sections.copy_from_slice(sos);
    sosfilt_zi(&mut init_sections);
    // Carry the cascade as reduced biquads: the per-sample recurrence is the same
    // section difference equation, but with the output substituted out of the
    // state update so each delay value depends on its predecessor through a
    // single FMA (see `reduced_step`). This shortens the loop-carried chain
    // without adding work, which matters most for the low-section filters whose
    // chain the out-of-order engine cannot hide behind neighbouring sections.
    (edge, core::array::from_fn(|i| ReducedBiquad::from_sos(&init_sections[i])))
}

#[inline]
fn sosfiltfilt_stack<const SECTIONS: usize>(sos: &[Sos<f32>], input_array: &[f32]) -> Vec<f32> {
    let (edge, init_reduced) = seeded_cascade::<SECTIONS>(sos);
    assert!(input_array.len() > edge);

    let two = 2.0f32;
    let left_end = input_array[0];
    let right_end = input_array[input_array.len() - 1];

    let x0 = two * left_end - input_array[edge];
    let mut forward_sections = init_reduced;
    scale_reduced_state(&mut forward_sections, x0);

    // Forward filter the left padding only to advance state. The backward pass
    // never reads those samples, so avoid storing them.
    for index in (1..=edge).rev() {
        let sample = two * left_end - input_array[index];
        reduced_sample_stack(sample, &mut forward_sections);
    }

    let n = input_array.len();
    let total = n + edge;
    // Build the forward-filtered buffer with `extend` over exact-size iterators:
    // that reserves `total` up front and writes each slot once via the
    // TrustedLen fast path (no per-element capacity check), so the hot loop is
    // as tight as the old indexed writes while skipping the `vec![0.0; total]`
    // zero-fill that was immediately overwritten in full.
    let mut filtered: Vec<f32> = Vec::with_capacity(total);
    filtered.extend(
        input_array
            .iter()
            .map(|&sample| reduced_sample_stack(sample, &mut forward_sections)),
    );
    filtered.extend((1..=edge).map(|index| -> f32 {
        let sample = two * right_end - input_array[n - 1 - index];
        reduced_sample_stack(sample, &mut forward_sections)
    }));

    let y0 = filtered[total - 1];
    let mut backward_sections = init_reduced;
    scale_reduced_state(&mut backward_sections, y0);

    // Backward filter in-place. The first `edge` reverse samples are the right
    // padding the backward pass never keeps, so advance state over them in a
    // separate branch-free loop; the rest are written back at their final
    // indices.
    let mut index = total;
    for _ in 0..edge {
        index -= 1;
        reduced_sample_stack(filtered[index], &mut backward_sections);
    }
    while index > 0 {
        index -= 1;
        debug_assert!(index < n);
        filtered[index] = reduced_sample_stack(filtered[index], &mut backward_sections);
    }

    filtered.truncate(n);
    filtered
}

/// Zero-phase filter for a single first-order section (`b[2] == a[2] == 0`, so
/// the second delay `zi1` is identically zero). Mirrors `sosfiltfilt_stack::<1>`
/// — same odd-extension padding, same steady-state seeding — but runs a
/// shortened recurrence.
///
/// The transposed-DF2 step `out = b0·x + zi0; zi0 = b1·x - a1·out` chains
/// `zi0 -> out -> zi0`, a three-FMA loop-carried dependency. With a single
/// section there is no neighbouring section for the out-of-order engine to
/// overlap, so that chain sets the throughput. Substituting `out` into the
/// state update collapses it to `zi0[t] = (b1 - a1·b0)·x[t] - a1·zi0[t-1]`: the
/// `(b1 - a1·b0)·x` term is off the carried path, leaving one FMA between
/// successive `zi0`, and `out` becomes a parallel tap. Mathematically identical
/// to the section recurrence (a precomputed coefficient and regrouped
/// arithmetic shift the result by a few ULP, well inside the similarity bound).
fn sosfiltfilt_order1(section: &Sos<f32>, input_array: &[f32]) -> Vec<f32> {
    // ntaps = (2*1 + 1) - 1 = 2 for a first-order section; edge = ntaps * 3.
    let edge = 6;
    let n = input_array.len();
    assert!(n > edge);

    // Steady-state seed (scipy `sosfilt_zi`); for a first-order section zi1 == 0.
    let mut seed = [*section];
    sosfilt_zi(&mut seed);
    let zi0_base = seed[0].zi0;

    let b0 = section.b[0];
    let b1 = section.b[1];
    let a1 = section.a[1];
    let neg_a1 = -a1;
    // Off-chain feed-forward coefficient `b1 - a1*b0`.
    let bff = b1 - a1 * b0;

    // One shortened step: returns the output and advances `zi0` in a single
    // loop-carried FMA.
    let step = |zi0: &mut f32, x: f32| -> f32 {
        let out = b0.mul_add(x, *zi0);
        *zi0 = neg_a1.mul_add(*zi0, bff * x);
        out
    };

    let two = 2.0f32;
    let left_end = input_array[0];
    let right_end = input_array[input_array.len() - 1];

    let x0 = two * left_end - input_array[edge];
    let mut zi0 = zi0_base * x0;

    // Forward pass: advance over the left padding (discarded), then emit the
    // input and right padding.
    for index in (1..=edge).rev() {
        step(&mut zi0, two * left_end - input_array[index]);
    }

    let total = n + edge;
    let mut filtered: Vec<f32> = Vec::with_capacity(total);
    filtered.extend(input_array.iter().map(|&sample| step(&mut zi0, sample)));
    filtered.extend(
        (1..=edge).map(|index| step(&mut zi0, two * right_end - input_array[n - 1 - index])),
    );

    // Backward pass in place: advance over the right padding (discarded), then
    // write the remaining samples back at their final indices.
    let y0 = filtered[total - 1];
    let mut zi0 = zi0_base * y0;
    let mut index = total;
    for _ in 0..edge {
        index -= 1;
        step(&mut zi0, filtered[index]);
    }
    while index > 0 {
        index -= 1;
        filtered[index] = step(&mut zi0, filtered[index]);
    }

    filtered.truncate(n);
    filtered
}

/// `sosfiltfilt_order1`, with the per-sample recurrence replaced by a 16-wide
/// scan. The first-order state obeys `zi0[t] = A*zi0[t-1] + bff*x[t]`, a linear
/// recurrence whose chunk solution is the decay-weighted prefix sum
/// `zi0[j] = A^(j+1)*zin + sum_k A^(j-k)*bff*x[k]`; four shift/multiply-add
/// steps build the sum for all 16 lanes, so the only chunk-carried value is the
/// leaving delay. The output stays `b0*x[t] + zi0[t-1]`, read from the lanes
/// shifted by one. Padding, seeding, and short tails reuse the scalar step.
#[cfg(nightly_portable_simd)]
fn sosfiltfilt_order1_scan_f32(section: &Sos<f32>, input_array: &[f32]) -> Vec<f32> {
    use std::simd::prelude::*;
    use std::simd::StdFloat;

    const LANES: usize = 16;
    let edge = 6;
    let n = input_array.len();
    assert!(n > edge);

    let mut seed = [*section];
    sosfilt_zi(&mut seed);
    let zi0_base = seed[0].zi0;

    let b0 = section.b[0];
    let neg_a1 = -section.a[1];
    let bff = section.b[1] - section.a[1] * section.b[0];

    let mut apow_arr = [0.0f32; LANES];
    let mut acc = 1.0f32;
    for entry in &mut apow_arr {
        acc *= neg_a1;
        *entry = acc;
    }
    let apow = Simd::from_array(apow_arr);
    let a_last = apow_arr[LANES - 1];
    let zero = Simd::splat(0.0f32);
    let vb0 = Simd::splat(b0);
    let vbff = Simd::splat(bff);
    let va1 = Simd::splat(neg_a1);
    let va2 = Simd::splat(neg_a1 * neg_a1);
    let va4 = Simd::splat(apow_arr[3]);
    let va8 = Simd::splat(apow_arr[7]);

    // One scan chunk: 16 inputs and the entering delay to 16 outputs and the
    // leaving delay. The prefix sum `s` is independent of the entering delay,
    // so the chunk-carried value is one scalar fused multiply-add; everything
    // through the broadcast and output evaluation hangs off that chain.
    let scan = |x: Simd<f32, LANES>, zin: f32| -> (Simd<f32, LANES>, f32) {
        let g = vbff * x;
        let s = va1.mul_add(
            simd_swizzle!(
                g,
                zero,
                [16, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14]
            ),
            g,
        );
        let s = va2.mul_add(
            simd_swizzle!(
                s,
                zero,
                [16, 17, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13]
            ),
            s,
        );
        let s = va4.mul_add(
            simd_swizzle!(
                s,
                zero,
                [16, 17, 18, 19, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11]
            ),
            s,
        );
        let s = va8.mul_add(
            simd_swizzle!(
                s,
                zero,
                [16, 17, 18, 19, 20, 21, 22, 23, 0, 1, 2, 3, 4, 5, 6, 7]
            ),
            s,
        );
        let vzin = Simd::splat(zin);
        let zi = apow.mul_add(vzin, s);
        let zi_prev = simd_swizzle!(
            zi,
            vzin,
            [16, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14]
        );
        (vb0.mul_add(x, zi_prev), a_last.mul_add(zin, s[LANES - 1]))
    };

    let step = |zi0: &mut f32, x: f32| -> f32 {
        let out = b0.mul_add(x, *zi0);
        *zi0 = neg_a1.mul_add(*zi0, bff * x);
        out
    };

    let left_end = input_array[0];
    let right_end = input_array[n - 1];

    let x0 = 2.0 * left_end - input_array[edge];
    let mut zi0 = zi0_base * x0;
    for index in (1..=edge).rev() {
        step(&mut zi0, 2.0 * left_end - input_array[index]);
    }

    let total = n + edge;
    let mut filtered: Vec<f32> = Vec::with_capacity(total);
    let mut chunks = input_array.chunks_exact(LANES);
    for chunk in &mut chunks {
        let (out, leaving) = scan(Simd::from_slice(chunk), zi0);
        zi0 = leaving;
        filtered.extend_from_slice(&out.to_array());
    }
    for &sample in chunks.remainder() {
        let out = step(&mut zi0, sample);
        filtered.push(out);
    }
    filtered.extend(
        (1..=edge).map(|index| step(&mut zi0, 2.0 * right_end - input_array[n - 1 - index])),
    );

    // Backward pass in place: reverse each chunk's lanes, run the same scan,
    // and store them back reversed.
    let y0 = filtered[total - 1];
    let mut zi0 = zi0_base * y0;
    let mut index = total;
    for _ in 0..edge {
        index -= 1;
        step(&mut zi0, filtered[index]);
    }
    while index >= LANES {
        let x = Simd::<f32, LANES>::from_slice(&filtered[index - LANES..index]).reverse();
        let (out, leaving) = scan(x, zi0);
        zi0 = leaving;
        filtered[index - LANES..index].copy_from_slice(&out.reverse().to_array());
        index -= LANES;
    }
    while index > 0 {
        index -= 1;
        filtered[index] = step(&mut zi0, filtered[index]);
    }

    filtered.truncate(n);
    filtered
}

/// A cascade of `SECTIONS` reduced biquads run as a wavefront over `VECTORS`
/// 8-lane vectors. Section `k`, in lane `k / VECTORS` of vector
/// `k % VECTORS`, filters sample `s - k` at step `s`: one step advances every
/// section by one sample, each taking its input from the previous output of
/// the section before it. That is the same lane of the vector before, and
/// for the first vector the last one moved up a lane, the only shuffle of a
/// step. Every lane computes exactly `reduced_step`, so the outputs equal the
/// scalar cascade's bit for bit. Lanes past the last section have zero
/// coefficients and stay zero.
#[cfg(nightly_portable_simd)]
struct Wavefront<const SECTIONS: usize, const VECTORS: usize> {
    b0: [std::simd::f32x8; VECTORS],
    neg_a1: [std::simd::f32x8; VECTORS],
    neg_a2: [std::simd::f32x8; VECTORS],
    bff1: [std::simd::f32x8; VECTORS],
    bff2: [std::simd::f32x8; VECTORS],
    zi0: [std::simd::f32x8; VECTORS],
    zi1: [std::simd::f32x8; VECTORS],
    /// Each section's output at the previous step.
    out: [std::simd::f32x8; VECTORS],
}

#[cfg(nightly_portable_simd)]
impl<const SECTIONS: usize, const VECTORS: usize> Wavefront<SECTIONS, VECTORS> {
    /// Steps the samples into the cascade until they reach its last section,
    /// on the scalar sections: `SECTIONS - 1` samples, the first of which
    /// leaves the cascade at the next `step`.
    fn start(mut sections: [ReducedBiquad; SECTIONS], mut samples: impl Iterator<Item = f32>) -> Self {
        use std::simd::f32x8;
        assert!(SECTIONS > 8 * (VECTORS - 1) && SECTIONS <= 8 * VECTORS);
        let mut out = [[0.0f32; 8]; VECTORS];
        for step in 0..SECTIONS - 1 {
            let sample = samples.next().expect("the cascade is filled from the padding");
            for k in (0..=step).rev() {
                let input = if k == 0 { sample } else { out[(k - 1) % VECTORS][(k - 1) / VECTORS] };
                out[k % VECTORS][k / VECTORS] = reduced_step(&mut sections[k], input);
            }
        }
        let lanes = |value: fn(&ReducedBiquad) -> f32| -> [f32x8; VECTORS] {
            core::array::from_fn(|v| {
                f32x8::from_array(core::array::from_fn(|lane| sections.get(VECTORS * lane + v).map_or(0.0, value)))
            })
        };
        Wavefront {
            b0: lanes(|s| s.b0),
            neg_a1: lanes(|s| s.neg_a1),
            neg_a2: lanes(|s| s.neg_a2),
            bff1: lanes(|s| s.bff1),
            bff2: lanes(|s| s.bff2),
            zi0: lanes(|s| s.zi0),
            zi1: lanes(|s| s.zi1),
            out: out.map(f32x8::from_array),
        }
    }

    /// Feeds `sample` to the first section and returns the last section's
    /// output, for the sample fed `SECTIONS - 1` steps earlier.
    #[inline(always)]
    fn step(&mut self, sample: f32) -> f32 {
        use std::simd::prelude::*;
        use std::simd::StdFloat;
        let first = simd_swizzle!(f32x8::splat(sample), self.out[VECTORS - 1], [0, 8, 9, 10, 11, 12, 13, 14]);
        // From the last vector to the first, each output is replaced once
        // the vector after it has read it, so nothing is held twice.
        for v in (0..VECTORS).rev() {
            let x = if v == 0 { first } else { self.out[v - 1] };
            let zi0 = self.zi0[v];
            self.out[v] = self.b0[v].mul_add(x, zi0);
            let feed = self.bff1[v].mul_add(x, self.zi1[v]);
            self.zi1[v] = self.neg_a2[v].mul_add(zi0, self.bff2[v] * x);
            self.zi0[v] = self.neg_a1[v].mul_add(zi0, feed);
        }
        // Read by value: a reference into the vector would keep the outputs
        // in memory from step to step.
        self.out[(SECTIONS - 1) % VECTORS].to_array()[(SECTIONS - 1) / VECTORS]
    }
}

/// The forward pass of a zero-phase filter over `input_array`, which is
/// longer than `edge + SECTIONS` samples, into `filtered`: the signal and its
/// right padding of `edge` samples. `init_reduced` is the cascade at rest on
/// a unit input. `SECTIONS - 1` zeros after the last sample bring it out of
/// the cascade; the state they leave is never read.
#[cfg(nightly_portable_simd)]
fn wavefront_forward<const SECTIONS: usize, const VECTORS: usize>(
    init_reduced: [ReducedBiquad; SECTIONS],
    edge: usize,
    input_array: &[f32],
    filtered: &mut Vec<f32>,
) {
    debug_assert!(edge >= SECTIONS);
    let n = input_array.len();
    let lag = SECTIONS - 1;
    let left_end = input_array[0];
    let right_end = input_array[n - 1];

    let mut forward_sections = init_reduced;
    scale_reduced_state(&mut forward_sections, 2.0 * left_end - input_array[edge]);
    let mut left = (1..=edge).rev().map(|index| 2.0 * left_end - input_array[index]);
    let mut wave = Wavefront::<SECTIONS, VECTORS>::start(forward_sections, &mut left);
    // The left padding's outputs, which the first `lag` samples of the
    // input bring out, are not kept.
    for sample in left {
        wave.step(sample);
    }
    for &sample in &input_array[..lag] {
        wave.step(sample);
    }
    filtered.clear();
    filtered.reserve(n + edge);
    filtered.extend(input_array[lag..].iter().map(|&sample| wave.step(sample)));
    filtered.extend((1..=edge).map(|index| wave.step(2.0 * right_end - input_array[n - 1 - index])));
    filtered.extend((0..lag).map(|_| wave.step(0.0)));
    debug_assert_eq!(filtered.len(), n + edge);
}

/// The backward pass over `forward`, what [`wavefront_forward`] made of a
/// signal of `forward.len() - edge` samples, up to the signal's last sample:
/// the next sample stepped in brings out the result at that sample.
#[cfg(nightly_portable_simd)]
fn wavefront_backward<const SECTIONS: usize, const VECTORS: usize>(
    init_reduced: [ReducedBiquad; SECTIONS],
    edge: usize,
    forward: &[f32],
) -> Wavefront<SECTIONS, VECTORS> {
    let lag = SECTIONS - 1;
    let total = forward.len();
    let mut backward_sections = init_reduced;
    scale_reduced_state(&mut backward_sections, forward[total - 1]);
    let mut wave =
        Wavefront::<SECTIONS, VECTORS>::start(backward_sections, (0..lag).map(|step| forward[total - 1 - step]));
    // The right padding's outputs are not kept.
    for step in lag..lag + edge {
        wave.step(forward[total - 1 - step]);
    }
    wave
}

/// `sosfiltfilt_stack`, with both passes run through a `Wavefront`.
#[cfg(nightly_portable_simd)]
fn sosfiltfilt_wavefront<const SECTIONS: usize, const VECTORS: usize>(
    sos: &[Sos<f32>],
    input_array: &[f32],
) -> Vec<f32> {
    let (edge, init_reduced) = seeded_cascade::<SECTIONS>(sos);
    let n = input_array.len();
    if n <= edge + SECTIONS {
        return sosfiltfilt_stack::<SECTIONS>(sos, input_array);
    }
    let lag = SECTIONS - 1;
    let mut filtered = Vec::new();
    wavefront_forward::<SECTIONS, VECTORS>(init_reduced, edge, input_array, &mut filtered);
    let mut wave = wavefront_backward::<SECTIONS, VECTORS>(init_reduced, edge, &filtered);
    // In place: the output for the sample read at index `i` arrives `lag`
    // steps later, when the read has moved down to `i - lag`.
    for index in (0..n - lag).rev() {
        filtered[index + lag] = wave.step(filtered[index]);
    }
    for index in (0..lag).rev() {
        filtered[index] = wave.step(0.0);
    }
    filtered.truncate(n);
    filtered
}

/// [`sosfiltfilt_f32_pieces`] through a `Wavefront`, for a signal longer
/// than `edge + SECTIONS` samples; false, with nothing done, for a shorter
/// one.
#[cfg(nightly_portable_simd)]
fn wavefront_pieces<const SECTIONS: usize, const VECTORS: usize>(
    sos: &[Sos<f32>],
    input_array: &[f32],
    lookahead: usize,
    work: &mut FilterWork,
    take: &mut impl FnMut(usize, &[f32], usize),
) -> bool {
    let (edge, init_reduced) = seeded_cascade::<SECTIONS>(sos);
    let n = input_array.len();
    if n <= edge + SECTIONS {
        return false;
    }
    assert!(lookahead <= PIECE, "a piece holds the samples kept from the one before");
    let lag = SECTIONS - 1;
    wavefront_forward::<SECTIONS, VECTORS>(init_reduced, edge, input_array, &mut work.memory);
    work.memory.resize(n + edge + PIECE + lookahead, 0.0);
    let (forward, piece) = work.memory.split_at_mut(n + edge);
    let mut wave = wavefront_backward::<SECTIONS, VECTORS>(init_reduced, edge, forward);
    // The result from `end` on is handed out.
    let mut end = n;
    while end > 0 {
        let begin = end.saturating_sub(PIECE);
        let fresh = end - begin;
        let kept = lookahead.min(n - end);
        piece.copy_within(..kept, fresh);
        // The result at a sample leaves the cascade when the pass reads
        // `lag` samples before it, and past the signal's first sample zeros.
        let read = begin.max(lag).min(end);
        if read < end {
            let read_before = &forward[read - lag..end - lag];
            for (result, &sample) in piece[read - begin..fresh].iter_mut().zip(read_before).rev() {
                *result = wave.step(sample);
            }
        }
        for result in piece[..read - begin].iter_mut().rev() {
            *result = wave.step(0.0);
        }
        take(begin, &piece[..fresh + kept], fresh);
        end = begin;
    }
    true
}
#[inline]
fn sosfiltfilt_ntaps(sos: &[Sos<f32>]) -> usize {
    let mut bzeros = 0;
    let mut azeros = 0;
    for section in sos {
        if section.b[2] == 0.0 {
            bzeros += 1;
        }
        if section.a[2] == 0.0 {
            azeros += 1;
        }
    }
    (2 * sos.len() + 1) - bzeros.min(azeros)
}

/// Set each section's delay state to the unit-step steady state, scaled by the
/// running cascade gain (scipy's `sosfilt_zi`) — the state the filter would
/// settle into if a constant 1.0 had been applied forever. The per-section
/// solve and the cascade gain run at double precision and the result is
/// narrowed to the stored state.
#[inline]
fn sosfilt_zi(sections: &mut [Sos<f32>]) {
    let mut scale = 1.0f64;
    for section in sections.iter_mut() {
        let (zi0, zi1) = sos_section_lfilter_zi(section);
        section.zi0 = (scale * zi0) as f32;
        section.zi1 = (scale * zi1) as f32;
        scale *= sum3(&section.b) / sum3(&section.a);
    }
}

#[inline]
fn sos_section_lfilter_zi(section: &Sos<f32>) -> (f64, f64) {
    // Drop leading zeros in the denominator, then normalize so a[0] == 1.
    // `a0` is the first nonzero coefficient, so dividing by it is always defined.
    // The solve runs at double precision (it is sensitive to coefficient
    // rounding) and narrows back to the stored state.
    let a_in = [
        f64::from(section.a[0]),
        f64::from(section.a[1]),
        f64::from(section.a[2]),
    ];
    let b_in = [
        f64::from(section.b[0]),
        f64::from(section.b[1]),
        f64::from(section.b[2]),
    ];
    let a_start = a_in
        .iter()
        .position(|&v| v != 0.0)
        .expect("There must be at least one nonzero `a` coefficient.");
    let a0 = a_in[a_start];

    let b = [b_in[0] / a0, b_in[1] / a0, b_in[2] / a0];
    let mut a = [1.0, 0.0, 0.0];
    for (dst, &src) in a[1..].iter_mut().zip(&a_in[a_start + 1..]) {
        *dst = src / a0;
    }

    let b1_term = b[1] - a[1] * b[0];
    let asum = a[0] + a[1] + a[2];
    let zi0 = (b1_term + (b[2] - a[2] * b[0])) / asum;
    let zi1 = (1.0 + a[1]) * zi0 - b1_term;
    (zi0, zi1)
}

/// Advance a single biquad section by one sample, returning its output.
#[inline(always)]
fn sos_step(section: &mut Sos<f32>, sample: f32) -> f32 {
    // Fused multiply-adds shorten the recurrence's dependency chain and halve
    // the rounding steps. This trades bit-exactness for speed but stays well
    // within the similarity tolerance.
    let output = section.b[0].mul_add(sample, section.zi0);
    section.zi0 = section.b[1].mul_add(sample, (-section.a[1]).mul_add(output, section.zi1));
    section.zi1 = section.b[2].mul_add(sample, -(section.a[2] * output));
    output
}

#[inline(always)]
fn sosfilt_sample_stack<const SECTIONS: usize>(
    mut sample: f32,
    sections: &mut [Sos<f32>; SECTIONS],
) -> f32 {
    for section in sections.iter_mut() {
        sample = sos_step(section, sample);
    }
    sample
}

#[inline(always)]
fn sosfilt_sample_slice(mut sample: f32, sections: &mut [Sos<f32>]) -> f32 {
    for section in sections.iter_mut() {
        sample = sos_step(section, sample);
    }
    sample
}

/// Forward (single-pass) SOS filter with zero initial conditions, run in f32.
/// Unlike `sosfiltfilt_f32` this is a single forward pass — no boundary padding
/// and no forward/backward symmetry — so it keeps the filter's phase response
/// instead of zeroing it.
pub(crate) fn sosfilt_f32(sos: &[Sos<f32>], input: &[f32]) -> Vec<f32> {
    match sos.len() {
        // A single section runs as the reduced recurrence, whose one
        // loop-carried FMA sets its throughput; its stored delays are zero.
        1 => {
            let mut section = ReducedBiquad::from_sos(&sos[0]);
            input
                .iter()
                .map(|&sample| reduced_step(&mut section, sample))
                .collect()
        }
        2 => sosfilt_stack::<2>(sos, input),
        3 => sosfilt_stack::<3>(sos, input),
        4 => sosfilt_stack::<4>(sos, input),
        5 => sosfilt_stack::<5>(sos, input),
        6 => sosfilt_stack::<6>(sos, input),
        7 => sosfilt_stack::<7>(sos, input),
        8 => sosfilt_stack::<8>(sos, input),
        9 => sosfilt_stack::<9>(sos, input),
        10 => sosfilt_stack::<10>(sos, input),
        11 => sosfilt_stack::<11>(sos, input),
        12 => sosfilt_stack::<12>(sos, input),
        _ => sosfilt_dynamic(sos, input),
    }
}

#[inline]
fn sosfilt_stack<const SECTIONS: usize>(sos: &[Sos<f32>], input: &[f32]) -> Vec<f32> {
    debug_assert_eq!(sos.len(), SECTIONS);
    // The stored sections carry zero delay state, which is exactly the zero
    // initial condition this single forward pass wants.
    let mut sections = [Sos::<f32>::default(); SECTIONS];
    sections.copy_from_slice(sos);
    input
        .iter()
        .map(|&sample| sosfilt_sample_stack(sample, &mut sections))
        .collect()
}

fn sosfilt_dynamic(sos: &[Sos<f32>], input: &[f32]) -> Vec<f32> {
    let mut sections: Vec<Sos<f32>> = sos.to_vec();
    input
        .iter()
        .map(|&sample| sosfilt_sample_slice(sample, &mut sections))
        .collect()
}

#[inline(always)]
fn sum3(values: &[f32; 3]) -> f64 {
    values.iter().map(|&v| f64::from(v)).sum()
}

#[cfg(all(test, nightly_portable_simd))]
mod tests {
    use super::*;

    /// `count` sections with conjugate poles at radius 0.9 to 0.999 and zeros
    /// on the unit circle, each scaled to unit gain at its pole frequency.
    fn cascade(count: usize) -> Vec<Sos<f32>> {
        let magnitude = |c: [f64; 3], theta: f64| {
            let re = c[0] + c[1] * theta.cos() + c[2] * (2.0 * theta).cos();
            let im = c[1] * theta.sin() + c[2] * (2.0 * theta).sin();
            re.hypot(im)
        };
        let sections: Vec<Sos<f64>> = (0..count)
            .map(|k| {
                let step = k as f64 / count as f64;
                let (radius, pole) = (0.9 + 0.099 * step, 0.2 + 0.4 * step);
                let zero: f64 = if k % 2 == 0 { 0.05 } else { 2.5 };
                let a = [1.0, -2.0 * radius * pole.cos(), radius * radius];
                let b = [1.0, -2.0 * zero.cos(), 1.0];
                let gain = magnitude(a, pole) / magnitude(b, pole);
                Sos::new(b.map(|v| v * gain), a)
            })
            .collect();
        narrow_sos(&sections)
    }

    fn signal(len: usize) -> Vec<f32> {
        let mut state = 0x9e37_79b9_7f4a_7c15u64;
        (0..len)
            .map(|i| {
                state ^= state << 13;
                state ^= state >> 7;
                state ^= state << 17;
                let noise = (state >> 40) as f32 / (1u64 << 23) as f32 - 1.0;
                0.2 * noise + 0.5 * (0.3 * i as f32).sin()
            })
            .collect()
    }

    fn assert_matches_scalar<const SECTIONS: usize, const VECTORS: usize>() {
        let sos = cascade(SECTIONS);
        let edge = 3 * sosfiltfilt_ntaps(&sos);
        for len in [edge + 1, edge + SECTIONS + 1, edge + SECTIONS + 2, 1_000, 65_537] {
            let input = signal(len);
            let wave = sosfiltfilt_wavefront::<SECTIONS, VECTORS>(&sos, &input);
            let scalar = sosfiltfilt_stack::<SECTIONS>(&sos, &input);
            assert_eq!(wave.len(), len);
            let first = wave.iter().zip(&scalar).position(|(w, s)| w.to_bits() != s.to_bits());
            assert_eq!(first, None, "{SECTIONS} sections, {len} samples");
        }
    }

    /// The pieces, with the work memory of longer and shorter signals before,
    /// are the scalar cascade's result, each followed by the start of the
    /// piece before.
    fn assert_pieces_match_scalar<const SECTIONS: usize, const VECTORS: usize>() {
        let sos = cascade(SECTIONS);
        let edge = 3 * sosfiltfilt_ntaps(&sos);
        let mut work = FilterWork::default();
        for (len, lookahead) in [
            (3 * PIECE + 17, 209),
            (edge + SECTIONS + 1, 1),
            (edge + SECTIONS + 2, 0),
            (PIECE, 1),
            (PIECE + 1, PIECE),
            (2 * PIECE, 53),
            (65_537, 1),
        ] {
            let input = signal(len);
            let scalar = sosfiltfilt_stack::<SECTIONS>(&sos, &input);
            let mut end = len;
            let done = wavefront_pieces::<SECTIONS, VECTORS>(&sos, &input, lookahead, &mut work, &mut |first, samples, fresh| {
                assert_eq!(first + fresh, end, "{SECTIONS} sections, {len} samples: the pieces follow each other");
                assert_eq!(samples.len(), fresh + lookahead.min(len - end));
                let differs = samples
                    .iter()
                    .zip(&scalar[first..])
                    .position(|(piece, scalar)| piece.to_bits() != scalar.to_bits());
                assert_eq!(differs, None, "{SECTIONS} sections, {len} samples, piece from {first}");
                end = first;
            });
            assert!(done);
            assert_eq!(end, 0);
        }
        let short = signal(edge + SECTIONS);
        assert!(!wavefront_pieces::<SECTIONS, VECTORS>(&sos, &short, 1, &mut work, &mut |_, _, _| unreachable!()));
    }

    #[test]
    fn wavefront_pieces_match_the_scalar_cascade() {
        assert_pieces_match_scalar::<8, 1>();
        assert_pieces_match_scalar::<9, 2>();
        assert_pieces_match_scalar::<16, 2>();
        assert_pieces_match_scalar::<22, 3>();
    }

    #[test]
    fn wavefront_matches_the_scalar_cascade() {
        assert_matches_scalar::<8, 1>();
        assert_matches_scalar::<9, 2>();
        assert_matches_scalar::<16, 2>();
        assert_matches_scalar::<22, 3>();
    }
}