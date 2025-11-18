"""Service package exports for easier imports across the app.

Expose the common service classes and key helper functions so other
modules can import from `app.services` (e.g. `from app.services import
TimelineService, upload_file`).
"""
from .ffmpeg_service import (
    extract_audio,
    get_video_duration,
    cut_video_segment,
    concat_videos,
    insert_clip,
    replace_audio_segment,
    transcode_to_h264,
    generate_preview,
)
from .s3_service import get_s3_client, upload_file
from .transcription_service import TranscriptionService
from .emotion_service import EmotionService
from .clip_service import ClipService
from .voice_service import VoiceService
from .render_service import RenderService
from .timeline_service import TimelineService

__all__ = [
    "extract_audio",
    "get_video_duration",
    "cut_video_segment",
    "concat_videos",
    "insert_clip",
    "replace_audio_segment",
    "transcode_to_h264",
    "generate_preview",
    "get_s3_client",
    "upload_file",
    "TranscriptionService",
    "EmotionService",
    "ClipService",
    "VoiceService",
    "RenderService",
    "TimelineService",
]
