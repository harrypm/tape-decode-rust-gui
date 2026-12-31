use std::fs::File;
use std::io::{Read, Seek, SeekFrom};
use std::marker::PhantomData;
use std::path::Path;

use anyhow::{bail, Context as _, Result};
use symphonia_core::io::{MediaSource, MediaSourceStream, ReadBytes};

/// Input encoding. The integer formats are centered and normalized to about
/// [-1, 1] (`U8` by 127.5, `S16LE` by 32768), `F32LE` is passed through
/// verbatim; `Flac` is decoded by [`crate::flac`].
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SampleFormat {
    U8,
    S8,
    S16LE,
    U16LE,
    F32LE,
    Flac,
}

impl SampleFormat {
    /// The name `--input-format` takes.
    pub fn name(self) -> &'static str {
        match self {
            SampleFormat::U8 => "u8",
            SampleFormat::S8 => "s8",
            SampleFormat::S16LE => "s16le",
            SampleFormat::U16LE => "u16le",
            SampleFormat::F32LE => "f32le",
            SampleFormat::Flac => "flac",
        }
    }

    /// The format a capture's file name states, by the extensions the
    /// launcher knows (`_EXTENSION_FORMATS` in decode_detect.py).
    pub fn from_extension(path: &Path) -> Option<Self> {
        let extension = path.extension()?.to_str()?.to_ascii_lowercase();
        match extension.as_str() {
            "flac" | "ldf" => Some(SampleFormat::Flac),
            "u8" | "r8" => Some(SampleFormat::U8),
            "s8" => Some(SampleFormat::S8),
            "s16" | "s16le" => Some(SampleFormat::S16LE),
            "u16" | "u16le" | "r16" => Some(SampleFormat::U16LE),
            "f32" | "f32le" => Some(SampleFormat::F32LE),
            _ => None,
        }
    }
}

/// The format to read `infile` in: the one given, else the one its extension
/// states, else `U8`. A FLAC file about to be read as raw samples is refused:
/// it would decode to nothing ("Unable to find any sync pulses").
pub fn resolve_input_format(given: Option<SampleFormat>, infile: &Path) -> Result<SampleFormat> {
    let format = match given {
        Some(format) => format,
        None => match SampleFormat::from_extension(infile) {
            Some(format) => {
                tracing::info!("Input format {} taken from the file name", format.name());
                format
            }
            None => SampleFormat::U8,
        },
    };
    if format != SampleFormat::Flac && infile.as_os_str() != "-" && starts_with_flac_marker(infile) {
        bail!(
            "{} is a FLAC file, but the input format is {}; use --input-format flac",
            infile.display(),
            format.name()
        );
    }
    Ok(format)
}

/// Whether the file starts with the FLAC stream marker.
fn starts_with_flac_marker(path: &Path) -> bool {
    let mut marker = [0u8; 4];
    File::open(path).and_then(|mut file| file.read_exact(&mut marker)).is_ok() && &marker == b"fLaC"
}

/// How one on-disk sample is sized and widened to `f32`. Implemented by a
/// zero-sized marker per [`SampleFormat`] so the per-sample widening loop is
/// monomorphized into [`Source`] with no runtime branch on the format.
trait SampleEncoding: Send {
    /// Bytes occupied by one sample on disk.
    const BYTES: usize;
    /// Widen `bytes` (exactly `out.len() * BYTES` long) into `out`.
    fn widen(bytes: &[u8], out: &mut [f32]);
}

/// One unsigned byte per sample, centered and normalized to ~[-1, 1].
struct U8Sample;
impl SampleEncoding for U8Sample {
    const BYTES: usize = 1;
    fn widen(bytes: &[u8], out: &mut [f32]) {
        const MID: f32 = 127.5;
        const INV: f32 = 1.0 / 127.5;
        for (dst, &byte) in out.iter_mut().zip(bytes) {
            *dst = (f32::from(byte) - MID) * INV;
        }
    }
}

/// One signed byte per sample, normalized to ~[-1, 1].
struct S8Sample;
impl SampleEncoding for S8Sample {
    const BYTES: usize = 1;
    fn widen(bytes: &[u8], out: &mut [f32]) {
        const INV: f32 = 1.0 / 128.0;
        for (dst, &byte) in out.iter_mut().zip(bytes) {
            *dst = f32::from(byte as i8) * INV;
        }
    }
}

/// One little-endian `i16` per sample, normalized to ~[-1, 1].
struct S16Sample;
impl SampleEncoding for S16Sample {
    const BYTES: usize = 2;
    fn widen(bytes: &[u8], out: &mut [f32]) {
        const INV: f32 = 1.0 / 32768.0;
        for (dst, word) in out.iter_mut().zip(bytes.chunks_exact(2)) {
            *dst = f32::from(i16::from_le_bytes([word[0], word[1]])) * INV;
        }
    }
}

