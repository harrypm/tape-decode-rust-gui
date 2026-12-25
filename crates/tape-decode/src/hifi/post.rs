//! The sequential end of the FM audio decoder: DC removal, optional spectral
//! noise reduction, the de-emphasis and expansion that undo the recorder's
//! noise reduction, and the mix of the carriers into the output channels.
//! Each carrier is expanded as it was compressed, before the mix. Each
//! channel carries its filter and envelope state from block to block.

use super::beta::BetaPlayback;
use super::design::{FirstOrder, FirstOrderState};
use super::spectral::SpectralGate;
use super::AudioMode;
use crate::request::FmAudioSystem;

/// Corner of the DC blocker, in Hz.
const DC_CORNER_HZ: f64 = 1.0;
const DC_STAGES: usize = 3;
/// Seconds muted at the start of the stream, while the expander settles.
const START_MUTE_SECONDS: f64 = 0.0015;

/// How the expander measures the signal level.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum EnvelopeDetection {
    /// Follow the peaks, as the tape standards specify.
    Peak,
    /// Follow the mean power, as some decks do.
    Rms,
}

/// Emphasis and expansion of one FM audio system. Time constants are in
/// seconds; every shelf is given by the time constants of its low and high
/// corner. Beta HiFi's equalisation and gains are fixed: of these only the
/// two switches apply to it.
#[derive(Clone, Copy, Debug)]
pub struct CompanderParams {
    pub expander: bool,
    pub deemphasis: bool,
    /// Gain after expansion, in dB.
    pub gain_db: f64,
    /// Decibels of output change per decibel of input change.
    pub ratio: f64,
    pub detection: EnvelopeDetection,
    pub attack_tau: f64,
    /// Time the envelope is held before it is released.
    pub hold_tau: f64,
    pub release_tau: f64,
    /// Weighting shelf in front of the level detector.
    pub weighting_low_tau: f64,
    pub weighting_high_tau: f64,
    /// Emphasis of the FM channel.
    pub deemphasis_low_tau: f64,
    pub deemphasis_high_tau: f64,
    /// Emphasis inside the noise reduction.
    pub nr_deemphasis_low_tau: f64,
    pub nr_deemphasis_high_tau: f64,
}

impl CompanderParams {
    /// The values of the system's standard.
    pub fn standard(system: FmAudioSystem) -> Self {
        match system {
            FmAudioSystem::VhsHifi => CompanderParams {
                expander: true,
                deemphasis: true,
                gain_db: 30.0,
                ratio: 2.0,
                detection: EnvelopeDetection::Peak,
                attack_tau: 6.5e-3,
                hold_tau: 0.0,
                release_tau: 70e-3,
                weighting_low_tau: 240e-6,
                weighting_high_tau: 24e-6,
                deemphasis_low_tau: 56e-6,
                deemphasis_high_tau: 20e-6,
                nr_deemphasis_low_tau: 240e-6,
                nr_deemphasis_high_tau: 56e-6,
            },
            FmAudioSystem::BetaHifi => Self::standard(FmAudioSystem::VhsHifi),
            FmAudioSystem::Video8Afm => CompanderParams {
                expander: true,
                deemphasis: true,
                gain_db: 0.0,
                ratio: 2.0,
                detection: EnvelopeDetection::Peak,
                attack_tau: 3e-3,
                hold_tau: 15e-3,
                release_tau: 40e-3,
                weighting_low_tau: 75e-6,
                weighting_high_tau: 27e-6,
                deemphasis_low_tau: 75e-6,
                deemphasis_high_tau: 27e-6,
                nr_deemphasis_low_tau: 75e-6,
                nr_deemphasis_high_tau: 19e-6,
            },
        }
    }
}

/// The expander's level detector and gain cell.
#[derive(Clone, Copy)]
struct Expander {
    weighting: FirstOrder,
    weighting_state: FirstOrderState,
    attack: f64,
    release: f64,
    hold_samples: u32,
    hold: u32,
    rms: bool,
    envelope: f64,
    gain: f64,
    exponent: f64,
}

