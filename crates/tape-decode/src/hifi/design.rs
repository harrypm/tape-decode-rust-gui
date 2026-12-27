//! Filter design for the FM audio decoder: Chebyshev type II sections for the
//! carrier band-pass and the head-switch detector, and the first-order shelves
//! of the emphasis curves. Construction-time only, so everything is f64.

use std::f64::consts::PI;

use sci_rs::na::Complex;
use sci_rs::signal::filter::design::{
    bilinear_zpk_dyn, lp2bp_zpk_dyn, zpk2sos_dyn, Sos, ZpkFormatFilter,
};

/// Analog Chebyshev type II low-pass prototype with its stop-band edge at
/// 1 rad/s and `stop_db` of stop-band attenuation.
fn cheby2_prototype(order: usize, stop_db: f64) -> ZpkFormatFilter<f64> {
    assert!(order > 0, "a filter has at least one pole");
    let n = order as f64;
    let ripple = 1.0 / (10f64.powf(0.1 * stop_db) - 1.0).sqrt();
    let mu = (1.0 / ripple).asinh() / n;
    let steps = || (0..order as i64).map(|index| 2 * index - (order as i64 - 1));

    // Zeros sit on the imaginary axis; an odd order has one at infinity.
    let zeros: Vec<Complex<f64>> = steps()
        .filter(|&m| m != 0)
        .map(|m| Complex::new(0.0, 1.0 / (m as f64 * PI / (2.0 * n)).sin()))
        .collect();
    let poles: Vec<Complex<f64>> = steps()
        .map(|m| {
            let unit = -Complex::from_polar(1.0, PI * m as f64 / (2.0 * n));
            Complex::new(mu.sinh() * unit.re, mu.cosh() * unit.im).inv()
        })
        .collect();
    let product = |values: &[Complex<f64>]| values.iter().fold(Complex::new(1.0, 0.0), |acc, v| acc * -v);
    let gain = (product(&poles) / product(&zeros)).re;
    ZpkFormatFilter::new(zeros, poles, gain)
}

/// Pre-warped analog frequency of `hz` for a bilinear transform at rate 2.
fn warp(hz: f64, rate_hz: f64) -> f64 {
    4.0 * (PI * hz / rate_hz).tan()
}

fn digital_sections(analog: ZpkFormatFilter<f64>, order: usize) -> Vec<Sos<f64>> {
    zpk2sos_dyn(order, bilinear_zpk_dyn(analog, 2.0), None, Some(false)).sos
}

/// Chebyshev type II band-pass whose stop band starts at `low_hz` and
/// `high_hz`, as `order` second-order sections.
pub(crate) fn cheby2_bandpass(
    order: usize,
    stop_db: f64,
    low_hz: f64,
    high_hz: f64,
    rate_hz: f64,
) -> Vec<Sos<f64>> {
    assert!(
        0.0 < low_hz && low_hz < high_hz && high_hz < rate_hz / 2.0,
        "band edges must be ordered and inside the Nyquist band"
    );
    let (low, high) = (warp(low_hz, rate_hz), warp(high_hz, rate_hz));
    let analog = lp2bp_zpk_dyn(
        cheby2_prototype(order, stop_db),
        Some((low * high).sqrt()),
        Some(high - low),
    );
    digital_sections(analog, order)
}

/// Chebyshev type II high-pass whose stop band ends at `edge_hz`.
pub(crate) fn cheby2_highpass(order: usize, stop_db: f64, edge_hz: f64, rate_hz: f64) -> Vec<Sos<f64>> {
    assert!(
        0.0 < edge_hz && edge_hz < rate_hz / 2.0,
        "the stop-band edge must be inside the Nyquist band"
    );
    // Low-pass to high-pass: every root r moves to edge / r, the zeros at
    // infinity to the origin, and the gain keeps the response at infinity
    // equal to the prototype's at zero.
    let prototype = cheby2_prototype(order, stop_db);
    let edge = warp(edge_hz, rate_hz);
    let negated = |values: &[Complex<f64>]| values.iter().fold(Complex::new(1.0, 0.0), |acc, v| acc * -v);
    let gain = prototype.k * (negated(&prototype.z) / negated(&prototype.p)).re;
    let mut zeros: Vec<Complex<f64>> = prototype.z.iter().map(|zero| edge / zero).collect();
    zeros.resize(prototype.p.len(), Complex::new(0.0, 0.0));
    let poles = prototype.p.iter().map(|pole| edge / pole).collect();
    digital_sections(ZpkFormatFilter::new(zeros, poles, gain), order)
}

/// A first-order section `y[n] = b0 x[n] + b1 x[n-1] - a1 y[n-1]`.
#[derive(Clone, Copy, Debug)]
pub(crate) struct FirstOrder {
    pub(crate) b0: f64,
    pub(crate) b1: f64,
    pub(crate) a1: f64,
}

impl FirstOrder {
    /// Bilinear transform of `(n1 s + n0) / (d1 s + d0)` at `rate_hz`.
    fn bilinear(n1: f64, n0: f64, d1: f64, d0: f64, rate_hz: f64) -> Self {
        let k = 2.0 * rate_hz;
        let scale = k * d1 + d0;
        FirstOrder {
            b0: (k * n1 + n0) / scale,
            b1: (n0 - k * n1) / scale,
            a1: (d0 - k * d1) / scale,
        }
    }

