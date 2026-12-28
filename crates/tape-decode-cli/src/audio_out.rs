//! Audio file output: 16-bit PCM WAV and 24-bit FLAC, written as the audio
//! arrives. Both formats state their length in the header, which is filled
//! in at the end when the output can seek and left open when it is a pipe.

use std::fs::File;
use std::io::{BufWriter, Seek, SeekFrom, Write};

use anyhow::{Context as _, Result};

/// Container and sample format of an audio output.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum AudioFormat {
    /// 16-bit PCM in a WAV file.
    Wav,
    /// 24-bit FLAC.
    Flac,
}

/// An audio output taking interleaved `f32` frames at full scale ±1.
pub trait AudioWriter: Send {
    fn write(&mut self, interleaved: &[f32]) -> Result<()>;
    /// Complete the file: flush what is buffered and fill in the header.
    fn finish(self: Box<Self>) -> Result<()>;
}

/// Start an audio file on `file`. `seekable` says whether the header can be
/// rewritten once the length is known.
pub fn create(
    file: File,
    format: AudioFormat,
    channels: u16,
    rate: u32,
    seekable: bool,
) -> Result<Box<dyn AudioWriter>> {
    let output = BufWriter::with_capacity(1 << 20, file);
    Ok(match format {
        AudioFormat::Wav => Box::new(WavWriter::new(output, channels, rate, seekable)?),
        AudioFormat::Flac => Box::new(FlacWriter::new(output, channels, rate, seekable)?),
    })
}

/// Round `value` to a signed integer of full scale `scale`, saturating.
#[inline]
fn quantize(value: f32, scale: f32) -> i32 {
    (value * scale).round().clamp(-scale - 1.0, scale) as i32
}

// ---------------------------------------------------------------- WAV

/// Bytes of the WAV header up to the sample data: RIFF, a reserved chunk the
/// size of a `ds64`, `fmt ` and the `data` chunk header.
const WAV_HEADER_BYTES: u64 = 12 + 36 + 24 + 8;

struct WavWriter {
    output: BufWriter<File>,
    channels: u16,
    rate: u32,
    seekable: bool,
    data_bytes: u64,
}

impl WavWriter {
    fn new(output: BufWriter<File>, channels: u16, rate: u32, seekable: bool) -> Result<Self> {
        let mut writer = WavWriter { output, channels, rate, seekable, data_bytes: 0 };
        // A stream of unknown length states the largest one.
        writer.write_header(u64::from(u32::MAX - WAV_HEADER_BYTES as u32 + 8))?;
        Ok(writer)
    }

    /// Write the header for `data_bytes` of samples. Sizes beyond 4 GB do not
    /// fit a RIFF header: the file becomes RF64, its sizes held by the
    /// `ds64` chunk that otherwise is an ignored `JUNK` chunk.
    fn write_header(&mut self, data_bytes: u64) -> Result<()> {
        let riff_bytes = WAV_HEADER_BYTES - 8 + data_bytes;
        let large = riff_bytes > u64::from(u32::MAX);
        let block_align = self.channels * 2;
        let frames = data_bytes / u64::from(block_align);
        let mut header = Vec::with_capacity(WAV_HEADER_BYTES as usize);
        header.extend_from_slice(if large { b"RF64" } else { b"RIFF" });
        header.extend_from_slice(&(if large { u32::MAX } else { riff_bytes as u32 }).to_le_bytes());
        header.extend_from_slice(b"WAVE");
        header.extend_from_slice(if large { b"ds64" } else { b"JUNK" });
        header.extend_from_slice(&28u32.to_le_bytes());
        header.extend_from_slice(&riff_bytes.to_le_bytes());
        header.extend_from_slice(&data_bytes.to_le_bytes());
        header.extend_from_slice(&frames.to_le_bytes());
        header.extend_from_slice(&0u32.to_le_bytes());
        header.extend_from_slice(b"fmt ");
        header.extend_from_slice(&16u32.to_le_bytes());
        header.extend_from_slice(&1u16.to_le_bytes());
        header.extend_from_slice(&self.channels.to_le_bytes());
        header.extend_from_slice(&self.rate.to_le_bytes());
        header.extend_from_slice(&(self.rate * u32::from(block_align)).to_le_bytes());
        header.extend_from_slice(&block_align.to_le_bytes());
        header.extend_from_slice(&16u16.to_le_bytes());
        header.extend_from_slice(b"data");
        header.extend_from_slice(&(if large { u32::MAX } else { data_bytes as u32 }).to_le_bytes());
        debug_assert_eq!(header.len() as u64, WAV_HEADER_BYTES);
        self.output.write_all(&header).context("failed to write the WAV header")
    }
}

