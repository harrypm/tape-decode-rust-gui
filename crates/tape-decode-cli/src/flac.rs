//! FLAC input via symphonia. Decodes a mono FLAC stream to `f32` samples behind
//! the same [`SampleSource`] interface as the raw formats. Signed integer FLAC
//! samples are normalized to ~[-1, 1], so a 16-bit FLAC reads identically to the
//! equivalent raw `s16` capture. File-backed input seeks via
//! symphonia's binary search; stdin can only skip forward by decoding.
//!
//! Frames are read on the calling thread, which is cheap; decoding them is
//! most of the work. Given threads, batches of frames decode on those, ahead of
//! the reads, and return in stream order.

use std::collections::BTreeMap;
use std::sync::mpsc::{channel, Receiver, Sender};
use std::sync::{Arc, Mutex};
use std::thread::JoinHandle;

use anyhow::{bail, Context as _, Result};
use symphonia_bundle_flac::{FlacDecoder, FlacReader};
use symphonia_core::audio::{Audio, GenericAudioBufferRef};
use symphonia_core::codecs::audio::{AudioCodecParameters, AudioDecoder, AudioDecoderOptions};
use symphonia_core::codecs::CodecParameters;
use symphonia_core::errors::{Error, SeekErrorKind};
use symphonia_core::formats::{FormatOptions, FormatReader, SeekMode, SeekTo};
use symphonia_core::io::{MediaSource, MediaSourceStream};
use symphonia_core::packet::Packet;
use symphonia_core::units::Timestamp;

use crate::reader::SampleSource;

/// Samples a batch of frames holds at least, unless the stream ends first.
const BATCH_SAMPLES: u64 = 1 << 16;

/// Decode `source` (a seekable file or a forward-only pipe) as a FLAC sample
/// source, on `threads` threads of its own; 0 decodes on the reading thread.
pub fn open(source: Box<dyn MediaSource>, threads: usize) -> Result<Box<dyn SampleSource>> {
    Ok(Box::new(FlacSource::new(source, threads)?))
}

struct FlacSource {
    frames: Frames,
    decoding: Decoding,
    /// Whether the source supports real seeking (a regular file); pipes can only
    /// skip forward by decoding.
    seekable: bool,
    /// Samples in the stream, when its header states them.
    num_frames: Option<u64>,
    /// Decoded samples not yet returned.
    pending: Vec<f32>,
    pending_pos: usize,
    /// Absolute index of the next sample `read` will return.
    position: u64,
}

/// The stream's frames, read in batches.
struct Frames {
    reader: FlacReader<'static>,
    track_id: u32,
    /// No frame follows: the stream ended, or reading it failed with `failure`.
    ended: bool,
    failure: Option<anyhow::Error>,
}

impl Frames {
    /// The next frames, [`BATCH_SAMPLES`] of samples or more; fewer at the end
    /// of the stream or before a failure to read, which is kept for after
    /// the frames before it are decoded.
    fn next_batch(&mut self) -> Vec<Packet> {
        let mut batch = Vec::new();
        let mut samples = 0;
        while !self.ended && samples < BATCH_SAMPLES {
            match self.reader.next_packet() {
                Ok(Some(frame)) => {
                    if frame.track_id == self.track_id {
                        samples += frame.dur.get();
                        batch.push(frame);
                    }
                }
                Ok(None) => self.ended = true,
                Err(error) => {
                    self.failure = Some(anyhow::Error::new(error).context("FLAC read error"));
                    self.ended = true;
                }
            }
        }
        batch
    }

    /// The end of the samples: the failure that ended the frames, if one did.
    fn end_of_samples(&mut self) -> Result<bool> {
        match self.failure.take() {
            Some(failure) => Err(failure),
            None => Ok(false),
        }
    }
}

