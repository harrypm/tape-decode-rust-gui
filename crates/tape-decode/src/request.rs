use anyhow::{bail, Error, Result};
use serde::Deserialize;

use crate::decode::SECAM_BLOCK_CENTRE;

/// Shelving filter orientation used by custom profile filters and [`crate::spec::gen_shelf`].
#[derive(Clone, Copy, Debug, Deserialize)]
pub enum ShelfKind {
    Low,
    High,
}

/// How to react when two consecutive fields share the same field order.
#[derive(Clone, Copy, Debug, Eq, PartialEq, Deserialize)]
pub enum FieldOrderAction {
    Detect,
    Duplicate,
    Drop,
    None,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct DecodeOptions {
    /// Refine hsync from the color burst phase.
    pub burst_hsync: bool,
    pub cafc: bool,
    pub chroma_afc_fine_tune_fh_ratio: f64,
    pub fallback_vsync: bool,
    pub field_order_action: FieldOrderAction,
    pub fm_audio_notch: f64,
    /// Measure the 0-IRE level from each field's back porch and use it as
    /// ire0 for the output mapping. Needed where a format's nominal FM levels
    /// do not match the machine that recorded the tape (e.g. Quadruplex
    /// highband against the inherited Type C geometry).
    pub ire0_adjust: bool,
    /// Fraction by which the metadata's black level is lowered and its
    /// white level raised, the headroom a tape's levels need.
    pub level_adjust: f32,
    /// Refine each line start from the rising edge of its sync pulse as
    /// well as the falling one.
    pub right_hsync: bool,
    pub use_fsc_notch_filter: bool,
}

impl Default for DecodeOptions {
    fn default() -> Self {
        Self {
            burst_hsync: true,
            cafc: false,
            chroma_afc_fine_tune_fh_ratio: 0.25,
            fallback_vsync: false,
            field_order_action: FieldOrderAction::Detect,
            fm_audio_notch: 0.0,
            ire0_adjust: false,
            level_adjust: 0.1,
            right_hsync: true,
            use_fsc_notch_filter: false,
        }
    }
}

/// Interpolation used by the wow level adjustment, mapped to a spline degree.
#[derive(Clone, Copy, Debug, Eq, PartialEq, Deserialize)]
pub enum WowInterpolation {
    Linear,
    Quadratic,
    Cubic,
}

impl WowInterpolation {
    pub fn spline_degree(self) -> usize {
        match self {
            WowInterpolation::Linear => 1,
            WowInterpolation::Quadratic => 2,
            WowInterpolation::Cubic => 3,
        }
    }
}

/// Per-field level corrections measured on the TBC output.
#[derive(Clone, Copy, Debug, Default, Eq, PartialEq, Deserialize)]
#[serde(default)]
pub struct Ire0Adjust {
    /// Take ire0 from the back porch level.
    pub backporch: bool,
    /// Scale hz_ire from the distance between the sync tip and ire0.
    pub hsync: bool,
}

/// Gain of the line clamp's output mapping.
#[derive(Clone, Copy, Debug, Deserialize)]
pub struct ClampAgc {
    /// Factor on the gain's IRE scale: above 1 lowers the white level.
    pub gain_factor: f32,
    /// Sync tip to blanking distance as a fraction of the input's full
    /// scale, in place of the one measured on each field.
    pub sync_depth: Option<f32>,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct DecodeProfile {
    pub sys_params: SysParams,
    pub decoder_params: DecoderParams,
    #[serde(default)]
    pub decode_options: DecodeOptions,
}

/// Scanning standard, defined purely by line count. Luma decoding depends only
/// on this.
#[derive(Clone, Copy, PartialEq, Eq, Debug, Deserialize)]
#[serde(try_from = "usize")]
pub enum LineSystem {
    Line405 = 405,
    Line819 = 819,
    Line525 = 525,
    Line625 = 625,
}

impl TryFrom<usize> for LineSystem {
    type Error = Error;

