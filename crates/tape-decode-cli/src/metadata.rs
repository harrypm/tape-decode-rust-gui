//! TBC sidecar metadata: the structures serialized into the `.tbc.json`
//! document and the conversion from a decoder's per-run metadata.

use serde::{Deserialize, Serialize};
use tape_decode::{ColorSystem, DecoderMetadata, FieldInfoEntry, LineSystem, SysParams};

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct TbcMetadata {
    pcm_audio_parameters: PcmAudioParameters,
    video_parameters: VideoParameters,
}

/// Full metadata, including the per-field array, as read back from a sidecar.
#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct TbcMetadataFull {
    pub(crate) fields: Vec<FieldInfoEntry>,
    pub(crate) pcm_audio_parameters: PcmAudioParameters,
    pub(crate) video_parameters: VideoParameters,
}

#[derive(Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct PcmAudioParameters {
    pub(crate) bits: usize,
    pub(crate) is_little_endian: bool,
    pub(crate) is_signed: bool,
    pub(crate) sample_rate: usize,
}

#[derive(Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct VideoParameters {
    pub(crate) number_of_sequential_fields: usize,
    pub(crate) os_info: String,
    pub(crate) git_branch: String,
    #[serde(default)]
    pub(crate) git_commit: String,
    #[serde(default, rename = "gitRelease")]
    pub(crate) git_release: String,
    pub(crate) system: String,
    #[serde(default)]
    pub(crate) medium: String,
    pub(crate) field_width: usize,
    pub(crate) sample_rate: f64,
    /// Input RF capture sample rate in Hz; written as `rfSourceSampleRate`.
    /// `#[serde(default)]` so sidecars produced before this field existed still
    /// deserialize (compare treats it as provenance and does not diff it).
    #[serde(default)]
    pub(crate) rf_source_sample_rate: f64,
    pub(crate) black_16b_ire: f64,
    pub(crate) white_16b_ire: f64,
    // Absent from older sidecars.
    #[serde(default)]
    pub(crate) blanking_16b_ire: Option<f64>,
    pub(crate) field_height: usize,
    pub(crate) colour_burst_start: i64,
    pub(crate) colour_burst_end: i64,
    pub(crate) active_video_start: i64,
    pub(crate) active_video_end: i64,
    pub(crate) tape_format: String,
    /// Written only for progressive fields: a reader takes a sidecar without
    /// it, as every older one is, for interlaced video.
    #[serde(default, skip_serializing_if = "ScanType::is_interlaced")]
    pub(crate) scan_type: ScanType,
}

/// How the fields make up the picture: `videoParameters.scanType`.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub(crate) enum ScanType {
    /// Two fields to a frame, a half line apart.
    #[default]
    Interlaced,
    /// Each field a whole picture (240p, 288p).
    Progressive,
}

impl ScanType {
    fn is_interlaced(&self) -> bool {
        *self == Self::Interlaced
    }
}

impl std::fmt::Display for ScanType {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(match self {
            Self::Interlaced => "interlaced",
            Self::Progressive => "progressive",
        })
    }
}

/// Provenance metadata derived from the selected decode profile name, the
/// build's git state, and the RF source sample rate. Threaded through to
/// [`metadata_to_tbc`] so the JSON sidecar carries a clear Medium / Format /
/// System / git chain plus `rfSourceSampleRate` for post audio alignment.
#[derive(Clone)]
pub(crate) struct MetadataContext {
    pub(crate) medium: String,
    pub(crate) format: String,
    pub(crate) system: String,
    pub(crate) git_branch: String,
    pub(crate) git_commit: String,
    pub(crate) git_release: String,
    /// Input RF capture sample rate in Hz (from `--frequency`), written to the
    /// sidecar as `videoParameters.rfSourceSampleRate`.
    pub(crate) rf_source_sample_rate_hz: f64,
    pub(crate) scan_type: ScanType,
}

/// Suffixes that may trail a profile name and are not part of the format:
/// recording speeds and the progressive variants (e.g. `SECAM_VHS_LP` ->
/// system "SECAM", format "VHS"; `NTSC_CVBS_240P` -> "NTSC", "CVBS").
const PROFILE_VARIANT_SUFFIXES: &[&str] = &["EP", "LP", "VP", "240P", "288P"];