impl AudioWriter for WavWriter {
    fn write(&mut self, interleaved: &[f32]) -> Result<()> {
        let mut bytes = Vec::with_capacity(interleaved.len() * 2);
        for &sample in interleaved {
            bytes.extend_from_slice(&(quantize(sample, 32767.0) as i16).to_le_bytes());
        }
        self.data_bytes += bytes.len() as u64;
        self.output.write_all(&bytes).context("failed to write audio")
    }

    fn finish(mut self: Box<Self>) -> Result<()> {
        if self.seekable {
            self.output.seek(SeekFrom::Start(0)).context("failed to rewind the WAV file")?;
            let data_bytes = self.data_bytes;
            self.write_header(data_bytes)?;
        }
        self.output.flush().context("failed to write audio")
    }
}

// ---------------------------------------------------------------- FLAC

const FLAC_BITS: u32 = 24;
const FLAC_BLOCK: usize = 4096;
/// Bytes before the STREAMINFO body: the stream marker and a block header.
const STREAMINFO_OFFSET: u64 = 8;
const MAX_FIXED_ORDER: usize = 4;
const MAX_PARTITION_ORDER: u32 = 6;

/// MSB-first bit packer.
#[derive(Default)]
struct BitWriter {
    bytes: Vec<u8>,
    accumulator: u64,
    pending: u32,
}

impl BitWriter {
    fn put(&mut self, value: u64, bits: u32) {
        debug_assert!(bits <= 32);
        if bits == 0 {
            return;
        }
        self.accumulator = (self.accumulator << bits) | (value & ((1u64 << bits) - 1));
        self.pending += bits;
        while self.pending >= 8 {
            self.pending -= 8;
            self.bytes.push((self.accumulator >> self.pending) as u8);
        }
    }

    fn put_signed(&mut self, value: i32, bits: u32) {
        self.put(value as u32 as u64, bits);
    }

    /// `zeros` zero bits and a one.
    fn put_unary(&mut self, mut zeros: u32) {
        while zeros >= 32 {
            self.put(0, 32);
            zeros -= 32;
        }
        self.put(1, zeros + 1);
    }

    fn align(&mut self) {
        if self.pending > 0 {
            self.put(0, 8 - self.pending);
        }
    }
}

fn crc8(bytes: &[u8]) -> u8 {
    bytes.iter().fold(0u8, |mut crc, &byte| {
        crc ^= byte;
        for _ in 0..8 {
            crc = if crc & 0x80 != 0 { (crc << 1) ^ 0x07 } else { crc << 1 };
        }
        crc
    })
}

fn crc16(bytes: &[u8]) -> u16 {
    bytes.iter().fold(0u16, |mut crc, &byte| {
        crc ^= u16::from(byte) << 8;
        for _ in 0..8 {
            crc = if crc & 0x8000 != 0 { (crc << 1) ^ 0x8005 } else { crc << 1 };
        }
        crc
    })
}

/// Residual of the fixed polynomial predictor of `order`, for the samples
/// after the first `order`.
fn fixed_residual(samples: &[i32], order: usize) -> Vec<i32> {
    let at = |i: usize| i64::from(samples[i]);
    (order..samples.len())
        .map(|i| {
            (match order {
                0 => at(i),
                1 => at(i) - at(i - 1),
                2 => at(i) - 2 * at(i - 1) + at(i - 2),
                3 => at(i) - 3 * at(i - 1) + 3 * at(i - 2) - at(i - 3),
                _ => at(i) - 4 * at(i - 1) + 6 * at(i - 2) - 4 * at(i - 3) + at(i - 4),
            }) as i32
        })
        .collect()
}

/// Fold a signed residual onto the unsigned integers.
#[inline]
fn fold(residual: i32) -> u32 {
    ((residual << 1) ^ (residual >> 31)) as u32
}

