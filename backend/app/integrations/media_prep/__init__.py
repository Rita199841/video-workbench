"""Upgraded Batch B plugin: pure-FFmpeg shot prep + pluggable vision_analyst dynamic tagging."""

from .pipeline import run_media_prep
from .probe import probe_video, sha256_file
from .proxy import ASTRA_MAX_BYTES, build_contact_sheet, build_proxy, extract_shot_thumbnails
from .scene_detect import detect_shots
from .schemas import (
    MediaPrepResult,
    ProxyArtifact,
    ShotCandidate,
    ShotTag,
    VideoProbe,
    WorkbenchStockDraft,
)
from .slicer import slice_shots
from .vision_providers import (
    GeminiVisionProvider,
    MockVisionProvider,
    OpenAIAstraProvider,
    OpenAICompatibleVisionProvider,
    VisionProvider,
    VisionProviderError,
    VisionTagRequest,
    build_vision_provider,
)

__all__ = [
    "ASTRA_MAX_BYTES",
    "GeminiVisionProvider",
    "MediaPrepResult",
    "MockVisionProvider",
    "OpenAIAstraProvider",
    "OpenAICompatibleVisionProvider",
    "ProxyArtifact",
    "ShotCandidate",
    "ShotTag",
    "VideoProbe",
    "VisionProvider",
    "VisionProviderError",
    "VisionTagRequest",
    "WorkbenchStockDraft",
    "build_contact_sheet",
    "build_proxy",
    "build_vision_provider",
    "detect_shots",
    "extract_shot_thumbnails",
    "probe_video",
    "run_media_prep",
    "sha256_file",
    "slice_shots",
]
