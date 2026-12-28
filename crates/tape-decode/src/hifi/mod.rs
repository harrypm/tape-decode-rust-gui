//! FM audio decoding: the frequency-modulated audio carriers recorded by
//! the video heads (VHS HiFi, Video8 AFM, Beta HiFi), from the RF capture to
//! audio.
//!
//! The decode runs in four steps. [`HifiSpec::demodulate`] turns a block of
//! RF into the carriers' audio at [`INTERMEDIATE_RATE`]; it keeps no state,
//! so blocks demodulate in any order and in parallel. A [`Finisher`] joins
//! the blocks in stream order and cuts the joined audio into overlapping
//! [`FinishJob`]s. [`HifiSpec::finish`] joins the heads' carriers where each
//! head has its own, compensates dropouts, removes the head-switch pulses and
//! resamples to the output rate; it too keeps no state, and a [`Tally`] adds
//! up what it measured, in stream order. A [`PostProcessor`] then undoes the
//! recorder's emphasis and compression and mixes the carriers into the
//! output channels.

mod beta;
mod design;
mod dropout;
mod heads;
mod headswitch;
mod post;
mod resample;
mod spectral;

use anyhow::{bail, Result};
use sci_rs::signal::filter::design::Sos;

use crate::optimized::{narrow_sos, sosfiltfilt_f32_pieces, FilterWork};
use crate::request::FmAudioSystem;
use design::cheby2_bandpass;
use dropout::DropoutCompensator;
use heads::HeadCarriers;
use headswitch::HeadSwitch;
use resample::{
    cic_droop_compensation, cic_time_offset, rational, CrossingWeights, Crossings, Resampler, CIC_ORDER,
    CROSSING_WEIGHT, MAX_DECIMATION,
};

pub use dropout::DropoutMode;
pub use post::{CompanderParams, EnvelopeDetection, PostProcessor};

/// Sample rate of the demodulated audio before the final rate conversion.
pub const INTERMEDIATE_RATE: u32 = 192_000;
/// Intermediate samples demodulated per block: half a second.
const BLOCK_SAMPLES: usize = INTERMEDIATE_RATE as usize / 2;
/// Rate the discriminator's output is decimated towards.
const DECIMATED_RATE_HZ: f64 = 1.0e6;
/// Seconds of RF either side of a block for the band-pass to settle.
const SETTLE_SECONDS: f64 = 1.0e-3;
/// Order and stop-band attenuation of the carrier band-pass.
const BANDPASS_ORDER: usize = 22;
const BANDPASS_STOP_DB: f64 = 220.0;
/// Edges of the intermediate audio's transition band, in Hz.
const INTERMEDIATE_PASS_HZ: f64 = 86_000.0;
const INTERMEDIATE_STOP_HZ: f64 = 106_000.0;
/// Share of the output's Nyquist band that is passed unattenuated.
const OUTPUT_PASS: f64 = 0.913;
/// Furthest automatic fine tuning moves a carrier from its nominal frequency.
const FINE_TUNE_LIMIT_HZ: f64 = 10_000.0;

/// What the two output channels carry. The carriers are mixed once each is
/// post-processed: a recorder compresses what it puts on a carrier.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum AudioMode {
    /// The two carriers as left and right.
    Stereo,
    /// The carriers hold sum and difference: left is their half sum, right
    /// their half difference.
    MidSide,
    /// The two carriers as two unrelated mono programmes.
    DualMono,
    /// [`AudioMode::MidSide`] as two unrelated mono programmes.
    DualMonoMidSide,
    /// The first carrier on both channels.
    Left,
    /// The second carrier on both channels.
    Right,
    /// The half sum of the carriers on both channels.
    Sum,
}

impl AudioMode {
    /// The mode a system's recordings are made in.
    pub fn standard(system: FmAudioSystem) -> Self {
        match system {
            FmAudioSystem::VhsHifi | FmAudioSystem::BetaHifi => AudioMode::Stereo,
            FmAudioSystem::Video8Afm => AudioMode::MidSide,
        }
    }

    /// Whether the output channels are unrelated programmes.
    pub fn dual_mono(self) -> bool {
        matches!(self, AudioMode::DualMono | AudioMode::DualMonoMidSide)
    }

    fn decodes(self) -> [bool; 2] {
        [self != AudioMode::Right, self != AudioMode::Left]
    }
}

/// Everything that determines an FM audio decode.
#[derive(Clone, Debug)]
pub struct HifiRequest {
    pub input_rate_hz: f64,
    pub output_rate_hz: u32,
    pub system: FmAudioSystem,
    /// Centre frequency of each channel's carrier.
    pub carriers_hz: [f64; 2],
    /// The second head's carriers, for a system whose heads each record on
    /// carriers of their own; [`Self::carriers_hz`] are then the first
    /// head's.
    pub second_head_carriers_hz: Option<[f64; 2]>,
    /// Peak deviation of each carrier: the deviation that decodes to ±1.
    pub deviations_hz: [f64; 2],
    /// Fields per second, the rate of the head switches.
    pub field_rate_hz: f64,
    pub mode: AudioMode,
    pub gain: f32,
    pub head_switch_interpolation: bool,
    pub dropout: DropoutMode,
    /// Centre each block's band-pass on the carrier measured in that block.
    pub auto_fine_tune: bool,
}

/// One carrier's band-pass and the scaling of its discriminator.
struct Carrier {
    sections: Vec<Sos<f32>>,
    /// The discriminator's weights, and its output for the resting carrier.
    weights: CrossingWeights,
    rest: i64,
    /// Audio per unit of decimator output.
    scale: f64,
}