/// Bits of `folded` residuals Rice coded with parameter `k`.
fn rice_bits(folded: &[u32], k: u32) -> u64 {
    folded.iter().map(|&value| u64::from(value >> k)).sum::<u64>() + folded.len() as u64 * u64::from(k + 1)
}

/// The cheapest Rice parameter for `folded` and its cost in bits.
fn best_rice(folded: &[u32]) -> (u32, u64) {
    if folded.is_empty() {
        return (0, 0);
    }
    let mean = folded.iter().map(|&value| u64::from(value)).sum::<u64>() / folded.len() as u64;
    let guess = 63 - (mean | 1).leading_zeros();
    (guess.saturating_sub(1)..=(guess + 1).min(30))
        .map(|k| (k, rice_bits(folded, k)))
        .min_by_key(|&(_, bits)| bits)
        .expect("the range holds at least one parameter")
}

/// One channel of a frame, with the coding chosen for it.
struct Subframe<'a> {
    samples: &'a [i32],
    bits_per_sample: u32,
    coding: Coding,
    /// Size of the coded subframe in bits.
    bits: u64,
}

enum Coding {
    Constant,
    Verbatim,
    Fixed { order: usize, residual: Vec<i32>, partition_order: u32, parameters: Vec<u32> },
}

impl<'a> Subframe<'a> {
    fn new(samples: &'a [i32], bits_per_sample: u32) -> Self {
        let count = samples.len();
        if samples.iter().all(|&sample| sample == samples[0]) {
            return Subframe { samples, bits_per_sample, coding: Coding::Constant, bits: 8 + u64::from(bits_per_sample) };
        }
        let verbatim = 8 + count as u64 * u64::from(bits_per_sample);
        let mut best = Subframe { samples, bits_per_sample, coding: Coding::Verbatim, bits: verbatim };

        // The order with the smallest residual, then the partitioning of its
        // Rice parameters that codes it in the fewest bits.
        let Some((order, residual)) = (0..=MAX_FIXED_ORDER.min(count - 1))
            .map(|order| (order, fixed_residual(samples, order)))
            .min_by_key(|(_, residual)| residual.iter().map(|&r| u64::from(r.unsigned_abs())).sum::<u64>())
        else {
            return best;
        };
        if residual.iter().any(|&r| r == i32::MIN) {
            return best;
        }
        let folded: Vec<u32> = residual.iter().map(|&r| fold(r)).collect();
        let max_partition_order = MAX_PARTITION_ORDER.min(count.trailing_zeros());
        for partition_order in 0..=max_partition_order {
            let partitions = 1usize << partition_order;
            let length = count >> partition_order;
            if length <= order {
                break;
            }
            let mut parameters = Vec::with_capacity(partitions);
            let mut bits = 8 + (order as u64) * u64::from(bits_per_sample) + 6;
            let mut position = 0;
            for partition in 0..partitions {
                let take = if partition == 0 { length - order } else { length };
                let (k, cost) = best_rice(&folded[position..position + take]);
                position += take;
                parameters.push(k);
                bits += cost;
            }
            let wide = parameters.iter().any(|&k| k > 14);
            bits += partitions as u64 * if wide { 5 } else { 4 };
            if bits < best.bits {
                best.bits = bits;
                best.coding = Coding::Fixed { order, residual: residual.clone(), partition_order, parameters };
            }
        }
        best
    }

    fn write(&self, out: &mut BitWriter) {
        match &self.coding {
            Coding::Constant => {
                out.put(0b0000_0000, 8);
                out.put_signed(self.samples[0], self.bits_per_sample);
            }
            Coding::Verbatim => {
                out.put(0b0000_0010, 8);
                for &sample in self.samples {
                    out.put_signed(sample, self.bits_per_sample);
                }
            }
            Coding::Fixed { order, residual, partition_order, parameters } => {
                out.put(0b0001_0000 | (*order as u64) << 1, 8);
                for &sample in &self.samples[..*order] {
                    out.put_signed(sample, self.bits_per_sample);
                }
                let wide = parameters.iter().any(|&k| k > 14);
                out.put(u64::from(wide), 2);
                out.put(u64::from(*partition_order), 4);
                let length = self.samples.len() >> partition_order;
                let mut position = 0;
                for (partition, &k) in parameters.iter().enumerate() {
                    out.put(u64::from(k), if wide { 5 } else { 4 });
                    let take = if partition == 0 { length - order } else { length };
                    for &value in &residual[position..position + take] {
                        let folded = fold(value);
                        out.put_unary(folded >> k);
                        out.put(u64::from(folded), k);
                    }
                    position += take;
                }
            }
        }
    }
}

