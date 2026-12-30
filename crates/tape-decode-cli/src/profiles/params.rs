//! vhs-decode `--params_file` overrides applied to a flattened profile.
//!
//! The file follows vhs-decode's schema: a `sys_params` and an `rf_params`
//! object whose keys are vhs-decode's flat parameter names, each replacing the
//! selected profile's value. tape-decode groups some of those parameters
//! (`deemph_gain` is `decoder_params.deemph.gain`), so the profile is first
//! viewed under the vhs-decode names, overridden there, and written back.
//! A group that tape-decode holds as optional exists when the parameters that
//! enable it are set: `video_bpf` with `video_bpf_order`, `boost_bpf` with
//! `boost_bpf_mult`, and the others with all of their parameters.
//!
//! As in vhs-decode, a key the group does not have is reported and left
//! unchanged. Keys of vhs-decode features tape-decode does not implement are
//! reported as such.

use std::path::Path;

use anyhow::{bail, Context as _, Result};
use serde_json::{Map, Value};

/// A tape-decode parameter, under the vhs-decode name it is read and written as.
struct Leaf {
    name: &'static str,
    /// Path inside the profile's group, e.g. `["deemph", "gain"]`.
    path: &'static [&'static str],
}

/// An optional tape-decode object built from several vhs-decode parameters.
struct OptionalGroup {
    path: &'static [&'static str],
    /// vhs-decode name -> field of the object.
    fields: &'static [(&'static str, &'static str)],
    /// The parameters that must be set (non-null) for the object to exist.
    enabled_by: &'static [&'static str],
}

const SYS_LEAVES: &[Leaf] = &[
    Leaf { name: "FPS", path: &["fps"] },
    Leaf { name: "activeVideoUS", path: &["active_video_us"] },
    Leaf { name: "colorBurstUS", path: &["color_burst_us"] },
    Leaf { name: "eqPulseUS", path: &["eq_pulse_us"] },
    Leaf { name: "hsyncPulseUS", path: &["hsync_pulse_us"] },
    Leaf { name: "vsyncPulseUS", path: &["vsync_pulse_us"] },
    Leaf { name: "numPulses", path: &["num_pulses"] },
    Leaf { name: "outputZero", path: &["output_zero"] },
    Leaf { name: "LD_VITS_whitelocs", path: &["ld_vits_whitelocs"] },
    Leaf { name: "blacksnr_slice", path: &["blacksnr_slice"] },
    Leaf { name: "burst_abs_ref", path: &["burst_abs_ref"] },
    Leaf { name: "field_lines", path: &["field_lines"] },
    Leaf { name: "frame_lines", path: &["frame_lines"] },
    Leaf { name: "fsc_mhz", path: &["fsc_mhz"] },
    Leaf { name: "hz_ire", path: &["hz_ire"] },
    Leaf { name: "ire0", path: &["ire0"] },
    Leaf { name: "line_period", path: &["line_period"] },
    Leaf { name: "nonlinear_deviation", path: &["nonlinear_deviation"] },
    Leaf { name: "outlinelen", path: &["outlinelen"] },
    Leaf { name: "vsync_ire", path: &["vsync_ire"] },
    // tape-decode's own: vhs-decode takes the colour system from --system.
    Leaf { name: "color_system", path: &["color_system"] },
    // tape-decode's own: 240p and 288p fields.
    Leaf { name: "progressive", path: &["progressive"] },
];

/// vhs-decode `sys_params` that drive features tape-decode does not have.
const SYS_UNSUPPORTED: &[&str] = &[
    "LD_VITS_code_slices",
    "analog_audio",
    "audio_lfreq",
    "audio_rfreq",
    "audio_rfreq_AC3",
    "fieldPhases",
    "firstFieldH",
    "outfreq",
    "outlinelen_pilot",
    "pilot_mhz",
];

