//! Rate conversion for the FM audio decoder. Both converters address their
//! input and output by absolute sample index, so a stream cut into blocks
//! anywhere converts to the same samples.

use std::f64::consts::PI;

use crate::optimized::product_signs;

/// Order of the CIC decimator behind the discriminator.
pub(crate) const CIC_ORDER: usize = 8;
/// Weight of one zero crossing in the decimator's integer arithmetic.
pub(crate) const CROSSING_WEIGHT: i64 = 4096;
/// Largest decimation whose full-scale output fits the 64-bit accumulators.
pub(crate) const MAX_DECIMATION: usize = 90;

/// Stop-band attenuation of the resampling filters.
const STOP_DB: f64 = 150.0;
/// Above this many distinct phases the filter rows are interpolated.
const MAX_EXACT_PHASES: i128 = 2048;
const INTERPOLATED_PHASES: i128 = 1024;

/// The weights of a carrier's zero-crossing discriminator and decimator.
/// Each pair of neighbouring samples of opposite sign counts one crossing;
/// the crossing density, which is twice the instantaneous frequency over the
/// sample rate, is decimated by `decimation` through a CIC filter in exact
/// integer arithmetic.
///
/// A pair with a zero sample carries no direction and counts `zero_weight`,
/// the weight of the resting carrier, so digital silence demodulates to
/// silence.
///
/// The filter, [`CIC_ORDER`] integrators each a sample behind the one before,
/// the decimation and [`CIC_ORDER`] combs, is [`CIC_ORDER`] boxcars of
/// `decimation` samples in a row. It runs as their impulse response: a pair
/// that counts adds its share to each of the [`CIC_ORDER`] outputs it reaches,
/// from its own group of `decimation` samples on, and the others cost
/// nothing. The sums are those of the integrators and combs, in integers and
/// so in any order.
pub(crate) struct CrossingWeights {
    decimation: usize,
    /// The shares of a crossing and of a pair with a zero sample: row `r`
    /// for the pair whose later sample is at place `r` of its group.
    crossing: Vec<[i64; CIC_ORDER]>,
    resting: Vec<[i64; CIC_ORDER]>,
}

impl CrossingWeights {
    pub(crate) fn new(decimation: usize, zero_weight: i64) -> Self {
        assert!((1..=MAX_DECIMATION).contains(&decimation));
        let shares = cic_shares(decimation);
        let weighted = |weight: i64| -> Vec<[i64; CIC_ORDER]> {
            shares.iter().map(|row| row.map(|share| share.wrapping_mul(weight))).collect()
        };
        CrossingWeights { decimation, crossing: weighted(CROSSING_WEIGHT), resting: weighted(zero_weight) }
    }
}

/// The decimated crossing density of a signal given in pieces.
///
/// Output `j` is taken after input sample `(j + 1) * decimation - 1` and is
/// scaled by [`CROSSING_WEIGHT`]` * decimation^`[`CIC_ORDER`]. The first
/// [`CIC_ORDER`]` + 1` outputs see the start of the signal instead of what
/// came before it.
pub(crate) struct Crossings<'a> {
    weights: &'a CrossingWeights,
    /// Samples that reach an output: the whole groups.
    used: usize,
    /// With room for the shares that reach past the last output.
    output: Vec<i64>,
}

impl<'a> Crossings<'a> {
    /// For a signal of `samples` samples.
    pub(crate) fn new(weights: &'a CrossingWeights, samples: usize) -> Self {
        let outputs = samples / weights.decimation;
        Crossings { weights, used: outputs * weights.decimation, output: vec![0; outputs + CIC_ORDER - 1] }
    }

