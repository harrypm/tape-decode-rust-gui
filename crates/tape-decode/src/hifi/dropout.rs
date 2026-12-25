//! Dropout compensation. Where a carrier is lost the discriminator outputs
//! broadband noise; it is recognised by its energy above the audio band and
//! the audio under it replaced by the other channel's, or by silence.
//!
//! Every decision is made from the audio near the sample it affects, so a
//! stream cut into blocks anywhere compensates to the same samples.

use std::f64::consts::PI;
use std::ops::Range;
use std::sync::Arc;

use realfft::{RealFftPlanner, RealToComplex};

use super::headswitch::mean_deviation;
use super::INTERMEDIATE_RATE;

/// Samples of one detection window; the windows tile the stream from
/// absolute sample 0.
const WINDOW: usize = 128;
/// Only energy above this frequency counts: below it may be recorded audio.
const DETECT_ABOVE_HZ: f64 = 40_000.0;
/// A window is a dropout when both the mean and the deviation of its
/// spectrum magnitudes exceed this.
const THRESHOLD: f64 = 1.0;
/// Samples of cross-fade either side of a replaced span.
const FADE: usize = 128;
/// Samples beyond the fades over which a channel's level is taken.
const LEVEL_WINDOW: usize = 256;
/// Longest lost span across which the level before it is carried to the
/// level after it. A longer span keeps each level for [`EASE`] samples from
/// that end and none in between.
const BRIDGE_LIMIT: usize = 4096;
const EASE: usize = BRIDGE_LIMIT / 2;
/// Level written where both channels are lost.
const SILENCE: f32 = 0.000_976_562_5;

/// What to do about a dropout.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum DropoutMode {
    /// Fill from the other channel where the carriers hold left and right;
    /// mute where both are lost, or the carriers hold a sum and a difference.
    Full,
    /// Always mute.
    Mute,
    /// Leave dropouts as they are.
    Off,
}

/// A lost stretch `[from, to)` of a slice of the stream. An open end is cut
/// by the edge of the slice: the stretch goes on beyond it.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
struct Span {
    from: usize,
    to: usize,
    open_start: bool,
    open_end: bool,
}

pub(crate) struct DropoutCompensator {
    fft: Arc<dyn RealToComplex<f32>>,
    /// Spectrum bins `[first, last)` that are examined.
    first_bin: usize,
    last_bin: usize,
}

impl DropoutCompensator {
    pub(crate) fn new() -> Self {
        let bin_hz = f64::from(INTERMEDIATE_RATE) / WINDOW as f64;
        DropoutCompensator {
            fft: RealFftPlanner::<f32>::new().plan_fft_forward(WINDOW),
            first_bin: (DETECT_ABOVE_HZ / bin_hz).floor() as usize,
            last_bin: WINDOW / 2 - 1,
        }
    }

    /// Samples of context wanted either side of the audio to compensate:
    /// the samples further than this from both edges of a slice do not
    /// depend on where the slice was cut.
    pub(crate) fn context() -> usize {
        BRIDGE_LIMIT + 2 * FADE + LEVEL_WINDOW + 3 * WINDOW
    }