    fn try_from(frame_lines: usize) -> Result<Self> {
        match frame_lines {
            405 => Ok(LineSystem::Line405),
            819 => Ok(LineSystem::Line819),
            525 => Ok(LineSystem::Line525),
            625 => Ok(LineSystem::Line625),
            other => bail!("unsupported line count: {other}"),
        }
    }
}

impl LineSystem {
    /// Number of lines per frame, i.e. the variant's discriminant value.
    pub fn line_count(self) -> usize {
        self as usize
    }
}

/// Colour encoding standard configured by resolved system parameters. Profiles
/// with no chroma processing use [`ColorSystem::Monochrome`].
#[derive(Clone, Copy, PartialEq, Eq, Debug, Deserialize)]
pub enum ColorSystem {
    #[serde(rename = "NTSC")]
    Ntsc,
    #[serde(rename = "PAL")]
    Pal,
    #[serde(rename = "SECAM")]
    Secam,
    Monochrome,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SysParams {
    pub color_system: ColorSystem,
    pub fsc_mhz: f64,
    pub frame_lines: LineSystem,
    pub field_lines: [i64; 2],
    /// The fields are not interlaced (240p, 288p): each opens on a first
    /// field's vertical interval, or one of the shapes a progressive source
    /// gives it, and runs a whole number of lines, the shorter field's or
    /// a line or two more.
    #[serde(default)]
    pub progressive: bool,
    pub line_period: f64,
    pub active_video_us: [f64; 2],
    pub fps: f64,
    pub ire0: f32,
    pub hz_ire: f32,
    pub vsync_ire: f32,
    pub color_burst_us: [f64; 2],
    pub blacksnr_slice: [usize; 3],

    pub num_pulses: usize,
    pub hsync_pulse_us: f64,
    pub eq_pulse_us: f64,
    pub vsync_pulse_us: f64,
    pub output_zero: i64,
    pub outlinelen: usize,
    pub ld_vits_whitelocs: Vec<[usize; 3]>,
    pub burst_abs_ref: Option<f32>,
    pub nonlinear_deviation: Option<f32>,
}

impl SysParams {
    /// A 525-line system carrying its colour on the 625-line systems' 4.43
    /// MHz subcarrier (PAL60, NTSC 4.43) instead of System M's 3.58 MHz one.
    pub fn is_525_line_443(&self) -> bool {
        self.frame_lines == LineSystem::Line525 && self.fsc_mhz > 4.0
    }
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct DecoderParams {
    /// The capture is the composite video signal itself (CVBS) rather than
    /// an FM carrier: its samples are levelled in place of demodulated.
    #[serde(default)]
    pub baseband: bool,
    pub video_bpf: Option<VideoBpf>,
    pub video_lpf_freq: f64,
    pub video_lpf_order: usize,

    pub deemph: Option<DeemphasisParams>,
    pub nonlinear: NonlinearParams,
    pub video_lpf_extra: f64,
    pub video_lpf_extra_order: usize,
    pub video_hpf_extra: f64,
    pub video_hpf_extra_order: usize,
    pub video_lpf_supergauss: bool,
    pub video_custom_luma_filters: Option<Vec<VideoLumaFilter>>,
    pub video_rf_peak: Option<RfPeaking>,
    pub video_eq: Option<VideoEqParams>,
    /// Force color system to [`ColorSystem::Monochrome`] to prevent processing.
    #[serde(default)]
    pub is_composite_color: bool,
    pub color_under_carrier: f64,
    /// When set, the color-under chroma is run through the deemphasis filter
    /// during upconversion. Has no effect on monochrome profiles.
    #[serde(default)]
    pub chroma_deemphasis_enabled: bool,
    pub chroma_bpf_upper: f64,
    pub chroma_bpf_order: usize,
    pub chroma_bpf_lower: f64,
    /// Explicit colour-under conversion LO in Hz (ME-SECAM). The chroma is
    /// then upconverted against it, referenced to the true TBC output rate,
    /// instead of against fsc plus the colour-under carrier, which only
    /// centres the band-pass.
    #[serde(default)]
    pub chroma_conversion_lo: Option<f64>,
    /// Carrier restore multiplier (SECAM method 1, recorded through a
    /// divide-by-4 counter): the chroma block is restored by multiplying the
    /// colour-under carrier phase by this instead of mixing against a
    /// heterodyne, and lands at `color_under_carrier` times it.
    #[serde(default)]
    pub chroma_carrier_mult: Option<u32>,
    pub chroma_rotation: Option<[i64; 2]>,
    pub chroma_audio_notch_freq: f64,
    pub chroma_offset: f64,
    pub fm_audio_channels: Option<FmAudioChannels>,
    pub boost_bpf: Option<BoostBpf>,
    pub boost_ramp: Option<BoostRampFilter>,
}

impl DecoderParams {
    /// Direct-composite SECAM (Type C / Quadruplex): SECAM colour system, no
    /// carrier multiplication, and the declared chroma carrier at the SECAM
    /// block centre - the demodulated composite carries the chroma block, so
    /// the format is CVBS. Colour-under SECAM variants are NOT direct:
    /// MESECAM transposes the block to the VHS colour-under carrier
    /// (`color_under_carrier` far below the block centre), and SECAM method 1
    /// records through a divide-by-4 counter (`chroma_carrier_mult`).
    pub fn is_secam_direct(&self, color_system: ColorSystem) -> bool {
        color_system == ColorSystem::Secam
            && self.chroma_carrier_mult.is_none()
            && (self.color_under_carrier - SECAM_BLOCK_CENTRE).abs() < 1.0e3
    }
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct VideoEqBand {
    pub corner: f64,
    pub transition: f64,
    pub order_limit: usize,
}
#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct VideoEqParams {
    pub loband: VideoEqBand,
}
#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FmAudioChannels {
    pub channel_0_freq: f64,
    pub channel_1_freq: f64,
    /// Carriers of the second head, for formats that record each channel on
    /// a different carrier per head (Beta Hi-Fi).
    #[serde(default)]
    pub channel_2_freq: Option<f64>,
    #[serde(default)]
    pub channel_3_freq: Option<f64>,
    /// Standard the audio on the carriers is recorded to, for the formats
    /// whose FM audio can be decoded.
    #[serde(default)]
    pub system: Option<FmAudioSystem>,
}

/// Standard of the FM audio recorded by the video heads: its deviation,
/// emphasis and noise reduction.
#[derive(Clone, Copy, Debug, Eq, PartialEq, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum FmAudioSystem {
    /// VHS HiFi (IEC 60774-2): left and right carriers.
    VhsHifi,
    /// Video8 and Hi8 AFM (IEC 60843-1): a main carrier, and a sub carrier
    /// holding the stereo difference.
    Video8Afm,
    /// Beta HiFi (NTSC Betamax and SuperBeta): left and right carriers, a
    /// pair of them per head.
    BetaHifi,
}

impl FmAudioSystem {
    /// Peak deviation of each carrier, in Hz.
    pub fn deviations(self) -> [f64; 2] {
        match self {
            FmAudioSystem::VhsHifi | FmAudioSystem::BetaHifi => [150e3, 150e3],
            FmAudioSystem::Video8Afm => [100e3, 50e3],
        }
    }

