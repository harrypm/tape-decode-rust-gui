//! The `hifi-decode` subcommand: FM audio (VHS HiFi, Video8 AFM, Betamax
//! HiFi) from an RF capture to an audio file.
//!
//! One thread reads the capture in overlapping blocks and a pool demodulates
//! them. The calling thread puts them back in order and cuts the audio into
//! jobs for a pool that finishes them; a writer thread post-processes the
//! finished audio in order, and a thread for each output file writes it.

use std::collections::BTreeMap;
use std::fs::{File, OpenOptions};
use std::io::{BufReader, BufWriter, Read, Write};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{channel, sync_channel, Receiver, SyncSender};
use std::sync::{Arc, Mutex};
use std::time::Instant;

use anyhow::{bail, Context as _, Result};
use clap::{ArgGroup, Args, ValueEnum};

use crate::audio_out::{self, AudioFormat, AudioWriter};
use crate::cli::{init_logging, parse_frequency, resolve_profile, CliSampleFormat};
use crate::os;
use crate::reader::{open_source, resolve_input_format, DecodeReader, SampleFormat};
use tape_decode::{
    AudioMode, CompanderParams, Demodulated, DropoutMode, EnvelopeDetection, FinishJob, Finished, Finisher,
    FmAudioSystem, HifiRequest, HifiSpec, PostProcessor, Tally, Workspace,
};

/// Blocks of the capture's start measured by `--bias-guess`: ten seconds.
const BIAS_GUESS_BLOCKS: u64 = 20;
/// Furthest `--bias-guess` moves a VHS carrier from its nominal frequency.
const BIAS_GUESS_LIMIT_HZ: f64 = 10_000.0;
/// A carrier lost in this share of the capture or more is reported missing.
const MISSING_CARRIER_SHARE: f64 = 0.5;
/// Carrier offsets from here on are reported as a calibration problem.
const OFFSET_MARGINAL_HZ: f64 = 9_000.0;
const OFFSET_BAD_HZ: f64 = 10_000.0;
/// Headroom `--normalize` leaves below full scale.
const NORMALIZE_HEADROOM: f32 = 0.000_976_562_5;
/// Blocks of audio an output file's thread may fall behind the writer by.
const SINK_BLOCKS: usize = 4;

#[derive(Clone, Copy, Debug, ValueEnum)]
enum CliAudioMode {
    /// The two carriers as left and right.
    Stereo,
    /// The carriers hold the sum and the difference of left and right.
    MidSide,
    /// The two carriers as separate mono files.
    DualMono,
    /// Sum and difference of the carriers as separate mono files.
    DualMonoMidSide,
    /// The first carrier only, on both channels.
    Left,
    /// The second carrier only, on both channels.
    Right,
    /// The mix of both carriers on both channels.
    Sum,
}

impl From<CliAudioMode> for AudioMode {
    fn from(value: CliAudioMode) -> Self {
        match value {
            CliAudioMode::Stereo => AudioMode::Stereo,
            CliAudioMode::MidSide => AudioMode::MidSide,
            CliAudioMode::DualMono => AudioMode::DualMono,
            CliAudioMode::DualMonoMidSide => AudioMode::DualMonoMidSide,
            CliAudioMode::Left => AudioMode::Left,
            CliAudioMode::Right => AudioMode::Right,
            CliAudioMode::Sum => AudioMode::Sum,
        }
    }
}

#[derive(Clone, Copy, Debug, ValueEnum)]
enum CliDropoutMode {
    /// Fill a VHS or Betamax dropout from the other channel, or mute it where both are lost. Video8 and Hi8 dropouts are muted: a lost difference carrier leaves mono.
    Full,
    /// Always mute dropouts.
    Mute,
    /// Leave dropouts as they are.
    Off,
}

#[derive(Clone, Copy, Debug, ValueEnum)]
enum CliEnvelopeDetection {
    /// Peak detection, as the tape standards specify.
    Peak,
    /// RMS detection, as some decks use.
    Rms,
}

#[derive(Args, Debug)]
#[command(group(
    ArgGroup::new("hifi_profile_source")
        .required(true)
        .args(["profile", "profile_file"]),
))]
pub struct HifiDecodeArgs {
    /// Profile name: the tape format and TV system of the recording.
    #[arg(long)]
    profile: Option<String>,
    /// Path to a profile to load instead of an embedded profile.
    #[arg(long, alias = "profile_file")]
    profile_file: Option<PathBuf>,
    /// vhs-decode params JSON overriding the profile: `sys_params` and `rf_params` objects keyed by vhs-decode parameter names.
    #[arg(long, alias = "params_file", value_name = "JSON")]
    params_file: Option<PathBuf>,
    /// Input RF sample rate in MHz; Hz, kHz, MHz, M, and k suffixes are accepted. Defaults to the rate in a FLAC input's header, else 40 MHz.
    #[arg(long, value_parser = parse_frequency)]
    frequency: Option<f64>,
    /// Input format. Without it, the one the input file's extension states (.flac, .ldf, .s16, .u16, .r16, .u8, .r8, .s8, .f32), else u8.
    #[arg(long, value_enum, ignore_case = true)]
    input_format: Option<CliSampleFormat>,
    /// Allow overwriting outputs.
    #[arg(long)]
    overwrite: bool,
    /// Enable debug-level logging unless RUST_LOG supplies an explicit filter.
    #[arg(long)]
    debug: bool,
    /// Number of threads for each stage that runs in parallel: decoding a FLAC capture, demodulating and finishing the blocks; defaults to the number of CPUs.
    #[arg(long)]
    threads: Option<usize>,
    /// Also write the audio to standard output as 16-bit WAV while it is decoded, for listening to a decode as it runs. Needs an output file.
    #[arg(long)]
    monitor: bool,
    /// End the decode when standard input closes, finishing the files with the audio decoded so far: how a program that runs the decode stops it early. Not with the capture on standard input.
    #[arg(long)]
    stop_on_stdin_close: bool,