/// A validated FM audio decode: filters, rate converters and block geometry.
pub struct HifiSpec {
    request: HifiRequest,
    /// Input rate over [`INTERMEDIATE_RATE`] as a ratio of integers.
    rate_ratio: (u64, u64),
    decimation: usize,
    settle: i64,
    carriers: [Option<Carrier>; 2],
    second_head: Option<[Option<Carrier>; 2]>,
    to_intermediate: Resampler,
    to_output: Option<Resampler>,
    head_switch: Option<HeadSwitch>,
    dropout: Option<DropoutCompensator>,
    /// Intermediate samples of context either side of an output block.
    context: i64,
}

impl HifiSpec {
    pub fn new(request: HifiRequest) -> Result<Self> {
        let rate = request.input_rate_hz;
        if !(rate.is_finite() && rate > 0.0) {
            bail!("the input sample rate must be positive");
        }
        let decimation = ((rate / DECIMATED_RATE_HZ).floor() as usize).max(1);
        if decimation > MAX_DECIMATION {
            bail!("input sample rates above {MAX_DECIMATION} MHz are not supported");
        }
        if !(8_000..=384_000).contains(&request.output_rate_hz) {
            bail!("the audio sample rate must be between 8000 and 384000 Hz");
        }
        if !(request.field_rate_hz.is_finite() && request.field_rate_hz > 0.0) {
            bail!("the field rate must be positive");
        }
        if !request.gain.is_finite() {
            bail!("the gain must be a finite number");
        }
        let per_head = request.system.carriers_per_head();
        if per_head != request.second_head_carriers_hz.is_some() {
            bail!("the second head has carriers of its own in Beta HiFi, and only there");
        }
        if per_head && request.auto_fine_tune {
            bail!("automatic fine tuning is not available for Beta HiFi, whose carriers alternate");
        }
        if per_head && request.output_rate_hz != beta::RATE {
            bail!("Beta HiFi audio is decoded at {} Hz only", beta::RATE);
        }
        let decodes = request.mode.decodes();
        let half_widths = request.system.band_half_widths();
        let heads = [Some(request.carriers_hz), request.second_head_carriers_hz];
        for (channel, carriers) in heads.into_iter().flatten().flat_map(|carriers| carriers.into_iter().enumerate()) {
            let (carrier, deviation) = (carriers, request.deviations_hz[channel]);
            if !(deviation.is_finite() && deviation > 0.0) {
                bail!("the carrier deviation must be positive");
            }
            if !decodes[channel] {
                continue;
            }
            let reach = half_widths[channel] + FINE_TUNE_LIMIT_HZ;
            if !(carrier.is_finite() && carrier - reach > 0.0) {
                bail!("the {carrier} Hz carrier is too low for its {reach} Hz wide band");
            }
            if carrier + reach >= rate / 2.0 {
                bail!(
                    "an input sample rate of {rate} Hz is too low for the {carrier} Hz carrier: at least {} Hz is needed",
                    2.0 * (carrier + reach)
                );
            }
        }

        let rate_ratio = rational(rate / f64::from(INTERMEDIATE_RATE), 1 << 24);
        let (p, q) = (i128::from(rate_ratio.0), i128::from(rate_ratio.1));
        let decimated_rate = rate / decimation as f64;
        let to_intermediate = Resampler::new(
            2 * p,
            -cic_time_offset(decimation) * q,
            2 * decimation as i128 * q,
            INTERMEDIATE_PASS_HZ / decimated_rate,
            INTERMEDIATE_STOP_HZ / decimated_rate,
            cic_droop_compensation(decimation),
        );
        let output_rate = i128::from(request.output_rate_hz);
        let to_output = (request.output_rate_hz != INTERMEDIATE_RATE).then(|| {
            let common = {
                let (mut a, mut b) = (i128::from(INTERMEDIATE_RATE), output_rate);
                while b != 0 {
                    (a, b) = (b, a % b);
                }
                a
            };
            // Cycles per intermediate sample of the narrower Nyquist band.
            let nyquist = 0.5 * (output_rate as f64 / f64::from(INTERMEDIATE_RATE)).min(1.0);
            Resampler::new(
                i128::from(INTERMEDIATE_RATE) / common,
                0,
                output_rate / common,
                OUTPUT_PASS * nyquist,
                nyquist,
                0.0,
            )
        });

        // Carriers that alternate with the heads have their switches
        // repaired where they are joined.
        let head_switch =
            (request.head_switch_interpolation && !per_head).then(|| HeadSwitch::new(request.field_rate_hz));
        let dropout = (request.dropout != DropoutMode::Off).then(DropoutCompensator::new);
        let context = head_switch.as_ref().map_or(0, HeadSwitch::context)
            + dropout.as_ref().map_or(0, |_| DropoutCompensator::context())
            + if per_head { heads::context() } else { 0 };

        let mut spec = HifiSpec {
            rate_ratio,
            decimation,
            settle: ((SETTLE_SECONDS * rate / decimation as f64).ceil() as usize * decimation) as i64,
            carriers: [None, None],
            second_head: None,
            to_intermediate,
            to_output,
            head_switch,
            dropout,
            context: context as i64,
            request,
        };
        let carriers = |nominal: [f64; 2]| {
            [0, 1].map(|channel| decodes[channel].then(|| spec.carrier(channel, nominal[channel], nominal[channel])))
        };
        let (first, second) = (carriers(spec.request.carriers_hz), spec.request.second_head_carriers_hz.map(carriers));
        (spec.carriers, spec.second_head) = (first, second);
        Ok(spec)
    }