/// Decodes frames to samples.
struct FrameDecoder {
    decoder: FlacDecoder,
    /// Right shift undoing symphonia's normalization of samples to the full i32
    /// range (`32 - bits_per_sample`), then `scale` normalizes the native signed
    /// integer amplitude to match raw signed PCM input.
    shift: u32,
    scale: f32,
}

impl FrameDecoder {
    fn new(params: &AudioCodecParameters, bits: u32) -> Result<Self> {
        let decoder = FlacDecoder::try_new(params, &AudioDecoderOptions::default())
            .context("failed to initialize FLAC decoder")?;
        Ok(Self {
            decoder,
            shift: 32 - bits,
            scale: 1.0 / ((1u64 << (bits - 1)) as f32),
        })
    }

    /// Append the samples of `frames` to `out`.
    fn decode(&mut self, frames: &[Packet], out: &mut Vec<f32>) -> Result<()> {
        let (shift, scale) = (self.shift, self.scale);
        for frame in frames {
            let decoded = self.decoder.decode(frame).context("FLAC decode error")?;
            if decoded.frames() == 0 {
                continue;
            }
            let GenericAudioBufferRef::S32(buf) = decoded else {
                bail!("unexpected FLAC sample format (expected signed 32-bit)");
            };
            let plane = buf.plane(0).expect("mono FLAC has one plane");
            out.extend(plane.iter().map(|&s| ((s >> shift) as f32) * scale));
        }
        Ok(())
    }
}

/// Where the frames decode.
enum Decoding {
    /// On the reading thread.
    Here(Box<FrameDecoder>),
    /// On a pool's threads, up to `depth` batches ahead of the reads. `spare`
    /// holds sample buffers read out, for the next batches.
    Pool {
        pool: Pool,
        depth: u64,
        spare: Vec<Vec<f32>>,
    },
}

/// A batch of frames for a decoding thread, with a buffer for its samples.
struct Batch {
    index: u64,
    frames: Vec<Packet>,
    samples: Vec<f32>,
}

/// Threads decoding batches of frames, each with a decoder of its own.
struct Pool {
    batches: Option<Sender<Batch>>,
    decoded: Receiver<(u64, Result<Vec<f32>>)>,
    workers: Vec<JoinHandle<()>>,
    /// Batches sent, and the index of the next one to hand out.
    sent: u64,
    next: u64,
    /// Decoded batches that came before their turn.
    early: BTreeMap<u64, Result<Vec<f32>>>,
}

impl Pool {
    fn new(decoders: Vec<FrameDecoder>) -> Result<Self> {
        let (batch_tx, batch_rx) = channel::<Batch>();
        let batch_rx = Arc::new(Mutex::new(batch_rx));
        let (decoded_tx, decoded_rx) = channel();
        let mut workers = Vec::with_capacity(decoders.len());
        for mut decoder in decoders {
            let (batch_rx, decoded_tx) = (Arc::clone(&batch_rx), decoded_tx.clone());
            let worker = std::thread::Builder::new()
                .name("flac-decode".into())
                .spawn(move || loop {
                    let batch = batch_rx
                        .lock()
                        .expect("no FLAC decoding thread panics holding the queue")
                        .recv();
                    let Ok(Batch { index, frames, mut samples }) = batch else {
                        break;
                    };
                    samples.clear();
                    let result = decoder.decode(&frames, &mut samples).map(|()| samples);
                    if decoded_tx.send((index, result)).is_err() {
                        break;
                    }
                })
                .context("failed to start a FLAC decoding thread")?;
            workers.push(worker);
        }
        Ok(Self {
            batches: Some(batch_tx),
            decoded: decoded_rx,
            workers,
            sent: 0,
            next: 0,
            early: BTreeMap::new(),
        })
    }

    fn in_flight(&self) -> u64 {
        self.sent - self.next
    }