    /// What the output channels carry. Defaults to the format's own: stereo for VHS and Betamax, mid-side for Video8 and Hi8. The carriers are mixed after their noise reduction is undone.
    #[arg(long, value_enum, ignore_case = true)]
    audio_mode: Option<CliAudioMode>,
    /// Output sample rate in Hz. Betamax HiFi decodes at 48000 Hz only.
    #[arg(long, default_value_t = 48_000)]
    audio_rate: u32,
    /// Factor on the output level.
    #[arg(long, default_value_t = 1.0)]
    gain: f32,
    /// Raise the finished audio so its peak sits at full scale. The audio is kept in a temporary file beside the output until the peak is known.
    #[arg(long)]
    normalize: bool,
    /// Measure the carrier frequencies over the capture's first ten seconds and decode around them. Needs an input that can be read twice. Not for Betamax HiFi.
    #[arg(long)]
    bias_guess: bool,
    /// Centre each half second's carrier filters on the carriers measured in it. Not for Betamax HiFi.
    #[arg(long)]
    auto_fine_tune: bool,
    /// Centre frequency of the first carrier in MHz, replacing the profile's. Not for Betamax HiFi, which has four.
    #[arg(long, value_parser = parse_frequency, value_name = "FREQUENCY")]
    left_carrier: Option<f64>,
    /// Centre frequency of the second carrier in MHz, replacing the profile's. Not for Betamax HiFi.
    #[arg(long, value_parser = parse_frequency, value_name = "FREQUENCY")]
    right_carrier: Option<f64>,
    /// Peak deviation of the first carrier in MHz, replacing the format's.
    #[arg(long, value_parser = parse_frequency, value_name = "FREQUENCY")]
    left_deviation: Option<f64>,
    /// Peak deviation of the second carrier in MHz, replacing the format's.
    #[arg(long, value_parser = parse_frequency, value_name = "FREQUENCY")]
    right_deviation: Option<f64>,

    /// Leave the head-switch pulses in the audio.
    #[arg(long)]
    no_head_switch_interpolation: bool,
    /// What to do where a carrier is lost.
    #[arg(long, value_enum, ignore_case = true, default_value = "full")]
    dropout_compensation: CliDropoutMode,
    /// Amount of broadband spectral noise reduction, from 0 (off) to 1.
    #[arg(long, default_value_t = 0.0, value_name = "AMOUNT")]
    spectral_nr: f32,

    /// Leave the audio compressed: skip the noise reduction's expander. Betamax HiFi's expander and de-emphasis are fixed: the options that tune them do not apply to it.
    #[arg(long)]
    no_expander: bool,
    /// Gain after expansion in dB. Defaults to the format's: 30 for VHS, 0 for Video8 and Hi8.
    #[arg(long, allow_negative_numbers = true, value_name = "DB")]
    expander_gain: Option<f64>,
    /// Expansion ratio. Defaults to 2.
    #[arg(long, value_name = "RATIO")]
    expander_ratio: Option<f64>,
    /// How the expander measures the level. Defaults to peak.
    #[arg(long, value_enum, ignore_case = true)]
    expander_detection: Option<CliEnvelopeDetection>,
    /// Attack time constant of the expander in seconds.
    #[arg(long, value_name = "SECONDS")]
    expander_attack: Option<f64>,
    /// Time the expander holds its level before releasing, in seconds.
    #[arg(long, value_name = "SECONDS")]
    expander_hold: Option<f64>,
    /// Release time constant of the expander in seconds.
    #[arg(long, value_name = "SECONDS")]
    expander_release: Option<f64>,
    /// Low corner of the expander's weighting shelf, as a time constant in seconds.
    #[arg(long, value_name = "SECONDS")]
    expander_weighting_low_tau: Option<f64>,
    /// High corner of the expander's weighting shelf, as a time constant in seconds.
    #[arg(long, value_name = "SECONDS")]
    expander_weighting_high_tau: Option<f64>,

    /// Leave the audio emphasised: skip both de-emphasis stages.
    #[arg(long)]
    no_deemphasis: bool,
    /// Low corner of the FM de-emphasis shelf, as a time constant in seconds.
    #[arg(long, value_name = "SECONDS")]
    deemphasis_low_tau: Option<f64>,
    /// High corner of the FM de-emphasis shelf, as a time constant in seconds.
    #[arg(long, value_name = "SECONDS")]
    deemphasis_high_tau: Option<f64>,
    /// Low corner of the noise reduction's de-emphasis shelf, as a time constant in seconds.
    #[arg(long, value_name = "SECONDS")]
    nr_deemphasis_low_tau: Option<f64>,
    /// High corner of the noise reduction's de-emphasis shelf, as a time constant in seconds.
    #[arg(long, value_name = "SECONDS")]
    nr_deemphasis_high_tau: Option<f64>,