    /// The carrier of `channel` at `nominal_hz`, with its band-pass centred
    /// on `centre_hz`. The audio is always measured from the nominal carrier.
    fn carrier(&self, channel: usize, nominal_hz: f64, centre_hz: f64) -> Carrier {
        let request = &self.request;
        let half_width = request.system.band_half_widths()[channel];
        let full_scale = CROSSING_WEIGHT as f64 * (self.decimation as f64).powi(CIC_ORDER as i32);
        // A carrier crosses zero twice per cycle.
        let rest = 2.0 * nominal_hz / request.input_rate_hz;
        Carrier {
            sections: narrow_sos(&cheby2_bandpass(
                BANDPASS_ORDER,
                BANDPASS_STOP_DB,
                centre_hz - half_width,
                centre_hz + half_width,
                request.input_rate_hz,
            )),
            weights: CrossingWeights::new(self.decimation, (rest * CROSSING_WEIGHT as f64).round() as i64),
            rest: (rest * full_scale).round() as i64,
            scale: request.input_rate_hz / (2.0 * request.deviations_hz[channel] * full_scale),
        }
    }

    pub fn request(&self) -> &HifiRequest {
        &self.request
    }

    /// Frames of one output block.
    pub fn block_frames(&self) -> usize {
        self.request.output_rate_hz as usize / 2
    }

    /// Intermediate samples a whole RF block demodulates to.
    pub fn block_samples(&self) -> usize {
        BLOCK_SAMPLES
    }

    /// Intermediate samples that `rf_samples` of input demodulate to.
    pub fn intermediate_samples(&self, rf_samples: u64) -> u64 {
        let (p, q) = (u128::from(self.rate_ratio.0), u128::from(self.rate_ratio.1));
        (u128::from(rf_samples) * q).div_ceil(p) as u64
    }

    /// Output frames that `rf_samples` of input decode to.
    pub fn output_frames(&self, rf_samples: u64) -> u64 {
        let (p, q) = (u128::from(self.rate_ratio.0), u128::from(self.rate_ratio.1));
        let numerator = u128::from(rf_samples) * q * u128::from(self.request.output_rate_hz);
        let denominator = p * u128::from(INTERMEDIATE_RATE);
        ((numerator + denominator / 2) / denominator) as u64
    }

    /// Input samples `[start, end)` read to demodulate block `block`. The
    /// span reaches past the block on both sides and may start before the
    /// stream or end after it; mirror the stream there.
    pub fn rf_span(&self, block: u64) -> (i64, i64) {
        let first = (block * BLOCK_SAMPLES as u64) as i64;
        let (low, high) = self.to_intermediate.input_span(first, first + BLOCK_SAMPLES as i64);
        let decimation = self.decimation as i64;
        (
            (low - CIC_ORDER as i64 - 2) * decimation - self.settle,
            high * decimation + self.settle,
        )
    }

    /// Demodulate the first `samples` intermediate samples of block `block`
    /// from `rf`, the input over [`Self::rf_span`]. A thread demodulating
    /// block after block keeps one `workspace` for them.
    pub fn demodulate(&self, block: u64, rf: &[f32], samples: usize, workspace: &mut Workspace) -> Demodulated {
        let (start, end) = self.rf_span(block);
        assert_eq!(rf.len() as i64, end - start, "the RF covers the block's span");
        assert!(samples <= BLOCK_SAMPLES);
        let first = (block * BLOCK_SAMPLES as u64) as i64;
        let work = &mut workspace.filter;
        // A carrier's band goes from the filter to the discriminator, and
        // to `power` if given, without being stored.
        let audio_of = |carrier: &Carrier, work: &mut FilterWork, mut power: Option<&mut Power>| {
            let mut crossings = Crossings::new(&carrier.weights, rf.len());
            let lookahead = power.as_ref().map_or(1, |power| power.longest());
            sosfiltfilt_f32_pieces(&carrier.sections, rf, lookahead, work, |from, band, fresh| {
                crossings.take(from, band, fresh);
                if let Some(power) = &mut power {
                    power.take(from, band);
                }
            });
            let baseband: Vec<f32> = crossings
                .finish()
                .iter()
                .map(|&value| (value.wrapping_sub(carrier.rest) as f64 * carrier.scale) as f32)
                .collect();
            let mut audio = vec![0.0f32; samples];
            self.to_intermediate
                .run(&baseband, start.div_euclid(self.decimation as i64), first, &mut audio);
            audio
        };
        let with_power = |carrier: &Carrier, work: &mut FilterWork| {
            let mut power = Power::new(self.rate_ratio, start, first, samples);
            let audio = audio_of(carrier, work, Some(&mut power));
            (audio, power.finish())
        };
        Demodulated([0, 1].map(|channel| {
            let carrier = self.carriers[channel].as_ref()?;
            let Some(second) = &self.second_head else {
                let mut audio = audio_of(carrier, work, None);
                if self.request.auto_fine_tune {
                    let nominal = self.request.carriers_hz[channel];
                    let measured = nominal + mean(&audio) * self.request.deviations_hz[channel];
                    let centre = measured
                        .round()
                        .clamp(nominal - FINE_TUNE_LIMIT_HZ, nominal + FINE_TUNE_LIMIT_HZ);
                    if centre != nominal {
                        audio = audio_of(&self.carrier(channel, nominal, centre), work, None);
                    }
                }
                return Some(Lanes { audio, second_head: None });
            };
            let second = second[channel].as_ref().expect("both heads decode the same channels");
            let (audio, power) = with_power(carrier, work);
            let (second_audio, second_power) = with_power(second, work);
            Some(Lanes { audio, second_head: Some(SecondHead { audio: second_audio, power: [power, second_power] }) })
        }))
    }

