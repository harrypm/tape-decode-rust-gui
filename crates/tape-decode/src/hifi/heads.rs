//! Joining the heads' carriers. Where each head records the channels on
//! carriers of its own, a channel's audio alternates between two carriers,
//! field by field. Which head is on the tape shows in the power of the
//! carriers: the head's own stand above the other head's, of which only
//! crosstalk remains.
//!
//! Every decision is made from the power near the sample it affects, on a
//! grid fixed to the stream, so a stream cut into blocks anywhere joins to
//! the same samples.

/// Samples of the moving average that steadies the carrier powers.
const SMOOTH: usize = 39;
/// Samples of one cell of the grid; a cell has one threshold between the
/// heads.
const CELL: usize = 4800;
/// Samples either side of a cell whose power sets its threshold: several
/// fields of each head.
const REACH: usize = 28_800;
/// Spacing of the samples of power that set a threshold.
const STRIDE: usize = 96;
/// Least distance, in dB per channel, between the power ratios of the two
/// heads for a threshold between them. Below it no carriers alternate and
/// the stronger pair is taken.
const LEAST_SWING_DB: f32 = 5.0;
/// Samples either side of a sample that vote on the head it is under: the
/// head most of them show.
const VOTE: usize = 96;
/// Samples either side of a head switch searched for its exact place.
const SEARCH: usize = 96;
/// Samples before the searched ones that tell how weak the carriers of the
/// head that leaves were while it was on the tape.
const BEFORE: usize = 192;
/// Share of those samples that count as weaker than the carriers were.
const WEAKEST: f64 = 0.05;
/// Last of the searched samples, which tell what the head that leaves left
/// on its carriers.
const AFTER: usize = 48;
/// Samples either side of a stretch whose mean audio the stretch is held
/// against.
const LEAD: usize = 16;
/// Samples either side of a head switch that are replaced: the pulse of the
/// carrier that leaves and of the one that arrives.
const GUARD: usize = 3;
/// Samples beyond those, either side, that the replacement is predicted
/// from.
const NEIGHBOURS: usize = 32;
/// Samples beyond the replaced ones, either side, whose autocorrelation
/// tells how the audio carries on: most of a field.
const SURROUNDINGS: usize = 2048;
/// Share of the audio's power added to every sample's own: it steadies the
/// prediction where neighbouring samples all but repeat each other.
const LOADING: f64 = 1e-4;
/// Furthest, in dB, a sample of power ratio counts from the threshold.
const RATIO_LIMIT_DB: f32 = 40.0;