    /// Input RF capture file, or `-` to read from standard input.
    infile: PathBuf,
    /// Output audio file: 16-bit WAV when it ends in `.wav` or is `-` (standard output), 24-bit FLAC otherwise. The dual mono modes write `_channel_1` and `_channel_2` files.
    outfile: PathBuf,
}

/// One output file and the decoded channels it holds.
struct Target {
    /// `None` is standard output.
    path: Option<PathBuf>,
    channels: Vec<usize>,
    format: AudioFormat,
}

impl Target {
    /// Where the audio waits for `--normalize` to learn the peak.
    fn pending_path(&self) -> PathBuf {
        let path = self.path.as_ref().expect("normalizing needs a file");
        let mut name = path.file_name().unwrap_or_default().to_os_string();
        name.push(".normalize.tmp");
        path.with_file_name(name)
    }

    fn open(&self, overwrite: bool) -> Result<File> {
        let Some(path) = &self.path else {
            return os::stdout_file().context("failed to open standard output for the audio");
        };
        let mut options = OpenOptions::new();
        if overwrite {
            options.write(true).create(true).truncate(true)
        } else {
            options.write(true).create_new(true)
        };
        options
            .open(path)
            .with_context(|| format!("failed to open output file {}", path.display()))
    }
}

/// Where a decode's audio goes while it runs.
enum Sink {
    Audio(Box<dyn AudioWriter>),
    /// Raw little-endian `f32` frames, kept until the peak is known.
    Pending(BufWriter<File>),
}

fn seconds_text(seconds: f64) -> String {
    let whole = seconds as u64;
    format!("{}:{:02}:{:06.3}", whole / 3600, whole / 60 % 60, seconds - (whole / 60 * 60) as f64)
}