    /// Count the pairs of a piece: `samples` from sample `first` of the
    /// signal on, of which the first `fresh` were in no piece before. The
    /// pairs counted are those whose earlier sample is fresh, so each piece
    /// holds the sample after its fresh ones, unless the signal ends there.
    /// The pieces come in any order.
    pub(crate) fn take(&mut self, first: usize, samples: &[f32], fresh: usize) {
        let CrossingWeights { decimation, crossing, resting } = self.weights;
        let decimation = *decimation;
        // The signal's first sample is paired with itself.
        if first == 0 && fresh > 0 && self.used > 0 && samples[0] * samples[0] == 0.0 {
            for (sum, share) in self.output.iter_mut().zip(&resting[0]) {
                *sum = sum.wrapping_add(*share);
            }
        }
        // The pairs by their later sample, the first of them `first + 1`.
        let pairs = fresh.min(samples.len().saturating_sub(1)).min(self.used.saturating_sub(first + 1));
        if pairs == 0 {
            return;
        }
        // The group the pairs are in, and the sample it ends before.
        let mut group = (first + 1) / decimation;
        let mut group_end = (group + 1) * decimation;
        for (index, (later, earlier)) in samples[1..=pairs].chunks(64).zip(samples[..pairs].chunks(64)).enumerate() {
            let (negative, zero) = product_signs(later, earlier);
            let mut counted = negative | zero;
            while counted != 0 {
                let bit = counted.trailing_zeros();
                counted &= counted - 1;
                let sample = first + 1 + 64 * index + bit as usize;
                while sample >= group_end {
                    group += 1;
                    group_end += decimation;
                }
                let weighted = if zero >> bit & 1 == 1 { resting } else { crossing };
                let sums: &mut [i64; CIC_ORDER] = (&mut self.output[group..group + CIC_ORDER])
                    .try_into()
                    .expect("a slice of that length");
                for (sum, share) in sums.iter_mut().zip(&weighted[sample + decimation - group_end]) {
                    *sum = sum.wrapping_add(*share);
                }
            }
        }
    }

    /// The outputs, once the pieces have covered the signal.
    pub(crate) fn finish(mut self) -> Vec<i64> {
        self.output.truncate(self.used / self.weights.decimation);
        self.output
    }
}
/// The share of a pair's weight that each output takes: row `r`, for the
/// pair whose later sample is at place `r` of its group of `decimation`,
/// holds the shares of that group's output and the [`CIC_ORDER`]` - 1` after.
fn cic_shares(decimation: usize) -> Vec<[i64; CIC_ORDER]> {
    // The boxcars in a row.
    let mut response = vec![1i64];
    for _ in 0..CIC_ORDER {
        let mut longer = vec![0i64; response.len() + decimation - 1];
        for (index, &value) in response.iter().enumerate() {
            for sum in &mut longer[index..index + decimation] {
                *sum = sum.wrapping_add(value);
            }
        }
        response = longer;
    }
    // An output is taken at its group's last sample, which the integrators
    // one behind the other reach `CIC_ORDER - 1` samples late.
    (0..decimation)
        .map(|place| {
            core::array::from_fn(|later| {
                ((later + 1) * decimation)
                    .checked_sub(CIC_ORDER + place)
                    .and_then(|index| response.get(index))
                    .copied()
                    .unwrap_or(0)
            })
        })
        .collect()
}
/// Twice the time, in input samples, between decimator output 0 and input
/// sample 0: `2 * time(j) = 2 * j * decimation + cic_time_offset`.
pub(crate) fn cic_time_offset(decimation: usize) -> i128 {
    let (d, m) = (decimation as i128, CIC_ORDER as i128);
    // The output is taken at sample D - 1, the pipelined integrators delay it
    // by M - 1, the M boxcars by (D - 1) / 2 each, and a crossing sits half a
    // sample before the later sample of its pair.
    2 * (d - 1) - 2 * (m - 1) - m * (d - 1) - 1
}

/// Tap weight of the three-tap filter that flattens the CIC's pass-band droop.
pub(crate) fn cic_droop_compensation(decimation: usize) -> f64 {
    let d = decimation as f64;
    CIC_ORDER as f64 / 24.0 * (1.0 - 1.0 / (d * d))
}

/// Best rational approximation `numerator / denominator` of `value` with the
/// denominator bounded by `max_denominator`.
pub(crate) fn rational(value: f64, max_denominator: u64) -> (u64, u64) {
    assert!(value.is_finite() && value > 0.0);
    let (mut p0, mut q0, mut p1, mut q1) = (0u64, 1u64, 1u64, 0u64);
    let mut x = value;
    loop {
        let a = x.floor();
        let (p2, q2) = (a as u64 * p1 + p0, a as u64 * q1 + q0);
        if q2 > max_denominator {
            break;
        }
        (p0, q0, p1, q1) = (p1, q1, p2, q2);
        let fraction = x - a;
        if fraction < 1e-12 || (p1 as f64 / q1 as f64 - value).abs() <= value * 1e-15 {
            break;
        }
        x = 1.0 / fraction;
    }
    (p1, q1)
}

fn gcd(a: i128, b: i128) -> i128 {
    let (mut a, mut b) = (a.abs(), b.abs());
    while b != 0 {
        (a, b) = (b, a % b);
    }
    a
}

