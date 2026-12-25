//! Head-switch noise removal. Each head switch leaves a short broadband
//! pulse in the demodulated audio, once per field. The pulses are found
//! above the audio band and the samples under them replaced by a smoothed
//! straight line.

use sci_rs::signal::filter::design::Sos;

use super::design::cheby2_highpass;
use super::INTERMEDIATE_RATE;
use crate::optimized::{narrow_sos, sosfiltfilt_f32};

/// Stop-band edge of the detector's high-pass: everything audible is removed.
const DETECT_EDGE_HZ: f64 = 28_000.0;
/// The head-switch rate may run this far above the field rate.
const RATE_DRIFT: f64 = 0.1;
/// Prominence beyond which a pulse widens the replaced span no further.
const PROMINENCE_LIMIT: f64 = 3.0;
/// Seconds of widening per unit of prominence.
const PADDING_SECONDS: f64 = 35e-6;
/// Seconds either side of a pulse searched for neighbouring noise.
const NEIGHBOUR_SECONDS: f64 = 200e-6;
/// Least prominence of a neighbouring noise peak.
const NEIGHBOUR_PROMINENCE: f64 = 0.25;

/// A peak of the detector signal.
#[derive(Clone, Copy, Debug)]
struct Peak {
    prominence: f64,
    /// Interpolated positions where the peak crosses half its prominence.
    left: f64,
    right: f64,
}

pub(crate) struct HeadSwitch {
    highpass: Vec<Sos<f32>>,
    /// Least distance, in samples, between two head-switch pulses.
    distance: usize,
    neighbour_range: usize,
    padding: f64,
}

impl HeadSwitch {
    pub(crate) fn new(field_rate_hz: f64) -> Self {
        let rate = f64::from(INTERMEDIATE_RATE);
        HeadSwitch {
            highpass: narrow_sos(&cheby2_highpass(22, 200.0, DETECT_EDGE_HZ, rate)),
            distance: (rate / (field_rate_hz * (1.0 + RATE_DRIFT))).ceil() as usize,
            neighbour_range: (NEIGHBOUR_SECONDS * rate).round() as usize,
            padding: (PADDING_SECONDS * rate).round(),
        }
    }

    /// Samples of context the detector wants either side of the audio whose
    /// pulses must be decided as they would be in an unbroken stream.
    pub(crate) fn context(&self) -> usize {
        self.distance * 11 / 5
    }

    /// Replace the head-switch pulses of `audio` in place.
    pub(crate) fn remove(&self, audio: &mut [f32]) {
        let mut detector = sosfiltfilt_f32(&self.highpass, audio);
        let (mean, deviation) = mean_deviation(&detector);
        detector.iter_mut().for_each(|sample| *sample = sample.abs());

        let mut spans = Vec::new();
        let mut span_of = |peak: &Peak| {
            let padding = peak.prominence.clamp(0.0, PROMINENCE_LIMIT) * self.padding;
            spans.push((
                (peak.left - padding).floor() as i64,
                (peak.right + padding).ceil() as i64,
            ));
        };
        for peak in spaced_peaks(&detector, self.distance) {
            span_of(&peak);
            let start = (peak.left.floor() as usize).saturating_sub(self.neighbour_range);
            let end = (peak.right.ceil() as usize + self.neighbour_range).min(detector.len());
            for mut neighbour in sharp_peaks(&detector[start..end], mean + deviation) {
                neighbour.left += start as f64;
                neighbour.right += start as f64;
                span_of(&neighbour);
            }
        }
        interpolate(audio, &merge_spans(spans));
    }
}

/// Mean and standard deviation of `signal`.
pub(crate) fn mean_deviation(signal: &[f32]) -> (f64, f64) {
    if signal.is_empty() {
        return (0.0, 0.0);
    }
    let count = signal.len() as f64;
    let mean = signal.iter().map(|&v| f64::from(v)).sum::<f64>() / count;
    let variance = signal
        .iter()
        .map(|&v| (f64::from(v) - mean) * (f64::from(v) - mean))
        .sum::<f64>()
        / count;
    (mean, variance.sqrt())
}

/// Indices of the strict local maxima of `x`; a flat top yields its middle.
fn local_maxima(x: &[f32]) -> Vec<usize> {
    let mut maxima = Vec::new();
    let last = x.len().saturating_sub(1);
    let mut i = 1;
    while i < last {
        if x[i - 1] < x[i] {
            let mut ahead = i + 1;
            while ahead < last && x[ahead] == x[i] {
                ahead += 1;
            }
            if x[ahead] < x[i] {
                maxima.push((i + ahead - 1) / 2);
                i = ahead;
            }
        }
        i += 1;
    }
    maxima
}

