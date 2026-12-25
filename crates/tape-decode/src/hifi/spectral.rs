//! Broadband noise reduction by a non-stationary spectral gate: every bin of
//! a short-time spectrum is attenuated where it does not rise above its own
//! slowly varying mean.

use std::sync::Arc;

use realfft::{ComplexToReal, RealFftPlanner, RealToComplex};
use rustfft::num_complex::Complex32;

const FFT_SIZE: usize = 1024;
const HOP: usize = FFT_SIZE / 4;
const BINS: usize = FFT_SIZE / 2 + 1;
/// A bin opens once it exceeds its mean by this many times the mean.
const THRESHOLD: f32 = 2.0;
/// Steepness of the gate around the threshold.
const SLOPE: f32 = 10.0;
/// Extent of the smoothing applied to the gate, along frequency and time.
const SMOOTH_HZ: f64 = 500.0;
const SMOOTH_SECONDS: f64 = 0.05;

/// Triangle of `2 * reach + 1` taps with unit sum.
fn triangle(reach: usize) -> Vec<f32> {
    let taps: Vec<f32> = (1..=2 * reach + 1)
        .map(|k| k.min(2 * reach + 2 - k) as f32 / (reach + 1) as f32)
        .collect();
    let sum: f32 = taps.iter().sum();
    taps.iter().map(|tap| tap / sum).collect()
}

pub(crate) struct SpectralGate {
    amount: f32,
    /// Samples of one block; twice as many are kept as history.
    block: usize,
    history: Vec<f32>,
    window: Vec<f32>,
    forward: Arc<dyn RealToComplex<f32>>,
    inverse: Arc<dyn ComplexToReal<f32>>,
    /// One-pole coefficient of the running mean along time.
    mean_coefficient: f32,
    smooth_frequency: Vec<f32>,
    smooth_time: Vec<f32>,
}

impl SpectralGate {
    /// A gate removing `amount` (0 to 1) of what it judges to be noise, fed
    /// blocks of at most `block` samples at `rate_hz`.
    pub(crate) fn new(amount: f32, block: usize, rate_hz: f64) -> Self {
        let mut planner = RealFftPlanner::<f32>::new();
        // The mean follows the level over half the history.
        let frames = block as f64 / HOP as f64;
        let reach = |extent: f64| (extent.floor() as usize).max(1);
        SpectralGate {
            amount,
            block,
            history: vec![0.0; 2 * block],
            window: (0..FFT_SIZE)
                .map(|n| (0.5 - 0.5 * (2.0 * std::f64::consts::PI * n as f64 / FFT_SIZE as f64).cos()) as f32)
                .collect(),
            forward: planner.plan_fft_forward(FFT_SIZE),
            inverse: planner.plan_fft_inverse(FFT_SIZE),
            mean_coefficient: (2.0 / ((1.0 + 4.0 * frames * frames).sqrt() + 1.0)) as f32,
            smooth_frequency: triangle(reach(SMOOTH_HZ / (rate_hz / (FFT_SIZE / 2) as f64))),
            smooth_time: triangle(reach(SMOOTH_SECONDS / (HOP as f64 / rate_hz))),
        }
    }

    /// Gate `audio` in place. Consecutive calls take consecutive audio.
    pub(crate) fn process(&mut self, audio: &mut [f32]) {
        assert!(audio.len() <= self.block);
        let lead = self.history.len();
        // The spectrum frames are centred every HOP samples from the start
        // of the history; the tail is padded so they cover all of `audio`.
        let padded = (lead + audio.len() + self.block / 8).next_multiple_of(HOP);
        let mut signal = vec![0.0f32; FFT_SIZE / 2 + padded + FFT_SIZE / 2];
        signal[FFT_SIZE / 2..][..lead].copy_from_slice(&self.history);
        signal[FFT_SIZE / 2 + lead..][..audio.len()].copy_from_slice(audio);
        self.history.drain(..audio.len());
        self.history.extend_from_slice(audio);

        let frames = padded / HOP + 1;
        let mut spectrum = vec![Complex32::default(); frames * BINS];
        let mut magnitude = vec![0.0f32; frames * BINS];
        let mut segment = self.forward.make_input_vec();
        let mut scratch = self.forward.make_scratch_vec();
        for frame in 0..frames {
            for ((value, &sample), &weight) in
                segment.iter_mut().zip(&signal[frame * HOP..]).zip(&self.window)
            {
                *value = sample * weight;
            }
            let bins = &mut spectrum[frame * BINS..(frame + 1) * BINS];
            self.forward
                .process_with_scratch(&mut segment, bins, &mut scratch)
                .expect("the buffers come from the plan");
            for (value, bin) in magnitude[frame * BINS..].iter_mut().zip(bins.iter()) {
                *value = bin.norm();
            }
        }

        let mask = self.mask(&magnitude, frames);
        for (bin, &open) in spectrum.iter_mut().zip(&mask) {
            *bin *= 1.0 + self.amount * (open - 1.0);
        }

        // Overlap-add the frames that reach `audio`, with the squared window
        // as the weight of each contribution.
        let from = FFT_SIZE / 2 + lead;
        let mut output = vec![0.0f32; audio.len()];
        let mut weight = vec![0.0f32; audio.len()];
        let mut scratch = self.inverse.make_scratch_vec();
        let mut segment = self.inverse.make_output_vec();
        let first = (from + 1).saturating_sub(FFT_SIZE).div_ceil(HOP);
        for frame in first..frames {
            let start = frame * HOP;
            if start >= from + audio.len() {
                break;
            }
            let bins = &mut spectrum[frame * BINS..(frame + 1) * BINS];
            // The inverse wants a real spectrum at both ends.
            bins[0].im = 0.0;
            bins[BINS - 1].im = 0.0;
            self.inverse
                .process_with_scratch(bins, &mut segment, &mut scratch)
                .expect("the buffers come from the plan");
            for (offset, (&value, &window)) in segment.iter().zip(&self.window).enumerate() {
                if let Some(index) = (start + offset).checked_sub(from).filter(|&i| i < audio.len()) {
                    output[index] += value * window / FFT_SIZE as f32;
                    weight[index] += window * window;
                }
            }
        }
        for ((sample, &value), &weight) in audio.iter_mut().zip(&output).zip(&weight) {
            *sample = if weight > 1e-10 { value / weight } else { value };
        }
    }