const RF_LEAVES: &[Leaf] = &[
    Leaf { name: "video_lpf_freq", path: &["video_lpf_freq"] },
    Leaf { name: "video_lpf_order", path: &["video_lpf_order"] },
    Leaf { name: "video_lpf_extra", path: &["video_lpf_extra"] },
    Leaf { name: "video_lpf_extra_order", path: &["video_lpf_extra_order"] },
    Leaf { name: "video_hpf_extra", path: &["video_hpf_extra"] },
    Leaf { name: "video_hpf_extra_order", path: &["video_hpf_extra_order"] },
    Leaf { name: "video_lpf_supergauss", path: &["video_lpf_supergauss"] },
    Leaf { name: "color_under_carrier", path: &["color_under_carrier"] },
    Leaf { name: "chroma_bpf_upper", path: &["chroma_bpf_upper"] },
    Leaf { name: "chroma_bpf_lower", path: &["chroma_bpf_lower"] },
    Leaf { name: "chroma_bpf_order", path: &["chroma_bpf_order"] },
    Leaf { name: "chroma_conversion_lo", path: &["chroma_conversion_lo"] },
    Leaf { name: "chroma_carrier_mult", path: &["chroma_carrier_mult"] },
    Leaf { name: "chroma_rotation", path: &["chroma_rotation"] },
    Leaf { name: "chroma_audio_notch_freq", path: &["chroma_audio_notch_freq"] },
    Leaf { name: "nonlinear_highpass_freq", path: &["nonlinear", "highpass_freq"] },
    Leaf { name: "nonlinear_highpass_limit_h", path: &["nonlinear", "highpass_limit_h"] },
    Leaf { name: "nonlinear_highpass_limit_l", path: &["nonlinear", "highpass_limit_l"] },
    Leaf { name: "nonlinear_exp_scaling", path: &["nonlinear", "exp_scaling"] },
    Leaf { name: "nonlinear_scaling_1", path: &["nonlinear", "scaling_1"] },
    Leaf { name: "nonlinear_scaling_2", path: &["nonlinear", "scaling_2"] },
    Leaf { name: "nonlinear_static_factor", path: &["nonlinear", "static_factor"] },
    Leaf { name: "nonlinear_bandpass_upper", path: &["nonlinear", "bandpass_upper"] },
    Leaf { name: "nonlinear_amp_lpf_freq", path: &["nonlinear", "amp_lpf_freq"] },
    Leaf { name: "use_sub_deemphasis", path: &["nonlinear", "use_sub_deemphasis"] },
    // tape-decode's own parameters, named in the same style.
    Leaf { name: "nonlinear_bandpass_order", path: &["nonlinear", "bandpass_order"] },
    Leaf { name: "chroma_offset", path: &["chroma_offset"] },
    Leaf { name: "chroma_deemphasis_enabled", path: &["chroma_deemphasis_enabled"] },
    Leaf { name: "is_composite_color", path: &["is_composite_color"] },
    Leaf { name: "baseband", path: &["baseband"] },
];

const RF_GROUPS: &[OptionalGroup] = &[
    OptionalGroup {
        path: &["video_bpf"],
        fields: &[("video_bpf_low", "low"), ("video_bpf_high", "high"), ("video_bpf_order", "order")],
        enabled_by: &["video_bpf_order", "video_bpf_low", "video_bpf_high"],
    },
    OptionalGroup {
        path: &["boost_bpf"],
        fields: &[("boost_bpf_low", "low"), ("boost_bpf_high", "high"), ("boost_bpf_mult", "mult")],
        enabled_by: &["boost_bpf_mult", "boost_bpf_low", "boost_bpf_high"],
    },
    OptionalGroup {
        path: &["deemph"],
        fields: &[("deemph_mid", "mid"), ("deemph_gain", "gain"), ("deemph_q", "q")],
        enabled_by: &["deemph_mid", "deemph_gain", "deemph_q"],
    },
    OptionalGroup {
        path: &["video_rf_peak"],
        fields: &[
            ("video_rf_peak_freq", "freq"),
            ("video_rf_peak_gain", "gain"),
            ("video_rf_peak_bandwidth", "bandwidth"),
        ],
        enabled_by: &["video_rf_peak_freq", "video_rf_peak_gain", "video_rf_peak_bandwidth"],
    },
    OptionalGroup {
        path: &["fm_audio_channels"],
        fields: &[
            ("fm_audio_channel_0_freq", "channel_0_freq"),
            ("fm_audio_channel_1_freq", "channel_1_freq"),
            // tape-decode's own: the second head's carriers (Beta Hi-Fi).
            ("fm_audio_channel_2_freq", "channel_2_freq"),
            ("fm_audio_channel_3_freq", "channel_3_freq"),
            // tape-decode's own: the standard the audio is recorded to.
            ("fm_audio_system", "system"),
        ],
        enabled_by: &["fm_audio_channel_0_freq", "fm_audio_channel_1_freq"],
    },
    OptionalGroup {
        path: &["boost_ramp"],
        fields: &[
            ("boost_rf_linear_0", "rf_linear_0"),
            ("boost_rf_linear_20", "rf_linear_20"),
            ("start_rf_linear", "start_freq"),
        ],
        enabled_by: &["boost_rf_linear_0", "boost_rf_linear_20", "start_rf_linear"],
    },
    OptionalGroup {
        path: &["nonlinear", "logistic"],
        fields: &[("nonlinear_logistic_mid", "mid"), ("nonlinear_logistic_rate", "rate")],
        enabled_by: &["nonlinear_logistic_mid", "nonlinear_logistic_rate"],
    },
];