    /// Shelf with unity gain at DC falling to `high_tau / low_tau` above the
    /// corner of `high_tau`: the de-emphasis shape.
    pub(crate) fn low_shelf(low_tau: f64, high_tau: f64, rate_hz: f64) -> Self {
        Self::bilinear(high_tau, 1.0, low_tau, 1.0, rate_hz)
    }

    /// Shelf with unity gain at high frequencies falling to
    /// `high_tau / low_tau` below the corner of `low_tau`: the weighting shape
    /// of the expander's level detector.
    pub(crate) fn high_shelf(low_tau: f64, high_tau: f64, rate_hz: f64) -> Self {
        Self::bilinear(high_tau, high_tau / low_tau, high_tau, 1.0, rate_hz)
    }

    /// DC blocker with its pole at radius `pole`.
    pub(crate) fn dc_block(pole: f64) -> Self {
        FirstOrder { b0: 1.0, b1: -1.0, a1: -pole }
    }
}

/// Running state of a [`FirstOrder`] section. The state is carried in f64
/// scalars: the audio-rate poles sit within 1e-4 of the unit circle.
#[derive(Clone, Copy, Debug, Default)]
pub(crate) struct FirstOrderState {
    x1: f64,
    y1: f64,
}

impl FirstOrderState {
    #[inline]
    pub(crate) fn step(&mut self, section: &FirstOrder, sample: f64) -> f64 {
        let output = section.b0 * sample + section.b1 * self.x1 - section.a1 * self.y1;
        self.x1 = sample;
        self.y1 = output;
        output
    }

    pub(crate) fn run(&mut self, section: &FirstOrder, samples: &mut [f32]) {
        for sample in samples {
            *sample = self.step(section, f64::from(*sample)) as f32;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Magnitude of a section cascade at `hz`.
    fn magnitude(sos: &[Sos<f64>], hz: f64, rate_hz: f64) -> f64 {
        let z = Complex::from_polar(1.0, -2.0 * PI * hz / rate_hz);
        sos.iter()
            .map(|s| {
                let num = s.b[0] + s.b[1] * z + s.b[2] * z * z;
                let den = s.a[0] + s.a[1] * z + s.a[2] * z * z;
                (num / den).norm()
            })
            .product()
    }

    fn db(value: f64) -> f64 {
        20.0 * value.log10()
    }

    #[test]
    fn bandpass_matches_its_specification() {
        let (low, high, rate) = (1.4e6 - 371_506.25, 1.4e6 + 371_506.25, 10.0e6);
        let sos = cheby2_bandpass(22, 220.0, low, high, rate);
        assert_eq!(sos.len(), 22);
        // Flat around the carrier, at the stop-band floor from the edges out.
        for hz in [1.25e6, 1.4e6, 1.55e6] {
            assert!(db(magnitude(&sos, hz, rate)).abs() < 0.01, "pass band at {hz}");
        }
        for hz in [0.2e6, low, high, 2.5e6, 4.5e6] {
            assert!(db(magnitude(&sos, hz, rate)) < -219.0, "stop band at {hz}");
        }
        // The cascade's first section carries the overall gain.
        let first = &sos[0];
        assert!((first.b[0] - 1.233_016_099_600_638_9e-10).abs() < 1e-18);
        assert!((first.a[1] + 1.109_134_945_380_867_2).abs() < 1e-9);
        assert!((first.a[2] - 0.721_239_403_491_637_6).abs() < 1e-9);
    }

    #[test]
    fn highpass_matches_its_specification() {
        let sos = cheby2_highpass(22, 200.0, 28_000.0, 192_000.0);
        assert_eq!(sos.len(), 11);
        for hz in [100.0, 10_000.0, 28_000.0] {
            assert!(db(magnitude(&sos, hz, 192_000.0)) < -199.0, "stop band at {hz}");
        }
        for hz in [60_000.0, 90_000.0] {
            assert!(db(magnitude(&sos, hz, 192_000.0)).abs() < 0.01, "pass band at {hz}");
        }
        assert!((sos[0].b[0] - 3.157_302_519_017_3e-4).abs() < 1e-12);
        assert!((sos[0].a[1] + 0.437_193_857_574_695_64).abs() < 1e-9);
    }

    #[test]
    fn shelves_reach_their_gains() {
        let rate = 48_000.0;
        let gain = |section: &FirstOrder, hz: f64| {
            let z = Complex::from_polar(1.0, -2.0 * PI * hz / rate);
            ((section.b0 + section.b1 * z) / (1.0 + section.a1 * z)).norm()
        };
        let low = FirstOrder::low_shelf(56e-6, 20e-6, rate);
        assert!((gain(&low, 0.0) - 1.0).abs() < 1e-12);
        assert!((gain(&low, 24_000.0) - 20.0 / 56.0).abs() < 1e-9);
        let high = FirstOrder::high_shelf(240e-6, 24e-6, rate);
        assert!((gain(&high, 0.0) - 0.1).abs() < 1e-12);
        assert!((gain(&high, 24_000.0) - 1.0).abs() < 1e-9);
    }
}