impl Expander {
    fn new(params: &CompanderParams, rate_hz: f64) -> Self {
        let rms = params.detection == EnvelopeDetection::Rms;
        Expander {
            weighting: FirstOrder::high_shelf(params.weighting_low_tau, params.weighting_high_tau, rate_hz),
            weighting_state: FirstOrderState::default(),
            attack: (-1.0 / (params.attack_tau * rate_hz)).exp(),
            release: (-1.0 / (params.release_tau * rate_hz)).exp(),
            hold_samples: (params.hold_tau * rate_hz).round() as u32,
            hold: 0,
            rms,
            envelope: if rms { 1e-12 } else { 0.0 },
            gain: 10f64.powf(params.gain_db / 20.0),
            exponent: params.ratio - 1.0,
        }
    }

    /// Expand `audio` by the level of `side`, the same programme as it was
    /// before the noise reduction's own emphasis.
    fn process(&mut self, side: &[f32], audio: &mut [f32]) {
        for (&side, sample) in side.iter().zip(audio) {
            let weighted = self.weighting_state.step(&self.weighting, f64::from(side)) as f32;
            let level = if self.rms {
                f64::from(weighted) * f64::from(weighted)
            } else {
                f64::from(weighted.abs())
            };
            if level > self.envelope {
                self.envelope = self.attack * self.envelope + (1.0 - self.attack) * level;
                self.hold = self.hold_samples;
            } else if self.hold > 0 {
                self.hold -= 1;
            } else {
                self.envelope *= self.release;
            }
            let detected = if self.rms {
                (self.envelope + f64::EPSILON).sqrt()
            } else {
                self.envelope
            };
            let detected = f64::from(detected as f32).max(f64::EPSILON);
            *sample = (f64::from(*sample) * detected.powf(self.exponent) * self.gain) as f32;
        }
    }
}

struct Channel {
    dc: [FirstOrderState; DC_STAGES],
    gate: Option<SpectralGate>,
    side_deemphasis: FirstOrderState,
    deemphasis: FirstOrderState,
    nr_deemphasis: FirstOrderState,
    expander: Expander,
}

/// Post-processing of both channels. Blocks must arrive in stream order.
pub struct PostProcessor {
    system: FmAudioSystem,
    mode: AudioMode,
    params: CompanderParams,
    beta: Option<BetaPlayback>,
    dc_block: FirstOrder,
    deemphasis: FirstOrder,
    nr_deemphasis: FirstOrder,
    channels: [Channel; 2],
    start_mute: usize,
    started: bool,
}

impl PostProcessor {
    /// A processor for the carriers' audio at `rate_hz`, arriving in blocks
    /// of at most `block` frames, that leaves the channels of `mode`.
    /// `spectral_amount` above 0 enables the spectral gate.
    pub fn new(
        system: FmAudioSystem,
        mode: AudioMode,
        params: CompanderParams,
        spectral_amount: f32,
        block: usize,
        rate_hz: f64,
    ) -> Self {
        // Each stage's corner is placed so the cascade is 3 dB down at the
        // blocker's corner.
        let stage_corner = DC_CORNER_HZ / (2f64.powf(1.0 / DC_STAGES as f64) - 1.0).sqrt();
        let channel = || Channel {
            dc: [FirstOrderState::default(); DC_STAGES],
            gate: (spectral_amount > 0.0).then(|| SpectralGate::new(spectral_amount, block, rate_hz)),
            side_deemphasis: FirstOrderState::default(),
            deemphasis: FirstOrderState::default(),
            nr_deemphasis: FirstOrderState::default(),
            expander: Expander::new(&params, rate_hz),
        };
        PostProcessor {
            system,
            mode,
            params,
            beta: (system == FmAudioSystem::BetaHifi)
                .then(|| BetaPlayback::new(params.deemphasis, params.expander)),
            dc_block: FirstOrder::dc_block((-2.0 * std::f64::consts::PI * stage_corner / rate_hz).exp()),
            deemphasis: FirstOrder::low_shelf(params.deemphasis_low_tau, params.deemphasis_high_tau, rate_hz),
            nr_deemphasis: FirstOrder::low_shelf(
                params.nr_deemphasis_low_tau,
                params.nr_deemphasis_high_tau,
                rate_hz,
            ),
            channels: [channel(), channel()],
            start_mute: (START_MUTE_SECONDS * rate_hz) as usize,
            started: false,
        }
    }