pub fn run(mut args: HifiDecodeArgs) -> Result<()> {
    init_logging(args.debug);
    let from_stdin = args.infile.as_os_str() == "-";
    let input_format = resolve_input_format(args.input_format.map(Into::into), &args.infile)?;
    if input_format == SampleFormat::Flac && !from_stdin {
        if let Some(header_mhz) = crate::flac::probe_rf_rate_mhz(&args.infile) {
            match args.frequency {
                None => {
                    tracing::info!("RF sample rate {header_mhz} MHz taken from the FLAC header");
                    args.frequency = Some(header_mhz);
                }
                Some(given) if (given - header_mhz).abs() > 1e-6 => tracing::warn!(
                    "--frequency {given} MHz differs from the FLAC header's {header_mhz} MHz"
                ),
                Some(_) => {}
            }
        }
    }

    let profile = resolve_profile(
        args.profile.as_deref(),
        args.profile_file.as_deref(),
        args.params_file.as_deref(),
    )?;
    let profile_name = args
        .profile
        .clone()
        .unwrap_or_else(|| "the profile file".to_string());
    let Some(carriers) = &profile.decoder_params.fm_audio_channels else {
        bail!("{profile_name} records no FM audio");
    };
    let Some(system) = carriers.system else {
        bail!("FM audio decoding is not available for {profile_name}");
    };
    let second_head_carriers_hz = if system.carriers_per_head() {
        let (Some(left), Some(right)) = (carriers.channel_2_freq, carriers.channel_3_freq) else {
            bail!("{profile_name} lacks the FM audio carriers of its second head");
        };
        if args.left_carrier.is_some() || args.right_carrier.is_some() || args.bias_guess {
            bail!("--left-carrier, --right-carrier and --bias-guess do not apply to Betamax HiFi, whose channels have a carrier per head");
        }
        let tuned = [
            args.expander_gain,
            args.expander_ratio,
            args.expander_attack,
            args.expander_hold,
            args.expander_release,
            args.expander_weighting_low_tau,
            args.expander_weighting_high_tau,
            args.deemphasis_low_tau,
            args.deemphasis_high_tau,
            args.nr_deemphasis_low_tau,
            args.nr_deemphasis_high_tau,
        ];
        if tuned.iter().any(Option::is_some) || args.expander_detection.is_some() {
            bail!("Betamax HiFi's expander and de-emphasis are fixed: only --no-expander and --no-deemphasis apply to them");
        }
        Some([left, right])
    } else {
        None
    };
    let megahertz = |value: Option<f64>, default: f64| value.map_or(default, |mhz| mhz * 1.0e6);
    let standard_deviations = system.deviations();
    let mode = args.audio_mode.map_or_else(|| AudioMode::standard(system), AudioMode::from);
    let mut request = HifiRequest {
        input_rate_hz: megahertz(args.frequency, 40.0e6),
        output_rate_hz: args.audio_rate,
        system,
        carriers_hz: [
            megahertz(args.left_carrier, carriers.channel_0_freq),
            megahertz(args.right_carrier, carriers.channel_1_freq),
        ],
        second_head_carriers_hz,
        deviations_hz: [
            megahertz(args.left_deviation, standard_deviations[0]),
            megahertz(args.right_deviation, standard_deviations[1]),
        ],
        field_rate_hz: 2.0 * profile.sys_params.fps,
        mode,
        gain: args.gain,
        head_switch_interpolation: !args.no_head_switch_interpolation,
        dropout: match args.dropout_compensation {
            CliDropoutMode::Full => DropoutMode::Full,
            CliDropoutMode::Mute => DropoutMode::Mute,
            CliDropoutMode::Off => DropoutMode::Off,
        },
        auto_fine_tune: args.auto_fine_tune,
    };

    let standard = CompanderParams::standard(system);
    let compander = CompanderParams {
        expander: !args.no_expander,
        deemphasis: !args.no_deemphasis,
        gain_db: args.expander_gain.unwrap_or(standard.gain_db),
        ratio: args.expander_ratio.unwrap_or(standard.ratio),
        detection: match args.expander_detection {
            Some(CliEnvelopeDetection::Peak) => EnvelopeDetection::Peak,
            Some(CliEnvelopeDetection::Rms) => EnvelopeDetection::Rms,
            None => standard.detection,
        },
        attack_tau: args.expander_attack.unwrap_or(standard.attack_tau),
        hold_tau: args.expander_hold.unwrap_or(standard.hold_tau),
        release_tau: args.expander_release.unwrap_or(standard.release_tau),
        weighting_low_tau: args.expander_weighting_low_tau.unwrap_or(standard.weighting_low_tau),
        weighting_high_tau: args.expander_weighting_high_tau.unwrap_or(standard.weighting_high_tau),
        deemphasis_low_tau: args.deemphasis_low_tau.unwrap_or(standard.deemphasis_low_tau),
        deemphasis_high_tau: args.deemphasis_high_tau.unwrap_or(standard.deemphasis_high_tau),
        nr_deemphasis_low_tau: args.nr_deemphasis_low_tau.unwrap_or(standard.nr_deemphasis_low_tau),
        nr_deemphasis_high_tau: args.nr_deemphasis_high_tau.unwrap_or(standard.nr_deemphasis_high_tau),
    };
    for (name, value) in [
        ("--expander-attack", compander.attack_tau),
        ("--expander-release", compander.release_tau),
        ("--expander-weighting-low-tau", compander.weighting_low_tau),
        ("--expander-weighting-high-tau", compander.weighting_high_tau),
        ("--deemphasis-low-tau", compander.deemphasis_low_tau),
        ("--deemphasis-high-tau", compander.deemphasis_high_tau),
        ("--nr-deemphasis-low-tau", compander.nr_deemphasis_low_tau),
        ("--nr-deemphasis-high-tau", compander.nr_deemphasis_high_tau),
    ] {
        if !(value.is_finite() && value > 0.0) {
            bail!("{name} must be a positive time");
        }
    }
    if !(compander.hold_tau.is_finite() && compander.hold_tau >= 0.0) {
        bail!("--expander-hold must not be negative");
    }
    if !(compander.ratio.is_finite() && compander.gain_db.is_finite()) {
        bail!("the expander's gain and ratio must be finite numbers");
    }
    if !(0.0..=1.0).contains(&args.spectral_nr) {
        bail!("--spectral-nr must be between 0 and 1");
    }
    let threads = match args.threads {
        Some(0) => bail!("--threads must be at least 1"),
        Some(threads) => threads,
        None => std::thread::available_parallelism().map_or(1, usize::from),
    };

    // The outputs: one stereo file, or a mono file per programme.
    let to_stdout = args.outfile.as_os_str() == "-";
    if to_stdout && (mode.dual_mono() || args.normalize || args.monitor) {
        bail!("dual mono output, --normalize and --monitor need an output file, not standard output");
    }
    if from_stdin && args.stop_on_stdin_close {
        bail!("--stop-on-stdin-close watches standard input, which holds the capture here");
    }
    let wav_name = args
        .outfile
        .extension()
        .is_some_and(|extension| extension.eq_ignore_ascii_case("wav"));
    let format = if to_stdout || wav_name {
        AudioFormat::Wav
    } else {
        AudioFormat::Flac
    };
    let targets: Vec<Target> = if mode.dual_mono() {
        (0..2)
            .map(|channel| {
                let stem = args.outfile.file_stem().unwrap_or_default().to_string_lossy();
                let mut name = format!("{stem}_channel_{}", channel + 1);
                if let Some(extension) = args.outfile.extension() {
                    name = format!("{name}.{}", extension.to_string_lossy());
                }
                Target { path: Some(args.outfile.with_file_name(name)), channels: vec![channel], format }
            })
            .collect()
    } else {
        vec![Target { path: (!to_stdout).then(|| args.outfile.clone()), channels: vec![0, 1], format }]
    };

    // An output that is the capture itself would be emptied as it is read.
    if let Ok(input) = std::fs::canonicalize(&args.infile) {
        for target in &targets {
            let same = target
                .path
                .as_ref()
                .and_then(|path| std::fs::canonicalize(path).ok())
                .is_some_and(|path| path == input);
            if same {
                bail!("the output {} is the input file", args.outfile.display());
            }
        }
    }

    // Every option is checked before an output file is created.
    let mut spec = HifiSpec::new(request.clone())?;
    let input_file = if from_stdin {
        os::stdin_file()?
    } else {
        File::open(&args.infile).with_context(|| format!("failed to open input {}", args.infile.display()))?
    };
    let mut reader = DecodeReader::new(open_source(input_file, input_format, threads)?);

    let stop = Arc::new(AtomicBool::new(false));
    if args.stop_on_stdin_close {
        let stop = Arc::clone(&stop);
        std::thread::spawn(move || {
            let mut input = std::io::stdin().lock();
            let mut discarded = [0u8; 256];
            loop {
                match input.read(&mut discarded) {
                    Ok(0) => break,
                    Ok(_) => {}
                    Err(error) if error.kind() == std::io::ErrorKind::Interrupted => {}
                    Err(_) => break,
                }
            }
            stop.store(true, Ordering::Relaxed);
        });
    }

    if args.bias_guess {
        if !reader.is_seekable() {
            bail!("--bias-guess reads the start of the input twice, which a pipe cannot be; use a file, or give --left-carrier and --right-carrier");
        }
        tracing::info!("Measuring the carriers over the first {} seconds...", BIAS_GUESS_BLOCKS / 2);
        let mut sums = [0.0f64; 2];
        let mut blocks = 0u32;
        demodulate_stream(&mut reader, &spec, threads, Some(BIAS_GUESS_BLOCKS), &stop, |block| {
            for (sum, offset) in sums.iter_mut().zip(spec.carrier_offsets(&block)) {
                *sum += offset.unwrap_or(0.0);
            }
            blocks += 1;
            Ok(())
        })?;
        if blocks == 0 {
            bail!("the input holds no samples");
        }
        for (carrier, sum) in request.carriers_hz.iter_mut().zip(sums) {
            let mut offset = sum / f64::from(blocks);
            if system == FmAudioSystem::VhsHifi {
                offset = offset.clamp(-BIAS_GUESS_LIMIT_HZ, BIAS_GUESS_LIMIT_HZ);
            }
            *carrier = (*carrier + offset).round();
        }
        tracing::info!(
            "Carriers: {:.6} MHz and {:.6} MHz",
            request.carriers_hz[0] / 1.0e6,
            request.carriers_hz[1] / 1.0e6
        );
        spec = HifiSpec::new(request.clone())?;
        reader.seek_samples(0)?;
    }

    let mut sinks = Vec::with_capacity(targets.len());
    let mut finals = Vec::with_capacity(targets.len());
    for target in &targets {
        let file = target.open(args.overwrite)?;
        if args.normalize {
            let pending = target.pending_path();
            let pending_file = File::create(&pending)
                .with_context(|| format!("failed to create temporary file {}", pending.display()))?;
            sinks.push(Sink::Pending(BufWriter::with_capacity(1 << 20, pending_file)));
            finals.push(Some(file));
        } else {
            let writer = audio_out::create(
                file,
                target.format,
                target.channels.len() as u16,
                request.output_rate_hz,
                target.path.is_some(),
            )?;
            sinks.push(Sink::Audio(writer));
            finals.push(None);
        }
    }
    let mut channel_lists: Vec<Vec<usize>> = targets.iter().map(|target| target.channels.clone()).collect();
    if args.monitor {
        let output = os::stdout_file().context("failed to open standard output for the monitor")?;
        let writer = audio_out::create(output, AudioFormat::Wav, 2, request.output_rate_hz, false)?;
        sinks.push(Sink::Audio(writer));
        channel_lists.push(vec![0, 1]);
    }

    tracing::info!(
        "Decoding {} audio at {} MHz to {} Hz on {threads} threads",
        match system {
            FmAudioSystem::VhsHifi => "VHS HiFi",
            FmAudioSystem::Video8Afm => "Video8 AFM",
            FmAudioSystem::BetaHifi => "Betamax HiFi",
        },
        request.input_rate_hz / 1.0e6,
        request.output_rate_hz
    );
    let started = Instant::now();
    let post = PostProcessor::new(
        system,
        mode,
        compander,
        args.spectral_nr,
        spec.block_frames(),
        f64::from(request.output_rate_hz),
    );
    // Blocks finish on `threads` threads and reach the writer in any order;
    // it restores the order.
    let (job_tx, job_rx) = sync_channel::<(u64, FinishJob)>(threads);
    let (block_tx, block_rx) = sync_channel::<(u64, Finished)>(threads);
    let spec_ref = &spec;
    let reader_ref = &mut reader;
    let (written, rf_samples) = std::thread::scope(|scope| -> Result<_> {
        let writer = scope.spawn(move || write_blocks(block_rx, post, Tally::new(spec_ref), sinks, &channel_lists));
        let job_rx = Arc::new(Mutex::new(job_rx));
        for _ in 0..threads {
            let (job_rx, block_tx) = (Arc::clone(&job_rx), block_tx.clone());
            scope.spawn(move || loop {
                let job = job_rx.lock().expect("no finishing thread panics holding the queue").recv();
                let Ok((index, job)) = job else { break };
                if block_tx.send((index, spec_ref.finish(job))).is_err() {
                    break;
                }
            });
        }
        // The queue closes once its threads stop, as they do when the writer
        // has stopped.
        drop((job_rx, block_tx));

        let mut finisher = Finisher::new(spec_ref);
        let mut blocks = 0u64;
        let mut reported = 0u64;
        let mut jobs = 0u64;
        let mut send = |finisher: &mut Finisher| -> bool {
            while let Some(job) = finisher.next_job() {
                if job_tx.send((jobs, job)).is_err() {
                    return false;
                }
                jobs += 1;
            }
            true
        };
        let mut open = true;
        let rf_samples = demodulate_stream(reader_ref, spec_ref, threads, None, &stop, |block| {
            blocks += 1;
            finisher.push(block);
            open = open && send(&mut finisher);
            if !open {
                bail!("the audio writer stopped");
            }
            // Progress every ten seconds of audio.
            if blocks - reported >= 20 {
                reported = blocks;
                let audio_seconds = blocks as f64 / 2.0;
                tracing::info!(
                    "Decoded {} of audio, {:.1} times real time",
                    seconds_text(audio_seconds),
                    audio_seconds / started.elapsed().as_secs_f64()
                );
            }
            Ok(())
        });
        // A writer that failed is the cause of the stream stopping.
        let rf_samples = match rf_samples {
            Ok(Some(rf_samples)) => {
                finisher.end(rf_samples);
                send(&mut finisher);
                Ok(rf_samples)
            }
            Ok(None) => unreachable!("a stream without a block limit runs to its end"),
            Err(error) => Err(error),
        };
        drop(job_tx);
        let written = writer.join().expect("the audio writer does not panic")?;
        let rf_samples = rf_samples?;
        Ok((written, rf_samples))
    })?;
    let (mut sinks, peaks, frames, tally) = written;

    // The monitor ends with the decode, before a normalizing pass.
    if args.monitor {
        match sinks.pop() {
            Some(Sink::Audio(writer)) => writer.finish()?,
            _ => unreachable!("the monitor is the last sink"),
        }
    }

    // Finish the files, raising the level first when normalizing.
    for (((target, sink), file), index) in targets.iter().zip(sinks).zip(finals).zip(0..) {
        match (sink, file) {
            (Sink::Audio(writer), _) => writer.finish()?,
            (Sink::Pending(mut pending), Some(file)) => {
                pending.flush().context("failed to write the temporary audio file")?;
                drop(pending);
                let peak = if targets.len() == 1 { peaks[0].max(peaks[1]) } else { peaks[index] };
                let gain = if peak > 0.0 { 1.0 / peak - NORMALIZE_HEADROOM } else { 1.0 };
                tracing::info!("Peak level {:.2} %, normalizing by {:.2} %", peak * 100.0, gain * 100.0);
                let result = normalize(target, file, gain, request.output_rate_hz);
                let _ = std::fs::remove_file(target.pending_path());
                result?;
            }
            (Sink::Pending(_), None) => unreachable!("a pending sink has its final file"),
        }
    }

    let audio_seconds = frames as f64 / f64::from(request.output_rate_hz);
    let elapsed = started.elapsed().as_secs_f64();
    tracing::info!(
        "Decoded {rf_samples} RF samples to {frames} frames ({}) in {elapsed:.1} s, {:.1} times real time",
        seconds_text(audio_seconds),
        audio_seconds / elapsed.max(1e-9)
    );
    if !args.normalize {
        tracing::info!("Peak level {:.2} %", peaks[0].max(peaks[1]) * 100.0);
    }
    report_carriers(system, tally.carrier_offsets(), tally.lost_shares());
    Ok(())
}

