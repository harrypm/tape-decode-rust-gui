/// The signs of the products of neighbouring samples, at most 64 of them:
/// bit `i` of the first mask is set where `samples[i] * previous[i]` is below
/// zero, of the second where it is zero.
pub(crate) fn product_signs(samples: &[f32], previous: &[f32]) -> (u64, u64) {
    assert!(samples.len() <= 64 && samples.len() == previous.len());
    let (mut negative, mut zero) = (0u64, 0u64);
    #[cfg(nightly_portable_simd)]
    let done = {
        use std::simd::prelude::*;
        let none = f32x8::splat(0.0);
        let vectors = samples.len() / 8;
        for (vector, (now, before)) in samples.chunks_exact(8).zip(previous.chunks_exact(8)).enumerate() {
            let product = f32x8::from_slice(now) * f32x8::from_slice(before);
            negative |= product.simd_lt(none).to_bitmask() << (8 * vector);
            zero |= product.simd_eq(none).to_bitmask() << (8 * vector);
        }
        8 * vectors
    };
    #[cfg(not(nightly_portable_simd))]
    let done = 0;
    for index in done..samples.len() {
        let product = samples[index] * previous[index];
        negative |= u64::from(product < 0.0) << index;
        zero |= u64::from(product == 0.0) << index;
    }
    (negative, zero)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn product_signs_match_the_comparisons() {
        let values = [0.5f32, -0.25, 0.0, -0.0, 1.0e-30, -1.0e-30, f32::NAN, 3.0, -7.0, f32::MIN_POSITIVE];
        let samples: Vec<f32> = (0..64).map(|i| values[(i * 7 + i / 3) % values.len()]).collect();
        let previous: Vec<f32> = (0..64).map(|i| values[(i * 3 + i / 5 + 1) % values.len()]).collect();
        for len in [0, 1, 7, 8, 9, 31, 63, 64] {
            let (negative, zero) = product_signs(&samples[..len], &previous[..len]);
            for index in 0..64 {
                let product = if index < len { samples[index] * previous[index] } else { 1.0 };
                assert_eq!(negative >> index & 1 == 1, product < 0.0, "{len} samples, sample {index}");
                assert_eq!(zero >> index & 1 == 1, product == 0.0, "{len} samples, sample {index}");
            }
        }
    }
}