/// Parse a profile name of the form `<SYSTEM>_<FORMAT>[_<VARIANT>]` into its
/// `(system, format)` pair. The trailing segment is dropped only when it is a
/// recording speed or progressive variant, so `NTSC_BETAMAX_HIFI` keeps
/// `BETAMAX_HIFI` as the format. A bare name with no `_` yields `(name, "")`.
pub(crate) fn parse_profile_flags(name: &str) -> (&str, &str) {
    let name = name.trim();
    let (system, rest) = match name.split_once('_') {
        Some((s, r)) => (s, r),
        None => (name, ""),
    };
    let format = match rest.rsplit_once('_') {
        Some((head, last)) if PROFILE_VARIANT_SUFFIXES.iter().any(|s| *s == last) => head,
        _ => rest,
    };
    (system, format)
}

/// The system name of a profile's line standard, colour system and
/// subcarrier, in the spelling profile names use (`PAL`, `NTSC`, `MPAL`,
/// `PAL60`, `NTSC443`, `SECAM`, `405`, `819`). Monochrome profiles take their
/// line standard's usual system.
pub(crate) fn system_name(sys_params: &SysParams) -> &'static str {
    let on_443 = sys_params.is_525_line_443();
    match (sys_params.frame_lines, sys_params.color_system) {
        (LineSystem::Line405, _) => "405",
        (LineSystem::Line819, _) => "819",
        (LineSystem::Line525, ColorSystem::Pal) if on_443 => "PAL60",
        (LineSystem::Line525, ColorSystem::Pal) => "MPAL",
        (LineSystem::Line525, ColorSystem::Ntsc) if on_443 => "NTSC443",
        (LineSystem::Line525, _) => "NTSC",
        (LineSystem::Line625, ColorSystem::Secam) => "SECAM",
        (LineSystem::Line625, _) => "PAL",
    }
}

impl MetadataContext {
    /// Build the metadata context from the selected profile name, the
    /// profile's system and the RF source sample rate. A named profile gives
    /// its system and format; a `--profile-file` (no name) takes
    /// `profile_system` and the "custom" format. The medium is the tape of an
    /// FM recording or, for a `baseband` profile, the composite video signal
    /// itself. A `progressive` profile's fields are each a whole picture.
    /// `rf_source_sample_rate_hz` is the input RF capture rate in Hz (e.g.
    /// 40 MHz -> 40_000_000.0).
    pub(crate) fn new(
        name: Option<&str>,
        profile_system: &str,
        baseband: bool,
        progressive: bool,
        rf_source_sample_rate_hz: f64,
    ) -> Self {
        let (system, format) = match name {
            Some(n) if !n.trim().is_empty() => parse_profile_flags(n),
            _ => (profile_system, "custom"),
        };
        Self {
            medium: if baseband { "CVBS" } else { "TAPE" }.to_string(),
            format: format.to_string(),
            system: system.to_string(),
            // Injected at build time by crates/tape-decode-cli/build.rs.
            git_branch: option_env!("GIT_BRANCH").unwrap_or("UNKNOWN").to_string(),
            git_commit: option_env!("GIT_COMMIT").unwrap_or("UNKNOWN").to_string(),
            git_release: option_env!("GIT_RELEASE").unwrap_or("UNKNOWN").to_string(),
            rf_source_sample_rate_hz,
            scan_type: if progressive {
                ScanType::Progressive
            } else {
                ScanType::Interlaced
            },
        }
    }
}