/// Report the carriers that are missing, the dropouts of the others and how
/// far those sit from their nominal frequencies. `offsets` has the offset of
/// each decoded channel's carrier in Hz; `lost` the share of the capture in
/// which it was lost, where that was looked for.
fn report_carriers(system: FmAudioSystem, offsets: [Option<f64>; 2], lost: [Option<f64>; 2]) {
    let mut used: Vec<(&str, f64)> = Vec::new();
    let mut dropouts: Vec<String> = Vec::new();
    // A channel with a carrier per head is named for the channel.
    let names = if system.carriers_per_head() { ["left", "right"] } else { ["first", "second"] };
    for (channel, name) in names.into_iter().enumerate() {
        let Some(offset) = offsets[channel] else {
            continue;
        };
        let share = lost[channel].unwrap_or(0.0);
        if share >= MISSING_CARRIER_SHARE {
            tracing::warn!(
                "No {name} carrier in {:.1} % of the capture: nothing is decoded from it there. The recording may lack it, or the profile or the sample rate may be wrong",
                share * 100.0
            );
            continue;
        }
        if share >= 0.0001 {
            dropouts.push(format!("{name} carrier {:.2} %", share * 100.0));
        }
        used.push((name, offset));
    }
    if !dropouts.is_empty() {
        tracing::info!("Dropouts: {} of the capture", dropouts.join(", "));
    }
    if used.is_empty() {
        return;
    }
    let text: Vec<String> = used
        .iter()
        .map(|(name, offset)| format!("{name} {:+.2} kHz", offset / 1.0e3))
        .collect();
    let worst = used.iter().map(|(_, offset)| offset.abs()).fold(0.0, f64::max);
    if worst >= OFFSET_BAD_HZ {
        tracing::warn!(
            "Carrier offsets: {}. The player or the recorder may be out of calibration, or the profile or the sample rate may be wrong",
            text.join(", ")
        );
    } else if worst >= OFFSET_MARGINAL_HZ {
        tracing::info!("Carrier offsets: {} (marginal player or recorder calibration)", text.join(", "));
    } else {
        tracing::info!("Carrier offsets: {} (good player and recorder calibration)", text.join(", "));
    }
}