/// One channel's carriers: per head the demodulated audio and the power of
/// the carrier it came from.
pub(crate) struct HeadCarriers<'a> {
    pub(crate) audio: [&'a [f32]; 2],
    pub(crate) power: [&'a [f32]; 2],
}

/// Samples of context wanted either side of the audio to join: the samples
/// further than this from both edges of a slice do not depend on where the
/// slice was cut.
pub(crate) fn context() -> usize {
    REACH + CELL + BEFORE + SEARCH + LEAD + SMOOTH + VOTE + GUARD
}

/// Join each channel's two carriers into its audio. `start` is the absolute
/// index of the first sample; a channel that is not decoded is `None`.
/// `bridged` replaces the pulse each head switch leaves.
pub(crate) fn join(channels: [Option<HeadCarriers>; 2], start: i64, bridged: bool) -> [Option<Vec<f32>>; 2] {
    let Some(len) = channels.iter().flatten().map(|channel| channel.audio[0].len()).next() else {
        return [None, None];
    };
    let decoded = channels.iter().flatten().count();

    // How far, in dB, the first head's carriers stand above the second's,
    // steadied to tell the heads apart; and each head's carriers as they
    // are, in dB, to place the switches.
    let mut steady = vec![0.0f32; len];
    let mut level = [vec![0.0f32; len], vec![0.0f32; len]];
    for channel in channels.iter().flatten() {
        let smoothed = channel.power.map(smooth);
        for index in 0..len {
            steady[index] += ratio_db(smoothed[0][index], smoothed[1][index]);
            level[0][index] += db(channel.power[0][index]);
            level[1][index] += db(channel.power[1][index]);
        }
    }

    let swing = LEAST_SWING_DB * decoded as f32;
    let thresholds = thresholds(&steady, start, swing);
    let cell_of = |index: usize| ((start + index as i64).div_euclid(CELL as i64) - start.div_euclid(CELL as i64)) as usize;
    let shown: Vec<bool> = (0..len).map(|index| steady[index] >= thresholds[cell_of(index)]).collect();
    let mut first_head = voted(&shown);

    // Place every switch at the split of its surroundings that best divides
    // the samples of the head that leaves from those of the head that
    // arrives. The ratio of the heads' carriers tells them apart by its
    // threshold; so do the carriers of the head that leaves by themselves,
    // while they stay within the least swing of the weakest they were
    // before, if they end up as far below that again. Something else on
    // either head's carriers near a switch misleads one or the other: where
    // the two lie further apart than the samples a switch replaces, the
    // head that leaves stays as long as its audio carries on better than
    // the other's.
    let limit = RATIO_LIMIT_DB * decoded as f32;
    let mut switches = Vec::new();
    let mut index = 1;
    while index < len {
        if first_head[index] == first_head[index - 1] {
            index += 1;
            continue;
        }
        let (low, high) = (index.saturating_sub(SEARCH), (index + SEARCH).min(len));
        let before = first_head[index - 1];
        let leaving = usize::from(!before);
        let sign = if before { 1.0 } else { -1.0 };
        let by_ratio = split(low..high, limit, |at| sign * (level[0][at] - level[1][at] - thresholds[cell_of(at)]));
        let carriers = &level[leaving];
        let gone = gone_below(&carriers[low.saturating_sub(BEFORE)..low], &carriers[high.saturating_sub(AFTER).max(low)..high], swing);
        let best = match gone {
            None => by_ratio,
            Some(gone) => {
                let by_carriers = split(low..high, limit, |at| carriers[at] - gone);
                let (from, to) = (by_ratio.min(by_carriers), by_ratio.max(by_carriers));
                if to - from <= GUARD || from < LEAD || to + LEAD > len {
                    by_ratio
                } else if carries_on(&channels, leaving, from..to) {
                    to
                } else {
                    from
                }
            }
        };
        first_head[low..best].fill(before);
        first_head[best..high].fill(!before);
        switches.push(best);
        index = high.max(index + 1);
    }

    channels.map(|channel| {
        channel.map(|channel| {
            let mut audio: Vec<f32> = (0..len)
                .map(|index| channel.audio[usize::from(!first_head[index])][index])
                .collect();
            if bridged {
                for &switch in &switches {
                    bridge(&mut audio, switch);
                }
            }
            audio
        })
    })
}

/// The place in `range` that best divides the samples before it, where
/// `held` is positive, from those after it, where it is negative. `held`
/// counts no further than `limit` from zero.
fn split(range: std::ops::Range<usize>, limit: f32, held: impl Fn(usize) -> f32) -> usize {
    let held = |at: usize| f64::from(held(at).clamp(-limit, limit));
    let total: f64 = range.clone().map(held).sum();
    let (mut best, mut best_score, mut passed) = (range.start, -total, 0.0);
    for at in range {
        passed += held(at);
        let score = 2.0 * passed - total;
        if score > best_score {
            (best, best_score) = (at + 1, score);
        }
    }
    best
}

/// Whether the audio of the head that leaves carries on over `stretch` at
/// least as well as that of the head that arrives: whether it lies as close
/// to the line from the audio the first held just before the stretch to the
/// audio the second holds just after it, each the mean of [`LEAD`] samples.
fn carries_on(channels: &[Option<HeadCarriers>; 2], leaving: usize, stretch: std::ops::Range<usize>) -> bool {
    let arriving = 1 - leaving;
    let mean = |audio: &[f32]| audio.iter().map(|&value| f64::from(value)).sum::<f64>() / audio.len() as f64;
    let (mut left, mut arrived) = (0.0f64, 0.0f64);
    for channel in channels.iter().flatten() {
        let from = mean(&channel.audio[leaving][stretch.start - LEAD..stretch.start]);
        let to = mean(&channel.audio[arriving][stretch.end..stretch.end + LEAD]);
        // Each mean lies at the middle of its samples.
        let first = stretch.start as f64 - (LEAD as f64 + 1.0) / 2.0;
        let slope = (to - from) / (stretch.len() + LEAD) as f64;
        for at in stretch.clone() {
            let line = from + slope * (at as f64 - first);
            left += (f64::from(channel.audio[leaving][at]) - line).powi(2);
            arrived += (f64::from(channel.audio[arriving][at]) - line).powi(2);
        }
    }
    left <= arrived
}

/// `power` in dB.
fn db(power: f32) -> f32 {
    10.0 * (power + 1e-20).log10()
}

/// Decibels by which `above` exceeds `below`.
fn ratio_db(above: f32, below: f32) -> f32 {
    10.0 * ((above + 1e-20) / (below + 1e-20)).log10()
}

/// The centred moving average of `power` over [`SMOOTH`] samples, fewer at
/// the ends.
fn smooth(power: &[f32]) -> Vec<f32> {
    let half = SMOOTH / 2;
    let len = power.len();
    let mut sum = 0.0f64;
    let (mut low, mut high) = (0usize, 0usize);
    (0..len)
        .map(|index| {
            let (from, to) = (index.saturating_sub(half), (index + half + 1).min(len));
            while high < to {
                sum += f64::from(power[high]);
                high += 1;
            }
            while low < from {
                sum -= f64::from(power[low]);
                low += 1;
            }
            (sum.max(0.0) / (to - from) as f64) as f32
        })
        .collect()
}

/// The threshold between the heads for every cell that `ratio`, whose first
/// sample is absolute sample `start`, touches: half way between the ratio's
/// low and high tenths around the cell. Where those lie closer than `swing`
/// the threshold is 0.
fn thresholds(ratio: &[f32], start: i64, swing: f32) -> Vec<f32> {
    let end = start + ratio.len() as i64;
    let (first_cell, last_cell) = (start.div_euclid(CELL as i64), (end - 1).div_euclid(CELL as i64));
    let mut values: Vec<f32> = Vec::new();
    (first_cell..=last_cell)
        .map(|cell| {
            let from = (cell * CELL as i64 - REACH as i64).max(start);
            let to = ((cell + 1) * CELL as i64 + REACH as i64).min(end);
            values.clear();
            let mut at = from + (-from).rem_euclid(STRIDE as i64);
            while at < to {
                values.push(ratio[(at - start) as usize]);
                at += STRIDE as i64;
            }
            if values.is_empty() {
                return 0.0;
            }
            values.sort_by(f32::total_cmp);
            let (low, high) = (quantile(&values, 0.1), quantile(&values, 0.9));
            if high - low > swing {
                0.5 * (low + high)
            } else {
                0.0
            }
        })
        .collect()
}

/// The `fraction` quantile of `sorted`, interpolated between its values.
fn quantile(sorted: &[f32], fraction: f64) -> f32 {
    let position = (sorted.len() - 1) as f64 * fraction;
    let low = position as usize;
    let high = (low + 1).min(sorted.len() - 1);
    sorted[low] + (sorted[high] - sorted[low]) * (position - low as f64) as f32
}

/// The head each sample is under: the one most of the samples within
/// [`VOTE`] of it show, and the one it shows itself where they are split.
fn voted(shown: &[bool]) -> Vec<bool> {
    let len = shown.len();
    let mut first = 0usize;
    let (mut low, mut high) = (0usize, 0usize);
    (0..len)
        .map(|index| {
            let (from, to) = (index.saturating_sub(VOTE), (index + VOTE + 1).min(len));
            while high < to {
                first += usize::from(shown[high]);
                high += 1;
            }
            while low < from {
                first -= usize::from(shown[low]);
                low += 1;
            }
            match (2 * first).cmp(&(to - from)) {
                std::cmp::Ordering::Greater => true,
                std::cmp::Ordering::Less => false,
                std::cmp::Ordering::Equal => shown[index],
            }
        })
        .collect()
}

/// The level, in dB, under which the carriers of a head that leaves are
/// gone: `swing` under the weakest they were in `before`, if `after` leaves
/// them as far under that again.
fn gone_below(before: &[f32], after: &[f32], swing: f32) -> Option<f32> {
    if before.is_empty() || after.is_empty() {
        return None;
    }
    let sorted = |levels: &[f32]| {
        let mut sorted = levels.to_vec();
        sorted.sort_by(f32::total_cmp);
        sorted
    };
    let gone = quantile(&sorted(before), WEAKEST) - swing;
    (quantile(&sorted(after), 0.5) < gone - swing).then_some(gone)
}

/// Replace the [`GUARD`] samples either side of `switch` by what the
/// [`NEIGHBOURS`] samples beyond them, on either side, predict with the
/// least expected error for audio that correlates from sample to sample as
/// the [`SURROUNDINGS`] do. The prediction carries what the audio holds at
/// any frequency across the gap.
fn bridge(audio: &mut [f32], switch: usize) {
    let reach = GUARD + SURROUNDINGS;
    if switch < reach || switch + reach > audio.len() {
        return;
    }
    let parts = [&audio[switch - reach..switch - GUARD], &audio[switch + GUARD..switch + reach]];
    let mut correlation = [0.0f64; 2 * (GUARD + NEIGHBOURS)];
    for (lag, sum) in correlation.iter_mut().enumerate() {
        for part in parts {
            *sum += part[lag..].iter().zip(part).map(|(&ahead, &value)| f64::from(ahead) * f64::from(value)).sum::<f64>();
        }
    }
    let gap = switch - GUARD..switch + GUARD;
    if correlation[0] == 0.0 {
        audio[gap].fill(0.0);
        return;
    }

    // Positions count from the first neighbour: the neighbours before the
    // gap, the gap, the neighbours after it.
    let position = |neighbour: usize| if neighbour < NEIGHBOURS { neighbour } else { neighbour + 2 * GUARD };
    let known = 2 * NEIGHBOURS;
    let mut matrix = vec![0.0f64; known * known];
    for row in 0..known {
        for column in 0..known {
            matrix[row * known + column] = correlation[position(row).abs_diff(position(column))];
        }
        matrix[row * known + row] *= 1.0 + LOADING;
    }
    let first = switch - GUARD - NEIGHBOURS;
    let mut weights: Vec<f64> = (0..known).map(|neighbour| f64::from(audio[first + position(neighbour)])).collect();
    solve_positive_definite(&mut matrix, &mut weights);
    for (offset, sample) in audio[gap].iter_mut().enumerate() {
        let at = NEIGHBOURS + offset;
        *sample = (0..known)
            .map(|neighbour| correlation[at.abs_diff(position(neighbour))] * weights[neighbour])
            .sum::<f64>() as f32;
    }
}

/// Solve `matrix · x = right` for `x`, in place of `right`. `matrix` is
/// symmetric and positive definite, stored row by row, and is left
/// factorised.
fn solve_positive_definite(matrix: &mut [f64], right: &mut [f64]) {
    let size = right.len();
    for column in 0..size {
        for row in column..size {
            let mut value = matrix[row * size + column];
            for before in 0..column {
                value -= matrix[row * size + before] * matrix[column * size + before];
            }
            matrix[row * size + column] =
                if row == column { value.sqrt() } else { value / matrix[column * size + column] };
        }
    }
    for row in 0..size {
        let mut value = right[row];
        for before in 0..row {
            value -= matrix[row * size + before] * right[before];
        }
        right[row] = value / matrix[row * size + row];
    }
    for row in (0..size).rev() {
        let mut value = right[row];
        for after in row + 1..size {
            value -= matrix[after * size + row] * right[after];
        }
        right[row] = value / matrix[row * size + row];
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Two heads alternating every `field` samples from absolute sample 0:
    /// the first head's audio is 1, the second's -1, and each carrier's
    /// power is `own` under its head and `crosstalk` under the other.
    fn heads(start: i64, len: usize, field: i64, own: [f32; 2], crosstalk: [f32; 2]) -> [Vec<f32>; 4] {
        let first = |index: usize| (start + index as i64).div_euclid(field) % 2 == 0;
        [
            vec![1.0; len],
            vec![-1.0; len],
            (0..len).map(|index| if first(index) { own[0] } else { crosstalk[0] }).collect(),
            (0..len).map(|index| if first(index) { crosstalk[1] } else { own[1] }).collect(),
        ]
    }

    fn joined(lanes: &[Vec<f32>; 4], start: i64) -> Vec<f32> {
        let [first, second, first_power, second_power] = lanes;
        let carriers = || HeadCarriers { audio: [first, second], power: [first_power, second_power] };
        let [left, right] = join([Some(carriers()), Some(carriers())], start, true);
        assert_eq!(left, right);
        left.unwrap()
    }

    #[test]
    fn each_field_takes_its_head() {
        let field = 3200;
        let lanes = heads(0, 96_000, field, [1.0, 1.0], [0.05, 0.05]);
        let audio = joined(&lanes, 0);
        for (index, &value) in audio.iter().enumerate() {
            let into_field = index as i64 % field;
            if into_field < GUARD as i64 + 1 || into_field >= field - GUARD as i64 - 1 {
                continue;
            }
            let expected = if (index as i64 / field) % 2 == 0 { 1.0 } else { -1.0 };
            assert_eq!(value, expected, "sample {index}");
        }
    }

    /// A weak head whose carriers lie under the other head's crosstalk on
    /// them is still told from it.
    #[test]
    fn a_weak_head_is_found_under_crosstalk() {
        let field = 3200;
        let lanes = heads(0, 96_000, field, [1.0, 0.002], [0.004, 0.01]);
        let audio = joined(&lanes, 0);
        let expected = |index: usize| if (index as i64 / field) % 2 == 0 { 1.0 } else { -1.0 };
        let wrong = (context()..96_000 - context())
            .filter(|&index| {
                let into_field = index as i64 % field;
                into_field >= GUARD as i64 + 1 && into_field < field - GUARD as i64 - 1 && audio[index] != expected(index)
            })
            .count();
        assert_eq!(wrong, 0);
    }

    #[test]
    fn the_join_does_not_depend_on_the_cut() {
        let field = 3203;
        let whole = heads(0, 200_000, field, [1.0, 0.3], [0.02, 0.05]);
        let reference = joined(&whole, 0);
        for cut in [50_000usize, 61_111] {
            let part = heads(cut as i64, 100_000, field, [1.0, 0.3], [0.02, 0.05]);
            let audio = joined(&part, cut as i64);
            let inner = context()..100_000 - context();
            assert_eq!(audio[inner.clone()], reference[cut + inner.start..cut + inner.end], "cut at {cut}");
        }
    }

    /// A tone goes through a head switch as if nothing were there, though
    /// the samples at the switch are lost to a pulse.
    #[test]
    fn a_switch_is_bridged_with_the_audio_around_it() {
        let tone = |index: usize| (0.3 * (index as f64 * 2.0 * std::f64::consts::PI * 9_000.0 / 192_000.0).sin()) as f32;
        let mut audio: Vec<f32> = (0..8_000).map(tone).collect();
        audio[3_999] = 2.0;
        audio[4_000] = -1.5;
        bridge(&mut audio, 4_000);
        for (index, &value) in audio.iter().enumerate() {
            assert!((value - tone(index)).abs() < 1e-3, "sample {index}: {value} for {}", tone(index));
        }
    }

    #[test]
    fn a_head_shown_briefly_is_outvoted() {
        let mut shown = vec![true; 900];
        shown[150..160].fill(false);
        shown[500..].fill(false);
        shown[700..780].fill(true);
        let head = voted(&shown);
        assert!(head[..500].iter().all(|&first| first));
        assert!(head[500..].iter().all(|&first| !first));
    }

    /// A tone the first head plays up to sample 4000 and the second from
    /// there on, joined from carriers of the given powers; a head that is
    /// not on the tape reads a steady -0.75 off its carriers. The joined
    /// audio is the tone throughout.
    fn assert_switch_found(first_power: impl Fn(usize) -> f32, second_power: impl Fn(usize) -> f32) {
        let (len, switch) = (8_000usize, 4_000usize);
        let tone = |index: usize| (0.3 * (index as f64 * 2.0 * std::f64::consts::PI * 400.0 / 192_000.0).sin()) as f32;
        let first: Vec<f32> = (0..len).map(|index| if index < switch { tone(index) } else { -0.75 }).collect();
        let second: Vec<f32> = (0..len).map(|index| if index < switch { -0.75 } else { tone(index) }).collect();
        let first_power: Vec<f32> = (0..len).map(first_power).collect();
        let second_power: Vec<f32> = (0..len).map(second_power).collect();
        let carriers = || HeadCarriers { audio: [&first, &second], power: [&first_power, &second_power] };
        let [left, _] = join([Some(carriers()), Some(carriers())], 0, false);
        for (index, &value) in left.unwrap().iter().enumerate() {
            assert_eq!(value, tone(index), "sample {index}");
        }
    }

    /// A head leaves where its carriers stop, though something weaker
    /// stays on them a while that is as strong as the carriers of the head
    /// that arrives, which are no stronger than what they held before.
    #[test]
    fn a_switch_is_where_the_carriers_of_the_head_that_leaves_stop() {
        assert_switch_found(|index| if index < 4_000 { 1.0 } else if index < 4_060 { 0.2 } else { 0.001 }, |_| 0.2);
    }

    /// A head leaves where the other's carriers arrive, though something
    /// as strong as its own carriers stays on them a while.
    #[test]
    fn a_switch_is_where_the_carriers_of_the_head_that_arrives_start() {
        assert_switch_found(
            |index| if index < 4_000 { 1.0 } else if index < 4_060 { 0.5 } else { 0.001 },
            |index| if index < 4_000 { 0.001 } else { 1.0 },
        );
    }
}