/// One little-endian `u16` per sample, centered and normalized to ~[-1, 1].
struct U16Sample;
impl SampleEncoding for U16Sample {
    const BYTES: usize = 2;
    fn widen(bytes: &[u8], out: &mut [f32]) {
        const MID: f32 = 32767.5;
        const INV: f32 = 1.0 / 32767.5;
        for (dst, word) in out.iter_mut().zip(bytes.chunks_exact(2)) {
            *dst = (f32::from(u16::from_le_bytes([word[0], word[1]])) - MID) * INV;
        }
    }
}

/// One little-endian `f32` per sample, passed through verbatim.
struct F32Sample;
impl SampleEncoding for F32Sample {
    const BYTES: usize = 4;
    fn widen(bytes: &[u8], out: &mut [f32]) {
        for (dst, word) in out.iter_mut().zip(bytes.chunks_exact(4)) {
            *dst = f32::from_le_bytes([word[0], word[1], word[2], word[3]]);
        }
    }
}

/// Streams input as `f32` samples. Templated over the [`SampleEncoding`] (width
/// and widening) so the widening loop is monomorphized; the seek strategy is
/// chosen at runtime from the [`MediaSource`]'s seekability. The underlying file
/// vs pipe distinction is hidden by symphonia's [`MediaSourceStream`], whose sole
/// dynamic dispatch is the boxed [`MediaSource`] it wraps.
struct Source<F: SampleEncoding> {
    stream: MediaSourceStream<'static>,
    // Reusable byte scratch so a read does not allocate per call.
    scratch: Vec<u8>,
    _format: PhantomData<F>,
}

impl<F: SampleEncoding> Source<F> {
    fn new(stream: MediaSourceStream<'static>) -> Self {
        Self {
            stream,
            scratch: Vec::new(),
            _format: PhantomData,
        }
    }
}

impl<F: SampleEncoding> SampleSource for Source<F> {
    fn read(&mut self, out: &mut [f32]) -> Result<usize> {
        let want = out.len() * F::BYTES;
        self.scratch.resize(want, 0);
        let mut filled = 0;
        while filled < want {
            let read = self.stream.read(&mut self.scratch[filled..])?;
            if read == 0 {
                break;
            }
            filled += read;
        }
        let samples = filled / F::BYTES;
        F::widen(&self.scratch[..samples * F::BYTES], &mut out[..samples]);
        Ok(samples)
    }

    fn is_seekable(&self) -> bool {
        self.stream.is_seekable()
    }

    fn seek_samples(&mut self, sample: u64) -> Result<()> {
        let target = sample
            .checked_mul(F::BYTES as u64)
            .context("seek offset is too large for input sample width")?;
        if self.stream.is_seekable() {
            // Seekable files reposition directly, in either direction.
            self.stream
                .seek(SeekFrom::Start(target))
                .context("failed to seek input")?;
        } else {
            // A forward-only pipe reaches a forward target by reading and
            // discarding; one that ends first is at its end, which the next
            // read reports. A backward target is an error.
            const SKIP_CHUNK: usize = 1 << 20;
            let pos = self.stream.pos();
            if target < pos {
                bail!("cannot seek backward on a non-seekable input (stdin)");
            }
            let mut remaining = target - pos;
            self.scratch.resize(SKIP_CHUNK, 0);
            while remaining > 0 {
                let want = remaining.min(SKIP_CHUNK as u64) as usize;
                let read = self.stream.read(&mut self.scratch[..want])?;
                if read == 0 {
                    break;
                }
                remaining -= read as u64;
            }
        }
        Ok(())
    }
}

/// Streams the input as `f32` samples and seeks by sample index, hiding the
/// on-disk [`SampleFormat`] and whether the source is a seekable file or a
/// forward-only pipe.
pub trait SampleSource: Send {
    /// Read up to `out.len()` samples; a count below `out.len()` means EOF. A
    /// trailing partial sample at EOF is dropped. Sequential-only, valid on pipes.
    fn read(&mut self, out: &mut [f32]) -> Result<usize>;
    /// Whether the input can be repositioned backward (a regular file rather
    /// than a pipe).
    fn is_seekable(&self) -> bool;
    /// Seek to absolute sample `sample`. An input that ends before it is left
    /// at its end, which the next `read` reports.
    fn seek_samples(&mut self, sample: u64) -> Result<()>;
}

