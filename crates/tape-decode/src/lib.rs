#![cfg_attr(nightly_portable_simd, feature(portable_simd))]

mod decode;
mod hifi;
mod optimized;
mod request;
mod spec;

pub use decode::{
    Decoder, DecoderMetadata, DropOuts, FieldInfoEntry, LumaOutput, VitsMetrics, WriteableField,
    BLOCKSIZE,
};
pub use hifi::{
    AudioMode, CompanderParams, Demodulated, DropoutMode, EnvelopeDetection, FinishJob, Finished, Finisher,
    HifiRequest, HifiSpec, PostProcessor, Tally, Workspace, INTERMEDIATE_RATE,
};
pub use request::{
    BoostBpf, BoostRampFilter, ClampAgc, ColorSystem, DecodeOptions, DecodeProfile, DecodeRequest,
    DecoderParams, DeemphasisParams, FieldOrderAction, FmAudioChannels, FmAudioSystem, Ire0Adjust,
    LineSystem, LogisticParams, NonlinearParams, NotchFilter, RfPeaking, ShelfKind, SysParams,
    VideoBpf, VideoEqBand, VideoEqParams, VideoLumaFilter, WowInterpolation,
};
pub use spec::DecoderSpec;