    /// Offset of each decoded carrier from its nominal frequency, in Hz, as
    /// the mean of a demodulated block. Carriers that alternate with the
    /// heads are measured once they are joined: [`Tally::carrier_offsets`].
    pub fn carrier_offsets(&self, block: &Demodulated) -> [Option<f64>; 2] {
        [0, 1].map(|channel| {
            block.0[channel]
                .as_ref()
                .map(|lanes| mean(&lanes.audio) * self.request.deviations_hz[channel])
        })
    }

    /// Intermediate samples `[start, end)` read to finish output frames
    /// `[first, first + frames)`.
    fn audio_span(&self, first: u64, frames: usize) -> (i64, i64) {
        let (first, end) = (first as i64, first as i64 + frames as i64);
        let (low, high) = match &self.to_output {
            Some(resampler) => resampler.input_span(first, end),
            None => (first, end),
        };
        (low - self.context, high + self.context)
    }

    /// Finish a block a [`Finisher`] cut: its output frames from the
    /// intermediate audio over [`Self::audio_span`], with the heads' carriers
    /// joined, dropouts, head switches, the output rate and the gain. A mode
    /// that decodes one channel has it on both. Blocks finish in any order
    /// and in parallel.
    pub fn finish(&self, job: FinishJob) -> Finished {
        let FinishJob { first, frames, channels } = job;
        let (start, end) = self.audio_span(first, frames);
        let counted = self.context as usize..(end - start - self.context) as usize;
        let mut channels = if self.second_head.is_some() {
            heads::join(
                channels.each_ref().map(|channel| {
                    channel.as_ref().map(|lanes| {
                        let second = lanes.second_head.as_ref().expect("both heads were demodulated");
                        HeadCarriers {
                            audio: [&lanes.audio, &second.audio],
                            power: [&second.power[0], &second.power[1]],
                        }
                    })
                }),
                start,
                self.request.head_switch_interpolation,
            )
        } else {
            channels.map(|channel| channel.map(|lanes| lanes.audio))
        };
        let sums = channels.each_ref().map(|channel| {
            channel
                .as_ref()
                .map_or(0.0, |audio| audio[counted.clone()].iter().map(|&value| f64::from(value)).sum::<f64>())
        });
        let mut lost = [0; 2];
        if let Some(dropout) = &self.dropout {
            let fill = self.request.dropout == DropoutMode::Full
                && self.request.system.left_right_carriers()
                && !self.request.mode.dual_mono();
            let [left, right] = &mut channels;
            lost = dropout.compensate(left.as_deref_mut(), right.as_deref_mut(), start, fill, counted.clone());
        }
        let resampled = channels.map(|channel| {
            channel.map(|mut audio| {
                if let Some(head_switch) = &self.head_switch {
                    head_switch.remove(&mut audio);
                }
                match &self.to_output {
                    Some(resampler) => {
                        let mut output = vec![0.0f32; frames];
                        resampler.run(&audio, start, first as i64, &mut output);
                        output
                    }
                    None => audio[self.context as usize..][..frames].to_vec(),
                }
            })
        });

        let [left, right] = match resampled {
            [Some(left), Some(right)] => [left, right],
            [Some(only), None] | [None, Some(only)] => [only.clone(), only],
            [None, None] => unreachable!("every audio mode decodes a carrier"),
        };
        let gain = self.request.gain;
        let audio = [left, right].map(|mut audio| {
            if gain != 1.0 {
                audio.iter_mut().for_each(|sample| *sample *= gain);
            }
            audio
        });
        Finished { audio, lost, sums, measured: counted.len() }
    }
}

/// A channel's demodulated audio. Where each head has carriers of its own
/// it is the first head's, with the second head's beside it.
struct Lanes {
    audio: Vec<f32>,
    second_head: Option<SecondHead>,
}

/// The second head's audio of a channel, and the power of the first and the
/// second head's carrier, sample for sample with the audio.
struct SecondHead {
    audio: Vec<f32>,
    power: [Vec<f32>; 2],
}

impl Lanes {
    fn each(&self) -> impl Iterator<Item = &Vec<f32>> {
        let second = self
            .second_head
            .iter()
            .flat_map(|second| [&second.audio, &second.power[0], &second.power[1]]);
        std::iter::once(&self.audio).chain(second)
    }

    fn each_mut(&mut self) -> impl Iterator<Item = &mut Vec<f32>> {
        let second = self.second_head.iter_mut().flat_map(|second| {
            let [first_power, second_power] = &mut second.power;
            [&mut second.audio, first_power, second_power]
        });
        std::iter::once(&mut self.audio).chain(second)
    }

    /// The same lanes, each made from the lane here by `lane`.
    fn map(&self, lane: impl Fn(&Vec<f32>) -> Vec<f32>) -> Lanes {
        Lanes {
            audio: lane(&self.audio),
            second_head: self.second_head.as_ref().map(|second| SecondHead {
                audio: lane(&second.audio),
                power: [lane(&second.power[0]), lane(&second.power[1])],
            }),
        }
    }
}

/// Memory [`HifiSpec::demodulate`] works in, a block of RF in size, which
/// goes from one block to the next instead of being asked for and returned
/// each time.
#[derive(Default)]
pub struct Workspace {
    filter: FilterWork,
}

/// Mean square of a carrier's band around each intermediate sample of a
/// block. The band is divided half way between the intermediate samples.
struct Power {
    /// Input rate over [`INTERMEDIATE_RATE`] as a ratio of integers.
    rate_ratio: (i128, i128),
    /// Absolute sample the band starts at, and the block's first
    /// intermediate sample.
    start: i64,
    first: i64,
    output: Vec<f32>,
    /// Intermediate samples not measured yet, the block's first ones, and
    /// the sample of the band their part ends before.
    left: usize,
    end: usize,
}