/// Zeroth-order modified Bessel function of the first kind.
fn bessel_i0(x: f64) -> f64 {
    let quarter = x * x / 4.0;
    let (mut term, mut sum, mut k) = (1.0, 1.0, 1.0);
    while term > sum * 1e-17 {
        term *= quarter / (k * k);
        sum += term;
        k += 1.0;
    }
    sum
}

/// Polyphase Kaiser-windowed-sinc resampler.
///
/// Output `n` sits at input position `(n * step + offset) / denominator`,
/// an exact rational, so the filter phase of every output is known exactly
/// and does not drift over a long stream.
pub(crate) struct Resampler {
    step: i128,
    offset: i128,
    denominator: i128,
    /// Half the taps of a filter row.
    half: usize,
    phases: i128,
    /// `phases + 1` rows of `2 * half` taps; the last row is the first one
    /// moved along by a sample, which closes the interpolation.
    rows: Vec<f64>,
}

impl Resampler {
    /// A resampler passing up to `pass` and stopping from `stop`, both in
    /// cycles per input sample. `droop` is the tap weight of a three-tap
    /// compensator folded into the filter (0 for none).
    pub(crate) fn new(step: i128, offset: i128, denominator: i128, pass: f64, stop: f64, droop: f64) -> Self {
        assert!(step > 0 && denominator > 0);
        assert!(0.0 < pass && pass < stop && stop <= 0.5);
        let beta = 0.1102 * (STOP_DB - 8.7);
        let transition = 2.0 * PI * (stop - pass);
        let window_half = ((STOP_DB - 7.95) / (2.285 * transition) / 2.0).ceil();
        let half = window_half as usize + 1;
        let cutoff = pass + stop;
        let norm = bessel_i0(beta);
        let sinc = |t: f64| {
            let window = 1.0 - (t / window_half) * (t / window_half);
            if window <= 0.0 {
                return 0.0;
            }
            let x = PI * cutoff * t;
            let lobe = if x.abs() < 1e-9 { 1.0 } else { x.sin() / x };
            cutoff * lobe * bessel_i0(beta * window.sqrt()) / norm
        };
        let kernel = |t: f64| (1.0 + 2.0 * droop) * sinc(t) - droop * (sinc(t - 1.0) + sinc(t + 1.0));

        let distinct = denominator / gcd(gcd(step, offset), denominator);
        let phases = if distinct <= MAX_EXACT_PHASES { distinct } else { INTERPOLATED_PHASES };
        let taps = 2 * half;
        let mut rows = Vec::with_capacity((phases as usize + 1) * taps);
        for phase in 0..=phases {
            let fraction = phase as f64 / phases as f64;
            let start = rows.len();
            rows.extend((0..taps).map(|tap| kernel(fraction + (half as f64 - 1.0 - tap as f64))));
            let sum: f64 = rows[start..].iter().sum();
            rows[start..].iter_mut().for_each(|tap| *tap /= sum);
        }
        Resampler { step, offset, denominator, half, phases, rows }
    }

    /// Whole input sample at or before output `n`, with the remainder over
    /// the denominator.
    fn position(&self, n: i64) -> (i64, i128) {
        let numerator = i128::from(n) * self.step + self.offset;
        (
            numerator.div_euclid(self.denominator) as i64,
            numerator.rem_euclid(self.denominator),
        )
    }

    /// Input index range `[start, end)` read to produce outputs `[n0, n1)`.
    pub(crate) fn input_span(&self, n0: i64, n1: i64) -> (i64, i64) {
        assert!(n0 < n1);
        let half = self.half as i64;
        (self.position(n0).0 - half + 1, self.position(n1 - 1).0 + half + 2)
    }

    /// Fill `output` with outputs `n0..`, reading `input` whose first sample
    /// has absolute index `input_start`. `input` must cover
    /// [`Self::input_span`] of the outputs.
    pub(crate) fn run(&self, input: &[f32], input_start: i64, n0: i64, output: &mut [f32]) {
        let taps = 2 * self.half;
        for (n, out) in (n0..).zip(output.iter_mut()) {
            let (whole, remainder) = self.position(n);
            let first = usize::try_from(whole - self.half as i64 + 1 - input_start)
                .expect("the input covers the span of the outputs");
            let scaled = remainder * self.phases;
            let row = (scaled / self.denominator) as usize;
            let between = scaled % self.denominator;
            let low = dot(&input[first..first + taps], &self.rows[row * taps..(row + 1) * taps]);
            *out = if between == 0 {
                low as f32
            } else {
                let high = dot(
                    &input[first..first + taps],
                    &self.rows[(row + 1) * taps..(row + 2) * taps],
                );
                let blend = between as f64 / self.denominator as f64;
                (low + blend * (high - low)) as f32
            };
        }
    }
}

