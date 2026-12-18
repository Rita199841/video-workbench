"""Batch C plugin: zero-copyright UGC bed, timed pluggable TTS, sidechain ducking, & clearance."""

from .bed_synth import generate_ugc_bed
from .clearance import build_clearance_manifest
from .mixer import mix_voice_with_bed, probe_audio
from .pipeline import run_audio_kit
from .schemas import (
    AudioClearanceManifest,
    AudioKitResult,
    AudioProbe,
    AudioRightsTier,
    BedMood,
    TimedLineResult,
    TrackRightsEntry,
    VoiceLineInput,
)
from .tts_providers import (
    DashScopeTTSProvider,
    EdgeTTSProvider,
    MockTTSProvider,
    OpenAITTSProvider,
    TTSLineUsage,
    TTSProvider,
    TTSProviderError,
    build_tts_provider,
)
from .voiceover import build_srt, format_srt_timestamp, synthesize_timed_voiceover

__all__ = [
    "AudioClearanceManifest",
    "AudioKitResult",
    "AudioProbe",
    "AudioRightsTier",
    "BedMood",
    "DashScopeTTSProvider",
    "EdgeTTSProvider",
    "MockTTSProvider",
    "OpenAITTSProvider",
    "TTSLineUsage",
    "TTSProvider",
    "TTSProviderError",
    "TimedLineResult",
    "TrackRightsEntry",
    "VoiceLineInput",
    "build_clearance_manifest",
    "build_srt",
    "build_tts_provider",
    "format_srt_timestamp",
    "generate_ugc_bed",
    "mix_voice_with_bed",
    "probe_audio",
    "run_audio_kit",
    "synthesize_timed_voiceover",
]