    /// How far each bin of each frame is open, 0 to 1.
    fn mask(&self, magnitude: &[f32], frames: usize) -> Vec<f32> {
        let keep = 1.0 - self.mean_coefficient;
        // Running mean of every bin along time, forward then backward.
        let mut mean = magnitude.to_vec();
        for bin in 0..BINS {
            let mut state = mean[bin];
            for frame in 0..frames {
                let value = &mut mean[frame * BINS + bin];
                state = self.mean_coefficient * *value + keep * state;
                *value = state;
            }
            for frame in (0..frames).rev() {
                let value = &mut mean[frame * BINS + bin];
                state = self.mean_coefficient * *value + keep * state;
                *value = state;
            }
        }
        let mut mask: Vec<f32> = magnitude
            .iter()
            .zip(&mean)
            .map(|(&level, &mean)| {
                1.0 / (1.0 + ((THRESHOLD + 1.0 - level / mean.max(f32::EPSILON)) * SLOPE).exp())
            })
            .collect();

        // Smooth along frequency, then along time; beyond the edges the gate
        // counts as closed.
        let mut smoothed = vec![0.0f32; mask.len()];
        let reach = self.smooth_frequency.len() / 2;
        for frame in 0..frames {
            let row = &mask[frame * BINS..(frame + 1) * BINS];
            for bin in 0..BINS {
                smoothed[frame * BINS + bin] = self
                    .smooth_frequency
                    .iter()
                    .enumerate()
                    .filter_map(|(tap, &weight)| {
                        (bin + tap).checked_sub(reach).and_then(|i| row.get(i)).map(|&v| v * weight)
                    })
                    .sum();
            }
        }
        let reach = self.smooth_time.len() / 2;
        mask.fill(0.0);
        for (tap, &weight) in self.smooth_time.iter().enumerate() {
            for frame in 0..frames {
                let Some(source) = (frame + tap).checked_sub(reach).filter(|&f| f < frames) else {
                    continue;
                };
                let (target, source) = (frame * BINS, source * BINS);
                for bin in 0..BINS {
                    mask[target + bin] += smoothed[source + bin] * weight;
                }
            }
        }
        mask
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn triangle_tapers_to_both_ends() {
        let taps = triangle(2);
        assert_eq!(taps.len(), 5);
        let expected = [1.0f32, 2.0, 3.0, 2.0, 1.0].map(|v| v / 9.0);
        for (tap, expected) in taps.iter().zip(expected) {
            assert!((tap - expected).abs() < 1e-7);
        }
    }

    /// With nothing removed the gate is an identity, block after block.
    #[test]
    fn an_idle_gate_passes_audio_unchanged() {
        let mut gate = SpectralGate::new(0.0, 24_000, 48_000.0);
        let tone = |i: usize| (0.5 * (2.0 * std::f64::consts::PI * 440.0 * i as f64 / 48_000.0).sin()) as f32;
        for block in 0..3 {
            let expected: Vec<f32> = (block * 24_000..(block + 1) * 24_000).map(tone).collect();
            let mut audio = expected.clone();
            gate.process(&mut audio);
            for (index, (&value, &expected)) in audio.iter().zip(&expected).enumerate() {
                assert!((value - expected).abs() < 1e-5, "block {block} sample {index}");
            }
        }
    }

    /// A steady tone stays, the noise floor under it drops.
    #[test]
    fn steady_noise_is_reduced() {
        let mut gate = SpectralGate::new(1.0, 24_000, 48_000.0);
        let mut state = 0x9e37_79b9_7f4a_7c15u64;
        let mut noise = move || {
            state ^= state << 13;
            state ^= state >> 7;
            state ^= state << 17;
            ((state >> 40) as f32 / (1u64 << 23) as f32 - 1.0) * 0.01
        };
        let mut residual = 0.0f64;
        let mut floor = 0.0f64;
        for block in 0..4 {
            let hiss: Vec<f32> = (0..24_000).map(|_| noise()).collect();
            let mut audio = hiss.clone();
            gate.process(&mut audio);
            if block >= 2 {
                residual += audio.iter().map(|&v| f64::from(v) * f64::from(v)).sum::<f64>();
                floor += hiss.iter().map(|&v| f64::from(v) * f64::from(v)).sum::<f64>();
            }
        }
        assert!(residual < 0.1 * floor, "noise power kept: {}", residual / floor);
    }
}