    /// Distance, in Hz, from each carrier to the stop-band edges of the
    /// band-pass that separates it.
    pub fn band_half_widths(self) -> [f64; 2] {
        match self {
            FmAudioSystem::VhsHifi => [371_506.25, 371_506.25],
            FmAudioSystem::Video8Afm => [240e3, 75e3],
            FmAudioSystem::BetaHifi => [196e3, 196e3],
        }
    }

    /// Whether the carriers hold a left and a right channel, so that either
    /// can stand in for the other where one is lost. A sum and a difference
    /// cannot.
    pub fn left_right_carriers(self) -> bool {
        match self {
            FmAudioSystem::VhsHifi | FmAudioSystem::BetaHifi => true,
            FmAudioSystem::Video8Afm => false,
        }
    }

    /// Whether each head records the channels on carriers of its own, so
    /// that a channel's audio alternates between two carriers with the
    /// heads.
    pub fn carriers_per_head(self) -> bool {
        self == FmAudioSystem::BetaHifi
    }
}

impl FmAudioChannels {
    /// Every carrier with the parameter name it came from.
    pub fn carriers(&self) -> impl Iterator<Item = (&'static str, f64)> {
        [
            ("fm_audio_channels.channel_0_freq", Some(self.channel_0_freq)),
            ("fm_audio_channels.channel_1_freq", Some(self.channel_1_freq)),
            ("fm_audio_channels.channel_2_freq", self.channel_2_freq),
            ("fm_audio_channels.channel_3_freq", self.channel_3_freq),
        ]
        .into_iter()
        .filter_map(|(name, freq)| freq.map(|freq| (name, freq)))
    }
}
#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RfPeaking {
    pub freq: f64,
    pub gain: f64,
    pub bandwidth: f64,
}
#[derive(Clone, Debug, Deserialize)]
pub struct NotchFilter {
    pub freq: f64,
    pub q: f64,
}
#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BoostRampFilter {
    pub rf_linear_0: f64,
    pub rf_linear_20: f64,
    pub start_freq: f64,
}
#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct VideoBpf {
    pub low: f64,
    pub high: f64,
    pub order: usize,
}
#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BoostBpf {
    pub low: f64,
    pub high: f64,
    pub mult: f64,
}
#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct DeemphasisParams {
    pub mid: f64,
    pub gain: f64,
    pub q: f64,
}
#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LogisticParams {
    pub mid: f32,
    pub rate: f32,
}
#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct NonlinearParams {
    pub highpass_freq: f64,
    pub highpass_limit_h: f32,
    pub highpass_limit_l: f32,
    pub exp_scaling: f32,
    pub scaling_1: Option<f32>,
    pub scaling_2: Option<f32>,
    pub logistic: Option<LogisticParams>,
    pub static_factor: Option<f32>,
    pub bandpass_upper: Option<f64>,
    pub bandpass_order: usize,
    pub amp_lpf_freq: f64,
    pub use_sub_deemphasis: bool,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(tag = "kind", deny_unknown_fields)]