/// The custom luma filter list, converted between vhs-decode's
/// `{"type": "analog" | "highshelf" | "lowshelf"}` entries and tape-decode's
/// `{"kind": "Analog" | "Shelf", "shelf_kind": ...}` ones.
const LUMA_FILTERS: &str = "video_custom_luma_filters";

/// The sharpness EQ bands. vhs-decode's bands also carry a `gain` it never
/// reads (its EQ gain comes from `order_limit`), which is dropped.
const VIDEO_EQ: &str = "video_eq";

/// vhs-decode `rf_params` that drive features tape-decode does not have.
const RF_UNSUPPORTED: &[&str] = &[
    "MTF_basemult",
    "MTF_freq",
    "MTF_poledist",
    "audio_filterorder",
    "audio_filterwidth",
    "audio_notchorder",
    "audio_notchwidth",
    "boost_rf_linear_double",
    "deemph_tau",
    "luma_carrier",
    "video_bpf_high_order",
    "video_bpf_low_order",
    "video_bpf_supergauss",
    "video_deemp",
    "video_hpf_freq",
    "video_hpf_order",
];

fn get<'a>(root: &'a Value, path: &[&str]) -> Option<&'a Value> {
    path.iter().try_fold(root, |value, key| value.get(*key))
}

fn set(root: &mut Value, path: &[&str], value: Value) -> Result<()> {
    let (last, parents) = path.split_last().expect("parameter paths are non-empty");
    let mut node = root;
    for key in parents {
        node = node
            .as_object_mut()
            .context("profile parameter group is not an object")?
            .entry(key.to_string())
            .or_insert_with(|| Value::Object(Map::new()));
    }
    node.as_object_mut()
        .context("profile parameter group is not an object")?
        .insert(last.to_string(), value);
    Ok(())
}

fn luma_filters_to_vhs(filters: &Value) -> Result<Value> {
    let Some(list) = filters.as_array() else {
        return Ok(filters.clone());
    };
    let converted = list
        .iter()
        .map(|filter| {
            let mut entry = filter
                .as_object()
                .context("video_custom_luma_filters entries must be objects")?
                .clone();
            let kind = entry.remove("kind").and_then(|k| k.as_str().map(str::to_owned));
            let shelf = entry.remove("shelf_kind").and_then(|k| k.as_str().map(str::to_owned));
            let vhs_type = match (kind.as_deref(), shelf.as_deref()) {
                (Some("Analog"), _) => "analog",
                (Some("Shelf"), Some("High")) => "highshelf",
                (Some("Shelf"), Some("Low")) => "lowshelf",
                other => bail!("unknown luma filter kind {other:?}"),
            };
            entry.insert("type".into(), Value::from(vhs_type));
            Ok(Value::Object(entry))
        })
        .collect::<Result<Vec<_>>>()?;
    Ok(Value::Array(converted))
}

fn video_eq_from_vhs(eq: &Value) -> Value {
    let mut eq = eq.clone();
    if let Some(bands) = eq.as_object_mut() {
        for band in bands.values_mut() {
            if let Some(band) = band.as_object_mut() {
                band.remove("gain");
            }
        }
    }
    eq
}

