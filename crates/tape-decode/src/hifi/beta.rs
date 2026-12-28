//! Beta HiFi playback processing: the equalisation and the level-dependent
//! gains that undo the recorder's emphasis and compression. The curves are
//! an empirical fit to recordings, not the circuit of a deck, and are
//! designed for audio at [`RATE`]. Both channels share one level detector,
//! so the stereo image does not move with the gain.

/// Sample rate, in Hz, the filters and time constants are designed for.
pub(crate) const RATE: u32 = 48_000;
/// Samples between two updates of the gains: a millisecond.
const TICK: u32 = 48;
/// Corner of the low-pass that ends the audio band, in Hz.
const BAND_EDGE_HZ: f64 = 20_000.0;
/// Level, in dB, at which the wide-band gain is [`REST_GAIN_DB`].
const REFERENCE_DB: f64 = -22.4264;
const REST_GAIN_DB: f64 = -2.530979500375161;
/// Decibels of wide-band gain per decibel of level, and the gain's limits.
const GAIN_SLOPE: f64 = 0.6434244433339258;
const GAIN_RANGE_DB: (f64, f64) = (-12.0, 6.0);
/// The treble shelf: its gain at the reference level with balanced bands,
/// per decibel of level, per decibel of band balance, and its limits.
const SHELF_REST_DB: f64 = 2.0820134934911185;
const SHELF_LEVEL_SLOPE: f64 = 0.04346560836625418;
const SHELF_BALANCE_SLOPE: f64 = 0.18803176557402168;
const SHELF_RANGE_DB: (f64, f64) = (-6.0, 3.0);
/// How far the high band lies below the fallback band on balanced audio.
const BALANCE_OFFSET_DB: f64 = 10.0;
/// Weight of the high band in the wide-band level: 18 dB.
const HIGH_WEIGHT: f64 = 63.09573444801933;
/// The top-octave shelf: the level at which it is flat, its decibels of
/// gain per decibel of level, and its limits.
const TOP_REFERENCE_DB: f64 = -55.54927441601673;
const TOP_SLOPE: f64 = 0.26618843764941263;
const TOP_RANGE_DB: (f64, f64) = (-1.5, 1.5);
/// Attack and release of the level detectors, in ticks.
const LEVEL_ATTACK: f64 = 5.0;
const WIDE_RELEASE: f64 = 20.0;
const BAND_RELEASE: f64 = 35.0;
/// Attack and release of the gains, in ticks.
const GAIN_ATTACK: f64 = 3.0;
const GAIN_RELEASE: f64 = 50.0;
/// Magnitude below which a filter state or a detector level is set to zero,
/// once a tick: inaudible by hundreds of decibels, and far enough above the
/// subnormal numbers, which processors compute slowly, that silence cannot
/// decay into them within a tick, nor can the squares the detectors take.
const FLUSH: f64 = 1e-100;

/// A second-order section, `[b0, b1, b2, a1, a2]`, with its state.
#[derive(Clone, Copy)]
struct Section {
    coefficients: [f64; 5],
    state: [f64; 2],
}

impl Section {
    const fn new(coefficients: [f64; 5]) -> Self {
        Section { coefficients, state: [0.0; 2] }
    }

    fn step(&mut self, input: f64) -> f64 {
        let [b0, b1, b2, a1, a2] = self.coefficients;
        let output = b0 * input + self.state[0];
        self.state[0] = b1 * input - a1 * output + self.state[1];
        self.state[1] = b2 * input - a2 * output;
        output
    }

    fn flush(&mut self) {
        for state in &mut self.state {
            if state.abs() < FLUSH {
                *state = 0.0;
            }
        }
    }

    /// A low-pass with its corner at `hz` and the given quality.
    fn low_pass(hz: f64, quality: f64) -> Self {
        let k = (std::f64::consts::PI * hz / f64::from(RATE)).tan();
        let norm = 1.0 / (1.0 + k / quality + k * k);
        Section::new([k * k * norm, 2.0 * k * k * norm, k * k * norm, 2.0 * (k * k - 1.0) * norm, (1.0 - k / quality + k * k) * norm])
    }