pub enum VideoLumaFilter {
    /// Analog transfer function of first-order real zeros and poles given as
    /// time constants in seconds: H(s) = prod(1 + s tz) / prod(1 + s tp).
    Analog {
        zeros_tau: Vec<f64>,
        poles_tau: Vec<f64>,
    },
    Shelf {
        shelf_kind: ShelfKind,
        gain: f64,
        midfreq: f64,
        q: f64,
    },
}

#[derive(Clone, Debug, Deserialize)]
pub struct DecodeRequest {
    pub inputfreq: f64,

    // RF options. Fields that the DecoderSpec constructor copies through
    // unchanged carry the DecoderSpec member name.
    pub chroma_trap: bool,
    /// Video EQ sharpening amount from 0 to 100; 0 disables it.
    pub sharpness: u32,
    pub notch: Option<NotchFilter>,
    pub dod_threshold_p: f32,
    pub dod_threshold_a: Option<f32>,
    pub dod_hysteresis: f32,
    pub track_phase: Option<i64>,
    pub high_boost: Option<f64>,
    pub video_disable_diff_demod: bool,
    pub fm_audio_notch: f64,
    pub disable_comb: bool,
    pub skip_chroma: bool,
    pub video_nldeemp_enabled: bool,
    pub subdeemp: bool,
    pub y_comb: f32,
    pub cafc: bool,
    pub rf_disable_right_hsync: bool,
    pub fallback_vsync: bool,
    pub rf_relaxed_line0: bool,
    pub rf_field_order_confidence: i64,
    pub rf_saved_levels: bool,
    pub rf_skip_hsync_refine: bool,
    pub rf_export_raw_tbc: bool,
    pub rf_ire0_adjust: Ire0Adjust,
    /// Take a baseband capture's levels as recorded, at the profile's
    /// nominal ones, instead of measuring them on each field's sync.
    pub baseband_fixed_levels: bool,
    /// The gain of a baseband capture's line clamp, when it is asked for by
    /// name or its gain is set. Without it a baseband capture is clamped at
    /// the gain measured on each field, unless its levels are fixed
    /// (`baseband_fixed_levels`) or the clamp is turned off (`no_clamp_agc`).
    pub clamp_agc: Option<ClampAgc>,
    /// Leave a baseband capture's lines as the TBC resampled them, without
    /// the clamp to the blanking level.
    #[serde(default)]
    pub no_clamp_agc: bool,
    pub rf_detect_chroma_track_phase: bool,
    pub rf_enable_color_killer: bool,
    pub rf_disable_burst_hsync: bool,
    pub rf_disable_phase_correction: bool,
    /// Measure the ME-SECAM rest carrier pair to trim the conversion LO.
    pub rf_secam_carrier_servo: bool,
    /// Conversion LO trim in Hz the ME-SECAM servo average starts from.
    pub secam_lo_trim: Option<f64>,
    /// Chroma transient improvement mix; 0 disables it.
    pub cti_mix: f32,
    /// Chroma transient improvement width in subcarrier cycles.
    pub cti_width: u32,

    // Extra options.
    pub wow_level_adjust_smoothing: Option<f32>,
    pub wow_interpolation_method: WowInterpolation,

    pub field_order_action: FieldOrderAction,
    pub level_adjust: f32,
    pub do_dod: bool,
    pub decode_profile: DecodeProfile,
    pub ntscj: bool,
}