    /// Process the next block in place, a carrier in `left` and `right`
    /// each, and return the peak level of each output channel.
    pub fn process(&mut self, left: &mut [f32], right: &mut [f32]) -> [f32; 2] {
        let first = !std::mem::replace(&mut self.started, true);
        for (audio, channel) in [&mut *left, &mut *right].into_iter().zip(&mut self.channels) {
            // The first block passes each stateful stage twice, so the
            // stream starts from that stage's settled state.
            if first {
                let mut settle = audio.to_vec();
                for stage in &mut channel.dc {
                    stage.run(&self.dc_block, &mut settle);
                }
            }
            for stage in &mut channel.dc {
                stage.run(&self.dc_block, audio);
            }

            let mut side = audio.to_vec();
            if let Some(gate) = &mut channel.gate {
                gate.process(audio);
            }
            let deemphasis = self.params.deemphasis;
            match self.system {
                FmAudioSystem::VhsHifi => {
                    if deemphasis {
                        channel.side_deemphasis.run(&self.deemphasis, &mut side);
                        channel.deemphasis.run(&self.deemphasis, audio);
                        channel.nr_deemphasis.run(&self.nr_deemphasis, audio);
                    }
                    Self::expand(self.params.expander, first, &mut channel.expander, &side, audio);
                }
                FmAudioSystem::Video8Afm => {
                    if deemphasis {
                        channel.deemphasis.run(&self.deemphasis, audio);
                    }
                    Self::expand(self.params.expander, first, &mut channel.expander, &side, audio);
                    if deemphasis {
                        channel.nr_deemphasis.run(&self.nr_deemphasis, audio);
                    }
                }
                FmAudioSystem::BetaHifi => {}
            }
        }
        if let Some(beta) = &mut self.beta {
            beta.process(left, right);
        }

        match self.mode {
            AudioMode::MidSide | AudioMode::DualMonoMidSide => {
                for (left, right) in left.iter_mut().zip(right.iter_mut()) {
                    (*left, *right) = ((*left + *right) * 0.5, (*left - *right) * 0.5);
                }
            }
            AudioMode::Sum => {
                for (left, right) in left.iter_mut().zip(right.iter_mut()) {
                    *left = (*left + *right) * 0.5;
                    *right = *left;
                }
            }
            AudioMode::Stereo | AudioMode::DualMono | AudioMode::Left | AudioMode::Right => {}
        }
        [left, right].map(|audio| {
            if first {
                let mute = self.start_mute.min(audio.len());
                audio[..mute].fill(0.0);
            }
            audio.iter().fold(0.0f32, |peak, &value| peak.max(value.abs()))
        })
    }