    /// A first-order low-pass with its corner at `hz`.
    fn first_order_low_pass(hz: f64) -> Self {
        let k = (std::f64::consts::PI * hz / f64::from(RATE)).tan();
        Section::new([k / (1.0 + k), k / (1.0 + k), 0.0, (k - 1.0) / (k + 1.0), 0.0])
    }
}

/// The filters of one channel.
#[derive(Clone, Copy)]
struct Channel {
    band_edge: [Section; 3],
    equaliser: Section,
    line_notch: [Section; 2],
    high_band: [Section; 2],
    fallback_band: [Section; 2],
    top_band: [Section; 2],
    shelf_split: Section,
    upper: Section,
    top_split: Section,
}

impl Channel {
    fn new() -> Self {
        // The line frequency, which leaks from the video into the audio.
        let line_notch = Section::new([
            0.9970665887563688,
            0.9360736023894386,
            0.9970665887563688,
            0.9360736023894386,
            0.9941331775127376,
        ]);
        Channel {
            // A fifth-order Butterworth low-pass.
            band_edge: [
                Section::first_order_low_pass(BAND_EDGE_HZ),
                Section::low_pass(BAND_EDGE_HZ, 0.6180339887498948),
                Section::low_pass(BAND_EDGE_HZ, 1.618033988749895),
            ],
            equaliser: Section::new([0.09835496353257453, 0.0722833497364509, 0.0, -0.9157105270297415, 0.0]),
            line_notch: [line_notch; 2],
            high_band: [
                Section::new([0.1866943331163784, 0.3733886662327568, 0.1866943331163784, -0.16292179235145482, 0.32719796013797375]),
                Section::new([1.0, -2.0, 1.0, -1.482760782667161, 0.6409433532780014]),
            ],
            fallback_band: [
                Section::new([0.4136239424029401, 0.8272478848058802, 0.4136239424029401, 0.45893731156438367, 0.21104050922719947]),
                Section::new([1.0, -2.0, 1.0, -1.9814884366082797, 0.9816596948720536]),
            ],
            top_band: [
                Section::new([0.07223087532575317, -0.14446175065150635, 0.07223087532575317, -0.28296446826868, 0.626020355471084]),
                Section::new([1.0, 2.0, 1.0, 0.49771451813574963, 0.6360053478162506]),
            ],
            shelf_split: Section::new([0.061511768503621556, 0.061511768503621556, 0.0, -0.8769764629927568, 0.0]),
            upper: Section::new([0.7158873405487501, -0.7984346476182613, 0.286893473882612, -1.2667540248817235, 0.47110019169482453]),
            top_split: Section::new([0.4341737512063021, 0.4341737512063021, 0.0, -0.13165249758739583, 0.0]),
        }
    }

    fn sections_mut(&mut self) -> impl Iterator<Item = &mut Section> {
        self.band_edge
            .iter_mut()
            .chain([&mut self.equaliser])
            .chain(&mut self.line_notch)
            .chain(&mut self.high_band)
            .chain(&mut self.fallback_band)
            .chain(&mut self.top_band)
            .chain([&mut self.shelf_split, &mut self.upper, &mut self.top_split])
    }
}

/// A gain in dB that moves in a straight line from its value at the last
/// tick to its value at this one.
#[derive(Clone, Copy)]
struct Gain {
    from_db: f64,
    to_db: f64,
}

impl Gain {
    fn at(&self, fraction: f64) -> f64 {
        10f64.powf((self.from_db + fraction * (self.to_db - self.from_db)) / 20.0)
    }

    fn follow(&mut self, target_db: f64) {
        self.from_db = self.to_db;
        self.to_db = follow(self.to_db, target_db, GAIN_ATTACK, GAIN_RELEASE);
    }
}