/// Open `input` as a sample source in the given `format`. The path `-` selects
/// standard input, read forward-only (no real seek); anything else is a regular,
/// seekable file. Raw formats stream bytes directly; `Flac` is decoded by
/// [`crate::flac`], on `threads` threads of its own (0: on the reading thread).
pub fn open_source(file: File, format: SampleFormat, threads: usize) -> Result<Box<dyn SampleSource>> {
    let source: Box<dyn MediaSource> = Box::new(file);
    match format {
        SampleFormat::U8 => raw::<U8Sample>(source),
        SampleFormat::S8 => raw::<S8Sample>(source),
        SampleFormat::S16LE => raw::<S16Sample>(source),
        SampleFormat::U16LE => raw::<U16Sample>(source),
        SampleFormat::F32LE => raw::<F32Sample>(source),
        SampleFormat::Flac => crate::flac::open(source, threads),
    }
}

/// Wrap a [`MediaSource`] as a raw stream of fixed-width samples.
fn raw<F: SampleEncoding + 'static>(source: Box<dyn MediaSource>) -> Result<Box<dyn SampleSource>> {
    let stream = MediaSourceStream::new(source, Default::default());
    Ok(Box::new(Source::<F>::new(stream)))
}

/// Wraps a boxed [`SampleSource`], forwarding reads and seeks to it. The concrete
/// stream and sample format are baked into the boxed source by [`open_source`],
/// so this layer is format- and transport-agnostic.
pub struct DecodeReader {
    source: Box<dyn SampleSource>,
}

impl DecodeReader {
    pub fn new(source: Box<dyn SampleSource>) -> Self {
        Self { source }
    }

    pub fn read(&mut self, out: &mut [f32]) -> Result<usize> {
        self.source.read(out).context("failed to read input")
    }

    pub fn is_seekable(&self) -> bool {
        self.source.is_seekable()
    }

    pub fn seek_samples(&mut self, sample: u64) -> Result<()> {
        self.source.seek_samples(sample)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;
    use std::path::PathBuf;

    fn temp_file(name: &str, content: &[u8]) -> PathBuf {
        let path = std::env::temp_dir().join(format!("tape-decode-reader-{}-{name}", std::process::id()));
        File::create(&path).unwrap().write_all(content).unwrap();
        path
    }

    #[test]
    fn format_from_extension() {
        let cases = [
            ("capture.flac", Some(SampleFormat::Flac)),
            ("capture.FLAC", Some(SampleFormat::Flac)),
            ("capture.ldf", Some(SampleFormat::Flac)),
            ("capture.s16", Some(SampleFormat::S16LE)),
            ("capture.u16", Some(SampleFormat::U16LE)),
            ("capture.r16", Some(SampleFormat::U16LE)),
            ("capture.u8", Some(SampleFormat::U8)),
            ("capture.r8", Some(SampleFormat::U8)),
            ("capture.s8", Some(SampleFormat::S8)),
            ("capture.f32", Some(SampleFormat::F32LE)),
            ("capture_40msps.flac.s16", Some(SampleFormat::S16LE)),
            ("capture.bin", None),
            ("capture", None),
            ("-", None),
        ];
        for (name, expected) in cases {
            assert_eq!(SampleFormat::from_extension(Path::new(name)), expected, "{name}");
        }
    }

    #[test]
    fn given_format_wins_over_the_extension() {
        let format = resolve_input_format(Some(SampleFormat::S8), Path::new("missing.s16")).unwrap();
        assert_eq!(format, SampleFormat::S8);
    }

    #[test]
    fn unknown_names_and_stdin_are_u8() {
        assert_eq!(resolve_input_format(None, Path::new("missing.bin")).unwrap(), SampleFormat::U8);
        assert_eq!(resolve_input_format(None, Path::new("-")).unwrap(), SampleFormat::U8);
    }

    #[test]
    fn flac_file_is_not_read_as_raw_samples() {
        let flac = temp_file("renamed.bin", b"fLaC\0\0\0\x22rest");
        // by the default, and when a raw format is asked for
        for given in [None, Some(SampleFormat::U8), Some(SampleFormat::S16LE)] {
            let error = resolve_input_format(given, &flac).unwrap_err().to_string();
            assert!(error.contains("is a FLAC file") && error.contains("--input-format flac"), "{error}");
        }
        assert_eq!(resolve_input_format(Some(SampleFormat::Flac), &flac).unwrap(), SampleFormat::Flac);
        std::fs::remove_file(&flac).unwrap();

        let raw = temp_file("raw.u8", &[128u8; 16]);
        assert_eq!(resolve_input_format(None, &raw).unwrap(), SampleFormat::U8);
        std::fs::remove_file(&raw).unwrap();
    }
}