impl Power {
    fn new(rate_ratio: (u64, u64), start: i64, first: i64, samples: usize) -> Self {
        let mut power = Power {
            rate_ratio: (i128::from(rate_ratio.0), i128::from(rate_ratio.1)),
            start,
            first,
            output: vec![0.0; samples],
            left: samples,
            end: 0,
        };
        power.end = power.edge(first + samples as i64);
        power
    }

    /// The first sample of the band not before the middle of intermediate
    /// samples `index - 1` and `index`.
    fn edge(&self, index: i64) -> usize {
        let (p, q) = self.rate_ratio;
        let numerator = (2 * i128::from(index) - 1) * p;
        (-(-numerator).div_euclid(2 * q) - i128::from(self.start)) as usize
    }

    /// Samples of the band that the longest part around an intermediate
    /// sample holds, at most.
    fn longest(&self) -> usize {
        let (p, q) = self.rate_ratio;
        (p / q) as usize + 1
    }

    /// Measure the parts that start in a piece of the band, `band` from its
    /// sample `from` on. The pieces come from the last to the first, each
    /// with [`Self::longest`] samples of the piece before after its own, or
    /// the whole band at once.
    fn take(&mut self, from: usize, band: &[f32]) {
        while self.left > 0 {
            let part_start = self.edge(self.first + self.left as i64 - 1);
            if part_start < from {
                break;
            }
            let part = &band[part_start - from..self.end - from];
            self.output[self.left - 1] = part.iter().map(|&value| value * value).sum::<f32>() / part.len() as f32;
            self.left -= 1;
            self.end = part_start;
        }
    }

    /// The mean squares, once the pieces have covered the band.
    fn finish(self) -> Vec<f32> {
        assert_eq!(self.left, 0, "the pieces cover the band");
        self.output
    }
}

/// One block of demodulated audio: what [`HifiSpec::demodulate`] makes and
/// a [`Finisher`] takes. A channel the audio mode does not use is `None`.
pub struct Demodulated([Option<Lanes>; 2]);

/// A block of joined audio a [`Finisher`] cut, with the context either side
/// that [`HifiSpec::finish`] reads.
pub struct FinishJob {
    first: u64,
    frames: usize,
    channels: [Option<Lanes>; 2],
}

/// A finished block: the output audio of each channel, and of the
/// intermediate samples between the context the count that were measured,
/// how many of each channel were lost and the sum of each channel's.
pub struct Finished {
    pub audio: [Vec<f32>; 2],
    lost: [usize; 2],
    sums: [f64; 2],
    measured: usize,
}

fn mean(audio: &[f32]) -> f64 {
    if audio.is_empty() {
        return 0.0;
    }
    audio.iter().map(|&v| f64::from(v)).sum::<f64>() / audio.len() as f64
}

/// Joins demodulated blocks, pushed in stream order, and cuts the joined
/// audio into the blocks to finish. The intermediate audio is mirrored about
/// both ends of the stream for the context the first and last blocks lack.
pub struct Finisher<'a> {
    spec: &'a HifiSpec,
    /// Intermediate audio from absolute sample `base` on.
    audio: [Option<Lanes>; 2],
    base: i64,
    pushed: i64,
    /// Total intermediate samples and output frames, once the end is known.
    totals: Option<(i64, u64)>,
    next_frame: u64,
}

impl<'a> Finisher<'a> {
    pub fn new(spec: &'a HifiSpec) -> Self {
        let decodes = spec.request.mode.decodes();
        let empty = || Lanes {
            audio: Vec::new(),
            second_head: spec
                .second_head
                .is_some()
                .then(|| SecondHead { audio: Vec::new(), power: [Vec::new(), Vec::new()] }),
        };
        Finisher {
            spec,
            audio: decodes.map(|decoded| decoded.then(empty)),
            base: 0,
            pushed: 0,
            totals: None,
            next_frame: 0,
        }
    }

    /// Append the next demodulated block.
    pub fn push(&mut self, block: Demodulated) {
        let mut added = 0;
        for (audio, block) in self.audio.iter_mut().zip(block.0) {
            match (audio, block) {
                (Some(audio), Some(block)) => {
                    added = block.audio.len();
                    for (lane, block) in audio.each_mut().zip(block.each()) {
                        lane.extend_from_slice(block);
                    }
                }
                (None, None) => {}
                _ => unreachable!("the audio mode decides which carriers are decoded"),
            }
        }
        self.pushed += added as i64;
    }

    /// Declare the stream complete after `rf_samples` of input.
    pub fn end(&mut self, rf_samples: u64) {
        let total = self.spec.intermediate_samples(rf_samples) as i64;
        assert_eq!(self.pushed, total, "every block of the stream was pushed");
        self.totals = Some((total, self.spec.output_frames(rf_samples)));
    }

    /// The next block to finish, or `None` while it waits for more of the
    /// stream or once the stream is finished.
    pub fn next_job(&mut self) -> Option<FinishJob> {
        let frames = match self.totals {
            Some((total, frames)) if total > 0 => {
                (frames.saturating_sub(self.next_frame)).min(self.spec.block_frames() as u64) as usize
            }
            Some(_) => 0,
            None => self.spec.block_frames(),
        };
        if frames == 0 {
            return None;
        }
        let (start, end) = self.spec.audio_span(self.next_frame, frames);
        let limit = match self.totals {
            Some((total, _)) => total,
            None if self.pushed >= end => self.pushed,
            None => return None,
        };
        let base = self.base;
        let window = |audio: &Vec<f32>| -> Vec<f32> {
            (start..end)
                .map(|index| {
                    let mirrored = if index < 0 {
                        -1 - index
                    } else if index >= limit {
                        2 * limit - 1 - index
                    } else {
                        index
                    };
                    audio[(mirrored.clamp(0, limit - 1) - base) as usize]
                })
                .collect()
        };
        let channels = [0, 1].map(|channel| self.audio[channel].as_ref().map(|lanes| lanes.map(window)));
        let job = FinishJob { first: self.next_frame, frames, channels };
        self.next_frame += frames as u64;

        // Drop the audio no later block reads; the mirror about the end of
        // the stream reaches a few samples before the last block's span.
        let keep_from = (self.spec.audio_span(self.next_frame, 1).0 - 64).max(self.base);
        for lane in self.audio.iter_mut().flatten().flat_map(Lanes::each_mut) {
            lane.drain(..(keep_from - self.base) as usize);
        }
        self.base = keep_from;
        Some(job)
    }
}