    /// Decode `frames` into `samples`, a buffer to reuse.
    fn send(&mut self, frames: Vec<Packet>, samples: Vec<f32>) {
        let batch = Batch { index: self.sent, frames, samples };
        self.batches
            .as_ref()
            .expect("the queue is open while the pool exists")
            .send(batch)
            .expect("the decoding threads run while the pool exists");
        self.sent += 1;
    }

    /// The samples of the next batch in stream order, which is in flight.
    fn receive(&mut self) -> Result<Vec<f32>> {
        assert!(self.in_flight() > 0, "a batch is in flight");
        loop {
            if let Some(result) = self.early.remove(&self.next) {
                self.next += 1;
                return result;
            }
            let (index, result) = self.decoded.recv().expect("the decoding threads answer every batch");
            self.early.insert(index, result);
        }
    }

    /// Wait out the batches in flight, dropping them.
    fn discard(&mut self) {
        while self.in_flight() > 0 {
            let _ = self.receive();
        }
    }
}

impl Drop for Pool {
    fn drop(&mut self) {
        // Closing the queue ends the threads.
        self.batches = None;
        for worker in self.workers.drain(..) {
            let _ = worker.join();
        }
    }
}

impl FlacSource {
    fn new(source: Box<dyn MediaSource>, threads: usize) -> Result<Self> {
        let seekable = source.is_seekable();
        let mss = MediaSourceStream::new(source, Default::default());
        let reader =
            FlacReader::try_new(mss, FormatOptions::default()).context("failed to read FLAC")?;

        let (track_id, num_frames, params) = {
            let track = reader.tracks().first().context("FLAC has no tracks")?;
            let params = track
                .codec_params
                .as_ref()
                .and_then(CodecParameters::audio)
                .context("FLAC track is not audio")?
                .clone();
            (track.id, track.num_frames, params)
        };

        let bits = params
            .bits_per_sample
            .context("FLAC stream info missing bits per sample")?;
        if !(1..=32).contains(&bits) {
            bail!("unsupported FLAC bit depth: {bits}");
        }
        let channels = params.channels.as_ref().map_or(1, |c| c.count());
        if channels != 1 {
            bail!("only mono FLAC input is supported, found {channels} channels");
        }

        let decoding = if threads == 0 {
            Decoding::Here(Box::new(FrameDecoder::new(&params, bits)?))
        } else {
            let decoders = (0..threads)
                .map(|_| FrameDecoder::new(&params, bits))
                .collect::<Result<Vec<_>>>()?;
            Decoding::Pool {
                pool: Pool::new(decoders)?,
                depth: 2 * threads as u64,
                spare: Vec::new(),
            }
        };

        Ok(Self {
            frames: Frames {
                reader,
                track_id,
                ended: false,
                failure: None,
            },
            decoding,
            seekable,
            num_frames,
            pending: Vec::new(),
            pending_pos: 0,
            position: 0,
        })
    }

    /// Refill `pending` with the next decoded samples. Returns false at the
    /// end of the input.
    fn decode_next(&mut self) -> Result<bool> {
        loop {
            match &mut self.decoding {
                Decoding::Here(decoder) => {
                    let batch = self.frames.next_batch();
                    if batch.is_empty() {
                        return self.frames.end_of_samples();
                    }
                    self.pending.clear();
                    decoder.decode(&batch, &mut self.pending)?;
                }
                Decoding::Pool { pool, depth, spare } => {
                    while !self.frames.ended && pool.in_flight() < *depth {
                        let batch = self.frames.next_batch();
                        if !batch.is_empty() {
                            pool.send(batch, spare.pop().unwrap_or_default());
                        }
                    }
                    if pool.in_flight() == 0 {
                        return self.frames.end_of_samples();
                    }
                    let samples = pool.receive()?;
                    spare.push(std::mem::replace(&mut self.pending, samples));
                }
            }
            self.pending_pos = 0;
            if !self.pending.is_empty() {
                return Ok(true);
            }
        }
    }