/// One block of RF for the demodulators.
struct Job {
    block: u64,
    rf: Vec<f32>,
    samples: usize,
}

/// Read `reader` to its end, or for `max_blocks` blocks, demodulating on
/// `threads` threads, and hand the blocks to `sink` in stream order. Returns
/// the RF samples in the stream when its end was reached.
fn demodulate_stream(
    reader: &mut DecodeReader,
    spec: &HifiSpec,
    threads: usize,
    max_blocks: Option<u64>,
    stop: &AtomicBool,
    mut sink: impl FnMut(Demodulated) -> Result<()>,
) -> Result<Option<u64>> {
    // The reader holds the span it cuts and the one before, and one more
    // waits for a demodulator, no further: a block of RF is tens of
    // megabytes. Its buffers come back for reuse.
    let (job_tx, job_rx) = sync_channel::<Job>(1);
    let job_rx = Arc::new(Mutex::new(job_rx));
    let (spare_tx, spare_rx) = channel::<Vec<f32>>();
    let (done_tx, done_rx) = sync_channel::<(u64, Demodulated)>(threads);
    std::thread::scope(|scope| {
        let reading = scope.spawn(move || read_blocks(reader, spec, max_blocks, stop, job_tx, spare_rx));
        for _ in 0..threads {
            let (job_rx, spare_tx, done_tx) = (Arc::clone(&job_rx), spare_tx.clone(), done_tx.clone());
            scope.spawn(move || {
                let mut workspace = Workspace::default();
                loop {
                    let job = job_rx.lock().expect("no demodulator panics holding the queue").recv();
                    let Ok(job) = job else { break };
                    let demodulated = spec.demodulate(job.block, &job.rf, job.samples, &mut workspace);
                    // A reader that has stopped takes no buffers.
                    let _ = spare_tx.send(job.rf);
                    if done_tx.send((job.block, demodulated)).is_err() {
                        break;
                    }
                }
            });
        }
        drop((spare_tx, done_tx));

        let mut waiting = BTreeMap::new();
        let mut next = 0u64;
        let mut result = Ok(());
        'stream: for (block, demodulated) in &done_rx {
            waiting.insert(block, demodulated);
            while let Some(demodulated) = waiting.remove(&next) {
                next += 1;
                result = sink(demodulated);
                if result.is_err() {
                    break 'stream;
                }
            }
        }
        // Closing the queue stops the demodulators and with them the reader.
        drop(done_rx);
        let read = reading.join().expect("the reader does not panic");
        result.and(read)
    })
}