fn luma_filters_from_vhs(filters: &Value) -> Result<Value> {
    let Some(list) = filters.as_array() else {
        return Ok(filters.clone());
    };
    let converted = list
        .iter()
        .map(|filter| {
            let mut entry = filter
                .as_object()
                .context("video_custom_luma_filters entries must be objects")?
                .clone();
            let vhs_type = entry
                .remove("type")
                .and_then(|t| t.as_str().map(str::to_owned))
                .context("video_custom_luma_filters entries need a \"type\"")?;
            match vhs_type.as_str() {
                "analog" => {
                    entry.insert("kind".into(), Value::from("Analog"));
                }
                "highshelf" | "lowshelf" => {
                    entry.insert("kind".into(), Value::from("Shelf"));
                    let shelf = if vhs_type == "highshelf" { "High" } else { "Low" };
                    entry.insert("shelf_kind".into(), Value::from(shelf));
                }
                other => bail!("unknown video_custom_luma_filters type {other:?}"),
            }
            Ok(Value::Object(entry))
        })
        .collect::<Result<Vec<_>>>()?;
    Ok(Value::Array(converted))
}

/// The profile's `sys_params` under vhs-decode names.
fn sys_view(sys: &Value) -> Map<String, Value> {
    SYS_LEAVES
        .iter()
        .map(|leaf| (leaf.name.to_string(), get(sys, leaf.path).cloned().unwrap_or(Value::Null)))
        .collect()
}

/// The profile's `decoder_params` under vhs-decode names.
fn rf_view(decoder: &Value) -> Result<Map<String, Value>> {
    let mut view: Map<String, Value> = RF_LEAVES
        .iter()
        .map(|leaf| (leaf.name.to_string(), get(decoder, leaf.path).cloned().unwrap_or(Value::Null)))
        .collect();
    for group in RF_GROUPS {
        let object = get(decoder, group.path);
        for (name, field) in group.fields {
            let value = object.and_then(|o| o.get(*field)).cloned().unwrap_or(Value::Null);
            view.insert(name.to_string(), value);
        }
    }
    view.insert(VIDEO_EQ.to_string(), decoder.get(VIDEO_EQ).cloned().unwrap_or(Value::Null));
    let filters = decoder.get(LUMA_FILTERS).cloned().unwrap_or(Value::Null);
    view.insert(LUMA_FILTERS.to_string(), luma_filters_to_vhs(&filters)?);
    Ok(view)
}

fn is_given(given: &[String], name: &str) -> bool {
    given.iter().any(|g| g == name)
}

/// Write the `given` parameters of `view` back into the profile's `sys_params`.
fn write_sys(sys: &mut Value, view: &Map<String, Value>, given: &[String]) -> Result<()> {
    for leaf in SYS_LEAVES.iter().filter(|leaf| is_given(given, leaf.name)) {
        set(sys, leaf.path, view[leaf.name].clone())?;
    }
    Ok(())
}

/// Write the `given` parameters of `view` back into the profile's
/// `decoder_params`, rebuilding each optional group one of them belongs to.
fn write_rf(decoder: &mut Value, view: &Map<String, Value>, given: &[String]) -> Result<()> {
    for leaf in RF_LEAVES.iter().filter(|leaf| is_given(given, leaf.name)) {
        set(decoder, leaf.path, view[leaf.name].clone())?;
    }
    for group in RF_GROUPS {
        let touched: Vec<&str> = group
            .fields
            .iter()
            .map(|(name, _)| *name)
            .filter(|name| is_given(given, name))
            .collect();
        if touched.is_empty() {
            continue;
        }
        let enabled = group.enabled_by.iter().all(|name| !view[*name].is_null());
        let value = if enabled {
            // Members outside `enabled_by` are optional: unset ones are left out.
            let object: Map<String, Value> = group
                .fields
                .iter()
                .filter(|(name, _)| !view[*name].is_null())
                .map(|(name, field)| (field.to_string(), view[*name].clone()))
                .collect();
            Value::Object(object)
        } else {
            if touched.iter().any(|name| !view[*name].is_null()) {
                tracing::warn!(
                    "params file: {} take effect only with {} all set",
                    touched.join(", "),
                    group.enabled_by.join(", ")
                );
            }
            Value::Null
        };
        set(decoder, group.path, value)?;
    }
    if is_given(given, VIDEO_EQ) {
        set(decoder, &[VIDEO_EQ], video_eq_from_vhs(&view[VIDEO_EQ]))?;
    }
    if is_given(given, LUMA_FILTERS) {
        set(decoder, &[LUMA_FILTERS], luma_filters_from_vhs(&view[LUMA_FILTERS])?)?;
    }
    Ok(())
}