pub(crate) fn metadata_to_tbc(
    metadata: &DecoderMetadata,
    field_count: usize,
    ctx: &MetadataContext,
) -> TbcMetadata {
    TbcMetadata {
        pcm_audio_parameters: PcmAudioParameters {
            bits: 16,
            is_little_endian: true,
            is_signed: true,
            sample_rate: 0,
        },
        video_parameters: VideoParameters {
            number_of_sequential_fields: field_count,
            os_info: String::new(),
            // The JSON `system` / `tapeFormat` / `medium` come from the profile
            // name (the user's "profile list info"), not from DecoderMetadata,
            // so the sidecar records the format the user actually selected.
            git_branch: ctx.git_branch.clone(),
            git_commit: ctx.git_commit.clone(),
            git_release: ctx.git_release.clone(),
            system: ctx.system.clone(),
            medium: ctx.medium.clone(),
            field_width: metadata.field_width,
            sample_rate: metadata.sample_rate,
            rf_source_sample_rate: ctx.rf_source_sample_rate_hz,
            black_16b_ire: metadata.black_16b_ire,
            white_16b_ire: metadata.white_16b_ire,
            blanking_16b_ire: Some(metadata.blanking_16b_ire),
            field_height: metadata.field_height,
            colour_burst_start: metadata.colour_burst_start,
            colour_burst_end: metadata.colour_burst_end,
            active_video_start: metadata.active_video_start,
            active_video_end: metadata.active_video_end,
            tape_format: ctx.format.clone(),
            scan_type: ctx.scan_type,
        },
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn dummy_decoder_metadata() -> DecoderMetadata {
        DecoderMetadata {
            system: "PAL",
            field_width: 1135,
            sample_rate: 17_734_475.0,
            black_16b_ire: 1024.0,
            white_16b_ire: 1024.0,
            blanking_16b_ire: 1024.0,
            field_height: 313,
            colour_burst_start: 0,
            colour_burst_end: 0,
            active_video_start: 0,
            active_video_end: 0,
        }
    }

    #[test]
    fn parse_profile_flags_covers_systems_and_speeds() {
        assert_eq!(parse_profile_flags("NTSC_VHS"), ("NTSC", "VHS"));
        assert_eq!(parse_profile_flags("PAL_VHS"), ("PAL", "VHS"));
        assert_eq!(parse_profile_flags("SECAM_VHS"), ("SECAM", "VHS"));
        assert_eq!(parse_profile_flags("SECAM_VHS_LP"), ("SECAM", "VHS"));
        assert_eq!(parse_profile_flags("MESECAM_VHS_EP"), ("MESECAM", "VHS"));
        assert_eq!(parse_profile_flags("405_BETAMAX"), ("405", "BETAMAX"));
        assert_eq!(parse_profile_flags("819_QUADRUPLEX"), ("819", "QUADRUPLEX"));
        assert_eq!(parse_profile_flags("MPAL_VHS"), ("MPAL", "VHS"));
        assert_eq!(parse_profile_flags("NLINHA_VHS"), ("NLINHA", "VHS"));
        // HIFI / HI are part of the format, not speed suffixes.
        assert_eq!(parse_profile_flags("NTSC_BETAMAX_HIFI"), ("NTSC", "BETAMAX_HIFI"));
        assert_eq!(parse_profile_flags("PAL_UMATIC_HI"), ("PAL", "UMATIC_HI"));
        // The progressive variants leave the format alone; scanType carries them.
        assert_eq!(parse_profile_flags("NTSC_CVBS_240P"), ("NTSC", "CVBS"));
        assert_eq!(parse_profile_flags("SECAM_CVBS_288P"), ("SECAM", "CVBS"));
        // The 525-line systems on a 4.43 MHz subcarrier.
        assert_eq!(parse_profile_flags("PAL60_CVBS"), ("PAL60", "CVBS"));
        assert_eq!(parse_profile_flags("NTSC443_CVBS_240P"), ("NTSC443", "CVBS"));
    }

    #[test]
    fn system_name_tells_the_443_systems_from_system_m() {
        // A profile file's system comes from its parameters: the subcarrier
        // tells PAL60 from PAL-M and NTSC 4.43 from NTSC.
        for (profile, system) in [
            ("NTSC_CVBS", "NTSC"),
            ("NTSC443_CVBS", "NTSC443"),
            ("MPAL_CVBS", "MPAL"),
            ("PAL60_CVBS_240P", "PAL60"),
            ("PAL_CVBS", "PAL"),
            ("SECAM_CVBS", "SECAM"),
            ("NTSC_VHS", "NTSC"),
        ] {
            let value = crate::profiles::flatten_profile(Some(profile), None).expect("embedded profile");
            let decode_profile =
                crate::profiles::deserialize_profile(value, profile).expect("valid profile");
            assert_eq!(system_name(&decode_profile.sys_params), system, "{profile}");
        }
    }

    #[test]
    fn progressive_profile_writes_scan_type() {
        let dm = dummy_decoder_metadata();
        let ctx = MetadataContext::new(Some("PAL_CVBS_288P"), "PAL", true, true, 28.0 * 1000_000.0);
        let tbc = metadata_to_tbc(&dm, 1, &ctx);
        assert_eq!(tbc.video_parameters.tape_format, "CVBS");
        assert_eq!(tbc.video_parameters.medium, "CVBS");
        let value = serde_json::to_value(&tbc).expect("serialize");
        assert_eq!(value["videoParameters"]["scanType"], "progressive");
        let back: VideoParameters =
            serde_json::from_value(value["videoParameters"].clone()).expect("read back");
        assert_eq!(back.scan_type, ScanType::Progressive);
    }

    #[test]
    fn interlaced_sidecar_has_no_scan_type() {
        // Interlaced sidecars keep their old shape; a reader takes the
        // missing key for interlaced.
        let dm = dummy_decoder_metadata();
        let ctx = MetadataContext::new(Some("PAL_CVBS"), "PAL", true, false, 28.0 * 1000_000.0);
        let value = serde_json::to_value(metadata_to_tbc(&dm, 1, &ctx)).expect("serialize");
        assert!(value["videoParameters"].get("scanType").is_none(), "{value}");
        let back: VideoParameters =
            serde_json::from_value(value["videoParameters"].clone()).expect("read back");
        assert_eq!(back.scan_type, ScanType::Interlaced);
    }

    #[test]
    fn metadata_to_tbc_writes_context_flags() {
        let dm = dummy_decoder_metadata();
        let ctx = MetadataContext::new(Some("SECAM_VHS_LP"), "SECAM", false, false, 40.0 * 1000_000.0);
        let tbc = metadata_to_tbc(&dm, 42, &ctx);
        assert_eq!(tbc.video_parameters.system, "SECAM");
        assert_eq!(tbc.video_parameters.tape_format, "VHS");
        assert_eq!(tbc.video_parameters.medium, "TAPE");
        assert_eq!(tbc.video_parameters.number_of_sequential_fields, 42);
    }

    #[test]
    fn metadata_context_custom_profile_file() {
        let ctx = MetadataContext::new(None, "NTSC", false, false, 40.0 * 1000_000.0);
        assert_eq!(ctx.system, "NTSC");
        assert_eq!(ctx.format, "custom");
        assert_eq!(ctx.medium, "TAPE");
    }

    #[test]
    fn metadata_to_tbc_serializes_camel_case_with_git() {
        let dm = dummy_decoder_metadata();
        let ctx = MetadataContext::new(Some("405_BETAMAX"), "405", false, false, 40.0 * 1000_000.0);
        let tbc = metadata_to_tbc(&dm, 1, &ctx);
        let json = serde_json::to_string(&tbc).expect("serialize");
        // camelCase JSON keys carry the profile-derived flags.
        assert!(json.contains("\"system\":\"405\""), "json: {json}");
        assert!(json.contains("\"tapeFormat\":\"BETAMAX\""), "json: {json}");
        assert!(json.contains("\"medium\":\"TAPE\""), "json: {json}");
        assert!(json.contains("\"gitBranch\":\""), "json: {json}");
        assert!(json.contains("\"gitCommit\":\""), "json: {json}");
        assert!(json.contains("\"gitRelease\":\""), "json: {json}");
        // Built inside a git checkout, so build.rs injected real (non-UNKNOWN) values.
        assert_ne!(ctx.git_branch, "UNKNOWN", "git branch not injected by build.rs");
        assert_ne!(ctx.git_commit, "UNKNOWN", "git commit not injected by build.rs");
        assert_ne!(ctx.git_release, "UNKNOWN", "git release not injected by build.rs");
        assert_ne!(ctx.git_release, "", "git release is empty");
    }

    #[test]
    fn metadata_to_tbc_writes_rf_source_sample_rate_in_hz() {
        let dm = dummy_decoder_metadata();
        // A 40 MHz RF capture is recorded in Hz, matching videoParameters.sampleRate's unit.
        let ctx = MetadataContext::new(Some("PAL_VHS"), "PAL", false, false, 40.0 * 1000_000.0);
        let tbc = metadata_to_tbc(&dm, 1, &ctx);
        assert_eq!(tbc.video_parameters.rf_source_sample_rate, 40_000_000.0);
        let json = serde_json::to_string(&tbc).expect("serialize");
        let value: serde_json::Value = serde_json::from_str(&json).expect("parse");
        let rf = value["videoParameters"]["rfSourceSampleRate"]
            .as_f64()
            .expect("rfSourceSampleRate number");
        assert!(
            (rf - 40_000_000.0).abs() < 1e-6,
            "rfSourceSampleRate was {rf}, expected 40000000.0; json: {json}"
        );
    }
}