/// Cut the input into the overlapping spans the demodulators read, mirroring
/// it about its start and its end, in buffers from `spare` where one has come
/// back. Each span goes out once the next is cut from the input it holds:
/// the part the spans share, and the input the mirror about the stream's end
/// reaches back to when the last block is short. The input read when `stop`
/// is set is taken as the whole stream. Returns the RF samples in the stream
/// when its end was reached.
fn read_blocks(
    reader: &mut DecodeReader,
    spec: &HifiSpec,
    max_blocks: Option<u64>,
    stop: &AtomicBool,
    jobs: SyncSender<Job>,
    spare: Receiver<Vec<f32>>,
) -> Result<Option<u64>> {
    let block_samples = spec.block_samples() as u64;
    // Input samples read; `total` is the stream's length once known.
    let mut read = 0i64;
    let mut total: Option<i64> = None;
    // The span before, with the absolute sample it starts at.
    let mut previous: Option<(i64, Job)> = None;
    let mut block = 0u64;
    let length = loop {
        if max_blocks.is_some_and(|limit| block >= limit) {
            break None;
        }
        let (start, end) = spec.rf_span(block);
        let have = read;
        if total.is_none() && stop.load(Ordering::Relaxed) {
            total = Some(have);
        }
        let len = (end - start) as usize;
        let mut rf = spare.try_recv().unwrap_or_else(|_| vec![0.0; len]);
        rf.resize(len, 0.0);
        // Input not read yet goes straight to its place in the span.
        if total.is_none() && end > have {
            assert!(start <= have, "each span starts inside the one before");
            let slot = &mut rf[(have - start) as usize..];
            let got = reader.read(slot)?;
            read += got as i64;
            if got < slot.len() {
                total = Some(read);
            }
        }
        let samples = match total {
            Some(total) => {
                let all = spec.intermediate_samples(total as u64);
                if block * block_samples >= all {
                    break Some(total as u64);
                }
                (all - block * block_samples).min(block_samples) as usize
            }
            None => block_samples as usize,
        };

        // The input read for the spans before, from the one before. The
        // input from `floor` up to the end of what is read is at hand.
        let floor = previous.as_ref().map_or(0, |(before, _)| (*before).max(0));
        let (from, to) = (start.max(0), have.min(end));
        if from < to {
            let (before, earlier) = previous.as_ref().expect("the spans before hold the input read");
            rf[(from - start) as usize..(to - start) as usize]
                .copy_from_slice(&earlier.rf[(from - before) as usize..(to - before) as usize]);
        }
        // The mirror images about the start and the end of the stream.
        let limit = read;
        for index in (start..end.min(0)).chain(limit.max(start)..end) {
            let mirrored = if index < 0 { -1 - index } else if index >= limit { 2 * limit - 1 - index } else { index };
            let source = mirrored.clamp(floor, limit - 1);
            rf[(index - start) as usize] = if source >= start {
                rf[(source - start) as usize]
            } else {
                let (before, earlier) = previous.as_ref().expect("the mirror reaches back into the span before");
                earlier.rf[(source - before) as usize]
            };
        }
        if let Some((_, job)) = previous.replace((start, Job { block, rf, samples })) {
            if jobs.send(job).is_err() {
                return Ok(None);
            }
        }
        block += 1;
    };
    if let Some((_, job)) = previous {
        if jobs.send(job).is_err() {
            return Ok(None);
        }
    }
    Ok(length)
}