/// One step of `previous` towards `target`, with a time constant of
/// `attack` steps upwards and `release` steps downwards.
fn follow(previous: f64, target: f64, attack: f64, release: f64) -> f64 {
    let keep = (-1.0 / if target > previous { attack } else { release }).exp();
    keep * previous + (1.0 - keep) * target
}

fn decibels(power: f64) -> f64 {
    10.0 * power.max(1e-30).log10()
}

/// Beta HiFi playback processing of both channels. Blocks must arrive in
/// stream order.
pub(crate) struct BetaPlayback {
    equalise: bool,
    expand: bool,
    channels: [Channel; 2],
    /// Mean power of each detector band, and its sum over the running tick.
    wide: (f64, f64),
    high: (f64, f64),
    fallback: (f64, f64),
    top: (f64, f64),
    gain: Gain,
    shelf: Gain,
    top_shelf: Gain,
    tick: u32,
}

impl BetaPlayback {
    /// `equalise` applies the fixed filters, `expand` the level-dependent
    /// gains.
    pub(crate) fn new(equalise: bool, expand: bool) -> Self {
        let rest = 10f64.powf(REFERENCE_DB / 10.0);
        BetaPlayback {
            equalise,
            expand,
            channels: [Channel::new(); 2],
            wide: (rest, 0.0),
            high: (10f64.powf((REFERENCE_DB - 18.0) / 10.0), 0.0),
            fallback: (10f64.powf((REFERENCE_DB - 18.0 + BALANCE_OFFSET_DB) / 10.0), 0.0),
            top: (10f64.powf(TOP_REFERENCE_DB / 10.0), 0.0),
            gain: Gain { from_db: REST_GAIN_DB, to_db: REST_GAIN_DB },
            shelf: Gain { from_db: 0.0, to_db: 0.0 },
            top_shelf: Gain { from_db: 0.0, to_db: 0.0 },
            tick: 0,
        }
    }

    /// Process the next block of both channels in place.
    pub(crate) fn process(&mut self, left: &mut [f32], right: &mut [f32]) {
        let tick = TICK as usize;
        for (left, right) in left.chunks_mut(tick).zip(right.chunks_mut(tick)) {
            for (left, right) in left.iter_mut().zip(right.iter_mut()) {
                let mut frame = [f64::from(*left), f64::from(*right)];
                if self.equalise {
                    for (sample, channel) in frame.iter_mut().zip(&mut self.channels) {
                        for section in &mut channel.band_edge {
                            *sample = section.step(*sample);
                        }
                        *sample = channel.equaliser.step(*sample);
                        for section in &mut channel.line_notch {
                            *sample = section.step(*sample);
                        }
                    }
                }
                if self.expand {
                    self.expand(&mut frame);
                } else if self.equalise {
                    for (sample, channel) in frame.iter_mut().zip(&mut self.channels) {
                        *sample = channel.upper.step(*sample);
                    }
                }
                *left = frame[0] as f32;
                *right = frame[1] as f32;
            }
            self.flush();
        }
    }

    /// Set the states and levels below [`FLUSH`] to zero.
    fn flush(&mut self) {
        for section in self.channels.iter_mut().flat_map(Channel::sections_mut) {
            section.flush();
        }
        for (level, _) in [&mut self.wide, &mut self.high, &mut self.fallback, &mut self.top] {
            if *level < FLUSH {
                *level = 0.0;
            }
        }
    }