/// What the finished blocks measured, added in stream order: how far each
/// carrier sits from its nominal frequency, and how much of it was lost.
pub struct Tally<'a> {
    spec: &'a HifiSpec,
    /// Samples of each channel found lost, of `examined` looked at.
    lost: [u64; 2],
    examined: u64,
    /// Sum of each channel's audio as it was demodulated, over `measured`
    /// samples.
    sums: [f64; 2],
    measured: u64,
}

impl<'a> Tally<'a> {
    pub fn new(spec: &'a HifiSpec) -> Self {
        Tally { spec, lost: [0; 2], examined: 0, sums: [0.0; 2], measured: 0 }
    }

    /// Add the next finished block.
    pub fn add(&mut self, block: &Finished) {
        if self.spec.dropout.is_some() {
            for (total, lost) in self.lost.iter_mut().zip(block.lost) {
                *total += lost as u64;
            }
            self.examined += block.measured as u64;
        }
        for (total, sum) in self.sums.iter_mut().zip(block.sums) {
            *total += sum;
        }
        self.measured += block.measured as u64;
    }

    /// Offset of each decoded channel's carrier from its nominal frequency,
    /// in Hz, over the blocks added; of carriers that alternate with the
    /// heads, the offset of both together.
    pub fn carrier_offsets(&self) -> [Option<f64>; 2] {
        let decodes = self.spec.request.mode.decodes();
        [0, 1].map(|channel| {
            (decodes[channel] && self.measured > 0).then(|| {
                self.sums[channel] / self.measured as f64 * self.spec.request.deviations_hz[channel]
            })
        })
    }