    /// Ensure `pending` has unconsumed samples, decoding if needed. False at EOF.
    fn fill(&mut self) -> Result<bool> {
        if self.pending_pos < self.pending.len() {
            return Ok(true);
        }
        self.decode_next()
    }

    /// Drop samples until `position` reaches `target` (forward only), or the
    /// input ends first.
    fn skip_to(&mut self, target: u64) -> Result<()> {
        while self.position < target {
            if !self.fill()? {
                break;
            }
            let avail = self.pending.len() - self.pending_pos;
            let n = avail.min((target - self.position) as usize);
            self.pending_pos += n;
            self.position += n as u64;
        }
        Ok(())
    }
}

impl SampleSource for FlacSource {
    fn read(&mut self, out: &mut [f32]) -> Result<usize> {
        let mut written = 0;
        while written < out.len() {
            if !self.fill()? {
                break;
            }
            let avail = &self.pending[self.pending_pos..];
            let n = avail.len().min(out.len() - written);
            out[written..written + n].copy_from_slice(&avail[..n]);
            self.pending_pos += n;
            written += n;
        }
        self.position += written as u64;
        Ok(written)
    }

    fn is_seekable(&self) -> bool {
        self.seekable
    }

    fn seek_samples(&mut self, sample: u64) -> Result<()> {
        if self.seekable {
            match &mut self.decoding {
                Decoding::Here(decoder) => decoder.decoder.reset(),
                Decoding::Pool { pool, .. } => pool.discard(),
            }
            self.pending.clear();
            self.pending_pos = 0;
            self.frames.failure = None;
            // A stream of stated length ends at or before a sample past it.
            if self.num_frames.is_some_and(|num_frames| sample >= num_frames) {
                self.frames.ended = true;
                return Ok(());
            }
            // Jump to the packet containing `sample` via symphonia's binary
            // search, then drop the handful of samples up to it.
            let ts = Timestamp::try_from(sample).context("seek offset too large")?;
            let seek = SeekTo::Timestamp {
                ts,
                track_id: self.frames.track_id,
            };
            match self.frames.reader.seek(SeekMode::Coarse, seek) {
                // The search lands past the sample only where the stream is
                // damaged, with no way back to it.
                Ok(seeked) if seeked.actual_ts > ts => bail!(
                    "FLAC seek to sample {sample} landed on sample {}: the stream is damaged before it",
                    seeked.actual_ts.get()
                ),
                Ok(seeked) => {
                    self.frames.ended = false;
                    self.position = seeked.actual_ts.get() as u64;
                }
                // The stream ends before the sample, whether its header
                // states a length past it or none: the input is at its end.
                Err(Error::SeekError(SeekErrorKind::OutOfRange)) => {
                    self.frames.ended = true;
                    return Ok(());
                }
                Err(Error::IoError(error))
                    if error.kind() == std::io::ErrorKind::UnexpectedEof =>
                {
                    self.frames.ended = true;
                    return Ok(());
                }
                Err(error) => return Err(error).context("FLAC seek failed"),
            }
        } else if sample < self.position {
            bail!("cannot seek backward on a non-seekable FLAC input (stdin)");
        }
        self.skip_to(sample)
    }
}

/// The RF capture rate in MHz a FLAC file's STREAMINFO states, if it has one.
/// FLAC cannot store RF rates directly, so captures record kHz as Hz
/// (40 MHz is written as 40000 Hz).
pub fn probe_rf_rate_mhz(path: &std::path::Path) -> Option<f64> {
    use std::io::Read as _;
    let mut head = [0u8; 21];
    std::fs::File::open(path).ok()?.read_exact(&mut head).ok()?;
    if &head[..4] != b"fLaC" || head[4] & 0x7f != 0 {
        return None;
    }
    let rate = (u32::from(head[18]) << 12) | (u32::from(head[19]) << 4) | u32::from(head[20] >> 4);
    (rate > 0).then(|| f64::from(rate) / 1000.0)
}