    /// The lost spans of `audio`, in order and apart. `start` is the absolute
    /// index of `audio[0]`. A span runs from the first lost window to the end
    /// of the first sound window after it.
    fn detect(&self, audio: &[f32], start: i64) -> Vec<Span> {
        let mut input = self.fft.make_input_vec();
        let mut spectrum = self.fft.make_output_vec();
        let mut scratch = self.fft.make_scratch_vec();
        let mut magnitudes = vec![0.0f32; self.last_bin - self.first_bin];

        let mut spans: Vec<Span> = Vec::new();
        let mut close = |from: usize, to: usize, open_start: bool, open_end: bool| match spans.last_mut() {
            Some(last) if last.to == from => (last.to, last.open_end) = (to, open_end),
            _ => spans.push(Span { from, to, open_start, open_end }),
        };
        let first = ((-start).rem_euclid(WINDOW as i64) as usize).min(audio.len());
        let mut open: Option<usize> = None;
        for (index, window) in audio[first..].chunks_exact(WINDOW).enumerate() {
            let position = first + index * WINDOW;
            input.copy_from_slice(window);
            self.fft
                .process_with_scratch(&mut input, &mut spectrum, &mut scratch)
                .expect("the buffers come from the plan");
            for (magnitude, bin) in magnitudes.iter_mut().zip(&spectrum[self.first_bin..self.last_bin]) {
                *magnitude = bin.norm();
            }
            let (mean, deviation) = mean_deviation(&magnitudes);
            match (mean > THRESHOLD && deviation > THRESHOLD, open) {
                (true, None) => open = Some(position),
                (false, Some(from)) => {
                    // Lost from the first whole window: it began before the slice.
                    let cut = from == first;
                    close(if cut { 0 } else { from }, position + WINDOW, cut, false);
                    open = None;
                }
                _ => {}
            }
        }
        if let Some(from) = open {
            let cut = from == first;
            close(if cut { 0 } else { from }, audio.len(), cut, true);
        }
        spans
    }

    /// Compensate the dropouts of the decoded channels in place. `start` is
    /// the absolute index of the first sample; a channel that is not decoded
    /// is `None` and counts as lost throughout. With `fill` a lost stretch
    /// takes the other channel's audio where that is sound. Returns the lost
    /// samples of each decoded channel within `counted`.
    pub(crate) fn compensate(
        &self,
        left: Option<&mut [f32]>,
        right: Option<&mut [f32]>,
        start: i64,
        fill: bool,
        counted: Range<usize>,
    ) -> [usize; 2] {
        let len = left.as_deref().or(right.as_deref()).map_or(0, <[f32]>::len);
        let mut channels = [left, right];
        let spans = channels.each_ref().map(|channel| match channel {
            Some(audio) => self.detect(audio, start),
            None => vec![Span { from: 0, to: len, open_start: true, open_end: true }],
        });
        if channels.iter().zip(&spans).all(|(channel, spans)| channel.is_none() || spans.is_empty()) {
            return [0, 0];
        }
        let lost = spans.each_ref().map(|spans| {
            let mut lost = vec![false; len];
            for span in spans {
                lost[span.from..span.to].fill(true);
            }
            lost
        });
        let found = [0, 1].map(|index| match channels[index] {
            Some(_) => lost[index][counted.clone()].iter().filter(|&&lost| lost).count(),
            None => 0,
        });
        // Both channels are restored from the audio as it was decoded.
        let decoded = channels.each_ref().map(|channel| channel.as_deref().map(<[f32]>::to_vec));
        for (index, channel) in channels.iter_mut().enumerate() {
            let (Some(audio), Some(own)) = (channel.as_deref_mut(), decoded[index].as_deref()) else {
                continue;
            };
            let other = match (fill, decoded[1 - index].as_deref()) {
                (true, Some(other)) => Some(Source { audio: other, lost: &lost[1 - index] }),
                _ => None,
            };
            let own = Source { audio: own, lost: &lost[index] };
            for span in &spans[index] {
                restore(audio, span, &own, other.as_ref());
            }
        }
        found
    }
}

/// A channel as it was decoded and where it is lost.
struct Source<'a> {
    audio: &'a [f32],
    lost: &'a [bool],
}

impl Source<'_> {
    /// Mean of the sound samples in `range`, or `None` when it has none.
    fn level(&self, range: Range<usize>) -> Option<f64> {
        let (mut sum, mut count) = (0.0f64, 0usize);
        for (&sample, &lost) in self.audio[range.clone()].iter().zip(&self.lost[range]) {
            if !lost {
                sum += f64::from(sample);
                count += 1;
            }
        }
        (count > 0).then(|| sum / count as f64)
    }
}