/// Override `view` with the file's `group_name` object, returning the keys
/// that were applied.
fn override_group(
    file: &Map<String, Value>,
    group_name: &str,
    view: &mut Map<String, Value>,
    unsupported: &[&str],
) -> Result<Vec<String>> {
    let Some(group) = file.get(group_name) else {
        return Ok(Vec::new());
    };
    let group = group
        .as_object()
        .with_context(|| format!("params file `{group_name}` must be an object"))?;
    let mut changed = Vec::new();
    for (key, value) in group {
        if let Some(slot) = view.get_mut(key) {
            *slot = value.clone();
            changed.push(key.clone());
        } else if unsupported.contains(&key.as_str()) {
            tracing::warn!("params file: {group_name} {key} is not used by tape-decode; not changed");
        } else {
            tracing::warn!("params file: {key} is not in {group_name}; not changed");
        }
    }
    if !changed.is_empty() {
        tracing::info!("params file: changed {} in {group_name}", changed.join(", "));
    }
    Ok(changed)
}

/// Apply a vhs-decode params file's `sys_params` and `rf_params` to a
/// flattened profile.
pub fn apply_params_file(profile: &mut Value, path: &Path) -> Result<()> {
    let data = std::fs::read_to_string(path)
        .with_context(|| format!("failed to read params file {}", path.display()))?;
    let file: Value = serde_json::from_str(&data)
        .with_context(|| format!("failed to parse params file {}", path.display()))?;
    apply_params(profile, &file).with_context(|| format!("params file {}", path.display()))
}