/// Prominence of the peak at `index`: its height above the higher of the two
/// lowest points between it and the next higher sample on either side. Also
/// returns the positions of those two lowest points.
fn prominence(x: &[f32], index: usize) -> (f64, usize, usize) {
    let height = x[index];
    let (mut left_base, mut left_min) = (index, height);
    for i in (0..=index).rev() {
        if x[i] > height {
            break;
        }
        if x[i] < left_min {
            (left_base, left_min) = (i, x[i]);
        }
    }
    let (mut right_base, mut right_min) = (index, height);
    for (i, &value) in x.iter().enumerate().skip(index) {
        if value > height {
            break;
        }
        if value < right_min {
            (right_base, right_min) = (i, value);
        }
    }
    (
        f64::from(height) - f64::from(left_min.max(right_min)),
        left_base,
        right_base,
    )
}

/// Measure the peak at `index`: its prominence and where it crosses half of
/// it, searched no further than the prominence's base points.
fn measure(x: &[f32], index: usize) -> Peak {
    let (prominence, left_base, right_base) = prominence(x, index);
    let level = f64::from(x[index]) - prominence * 0.5;
    let at = |i: usize| f64::from(x[i]);

    let mut i = index;
    while left_base < i && level < at(i) {
        i -= 1;
    }
    let mut left = i as f64;
    if at(i) < level {
        left += (level - at(i)) / (at(i + 1) - at(i));
    }
    let mut i = index;
    while i < right_base && level < at(i) {
        i += 1;
    }
    let mut right = i as f64;
    if at(i) < level {
        right -= (level - at(i)) / (at(i - 1) - at(i));
    }
    Peak { prominence, left, right }
}

/// The peaks left when no two may sit closer than `distance`, the higher of
/// any close pair winning, and each must be at least a sample wide.
fn spaced_peaks(x: &[f32], distance: usize) -> Vec<Peak> {
    let maxima = local_maxima(x);
    let mut order: Vec<usize> = (0..maxima.len()).collect();
    order.sort_by(|&a, &b| x[maxima[b]].total_cmp(&x[maxima[a]]).then(b.cmp(&a)));
    let mut keep = vec![true; maxima.len()];
    for &j in &order {
        if !keep[j] {
            continue;
        }
        for k in (0..j).rev().take_while(|&k| maxima[j] - maxima[k] < distance) {
            keep[k] = false;
        }
        for k in (j + 1..maxima.len()).take_while(|&k| maxima[k] - maxima[j] < distance) {
            keep[k] = false;
        }
    }
    maxima
        .iter()
        .zip(&keep)
        .filter(|(_, &kept)| kept)
        .map(|(&index, _)| measure(x, index))
        .filter(|peak| peak.right - peak.left >= 1.0)
        .collect()
}

/// The peaks that stand at least `step` above both neighbouring samples,
/// with a prominence of [`NEIGHBOUR_PROMINENCE`] and a width of a sample.
fn sharp_peaks(x: &[f32], step: f64) -> Vec<Peak> {
    local_maxima(x)
        .into_iter()
        .filter(|&i| {
            let height = f64::from(x[i]);
            (height - f64::from(x[i - 1])).min(height - f64::from(x[i + 1])) >= step
        })
        .map(|index| measure(x, index))
        .filter(|peak| peak.prominence >= NEIGHBOUR_PROMINENCE && peak.right - peak.left >= 1.0)
        .collect()
}

/// Sort `spans` and join those that overlap or touch.
fn merge_spans(mut spans: Vec<(i64, i64)>) -> Vec<(i64, i64)> {
    spans.sort_by_key(|span| span.0);
    let mut merged: Vec<(i64, i64)> = Vec::with_capacity(spans.len());
    for span in spans {
        match merged.last_mut() {
            Some(last) if last.1 >= span.0 => last.1 = last.1.max(span.1),
            _ => merged.push(span),
        }
    }
    merged
}