/// Streaming MD5 (RFC 1321), the signature FLAC keeps of the unencoded audio.
struct Md5 {
    state: [u32; 4],
    /// The round constants: the integer part of |sin(i + 1)| * 2^32.
    constants: [u32; 64],
    buffer: Vec<u8>,
    length: u64,
}

impl Md5 {
    const SHIFTS: [u32; 16] = [7, 12, 17, 22, 5, 9, 14, 20, 4, 11, 16, 23, 6, 10, 15, 21];

    fn new() -> Self {
        Md5 {
            state: [0x6745_2301, 0xefcd_ab89, 0x98ba_dcfe, 0x1032_5476],
            constants: std::array::from_fn(|i| ((i as f64 + 1.0).sin().abs() * 4_294_967_296.0) as u32),
            buffer: Vec::with_capacity(64),
            length: 0,
        }
    }

    fn block(state: &mut [u32; 4], constants: &[u32; 64], block: &[u8]) {
        let mut words = [0u32; 16];
        for (word, bytes) in words.iter_mut().zip(block.chunks_exact(4)) {
            *word = u32::from_le_bytes([bytes[0], bytes[1], bytes[2], bytes[3]]);
        }
        let [mut a, mut b, mut c, mut d] = *state;
        for i in 0..64 {
            let (mix, index) = match i / 16 {
                0 => ((b & c) | (!b & d), i),
                1 => ((d & b) | (!d & c), (5 * i + 1) % 16),
                2 => (b ^ c ^ d, (3 * i + 5) % 16),
                _ => (c ^ (b | !d), (7 * i) % 16),
            };
            let sum = a.wrapping_add(mix).wrapping_add(constants[i]).wrapping_add(words[index]);
            (a, d, c) = (d, c, b);
            b = b.wrapping_add(sum.rotate_left(Self::SHIFTS[i / 16 * 4 + i % 4]));
        }
        for (value, add) in state.iter_mut().zip([a, b, c, d]) {
            *value = value.wrapping_add(add);
        }
    }

    fn update(&mut self, mut bytes: &[u8]) {
        self.length += bytes.len() as u64;
        if !self.buffer.is_empty() {
            let take = (64 - self.buffer.len()).min(bytes.len());
            self.buffer.extend_from_slice(&bytes[..take]);
            bytes = &bytes[take..];
            if self.buffer.len() < 64 {
                return;
            }
            Self::block(&mut self.state, &self.constants, &self.buffer);
            self.buffer.clear();
        }
        let mut blocks = bytes.chunks_exact(64);
        for block in &mut blocks {
            Self::block(&mut self.state, &self.constants, block);
        }
        self.buffer.extend_from_slice(blocks.remainder());
    }

    fn finish(mut self) -> [u8; 16] {
        let bit_length = self.length.wrapping_mul(8);
        let mut tail = std::mem::take(&mut self.buffer);
        tail.push(0x80);
        while tail.len() % 64 != 56 {
            tail.push(0);
        }
        tail.extend_from_slice(&bit_length.to_le_bytes());
        for block in tail.chunks_exact(64) {
            Self::block(&mut self.state, &self.constants, block);
        }
        let mut digest = [0u8; 16];
        for (bytes, value) in digest.chunks_exact_mut(4).zip(self.state) {
            bytes.copy_from_slice(&value.to_le_bytes());
        }
        digest
    }
}

struct FlacWriter {
    output: BufWriter<File>,
    channels: usize,
    rate: u32,
    seekable: bool,
    /// Interleaved samples waiting for a full block.
    pending: Vec<i32>,
    frame_number: u64,
    frames_written: u64,
    frame_bytes: (u32, u32),
    md5: Md5,
}