fn apply_params(profile: &mut Value, file: &Value) -> Result<()> {
    let file = file.as_object().context("a params file is a JSON object")?;
    for key in file.keys() {
        if key != "sys_params" && key != "rf_params" {
            tracing::warn!("params file: `{key}` is not a parameter group (sys_params, rf_params); ignored");
        }
    }

    let sys = profile.get_mut("sys_params").context("profile has no sys_params")?;
    let mut view = sys_view(sys);
    let given = override_group(file, "sys_params", &mut view, SYS_UNSUPPORTED)?;
    write_sys(sys, &view, &given)?;

    let decoder = profile
        .get_mut("decoder_params")
        .context("profile has no decoder_params")?;
    let mut view = rf_view(decoder)?;
    let given = override_group(file, "rf_params", &mut view, RF_UNSUPPORTED)?;
    write_rf(decoder, &view, &given)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::profiles::flatten_profile;
    use serde_json::json;

    fn profile(name: &str) -> Value {
        flatten_profile(Some(name), None).expect("embedded profile")
    }

    #[test]
    fn every_profile_survives_the_vhs_decode_view() {
        // Writing back every parameter the profile sets, unchanged, must give
        // the same profile: the name map loses nothing.
        for name in crate::profiles::profile_names().unwrap() {
            let original = profile(&name);
            let mut viewed = original.clone();
            let decoder = viewed.get_mut("decoder_params").unwrap();
            let view = rf_view(decoder).unwrap();
            let set_keys: Vec<String> =
                view.iter().filter(|(_, v)| !v.is_null()).map(|(k, _)| k.clone()).collect();
            write_rf(decoder, &view, &set_keys).unwrap();
            let sys = viewed.get_mut("sys_params").unwrap();
            let view = sys_view(sys);
            let set_keys: Vec<String> =
                view.iter().filter(|(_, v)| !v.is_null()).map(|(k, _)| k.clone()).collect();
            write_sys(sys, &view, &set_keys).unwrap();
            assert_eq!(viewed, original, "{name} does not survive the vhs-decode view");
        }
    }

    #[test]
    fn every_profile_parameter_has_a_vhs_decode_name() {
        // A parameter added to tape-decode's profiles needs a name in the map.
        fn leaves(value: &Value, prefix: String, out: &mut Vec<String>) {
            match value {
                Value::Object(map) => {
                    for (k, v) in map {
                        leaves(v, format!("{prefix}{k}."), out);
                    }
                }
                _ => out.push(prefix.trim_end_matches('.').to_string()),
            }
        }
        let mapped: Vec<String> = RF_LEAVES
            .iter()
            .map(|l| l.path.join("."))
            .chain(RF_GROUPS.iter().flat_map(|g| {
                g.fields.iter().map(move |(_, f)| format!("{}.{f}", g.path.join(".")))
            }))
            .chain(RF_GROUPS.iter().map(|g| g.path.join(".")))
            .chain([LUMA_FILTERS.to_string(), VIDEO_EQ.to_string()])
            .collect();
        for name in crate::profiles::profile_names().unwrap() {
            let p = profile(&name);
            let mut found = Vec::new();
            leaves(&p["decoder_params"], String::new(), &mut found);
            for leaf in found {
                assert!(
                    mapped.iter().any(|m| leaf == *m || leaf.starts_with(&format!("{m}."))),
                    "{name}: decoder_params.{leaf} has no vhs-decode name"
                );
            }
            for key in p["sys_params"].as_object().unwrap().keys() {
                assert!(
                    SYS_LEAVES.iter().any(|l| l.path == [key.as_str()]),
                    "{name}: sys_params.{key} has no vhs-decode name"
                );
            }
        }
    }

    #[test]
    fn vhs_decode_names_reach_the_grouped_parameters() {
        let mut p = profile("PAL_VHS");
        let file = json!({
            "sys_params": {"FPS": 25, "hsyncPulseUS": 4.8},
            "rf_params": {"deemph_gain": 12.0, "video_lpf_freq": 3200000, "nonlinear_exp_scaling": 0.1}
        });
        apply_params(&mut p, &file).unwrap();
        assert_eq!(p["sys_params"]["hsync_pulse_us"], json!(4.8));
        assert_eq!(p["decoder_params"]["deemph"]["gain"], json!(12.0));
        assert_eq!(p["decoder_params"]["video_lpf_freq"], json!(3200000));
        assert_eq!(p["decoder_params"]["nonlinear"]["exp_scaling"], json!(0.1));
        // Untouched members of a group keep the profile's values.
        assert_eq!(p["decoder_params"]["deemph"]["q"], profile("PAL_VHS")["decoder_params"]["deemph"]["q"]);
        let _: tape_decode::DecodeProfile = serde_json::from_value(p).expect("still a valid profile");
    }

    #[test]
    fn optional_groups_follow_their_enabling_parameters() {
        let mut p = profile("PAL_VHS");
        assert!(p["decoder_params"]["video_bpf"].is_null());
        let file = json!({"rf_params": {"video_bpf_low": 1300000, "video_bpf_high": 5780000, "video_bpf_order": 2}});
        apply_params(&mut p, &file).unwrap();
        assert_eq!(p["decoder_params"]["video_bpf"], json!({"low": 1300000, "high": 5780000, "order": 2}));

        let file = json!({"rf_params": {"video_bpf_order": null}});
        apply_params(&mut p, &file).unwrap();
        assert!(p["decoder_params"]["video_bpf"].is_null());
    }

    #[test]
    fn unknown_and_unsupported_keys_change_nothing() {
        let original = profile("NTSC_VHS");
        let mut p = original.clone();
        let file = json!({
            "sys_params": {"pilot_mhz": 3.75, "no_such_key": 1},
            "rf_params": {"MTF_freq": 10, "video_hpf_freq": 1},
            "other_group": {}
        });
        apply_params(&mut p, &file).unwrap();
        assert_eq!(p, original);
    }

    #[test]
    fn luma_filters_use_vhs_decode_types() {
        let mut p = profile("PAL_SVHS");
        let file = json!({"rf_params": {"video_custom_luma_filters": [
            {"type": "analog", "zeros_tau": [1.0e-6], "poles_tau": [2.0e-7]},
            {"type": "highshelf", "gain": 3.0, "midfreq": 2000000, "q": 0.5}
        ]}});
        apply_params(&mut p, &file).unwrap();
        assert_eq!(
            p["decoder_params"]["video_custom_luma_filters"],
            json!([
                {"kind": "Analog", "zeros_tau": [1.0e-6], "poles_tau": [2.0e-7]},
                {"kind": "Shelf", "shelf_kind": "High", "gain": 3.0, "midfreq": 2000000, "q": 0.5}
            ])
        );
        let _: tape_decode::DecodeProfile = serde_json::from_value(p).expect("still a valid profile");
    }
}