    /// Share of the blocks added in which each carrier was lost. `None` for
    /// a carrier that is not decoded, and while dropouts are not looked for.
    pub fn lost_shares(&self) -> [Option<f64>; 2] {
        let decodes = self.spec.request.mode.decodes();
        [0, 1].map(|channel| {
            (decodes[channel] && self.examined > 0).then(|| self.lost[channel] as f64 / self.examined as f64)
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn request(input_rate_hz: f64, mode: AudioMode) -> HifiRequest {
        HifiRequest {
            input_rate_hz,
            output_rate_hz: 48_000,
            system: FmAudioSystem::VhsHifi,
            carriers_hz: [1.4e6, 1.8e6],
            second_head_carriers_hz: None,
            deviations_hz: [150e3, 150e3],
            field_rate_hz: 50.0,
            mode,
            gain: 1.0,
            head_switch_interpolation: true,
            dropout: DropoutMode::Full,
            auto_fine_tune: false,
        }
    }

    /// Two carriers, each frequency-modulated by its own tone.
    fn capture(rate: f64, samples: usize, tones: [(f64, f64); 2]) -> Vec<f32> {
        let mut phases = [0.0f64; 2];
        (0..samples)
            .map(|i| {
                let t = i as f64 / rate;
                let mut sum = 0.0;
                for (channel, carrier) in [1.4e6, 1.8e6].into_iter().enumerate() {
                    let (hz, level) = tones[channel];
                    let frequency = carrier + 150e3 * level * (2.0 * std::f64::consts::PI * hz * t).sin();
                    phases[channel] += 2.0 * std::f64::consts::PI * frequency / rate;
                    sum += phases[channel].sin();
                }
                (sum * 0.4) as f32
            })
            .collect()
    }

    fn decode(spec: &HifiSpec, capture: &[f32]) -> [Vec<f32>; 2] {
        decode_counting(spec, capture).0
    }

    /// Decode a whole capture, pushing the RF blocks through in order. With
    /// the audio comes the share of it in which each carrier was lost.
    fn decode_counting(spec: &HifiSpec, capture: &[f32]) -> ([Vec<f32>; 2], [Option<f64>; 2]) {
        let total = capture.len() as i64;
        let samples = spec.intermediate_samples(capture.len() as u64) as usize;
        let mut finisher = Finisher::new(spec);
        let mut tally = Tally::new(spec);
        let mut output = [Vec::new(), Vec::new()];
        let mut workspace = Workspace::default();
        let mut drain = |finisher: &mut Finisher| {
            while let Some(job) = finisher.next_job() {
                let block = spec.finish(job);
                tally.add(&block);
                let [left, right] = block.audio;
                output[0].extend(left);
                output[1].extend(right);
            }
        };
        for block in 0..samples.div_ceil(BLOCK_SAMPLES) {
            let (start, end) = spec.rf_span(block as u64);
            let rf: Vec<f32> = (start..end)
                .map(|i| {
                    let mirrored = if i < 0 { -1 - i } else if i >= total { 2 * total - 1 - i } else { i };
                    capture[mirrored.clamp(0, total - 1) as usize]
                })
                .collect();
            let count = (samples - block * BLOCK_SAMPLES).min(BLOCK_SAMPLES);
            finisher.push(spec.demodulate(block as u64, &rf, count, &mut workspace));
            drain(&mut finisher);
        }
        finisher.end(capture.len() as u64);
        drain(&mut finisher);
        let lost = tally.lost_shares();
        (output, lost)
    }

    /// Amplitude and phase of the `hz` component of `audio` at 48 kHz.
    fn component(audio: &[f32], hz: f64) -> (f64, f64) {
        let (mut re, mut im) = (0.0, 0.0);
        for (n, &value) in audio.iter().enumerate() {
            let angle = 2.0 * std::f64::consts::PI * hz * n as f64 / 48_000.0;
            re += f64::from(value) * angle.sin();
            im += f64::from(value) * angle.cos();
        }
        let scale = 2.0 / audio.len() as f64;
        ((re * scale).hypot(im * scale), (im * scale).atan2(re * scale))
    }

    #[test]
    fn tones_decode_at_their_level_and_time() {
        let rate = 8.0e6;
        // 1.2 s: three RF blocks, the last one partial.
        let rf = capture(rate, 9_600_000, [(1000.0, 0.5), (3000.0, 0.25)]);
        let spec = HifiSpec::new(request(rate, AudioMode::Stereo)).unwrap();
        let [left, right] = decode(&spec, &rf);
        assert_eq!(left.len(), 57_600);
        assert_eq!(right.len(), 57_600);
        // Whole periods of both tones, away from the ends of the stream.
        let (left_level, left_phase) = component(&left[4_800..52_800], 1000.0);
        let (right_level, right_phase) = component(&right[4_800..52_800], 3000.0);
        assert!((left_level - 0.5).abs() < 2e-3, "left level {left_level}");
        assert!((right_level - 0.25).abs() < 2e-3, "right level {right_level}");
        // The audio is in step with the RF: under a microsecond of skew.
        assert!(left_phase.abs() < 2.0 * std::f64::consts::PI * 1000.0 * 1e-6, "left phase {left_phase}");
        assert!(right_phase.abs() < 2.0 * std::f64::consts::PI * 3000.0 * 1e-6, "right phase {right_phase}");
        // The other carrier's tone does not leak across.
        assert!(component(&left[4_800..52_800], 3000.0).0 < 1e-3);
    }

    #[test]
    fn modes_route_the_carriers() {
        let rate = 8.0e6;
        let rf = capture(rate, 4_800_000, [(1000.0, 0.5), (1000.0, 0.25)]);
        let level = |mode: AudioMode| {
            let spec = HifiSpec::new(HifiRequest { dropout: DropoutMode::Off, ..request(rate, mode) }).unwrap();
            let [left, right] = decode(&spec, &rf);
            [left, right].map(|audio| component(&audio[4_800..19_200], 1000.0).0)
        };
        let close = |got: [f64; 2], expected: [f64; 2]| {
            assert!((got[0] - expected[0]).abs() < 2e-3 && (got[1] - expected[1]).abs() < 2e-3, "{got:?}");
        };
        // The carriers leave as they are; a mode of one carrier has it twice.
        close(level(AudioMode::Stereo), [0.5, 0.25]);
        close(level(AudioMode::MidSide), [0.5, 0.25]);
        close(level(AudioMode::Left), [0.5, 0.5]);
        close(level(AudioMode::Right), [0.25, 0.25]);
    }

    #[test]
    fn a_missing_carrier_is_counted_and_replaced() {
        let rate = 8.0e6;
        // The first carrier alone, over a noise floor. The deviation is a
        // third of the band's, which makes the noise of the empty band loud.
        let narrow = |mode: AudioMode| HifiRequest { deviations_hz: [50e3, 50e3], ..request(rate, mode) };
        let (mut phase, mut state) = (0.0f64, 0x9e37_79b9_7f4a_7c15u64);
        let rf: Vec<f32> = (0..4_800_000)
            .map(|i| {
                let tone = (2.0 * std::f64::consts::PI * 1000.0 * i as f64 / rate).sin();
                phase += 2.0 * std::f64::consts::PI * (1.4e6 + 25e3 * tone) / rate;
                state ^= state << 13;
                state ^= state >> 7;
                state ^= state << 17;
                let noise = (state >> 40) as f64 / (1u64 << 23) as f64 - 1.0;
                (0.4 * phase.sin() + 0.004 * noise) as f32
            })
            .collect();
        // Left and right carriers: the lost one takes the other's audio.
        let spec = HifiSpec::new(narrow(AudioMode::Stereo)).unwrap();
        let ([left, right], lost) = decode_counting(&spec, &rf);
        assert!(lost[0].unwrap() < 0.001 && lost[1].unwrap() > 0.999, "lost {lost:?}");
        assert!((component(&left[4_800..19_200], 1000.0).0 - 0.5).abs() < 2e-3);
        assert_eq!(left, right);
        // Sum and difference carriers: the lost difference is silent.
        let afm = HifiRequest { system: FmAudioSystem::Video8Afm, ..narrow(AudioMode::MidSide) };
        let ([sum, difference], lost) = decode_counting(&HifiSpec::new(afm).unwrap(), &rf);
        assert!(lost[0].unwrap() < 0.001 && lost[1].unwrap() > 0.999, "lost {lost:?}");
        assert!((component(&sum[4_800..19_200], 1000.0).0 - 0.5).abs() < 2e-3);
        assert!(difference.iter().all(|value| value.abs() < 2e-3));
        // A carrier that is not decoded has no count.
        let spec = HifiSpec::new(narrow(AudioMode::Left)).unwrap();
        assert_eq!(decode_counting(&spec, &rf).1[1], None);
    }

    #[test]
    fn a_detuned_carrier_is_measured_and_followed() {
        let rate = 8.0e6;
        let mut phase = 0.0f64;
        let rf: Vec<f32> = (0..4_800_000)
            .map(|_| {
                phase += 2.0 * std::f64::consts::PI * 1.406e6 / rate;
                (0.5 * phase.sin()) as f32
            })
            .collect();
        let mut tuned = request(rate, AudioMode::Left);
        tuned.auto_fine_tune = true;
        for request in [request(rate, AudioMode::Left), tuned] {
            let spec = HifiSpec::new(request).unwrap();
            let (start, end) = spec.rf_span(0);
            let total = rf.len() as i64;
            let window: Vec<f32> = (start..end)
                .map(|i| rf[(if i < 0 { -1 - i } else { i }).clamp(0, total - 1) as usize])
                .collect();
            let block = spec.demodulate(0, &window, BLOCK_SAMPLES, &mut Workspace::default());
            let offset = spec.carrier_offsets(&block)[0].unwrap();
            assert!((offset - 6_000.0).abs() < 20.0, "measured offset {offset}");
        }
    }

    /// Beta HiFi: each head's own pair of carriers, alternating by field,
    /// with the other head's crosstalk under them.
    #[test]
    fn carriers_that_alternate_with_the_heads_are_joined() {
        let rate = 8.0e6;
        let carriers = [[1.38e6, 1.68e6], [1.53e6, 1.83e6]];
        let tones = [(1000.0, 0.25), (3000.0, 0.125)];
        let field = rate / 59.94;
        let mut phases = [[0.0f64; 2]; 2];
        let rf: Vec<f32> = (0..9_600_000)
            .map(|i| {
                let t = i as f64 / rate;
                let on_tape = (i as f64 / field) as usize % 2;
                let mut sum = 0.0;
                for head in 0..2 {
                    for channel in 0..2 {
                        let (hz, level) = tones[channel];
                        let frequency =
                            carriers[head][channel] + 150e3 * level * (2.0 * std::f64::consts::PI * hz * t).sin();
                        phases[head][channel] += 2.0 * std::f64::consts::PI * frequency / rate;
                        let amplitude = if head == on_tape { 0.2 } else { 0.02 };
                        sum += amplitude * phases[head][channel].sin();
                    }
                }
                sum as f32
            })
            .collect();
        let request = HifiRequest {
            output_rate_hz: 48_000,
            system: FmAudioSystem::BetaHifi,
            carriers_hz: carriers[0],
            second_head_carriers_hz: Some(carriers[1]),
            field_rate_hz: 59.94,
            ..request(rate, AudioMode::Stereo)
        };
        let spec = HifiSpec::new(request.clone()).unwrap();
        let ([left, right], lost) = decode_counting(&spec, &rf);
        assert!(lost[0].unwrap() < 0.001 && lost[1].unwrap() < 0.001, "lost {lost:?}");
        let (left_level, left_phase) = component(&left[4_800..52_800], 1000.0);
        let (right_level, _) = component(&right[4_800..52_800], 3000.0);
        assert!((left_level - 0.25).abs() < 2e-3, "left level {left_level}");
        assert!((right_level - 0.125).abs() < 2e-3, "right level {right_level}");
        assert!(left_phase.abs() < 2.0 * std::f64::consts::PI * 1000.0 * 2e-6, "left phase {left_phase}");
        // No pulse is left where the heads change.
        let peak = left[4_800..52_800].iter().fold(0.0f32, |peak, &value| peak.max(value.abs()));
        assert!(peak < 0.27, "peak {peak}");
        let unrepaired = HifiRequest { head_switch_interpolation: false, ..request.clone() };
        let [left, _] = decode(&HifiSpec::new(unrepaired).unwrap(), &rf);
        let peak = left[4_800..52_800].iter().fold(0.0f32, |peak, &value| peak.max(value.abs()));
        assert!(peak > 0.28, "unrepaired peak {peak}");
        // The alternating carriers are not fine tuned, and decode at 48 kHz.
        assert!(HifiSpec::new(HifiRequest { auto_fine_tune: true, ..request.clone() }).is_err());
        assert!(HifiSpec::new(HifiRequest { output_rate_hz: 44_100, ..request.clone() }).is_err());
        assert!(HifiSpec::new(HifiRequest { second_head_carriers_hz: None, ..request }).is_err());
    }

    #[test]
    fn rates_the_carriers_do_not_fit_are_refused() {
        assert!(HifiSpec::new(request(4.0e6, AudioMode::Stereo)).is_err());
        assert!(HifiSpec::new(request(4.0e6, AudioMode::Left)).is_ok());
        assert!(HifiSpec::new(request(120.0e6, AudioMode::Stereo)).is_err());
    }
    /// A band given in pieces from its end, each with the start of the piece
    /// before, measures as the band given whole.
    #[test]
    fn power_measures_a_band_in_pieces() {
        let band: Vec<f32> = (0..30_000)
            .map(|index| (0.37 * index as f32).sin() * (1.0 + 0.5 * (0.001 * index as f32).cos()))
            .collect();
        let power = || Power::new((625, 12), 400, 10, 500);
        let edge = |index: i64| power().edge(index);
        let expected: Vec<f32> = (10..510)
            .map(|index| {
                let part = &band[edge(index)..edge(index + 1)];
                part.iter().map(|&value| value * value).sum::<f32>() / part.len() as f32
            })
            .collect();
        let mut whole = power();
        whole.take(0, &band);
        assert_eq!(whole.finish(), expected);
        for size in [53, 100, 4_096] {
            let mut pieces = power();
            let mut end = band.len();
            while end > 0 {
                let from = end.saturating_sub(size);
                pieces.take(from, &band[from..(end + pieces.longest()).min(band.len())]);
                end = from;
            }
            assert_eq!(pieces.finish(), expected, "pieces of {size}");
        }
    }
}