impl FlacWriter {
    fn new(output: BufWriter<File>, channels: u16, rate: u32, seekable: bool) -> Result<Self> {
        assert!((1..=2).contains(&channels), "mono and stereo are coded");
        let mut writer = FlacWriter {
            output,
            channels: usize::from(channels),
            rate,
            seekable,
            pending: Vec::new(),
            frame_number: 0,
            frames_written: 0,
            frame_bytes: (u32::MAX, 0),
            md5: Md5::new(),
        };
        writer.output.write_all(b"fLaC").context("failed to write the FLAC header")?;
        writer.output.write_all(&[0x00, 0x00, 0x00, 34]).context("failed to write the FLAC header")?;
        writer.write_streaminfo(0, (0, 0), [0; 16])?;
        // A comment block naming the encoder closes the metadata.
        let vendor = b"tape-decode";
        let mut comment = vec![0x84, 0x00, 0x00, (8 + vendor.len()) as u8];
        comment.extend_from_slice(&(vendor.len() as u32).to_le_bytes());
        comment.extend_from_slice(vendor);
        comment.extend_from_slice(&0u32.to_le_bytes());
        writer.output.write_all(&comment).context("failed to write the FLAC header")?;
        Ok(writer)
    }

    fn write_streaminfo(&mut self, frames: u64, frame_bytes: (u32, u32), md5: [u8; 16]) -> Result<()> {
        let mut bits = BitWriter::default();
        bits.put(FLAC_BLOCK as u64, 16);
        bits.put(FLAC_BLOCK as u64, 16);
        bits.put(u64::from(frame_bytes.0), 24);
        bits.put(u64::from(frame_bytes.1), 24);
        bits.put(u64::from(self.rate), 20);
        bits.put(self.channels as u64 - 1, 3);
        bits.put(u64::from(FLAC_BITS - 1), 5);
        bits.put(frames >> 32, 4);
        bits.put(frames & 0xffff_ffff, 32);
        bits.bytes.extend_from_slice(&md5);
        self.output.write_all(&bits.bytes).context("failed to write the FLAC header")
    }

    /// Code `samples`, one block of interleaved frames, as a FLAC frame.
    fn write_frame(&mut self, samples: &[i32]) -> Result<()> {
        let count = samples.len() / self.channels;
        let mut signature = Vec::with_capacity(samples.len() * 3);
        for &sample in samples {
            signature.extend_from_slice(&sample.to_le_bytes()[..3]);
        }
        self.md5.update(&signature);

        let plane = |channel: usize| -> Vec<i32> {
            samples.iter().skip(channel).step_by(self.channels).copied().collect()
        };
        let (left, right) = (plane(0), if self.channels == 2 { plane(1) } else { Vec::new() });
        let mid: Vec<i32> = left.iter().zip(&right).map(|(&l, &r)| (l + r) >> 1).collect();
        let side: Vec<i32> = left.iter().zip(&right).map(|(&l, &r)| l - r).collect();
        // Channel assignment code and the two subframes it pairs.
        let (assignment, subframes) = if self.channels == 1 {
            (0b0000, vec![Subframe::new(&left, FLAC_BITS)])
        } else {
            let [l, r, m, s] = [
                Subframe::new(&left, FLAC_BITS),
                Subframe::new(&right, FLAC_BITS),
                Subframe::new(&mid, FLAC_BITS),
                Subframe::new(&side, FLAC_BITS + 1),
            ];
            let costs = [l.bits + r.bits, l.bits + s.bits, s.bits + r.bits, m.bits + s.bits];
            match (0..4).min_by_key(|&choice| costs[choice]).expect("four choices") {
                0 => (0b0001, vec![l, r]),
                1 => (0b1000, vec![l, s]),
                2 => (0b1001, vec![s, r]),
                _ => (0b1010, vec![m, s]),
            }
        };

        let mut frame = BitWriter::default();
        frame.put(0xfff8, 16);
        let (block_code, block_bits) = match count {
            FLAC_BLOCK => (0b1100, 0),
            1..=256 => (0b0110, 8),
            _ => (0b0111, 16),
        };
        let rate_code = match self.rate {
            88_200 => 0b0001,
            176_400 => 0b0010,
            192_000 => 0b0011,
            8_000 => 0b0100,
            16_000 => 0b0101,
            22_050 => 0b0110,
            24_000 => 0b0111,
            32_000 => 0b1000,
            44_100 => 0b1001,
            48_000 => 0b1010,
            96_000 => 0b1011,
            _ => 0b0000,
        };
        frame.put(block_code << 4 | rate_code, 8);
        frame.put(assignment << 4 | 0b110 << 1, 8);
        // The frame number, coded as UTF-8 extended to 36 bits.
        let number = self.frame_number;
        if number < 0x80 {
            frame.put(number, 8);
        } else {
            let continuation = (1..7).find(|&bytes| number < 1u64 << (6 + 5 * bytes)).expect("frame numbers fit 36 bits") as u32;
            let lead_bits = 6 - continuation;
            frame.put((0xffu64 << (lead_bits + 1)) & 0xff | number >> (6 * continuation), 8);
            for index in (0..continuation).rev() {
                frame.put(0x80 | (number >> (6 * index)) & 0x3f, 8);
            }
        }
        frame.put(count as u64 - 1, block_bits);
        let header_crc = crc8(&frame.bytes);
        frame.put(u64::from(header_crc), 8);
        for subframe in &subframes {
            subframe.write(&mut frame);
        }
        frame.align();
        let frame_crc = crc16(&frame.bytes);
        frame.put(u64::from(frame_crc), 16);

        let bytes = frame.bytes.len() as u32;
        self.frame_bytes = (self.frame_bytes.0.min(bytes), self.frame_bytes.1.max(bytes));
        self.frame_number += 1;
        self.frames_written += count as u64;
        self.output.write_all(&frame.bytes).context("failed to write audio")
    }
}