    fn expand(enabled: bool, first: bool, expander: &mut Expander, side: &[f32], audio: &mut [f32]) {
        if !enabled {
            return;
        }
        if first {
            expander.process(side, &mut audio.to_vec());
        }
        expander.process(side, audio);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn tone(len: usize, hz: f64, amplitude: f64, offset: f32) -> Vec<f32> {
        (0..len)
            .map(|i| offset + (amplitude * (2.0 * std::f64::consts::PI * hz * i as f64 / 48_000.0).sin()) as f32)
            .collect()
    }

    fn rms(audio: &[f32]) -> f64 {
        (audio.iter().map(|&v| f64::from(v) * f64::from(v)).sum::<f64>() / audio.len() as f64).sqrt()
    }

    fn plain(system: FmAudioSystem) -> CompanderParams {
        CompanderParams { expander: false, deemphasis: false, ..CompanderParams::standard(system) }
    }

    #[test]
    fn dc_is_removed_and_the_start_muted() {
        let mut post = PostProcessor::new(
            FmAudioSystem::VhsHifi,
            AudioMode::Stereo,
            plain(FmAudioSystem::VhsHifi),
            0.0,
            24_000,
            48_000.0,
        );
        let mut left = tone(24_000, 1000.0, 0.5, 0.2);
        let mut right = tone(24_000, 1000.0, 0.25, -0.1);
        let peaks = post.process(&mut left, &mut right);
        assert!(left[..72].iter().all(|&value| value == 0.0));
        assert!(left[72] != 0.0);
        let mean = left[12_000..].iter().map(|&v| f64::from(v)).sum::<f64>() / 12_000.0;
        assert!(mean.abs() < 2e-3, "residual DC {mean}");
        assert!((rms(&left[12_000..]) - 0.5 / 2f64.sqrt()).abs() < 2e-3);
        assert!((peaks[0] - 0.5).abs() < 0.02 && (peaks[1] - 0.25).abs() < 0.02, "{peaks:?}");
    }

    /// Twice the level in gives four times the level out.
    #[test]
    fn expansion_is_two_to_one() {
        let level_out = |amplitude: f64| {
            let params = CompanderParams { deemphasis: false, ..CompanderParams::standard(FmAudioSystem::VhsHifi) };
            let mut post =
                PostProcessor::new(FmAudioSystem::VhsHifi, AudioMode::Stereo, params, 0.0, 24_000, 48_000.0);
            let mut left = tone(24_000, 5000.0, amplitude, 0.0);
            let mut right = left.clone();
            post.process(&mut left, &mut right);
            rms(&left[12_000..])
        };
        let (quiet, loud) = (level_out(0.01), level_out(0.02));
        assert!((loud / quiet - 4.0).abs() < 0.05, "ratio {}", loud / quiet);
        // A peak of 0.01 through the weighting shelf at 5 kHz, times 30 dB.
        assert!(quiet > 0.001 && quiet < 0.003, "level {quiet}");
    }

    #[test]
    fn modes_mix_the_carriers() {
        let level = |mode: AudioMode| {
            let system = FmAudioSystem::Video8Afm;
            let mut post = PostProcessor::new(system, mode, plain(system), 0.0, 24_000, 48_000.0);
            let mut left = tone(24_000, 1000.0, 0.5, 0.0);
            let mut right = tone(24_000, 1000.0, 0.25, 0.0);
            let peaks = post.process(&mut left, &mut right);
            let levels = [left, right].map(|audio| rms(&audio[12_000..]) * 2f64.sqrt());
            assert!((f64::from(peaks[0]) - levels[0]).abs() < 0.02 && (f64::from(peaks[1]) - levels[1]).abs() < 0.02);
            levels
        };
        let close = |got: [f64; 2], expected: [f64; 2]| {
            assert!((got[0] - expected[0]).abs() < 2e-3 && (got[1] - expected[1]).abs() < 2e-3, "{got:?}");
        };
        close(level(AudioMode::Stereo), [0.5, 0.25]);
        close(level(AudioMode::MidSide), [0.375, 0.125]);
        close(level(AudioMode::DualMonoMidSide), [0.375, 0.125]);
        close(level(AudioMode::Sum), [0.375, 0.375]);
    }

    /// A sum and a difference carrier are each expanded by their own level
    /// before they are mixed: a programme on the left alone stays there.
    #[test]
    fn carriers_are_expanded_before_they_are_mixed() {
        let system = FmAudioSystem::Video8Afm;
        let params = CompanderParams { deemphasis: false, ..CompanderParams::standard(system) };
        let mut post = PostProcessor::new(system, AudioMode::MidSide, params, 0.0, 24_000, 48_000.0);
        // Left alone: the sum and the difference are the same signal.
        let mut sum = tone(24_000, 1000.0, 0.1, 0.0);
        let mut difference = sum.clone();
        post.process(&mut sum, &mut difference);
        let (left, right) = (rms(&sum[12_000..]), rms(&difference[12_000..]));
        assert!(left > 1e-3 && right < left * 1e-4, "left {left} right {right}");
    }

    #[test]
    fn deemphasis_follows_the_system_curve() {
        for (system, expected) in [(FmAudioSystem::VhsHifi, 20.0 / 240.0), (FmAudioSystem::Video8Afm, 27.0 * 19.0 / (75.0 * 75.0))] {
            let params = CompanderParams { expander: false, ..CompanderParams::standard(system) };
            let mut post = PostProcessor::new(system, AudioMode::Stereo, params, 0.0, 24_000, 192_000.0);
            let mut left: Vec<f32> = (0..24_000).map(|i| if i % 2 == 0 { 0.5 } else { -0.5 }).collect();
            let mut right = left.clone();
            post.process(&mut left, &mut right);
            // At the Nyquist frequency both shelves have reached their floor.
            assert!((rms(&left[12_000..]) / 0.5 - expected).abs() < 1e-3, "{system:?}");
        }
    }
}