    fn expand(&mut self, frame: &mut [f64; 2]) {
        let through = |sections: &mut [Section; 2], sample: f64| {
            let first = sections[0].step(sample);
            sections[1].step(first)
        };
        let (mut high, mut fallback, mut top) = (0.0, 0.0, 0.0);
        for (&sample, channel) in frame.iter().zip(&mut self.channels) {
            high += 0.5 * through(&mut channel.high_band, sample).powi(2);
            fallback += 0.5 * through(&mut channel.fallback_band, sample).powi(2);
            top += 0.5 * through(&mut channel.top_band, sample).powi(2);
        }
        self.wide.1 += fallback + HIGH_WEIGHT * high;
        self.high.1 += high;
        self.fallback.1 += fallback;
        self.top.1 += top;

        let fraction = f64::from(self.tick + 1) / f64::from(TICK);
        let (gain, shelf, top_shelf) = (self.gain.at(fraction), self.shelf.at(fraction), self.top_shelf.at(fraction));
        for (sample, channel) in frame.iter_mut().zip(&mut self.channels) {
            let low = channel.shelf_split.step(*sample);
            *sample = (*sample + (shelf - 1.0) * (*sample - low)) * gain;
            *sample = channel.upper.step(*sample);
            let low = channel.top_split.step(*sample);
            *sample += (top_shelf - 1.0) * (*sample - low);
        }

        self.tick += 1;
        if self.tick == TICK {
            self.tick = 0;
            let ticks = f64::from(TICK);
            self.wide = (follow(self.wide.0, self.wide.1 / ticks, LEVEL_ATTACK, WIDE_RELEASE), 0.0);
            for band in [&mut self.high, &mut self.fallback, &mut self.top] {
                *band = (follow(band.0, band.1 / ticks, LEVEL_ATTACK, BAND_RELEASE), 0.0);
            }
            let level = decibels(self.wide.0) - REFERENCE_DB;
            let balance = decibels(self.high.0) - decibels(self.fallback.0) + BALANCE_OFFSET_DB;
            self.gain
                .follow(REST_GAIN_DB + (level * GAIN_SLOPE).clamp(GAIN_RANGE_DB.0, GAIN_RANGE_DB.1));
            self.shelf.follow(
                (SHELF_REST_DB + SHELF_LEVEL_SLOPE * level + SHELF_BALANCE_SLOPE * balance)
                    .clamp(SHELF_RANGE_DB.0, SHELF_RANGE_DB.1),
            );
            self.top_shelf.follow(
                (TOP_SLOPE * (decibels(self.top.0) - TOP_REFERENCE_DB)).clamp(TOP_RANGE_DB.0, TOP_RANGE_DB.1),
            );
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn tone(len: usize, hz: f64, amplitude: f64) -> Vec<f32> {
        (0..len)
            .map(|i| (amplitude * (2.0 * std::f64::consts::PI * hz * i as f64 / f64::from(RATE)).sin()) as f32)
            .collect()
    }

    fn rms(audio: &[f32]) -> f64 {
        (audio.iter().map(|&v| f64::from(v) * f64::from(v)).sum::<f64>() / audio.len() as f64).sqrt()
    }

    /// Louder audio is raised and quieter audio lowered, within the limits
    /// of the gain.
    #[test]
    fn the_gain_follows_the_level() {
        let level_out = |amplitude: f64| {
            let mut playback = BetaPlayback::new(false, true);
            let mut left = tone(48_000, 1000.0, amplitude);
            let mut right = left.clone();
            playback.process(&mut left, &mut right);
            assert_eq!(left, right);
            rms(&left[24_000..]) / (amplitude / 2f64.sqrt())
        };
        let (quiet, middle, loud) = (level_out(0.003), level_out(0.05), level_out(0.4));
        assert!(quiet < middle && middle < loud, "gains {quiet} {middle} {loud}");
        let span_db = 20.0 * (loud / quiet).log10();
        assert!(span_db > 10.0 && span_db < 21.0, "gain span {span_db} dB");
    }

    #[test]
    fn the_line_frequency_is_removed() {
        let mut playback = BetaPlayback::new(true, false);
        let mut left = tone(48_000, 15_734.27, 0.25);
        let mut right = left.clone();
        playback.process(&mut left, &mut right);
        assert!(rms(&left[24_000..]) < 0.25 * 1e-3, "residue {}", rms(&left[24_000..]));
    }

    #[test]
    fn switched_off_it_passes_audio_unchanged() {
        let mut playback = BetaPlayback::new(false, false);
        let original = tone(4_800, 1000.0, 0.25);
        let (mut left, mut right) = (original.clone(), original.clone());
        playback.process(&mut left, &mut right);
        assert_eq!(left, original);
        assert_eq!(right, original);
    }
}