/// Dot product accumulated in double precision: the stop band is 150 dB down
/// from a pass band that carries the discriminator's wide-band noise.
#[inline]
fn dot(samples: &[f32], taps: &[f64]) -> f64 {
    const LANES: usize = 8;
    let mut sums = [0.0f64; LANES];
    let mut sample_chunks = samples.chunks_exact(LANES);
    let mut tap_chunks = taps.chunks_exact(LANES);
    for (sample_chunk, tap_chunk) in (&mut sample_chunks).zip(&mut tap_chunks) {
        for lane in 0..LANES {
            sums[lane] = f64::from(sample_chunk[lane]).mul_add(tap_chunk[lane], sums[lane]);
        }
    }
    let tail: f64 = sample_chunks
        .remainder()
        .iter()
        .zip(tap_chunks.remainder())
        .map(|(&sample, &tap)| f64::from(sample) * tap)
        .sum();
    sums.iter().sum::<f64>() + tail
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rational_recovers_capture_rates() {
        assert_eq!(rational(10.0e6 / 192_000.0, 1 << 24), (625, 12));
        assert_eq!(rational(40.0e6 / 192_000.0, 1 << 24), (625, 3));
        let (p, q) = rational(28_636_363.0 / 192_000.0, 1 << 24);
        assert!((p as f64 / q as f64 * 192_000.0 - 28_636_363.0).abs() < 1e-3);
    }

    /// The crossing density of a signal given whole.
    fn crossing_density(filtered: &[f32], decimation: usize, zero_weight: i64) -> Vec<i64> {
        let weights = CrossingWeights::new(decimation, zero_weight);
        let mut crossings = Crossings::new(&weights, filtered.len());
        crossings.take(0, filtered, filtered.len());
        crossings.finish()
    }

    /// The decimator as integrators and combs, a sample at a time.
    fn integrators_and_combs(filtered: &[f32], decimation: usize, zero_weight: i64) -> Vec<i64> {
        let mut integrators = [0i64; CIC_ORDER];
        let mut combs = [0i64; CIC_ORDER];
        let mut previous = filtered.first().copied().unwrap_or(0.0);
        let mut output = Vec::new();
        for chunk in filtered.chunks_exact(decimation) {
            for &sample in chunk {
                let product = sample * previous;
                previous = sample;
                let weight = if product < 0.0 {
                    CROSSING_WEIGHT
                } else if product == 0.0 {
                    zero_weight
                } else {
                    0
                };
                // Each integrator adds the previous value of the one before.
                for stage in (1..CIC_ORDER).rev() {
                    integrators[stage] = integrators[stage].wrapping_add(integrators[stage - 1]);
                }
                integrators[0] = integrators[0].wrapping_add(weight);
            }
            let mut value = integrators[CIC_ORDER - 1];
            for comb in &mut combs {
                let difference = value.wrapping_sub(*comb);
                *comb = value;
                value = difference;
            }
            output.push(value);
        }
        output
    }

    #[test]
    fn decimator_equals_integrators_and_combs() {
        let mut state = 0x9e37_79b9_7f4a_7c15u64;
        let mut noise = move || {
            state ^= state << 13;
            state ^= state >> 7;
            state ^= state << 17;
            (state >> 40) as f32 / (1u64 << 23) as f32 - 1.0
        };
        // Noise with runs of silence and of samples whose products vanish.
        let signal: Vec<f32> = (0..20_000)
            .map(|index| match index / 700 % 5 {
                3 => 0.0,
                4 => 1.0e-30 * noise(),
                _ => noise(),
            })
            .collect();
        for decimation in [1, 2, 3, 7, 8, 9, 26, 52, 64, 65, MAX_DECIMATION] {
            for len in [0, 1, 2, decimation - 1, decimation, 63, 64, 65, 66, 1_000, 4_099, signal.len()] {
                for start in [0, 2_100, 2_799] {
                    let part = &signal[start..(start + len).min(signal.len())];
                    assert_eq!(
                        crossing_density(part, decimation, 1_234),
                        integrators_and_combs(part, decimation, 1_234),
                        "decimation {decimation}, {len} samples from {start}"
                    );
                }
            }
        }
    }

    /// Pieces from the last to the first, each with the sample after it, and
    /// pieces in a mixed order count what the whole signal does.
    #[test]
    fn decimator_counts_a_signal_in_pieces() {
        let signal: Vec<f32> = (0..10_000)
            .map(|index| if index / 300 % 4 == 2 { 0.0 } else { (0.9 * index as f32).sin() })
            .collect();
        for decimation in [1, 7, 52] {
            let weights = CrossingWeights::new(decimation, 777);
            let whole = integrators_and_combs(&signal, decimation, 777);
            for size in [1, 63, 64, 65, 1_000, 4_096] {
                let mut starts: Vec<usize> = (0..signal.len()).step_by(size).collect();
                starts.reverse();
                let mut mixed = starts.clone();
                mixed.rotate_left(starts.len() / 3);
                for order in [starts, mixed] {
                    let mut crossings = Crossings::new(&weights, signal.len());
                    for first in order {
                        let fresh = size.min(signal.len() - first);
                        let end = (first + fresh + 1).min(signal.len());
                        crossings.take(first, &signal[first..end], fresh);
                    }
                    assert_eq!(crossings.finish(), whole, "decimation {decimation}, pieces of {size}");
                }
            }
        }
    }

    /// The decimator equals `CIC_ORDER` boxcars of `decimation` samples.
    #[test]
    fn decimator_counts_crossings_exactly() {
        let decimation = 5;
        // A square wave of period 8: one crossing every 4 samples.
        let signal: Vec<f32> = (0..4000).map(|i| if (i / 4) % 2 == 0 { 1.0 } else { -1.0 }).collect();
        let density = crossing_density(&signal, decimation, 0);
        let full_scale = CROSSING_WEIGHT * (decimation as i64).pow(CIC_ORDER as u32);
        for (index, &value) in density.iter().enumerate().skip(CIC_ORDER + 1) {
            let ratio = value as f64 / full_scale as f64;
            // The mean density is exactly 1/4; a period of 8 samples against
            // a decimation of 5 leaves a ripple far below it.
            assert!((ratio - 0.25).abs() < 0.02, "output {index}: {ratio}");
        }
        let mean: f64 = density[CIC_ORDER + 1..].iter().map(|&v| v as f64).sum::<f64>()
            / (density.len() - CIC_ORDER - 1) as f64
            / full_scale as f64;
        assert!((mean - 0.25).abs() < 1e-4, "mean density {mean}");
        // Silence counts the resting weight.
        let silent = crossing_density(&vec![0.0; 400], decimation, 1000);
        assert_eq!(silent[CIC_ORDER + 1], 1000 * (decimation as i64).pow(CIC_ORDER as u32));
    }

    /// A tone keeps its amplitude and its absolute phase through a block cut.
    #[test]
    fn resampler_is_position_exact() {
        // 192 kHz to 48 kHz.
        let resampler = Resampler::new(4, 0, 1, 0.913 * 0.125, 0.125, 0.0);
        let tone = |index: i64| (2.0 * PI * 1000.0 * index as f64 / 192_000.0).sin() as f32;
        let render = |n0: i64, n1: i64| {
            let (start, end) = resampler.input_span(n0, n1);
            let input: Vec<f32> = (start..end).map(tone).collect();
            let mut output = vec![0.0f32; (n1 - n0) as usize];
            resampler.run(&input, start, n0, &mut output);
            output
        };
        let whole = render(-50, 450);
        let (first, second) = (render(-50, 123), render(123, 450));
        assert_eq!(whole[..173], first[..]);
        assert_eq!(whole[173..], second[..]);
        for (n, &value) in (-50i64..).zip(&whole) {
            let expected = (2.0 * PI * 1000.0 * n as f64 / 48_000.0).sin();
            assert!((f64::from(value) - expected).abs() < 2e-7, "output {n}");
        }
    }

    /// Interpolated rows track a ratio with no small denominator.
    #[test]
    fn resampler_interpolates_irrational_ratios() {
        let (p, q) = rational(1_000_000.0 / 191_999.37, 1 << 24);
        let resampler = Resampler::new(i128::from(p), 0, i128::from(q), 0.086, 0.106, 0.0);
        let ratio = p as f64 / q as f64;
        let (start, end) = resampler.input_span(0, 2000);
        let input: Vec<f32> = (start..end).map(|i| (2.0 * PI * 0.01 * i as f64).cos() as f32).collect();
        let mut output = vec![0.0f32; 2000];
        resampler.run(&input, start, 0, &mut output);
        for (n, &value) in output.iter().enumerate() {
            let expected = (2.0 * PI * 0.01 * n as f64 * ratio).cos();
            assert!((f64::from(value) - expected).abs() < 3e-7, "output {n}");
        }
    }
}