impl AudioWriter for FlacWriter {
    fn write(&mut self, interleaved: &[f32]) -> Result<()> {
        self.pending.extend(interleaved.iter().map(|&sample| quantize(sample, 8_388_607.0)));
        let block = FLAC_BLOCK * self.channels;
        let whole = self.pending.len() / block * block;
        let pending = std::mem::take(&mut self.pending);
        for samples in pending[..whole].chunks_exact(block) {
            self.write_frame(samples)?;
        }
        self.pending = pending[whole..].to_vec();
        Ok(())
    }

    fn finish(mut self: Box<Self>) -> Result<()> {
        let pending = std::mem::take(&mut self.pending);
        if !pending.is_empty() {
            self.write_frame(&pending)?;
        }
        if self.seekable {
            let md5 = std::mem::replace(&mut self.md5, Md5::new()).finish();
            let frame_bytes = if self.frame_number == 0 { (0, 0) } else { self.frame_bytes };
            self.output
                .seek(SeekFrom::Start(STREAMINFO_OFFSET))
                .context("failed to rewind the FLAC file")?;
            let frames = self.frames_written;
            self.write_streaminfo(frames, frame_bytes, md5)?;
        }
        self.output.flush().context("failed to write audio")
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::reader::{open_source, SampleFormat};
    use std::io::Read;

    fn temp_path(name: &str) -> std::path::PathBuf {
        std::env::temp_dir().join(format!("tape-decode-{}-{name}", std::process::id()))
    }

    #[test]
    fn md5_matches_the_reference_digests() {
        let hex = |bytes: &[u8]| {
            let mut md5 = Md5::new();
            md5.update(bytes);
            md5.finish().iter().map(|byte| format!("{byte:02x}")).collect::<String>()
        };
        assert_eq!(hex(b""), "d41d8cd98f00b204e9800998ecf8427e");
        assert_eq!(hex(b"abc"), "900150983cd24fb0d6963f7d28e17f72");
        assert_eq!(
            hex(b"12345678901234567890123456789012345678901234567890123456789012345678901234567890"),
            "57edf4a22be3c955ac49da2e2107b67a"
        );
    }

    #[test]
    fn checksums_match_their_check_values() {
        assert_eq!(crc8(b"123456789"), 0xf4);
        assert_eq!(crc16(b"123456789"), 0xfee8);
    }

    /// Tone, noise, silence and full scale survive the encoder bit for bit,
    /// read on the reading thread and on threads of their own, from the start
    /// and after seeks forward and back, in reads long enough to decode into
    /// their place and in shorter ones.
    #[test]
    fn flac_decodes_to_the_samples_written() {
        let path = temp_path("roundtrip.flac");
        let mut state = 0x1234_5678_9abc_def1u64;
        let samples: Vec<f32> = (0..2_500_000)
            .map(|i| match i {
                0..=5_999 => (0.6 * (i as f64 * 0.05).sin()) as f32,
                6_000..=6_999 => 0.0,
                7_000..=7_099 => if i % 2 == 0 { 1.0 } else { -1.0 },
                _ => {
                    state ^= state << 13;
                    state ^= state >> 7;
                    state ^= state << 17;
                    (state >> 40) as f32 / (1u64 << 23) as f32 - 1.0
                }
            })
            .collect();
        let mut writer = create(File::create(&path).unwrap(), AudioFormat::Flac, 1, 48_000, true).unwrap();
        for chunk in samples.chunks(3_333) {
            writer.write(chunk).unwrap();
        }
        writer.finish().unwrap();

        let expected: Vec<f32> = samples
            .iter()
            .map(|&sent| quantize(sent, 8_388_607.0) as f32 / 8_388_608.0)
            .collect();
        let check = |decoded: &[f32], first: usize, threads: usize| {
            assert_eq!(decoded.len(), expected.len() - first, "{threads} threads, from {first}");
            if let Some(index) = decoded.iter().zip(&expected[first..]).position(|(got, sent)| got != sent) {
                panic!("{threads} threads, from {first}: sample {} differs", first + index);
            }
        };
        for threads in [0, 3] {
            let mut source = open_source(File::open(&path).unwrap(), SampleFormat::Flac, threads).unwrap();
            let mut decoded = vec![0.0f32; samples.len() + 10];
            let count = source.read(&mut decoded).unwrap();
            check(&decoded[..count], 0, threads);
            // A seek forward with batches in flight, then back to the start.
            source.read(&mut decoded[..100_000]).unwrap();
            source.seek_samples(0).unwrap();
            source.read(&mut decoded[..100_000]).unwrap();
            source.seek_samples(123_457).unwrap();
            let count = source.read(&mut decoded).unwrap();
            check(&decoded[..count], 123_457, threads);
            source.seek_samples(0).unwrap();
            let count = source.read(&mut decoded).unwrap();
            check(&decoded[..count], 0, threads);
            // A long read after a short one, with batches in flight.
            source.seek_samples(0).unwrap();
            let short = source.read(&mut decoded[..70_000]).unwrap();
            let long = source.read(&mut decoded[short..]).unwrap();
            check(&decoded[..short + long], 0, threads);
            // Long reads that end inside a batch, then a short one.
            source.seek_samples(0).unwrap();
            let mut count = 0;
            loop {
                let end = (count + 1_200_000).min(decoded.len());
                let got = source.read(&mut decoded[count..end]).unwrap();
                count += got;
                if got == 0 {
                    break;
                }
            }
            check(&decoded[..count], 0, threads);
        }
        std::fs::remove_file(&path).unwrap();
    }

    #[test]
    fn wav_header_states_the_length_written() {
        let path = temp_path("header.wav");
        let mut writer = create(File::create(&path).unwrap(), AudioFormat::Wav, 2, 44_100, true).unwrap();
        writer.write(&[0.5, -0.5, 1.5, -1.5]).unwrap();
        writer.finish().unwrap();
        let mut bytes = Vec::new();
        File::open(&path).unwrap().read_to_end(&mut bytes).unwrap();
        std::fs::remove_file(&path).unwrap();
        assert_eq!(bytes.len(), 88);
        assert_eq!(&bytes[..4], b"RIFF");
        assert_eq!(u32::from_le_bytes(bytes[4..8].try_into().unwrap()), 80);
        assert_eq!(&bytes[72..76], b"data");
        assert_eq!(u32::from_le_bytes(bytes[76..80].try_into().unwrap()), 8);
        let sample = |index: usize| i16::from_le_bytes(bytes[80 + 2 * index..][..2].try_into().unwrap());
        assert_eq!([sample(0), sample(1), sample(2), sample(3)], [16_384, -16_384, 32_767, -32_768]);
    }
}