/// Take the finished blocks, which come numbered in any order, in stream
/// order: add them to `tally`, post-process them and hand them to a thread
/// for each of `sinks`, which writes the channels listed for it. Returns the
/// sinks, the peak level of each channel, the frames written and the tally.
fn write_blocks<'a>(
    blocks: Receiver<(u64, Finished)>,
    mut post: PostProcessor,
    mut tally: Tally<'a>,
    sinks: Vec<Sink>,
    channel_lists: &[Vec<usize>],
) -> Result<(Vec<Sink>, [f32; 2], u64, Tally<'a>)> {
    std::thread::scope(|scope| {
        let (outputs, writers): (Vec<_>, Vec<_>) = sinks
            .into_iter()
            .zip(channel_lists)
            .map(|(sink, channels)| {
                let (audio_tx, audio_rx) = sync_channel::<Arc<[Vec<f32>; 2]>>(SINK_BLOCKS);
                (audio_tx, scope.spawn(move || write_sink(sink, channels, audio_rx)))
            })
            .unzip();
        let mut peaks = [0.0f32; 2];
        let mut frames = 0u64;
        let mut waiting = BTreeMap::new();
        let mut next = 0u64;
        'stream: for (index, block) in blocks {
            waiting.insert(index, block);
            while let Some(block) = waiting.remove(&next) {
                next += 1;
                tally.add(&block);
                let [mut left, mut right] = block.audio;
                let block_peaks = post.process(&mut left, &mut right);
                peaks = [peaks[0].max(block_peaks[0]), peaks[1].max(block_peaks[1])];
                frames += left.len() as u64;
                let audio = Arc::new([left, right]);
                // A sink stops only on an error, which its thread returns.
                if outputs.iter().any(|output| output.send(Arc::clone(&audio)).is_err()) {
                    break 'stream;
                }
            }
        }
        drop(outputs);
        let sinks = writers
            .into_iter()
            .map(|writer| writer.join().expect("an audio sink does not panic"))
            .collect::<Result<Vec<_>>>()?;
        Ok((sinks, peaks, frames, tally))
    })
}

/// Write the blocks `audio` brings to `sink`, with the channels `channels`
/// lists interleaved. Returns the sink.
fn write_sink(mut sink: Sink, channels: &[usize], audio: Receiver<Arc<[Vec<f32>; 2]>>) -> Result<Sink> {
    let mut interleaved = Vec::new();
    for block in audio {
        interleaved.clear();
        for frame in 0..block[0].len() {
            interleaved.extend(channels.iter().map(|&channel| block[channel][frame]));
        }
        match &mut sink {
            Sink::Audio(writer) => writer.write(&interleaved)?,
            Sink::Pending(file) => {
                let bytes: Vec<u8> = interleaved.iter().flat_map(|sample| sample.to_le_bytes()).collect();
                file.write_all(&bytes).context("failed to write the temporary audio file")?;
            }
        }
    }
    Ok(sink)
}

/// Write the audio waiting in `target`'s temporary file to `file`, its final
/// file, scaled by `gain`.
fn normalize(target: &Target, file: File, gain: f32, rate: u32) -> Result<()> {
    let pending = target.pending_path();
    let mut input = BufReader::with_capacity(
        1 << 20,
        File::open(&pending).with_context(|| format!("failed to open temporary file {}", pending.display()))?,
    );
    let mut writer = audio_out::create(file, target.format, target.channels.len() as u16, rate, true)?;
    let mut bytes = vec![0u8; 1 << 20];
    let mut samples = Vec::with_capacity(bytes.len() / 4);
    loop {
        let mut filled = 0;
        while filled < bytes.len() {
            let read = input
                .read(&mut bytes[filled..])
                .context("failed to read the temporary audio file")?;
            if read == 0 {
                break;
            }
            filled += read;
        }
        if filled == 0 {
            break;
        }
        samples.clear();
        samples.extend(
            bytes[..filled]
                .chunks_exact(4)
                .map(|word| f32::from_le_bytes([word[0], word[1], word[2], word[3]]) * gain),
        );
        writer.write(&samples)?;
    }
    writer.finish()
}