/// Replace every span `[start, end)` of `audio` by the straight line between
/// the samples either side of it, then smooth the line and its surroundings
/// with a moving average a quarter of the span wide. The average narrows
/// towards the ends of the smoothed stretch, which so joins the audio around
/// it without a step.
fn interpolate(audio: &mut [f32], spans: &[(i64, i64)]) {
    let len = audio.len() as i64;
    // The line's end points are the samples as they were before any span was
    // replaced; smoothing one span may reach the end points of the next.
    let original = audio.to_vec();
    for &(start, end) in spans {
        let (first, last) = (start.max(0) as usize, end.min(len) as usize);
        if first >= last {
            continue;
        }
        if start <= 0 || end >= len {
            // A span cut by the edge has one end point: hold it.
            let held = if start <= 0 { original[last.min(original.len() - 1)] } else { original[first - 1] };
            audio[first..last].fill(held);
            continue;
        }
        let (before, after) = (f64::from(original[first - 1]), f64::from(original[last]));
        let length = (last - first + 1) as f64;
        for (offset, sample) in audio[first..last].iter_mut().enumerate() {
            *sample = (before + (after - before) * (offset + 1) as f64 / length) as f32;
        }

        let reach = last - first + 1;
        let window = reach.div_ceil(4);
        let (from, to) = (first.saturating_sub(reach), (last + reach).min(audio.len()));
        let source = audio[from..to].to_vec();
        for (i, sample) in audio[from..to].iter_mut().enumerate() {
            let half = window.min(i).min(source.len() - 1 - i);
            let slice = &source[i - half..=i + half];
            *sample = (slice.iter().map(|&v| f64::from(v)).sum::<f64>() / slice.len() as f64) as f32;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn peaks_are_measured_at_half_prominence() {
        let x = [0.0f32, 1.0, 0.0, 2.0, 4.0, 2.0, 0.0, 3.0, 0.0];
        assert_eq!(local_maxima(&x), vec![1, 4, 7]);
        let peak = measure(&x, 4);
        assert_eq!(peak.prominence, 4.0);
        // Half prominence is level 2, reached exactly at samples 3 and 5.
        assert_eq!((peak.left, peak.right), (3.0, 5.0));
        let small = measure(&x, 1);
        assert_eq!(small.prominence, 1.0);
        assert_eq!((small.left, small.right), (0.5, 1.5));
    }

    #[test]
    fn close_peaks_yield_to_the_highest() {
        let mut x = vec![0.0f32; 60];
        for (index, height) in [(10, 2.0), (14, 5.0), (19, 3.0), (40, 1.0)] {
            x[index - 1] = height / 2.0;
            x[index] = height;
            x[index + 1] = height / 2.0;
        }
        let centre = |peak: &Peak| ((peak.left + peak.right) / 2.0).round() as usize;
        let kept: Vec<usize> = spaced_peaks(&x, 8).iter().map(centre).collect();
        assert_eq!(kept, vec![14, 40]);
        let sharp: Vec<usize> = sharp_peaks(&x, 1.2).iter().map(centre).collect();
        assert_eq!(sharp, vec![14, 19]);
    }

    #[test]
    fn spans_merge_when_they_touch() {
        assert_eq!(
            merge_spans(vec![(10, 12), (0, 3), (3, 5), (11, 20), (30, 31)]),
            vec![(0, 5), (10, 20), (30, 31)]
        );
    }

    #[test]
    fn a_pulse_is_replaced_by_the_line_under_it() {
        let ramp = |i: usize| i as f32 * 0.01;
        let mut audio: Vec<f32> = (0..200).map(ramp).collect();
        audio[100] += 5.0;
        audio[101] -= 4.0;
        interpolate(&mut audio, &[(99, 103)]);
        for (i, &value) in audio.iter().enumerate() {
            assert!((value - ramp(i)).abs() < 1e-5, "sample {i}: {value}");
        }
    }

    #[test]
    fn head_switch_pulses_are_removed_from_a_tone() {
        let removal = HeadSwitch::new(50.0);
        let tone = |i: usize| (0.2 * (2.0 * std::f64::consts::PI * 400.0 * i as f64 / 192_000.0).sin()) as f32;
        let mut audio: Vec<f32> = (0..40_000).map(tone).collect();
        for pulse in (2_000..40_000).step_by(3_840) {
            audio[pulse] += 1.5;
            audio[pulse + 1] -= 1.0;
        }
        removal.remove(&mut audio);
        let worst = audio
            .iter()
            .enumerate()
            .skip(1_000)
            .take(38_000)
            .map(|(i, &value)| (value - tone(i)).abs())
            .fold(0.0f32, f32::max);
        assert!(worst < 0.01, "residual {worst}");
    }
}