/// Replace the lost `span` of `outer`, with a cross-fade before and after
/// it. The span takes the audio of `other` where that is sound and silence
/// elsewhere, shifted to the level `own` has around the span. A span no
/// longer than [`BRIDGE_LIMIT`] eases from the level before it to the level
/// after it; a longer one, or one whose other end is out of sight, eases
/// from each level to none.
///
/// The spans of a channel are restored in stream order: where two lie a
/// single window apart, the fade into the later one runs over the fade out
/// of the earlier one, and little of that window remains.
fn restore(outer: &mut [f32], span: &Span, own: &Source, other: Option<&Source>) {
    let len = outer.len();
    let (start, end) = (span.from, span.to);
    let fade_start = if span.open_start { start } else { start.saturating_sub(FADE) };
    let fade_end = if span.open_end { end } else { (end + FADE).min(len) };

    // Per end of the span: the level of this channel there, and how far that
    // is above the other channel's.
    let ends = [
        (!span.open_start).then(|| fade_start.saturating_sub(LEVEL_WINDOW)..start),
        (!span.open_end).then(|| end..(fade_end + LEVEL_WINDOW).min(len)),
    ]
    .map(|range| {
        let level = range.clone().and_then(|range| own.level(range));
        let above = match (level, range, other) {
            (Some(level), Some(range), Some(other)) => other.level(range).map(|other| level - other),
            _ => None,
        };
        (level.unwrap_or(0.0), above.unwrap_or(0.0))
    });

    let total = fade_end - fade_start;
    let bridged = !span.open_start && !span.open_end && end - start <= BRIDGE_LIMIT;
    // Shares of the levels before and after the span that apply at `index`.
    let shares = |index: usize| -> (f64, f64) {
        if bridged {
            let t = if total > 1 { (index - fade_start) as f64 / (total - 1) as f64 } else { 0.0 };
            let after = 0.5 * (1.0 - (PI * t).cos());
            (1.0 - after, after)
        } else {
            let ease = |distance: usize| {
                if distance < EASE {
                    0.5 * (1.0 + (PI * distance as f64 / EASE as f64).cos())
                } else {
                    0.0
                }
            };
            (
                if span.open_start { 0.0 } else { ease(index - fade_start) },
                if span.open_end { 0.0 } else { ease(fade_end - 1 - index) },
            )
        }
    };
    let substitute = |index: usize, filled: bool| -> f64 {
        let (before, after) = shares(index);
        match (filled, other) {
            (true, Some(other)) => f64::from(other.audio[index]) + before * ends[0].1 + after * ends[1].1,
            _ => f64::from(SILENCE) + before * ends[0].0 + after * ends[1].0,
        }
    };

    // The parts of the span that are filled and those that are muted.
    let mut parts: Vec<(usize, usize, bool)> = Vec::new();
    for index in start..end {
        let filled = other.is_some_and(|other| !other.lost[index]);
        match parts.last_mut() {
            Some(last) if last.2 == filled => last.1 = index + 1,
            _ => parts.push((index, index + 1, filled)),
        }
    }

    for (position, &(from, to, filled)) in parts.iter().enumerate() {
        let from = if position == 0 { fade_start } else { from };
        let next = parts.get(position + 1).map(|part| part.2);
        let to = if next.is_none() { fade_end } else { to };
        // The last samples of a part cross-fade into the next part.
        let cross_from = if next.is_some() { to.saturating_sub(FADE).max(from) } else { to };
        for index in from..to {
            let mut value = substitute(index, filled);
            if let (Some(next), true) = (next, index >= cross_from) {
                let weight = (index - cross_from) as f64 / (to - cross_from) as f64;
                value = value * (1.0 - weight) + substitute(index, next) * weight;
            }
            if index < start {
                let weight = (index - fade_start) as f64 / (start - fade_start) as f64;
                value = f64::from(outer[index]) * (1.0 - weight) + value * weight;
            } else if index >= end {
                let weight = (index - end + 1) as f64 / (fade_end - end) as f64;
                value = f64::from(outer[index]) * weight + value * (1.0 - weight);
            }
            outer[index] = value as f32;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Deterministic full-band noise of the given amplitude.
    fn noise(len: usize, amplitude: f32, seed: u64) -> Vec<f32> {
        let mut state = 0x2545_f491_4f6c_dd1du64 ^ seed;
        (0..len)
            .map(|_| {
                state ^= state << 13;
                state ^= state >> 7;
                state ^= state << 17;
                ((state >> 40) as f32 / (1u64 << 23) as f32 - 1.0) * amplitude
            })
            .collect()
    }

    fn tone(len: usize, hz: f64, level: f32) -> Vec<f32> {
        (0..len)
            .map(|i| level + 0.3 * (2.0 * PI * hz * i as f64 / 192_000.0).sin() as f32)
            .collect()
    }

    fn closed(from: usize, to: usize) -> Span {
        Span { from, to, open_start: false, open_end: false }
    }

    #[test]
    fn noise_bursts_are_found_on_the_window_grid() {
        let compensator = DropoutCompensator::new();
        let mut audio = tone(8192, 1500.0, 0.0);
        audio[2000..3000].copy_from_slice(&noise(1000, 3.0, 0));
        // The burst touches windows 15 to 23; window 24 is the first sound one.
        assert_eq!(compensator.detect(&audio, 0), vec![closed(1920, 3200)]);
        // The same audio 100 samples into the stream: the grid moves with it.
        assert_eq!(compensator.detect(&audio[100..], 100), vec![closed(1820, 3100)]);
    }

    #[test]
    fn spans_cut_by_the_slice_are_open() {
        let compensator = DropoutCompensator::new();
        let mut audio = tone(8192, 1500.0, 0.0);
        audio[..3000].copy_from_slice(&noise(3000, 3.0, 1));
        audio[6000..].copy_from_slice(&noise(2192, 3.0, 2));
        // The slice starts 28 samples before a window boundary.
        assert_eq!(
            compensator.detect(&audio[100..], 100),
            vec![
                Span { from: 0, to: 3100, open_start: true, open_end: false },
                Span { from: 5788, to: 8092, open_start: false, open_end: true },
            ]
        );
        assert_eq!(
            compensator.detect(&noise(1000, 3.0, 3), 0),
            vec![Span { from: 0, to: 1000, open_start: true, open_end: true }]
        );
    }

    #[test]
    fn a_lost_channel_is_filled_from_the_other() {
        let compensator = DropoutCompensator::new();
        let mut left = tone(8192, 1500.0, 0.05);
        let mut right = tone(8192, 1500.0, -0.02);
        let clean = left.clone();
        left[2000..3000].copy_from_slice(&noise(1000, 3.0, 0));
        // The lost span is [1920, 3200); 1200 samples of it are counted.
        assert_eq!(compensator.compensate(Some(&mut left), Some(&mut right), 0, true, 2000..8192), [1200, 0]);
        // The fill carries the other channel's programme at this channel's level.
        for (index, (&value, &expected)) in left.iter().zip(&clean).enumerate() {
            assert!((value - expected).abs() < 2e-3, "sample {index}: {value} vs {expected}");
        }
    }

    #[test]
    fn a_dropout_in_both_channels_is_muted() {
        let compensator = DropoutCompensator::new();
        let mut left = tone(8192, 1500.0, 0.05);
        let mut right = tone(8192, 1500.0, 0.0);
        left[2000..3000].copy_from_slice(&noise(1000, 3.0, 0));
        right[2000..3000].copy_from_slice(&noise(1000, 2.0, 1));
        compensator.compensate(Some(&mut left), Some(&mut right), 0, true, 0..8192);
        for &value in &left[1920..3200] {
            assert!((value - 0.05 - SILENCE).abs() < 1e-3, "muted level {value}");
        }
        // Without filling, a dropout in one channel is muted as well.
        let mut left = tone(8192, 1500.0, 0.0);
        left[2000..3000].copy_from_slice(&noise(1000, 3.0, 0));
        assert_eq!(compensator.compensate(Some(&mut left), None, 0, false, 0..8192), [1280, 0]);
        assert!(left[1920..3200].iter().all(|&value| (value - SILENCE).abs() < 1e-3));
    }

    #[test]
    fn a_span_lost_in_part_by_both_channels_fills_and_mutes() {
        let compensator = DropoutCompensator::new();
        let mut left = tone(16384, 1500.0, 0.05);
        let mut right = tone(16384, 1500.0, -0.02);
        let clean = left.clone();
        // Left is lost over [3968, 7168), right over [4992, 6016) of that.
        left[4000..7000].copy_from_slice(&noise(3000, 3.0, 0));
        right[5000..5888].copy_from_slice(&noise(888, 3.0, 1));
        compensator.compensate(Some(&mut left), Some(&mut right), 0, true, 0..16384);
        for index in (0..4800).chain(6100..16384) {
            assert!((left[index] - clean[index]).abs() < 2e-3, "filled sample {index}: {}", left[index]);
        }
        for index in 4992..5888 {
            assert!((left[index] - 0.05 - SILENCE).abs() < 2e-3, "muted sample {index}: {}", left[index]);
        }
        // No step where the fill and the silence meet.
        for index in 4700..6200 {
            assert!((left[index] - left[index - 1]).abs() < 0.03, "step at {index}");
        }
    }

    #[test]
    fn a_channel_lost_throughout_is_the_other_channel_or_silence() {
        let compensator = DropoutCompensator::new();
        let sound = tone(20000, 700.0, 0.1);
        let (mut left, mut right) = (sound.clone(), noise(20000, 3.0, 0));
        assert_eq!(compensator.compensate(Some(&mut left), Some(&mut right), 37, true, 0..20000), [0, 20000]);
        assert_eq!(left, sound);
        assert_eq!(right, sound);
        let mut right = noise(20000, 3.0, 0);
        compensator.compensate(Some(&mut left), Some(&mut right), 37, false, 0..20000);
        assert!(right.iter().all(|&value| value == SILENCE));
        let (mut left, mut right) = (noise(20000, 3.0, 1), noise(20000, 2.0, 2));
        compensator.compensate(Some(&mut left), Some(&mut right), 37, true, 0..20000);
        assert!(left.iter().chain(&right).all(|&value| value == SILENCE));
    }

    #[test]
    fn the_cut_of_the_stream_does_not_change_the_audio() {
        let compensator = DropoutCompensator::new();
        let len = 60_000;
        let mut left = tone(len, 440.0, 0.08);
        let mut right = tone(len, 615.0, -0.03);
        // Short and long dropouts, alone, overlapping and in quick succession.
        for (channel, from, to, seed) in [
            (0, 9_000, 9_700, 1),
            (1, 9_300, 10_400, 2),
            (0, 15_000, 15_200, 3),
            (0, 15_500, 15_650, 4),
            (0, 20_000, 39_000, 5),
            (1, 30_000, 31_000, 6),
            (1, 38_500, 52_000, 7),
            (0, 50_000, 50_300, 8),
        ] {
            let audio = if channel == 0 { &mut left } else { &mut right };
            audio[from..to].copy_from_slice(&noise(to - from, 3.0, seed));
        }
        for fill in [true, false] {
            let (mut whole_left, mut whole_right) = (left.clone(), right.clone());
            compensator.compensate(Some(&mut whole_left), Some(&mut whole_right), 0, fill, 0..len);
            assert_ne!(whole_left, left);
            let context = DropoutCompensator::context();
            for (from, to) in [(7_000, 12_000), (9_500, 16_000), (15_100, 33_333), (29_999, 39_100), (38_000, 54_000)] {
                let slice = from - context..to + context;
                let (mut part_left, mut part_right) = (left[slice.clone()].to_vec(), right[slice.clone()].to_vec());
                let counted = context..context + to - from;
                compensator.compensate(Some(&mut part_left), Some(&mut part_right), slice.start as i64, fill, counted);
                assert_eq!(part_left[context..][..to - from], whole_left[from..to], "left of {from}..{to}");
                assert_eq!(part_right[context..][..to - from], whole_right[from..to], "right of {from}..{to}");
            }
        }
    }
}
