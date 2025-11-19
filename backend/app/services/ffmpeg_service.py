import os
import uuid
import shutil
from typing import List, Optional
from datetime import datetime
import ffmpeg

from app.core.config import get_settings
from app.core.logger import get_logger

settings = get_settings()
logger = get_logger("ffmpeg_service")


def _ensure_dir(path: str) -> None:
    os.makedirs(path, exist_ok=True)


def _ensure_ffmpeg_available() -> None:
    """Raise a FileNotFoundError with a helpful message if ffmpeg binary isn't available.

    This checks `settings.FFMPEG_PATH` first (if set), then falls back to `ffmpeg` on PATH.
    """
    candidate = getattr(settings, "FFMPEG_PATH", "ffmpeg") or "ffmpeg"
    # shutil.which already imported at top
    if shutil.which(candidate) is None and shutil.which("ffmpeg") is None:
        raise FileNotFoundError(
            "ffmpeg executable not found. Install ffmpeg and ensure it's on PATH, "
            "or set the FFMPEG_PATH environment variable to the full path of the ffmpeg executable."
        )


def _tmp_path(*parts: str) -> str:
    base = os.path.abspath(settings.TEMP_DIR)
    _ensure_dir(base)
    return os.path.join(base, *parts)


def _unique_filename(prefix: str, ext: str) -> str:
    uid = uuid.uuid4().hex
    return f"{prefix}_{uid}.{ext.lstrip('.')}"


def extract_audio(video_path: str, output_ext: str = "wav") -> str:
    if not os.path.exists(video_path):
        raise FileNotFoundError(f"Video file not found: {video_path}")

    _ensure_ffmpeg_available()

    out_name = _unique_filename("audio", output_ext)
    out_path = _tmp_path(out_name)

    try:
        # Probe to see if the file has an audio stream
        probe = ffmpeg.probe(video_path)
        streams = probe.get("streams", []) or []
        has_audio = any(s.get("codec_type") == "audio" for s in streams)

        if not has_audio:
            # No audio track — generate a silent audio file matching the video's duration
            duration = float(probe.get("format", {}).get("duration", 0.0) or 0.0)
            # Ensure at least 1 second to avoid zero-length outputs
            if duration <= 0:
                duration = 1.0

            (
                ffmpeg
                .input('anullsrc=channel_layout=mono:sample_rate=16000', f='lavfi', t=duration)
                .output(out_path, format=output_ext, ac=1, ar='16000')
                .overwrite_output()
                .run(quiet=True)
            )
            logger.info(f"Generated silent audio: {out_path} (duration={duration})")
            return out_path

        (
            ffmpeg
            .input(video_path)
            .output(out_path, format=output_ext, ac=1, ar="16000")
            .overwrite_output()
            .run(quiet=True)
        )
        logger.info(f"Extracted audio: {out_path}")
        return out_path
    except ffmpeg.Error as e:
        # ffmpeg.Error often contains stderr output which is bytes; include it in logs for debugging
        stderr = getattr(e, 'stderr', None)
        if isinstance(stderr, (bytes, bytearray)):
            try:
                stderr_text = stderr.decode('utf-8', errors='ignore')
            except Exception:
                stderr_text = str(stderr)
        else:
            stderr_text = str(stderr) if stderr is not None else None

        logger.error(f"ffmpeg error: {str(e)}")
        if stderr_text:
            logger.error(f"ffmpeg stderr:\n{stderr_text}")
        raise


def get_video_duration(video_path: str) -> float:
    if not os.path.exists(video_path):
        raise FileNotFoundError(f"Video file not found: {video_path}")

    _ensure_ffmpeg_available()
    try:
        probe = ffmpeg.probe(video_path)
        return float(probe.get("format", {}).get("duration", 0.0))
    except ffmpeg.Error as e:
        stderr = getattr(e, 'stderr', None)
        if isinstance(stderr, (bytes, bytearray)):
            try:
                stderr_text = stderr.decode('utf-8', errors='ignore')
            except Exception:
                stderr_text = str(stderr)
        else:
            stderr_text = str(stderr) if stderr is not None else None
        logger.error(f"ffmpeg error: {str(e)}")
        if stderr_text:
            logger.error(f"ffmpeg stderr:\n{stderr_text}")
        raise


def cut_video_segment(video_path: str, start: float, end: float, output_filename: Optional[str] = None) -> str:
    if not os.path.exists(video_path):
        raise FileNotFoundError("Video not found")

    if end <= start:
        raise ValueError("end must be greater than start")

    _ensure_ffmpeg_available()

    duration = end - start
    out_name = output_filename or _unique_filename("segment", "mp4")
    out_path = _tmp_path(out_name)

    try:
        (
            ffmpeg
            .input(video_path, ss=start, t=duration)
            .output(out_path, vcodec="libx264", acodec="aac", strict="-2")
            .overwrite_output()
            .run(quiet=True)
        )
        return out_path
    except ffmpeg.Error as e:
        stderr = getattr(e, 'stderr', None)
        if isinstance(stderr, (bytes, bytearray)):
            try:
                stderr_text = stderr.decode('utf-8', errors='ignore')
            except Exception:
                stderr_text = str(stderr)
        else:
            stderr_text = str(stderr) if stderr is not None else None
        logger.error(f"ffmpeg error: {str(e)}")
        if stderr_text:
            logger.error(f"ffmpeg stderr:\n{stderr_text}")
        raise


def concat_videos(video_paths: List[str], output_filename: Optional[str] = None) -> str:
    if not video_paths:
        raise ValueError("video_paths empty")

    for p in video_paths:
        if not os.path.exists(p):
            raise FileNotFoundError(f"Input missing: {p}")

    out_name = output_filename or _unique_filename("concat", "mp4")
    out_path = _tmp_path(out_name)
    filelist_path = _tmp_path(_unique_filename("filelist", "txt"))

    try:
        _ensure_ffmpeg_available()
        with open(filelist_path, "w", encoding="utf-8") as f:
            for p in video_paths:
                f.write(f"file '{os.path.abspath(p)}'\n")

        (
            ffmpeg
            .input(filelist_path, format='concat', safe=0)
            .output(out_path, c='copy')
            .overwrite_output()
            .run(quiet=True)
        )
        return out_path
    except ffmpeg.Error as e:
        stderr = getattr(e, 'stderr', None)
        if isinstance(stderr, (bytes, bytearray)):
            try:
                stderr_text = stderr.decode('utf-8', errors='ignore')
            except Exception:
                stderr_text = str(stderr)
        else:
            stderr_text = str(stderr) if stderr is not None else None
        logger.error(f"ffmpeg error: {str(e)}")
        if stderr_text:
            logger.error(f"ffmpeg stderr:\n{stderr_text}")
        raise
    finally:
        if os.path.exists(filelist_path):
            os.remove(filelist_path)


def insert_clip(main_video: str, clip_video: str, timestamp: float, output_filename: Optional[str] = None) -> str:
    if not os.path.exists(main_video) or not os.path.exists(clip_video):
        raise FileNotFoundError("Missing video")

    _ensure_ffmpeg_available()
    a_path = cut_video_segment(main_video, 0.0, timestamp, output_filename=_unique_filename("partA", "mp4"))
    main_duration = get_video_duration(main_video)

    if timestamp < main_duration:
        b_path = cut_video_segment(main_video, timestamp, main_duration, output_filename=_unique_filename("partB", "mp4"))
        to_concat = [a_path, clip_video, b_path]
    else:
        to_concat = [a_path, clip_video]

    out_name = output_filename or _unique_filename("inserted", "mp4")
    return concat_videos(to_concat, output_filename=out_name)


def replace_audio_segment(video_path: str, new_audio_path: str, start: float, end: float, output_filename: Optional[str] = None) -> str:
    if not os.path.exists(video_path) or not os.path.exists(new_audio_path):
        raise FileNotFoundError("Input missing")

    if end <= start:
        raise ValueError("end <= start")

    main_duration = get_video_duration(video_path)

    _ensure_ffmpeg_available()

    a = cut_video_segment(video_path, 0.0, start, output_filename=_unique_filename("rA", "mp4"))
    mid = cut_video_segment(video_path, start, end, output_filename=_unique_filename("rM", "mp4"))

    b = None
    if end < main_duration:
        b = cut_video_segment(video_path, end, main_duration, output_filename=_unique_filename("rB", "mp4"))

    mid_no_audio = _tmp_path(_unique_filename("mid_no_audio", "mp4"))
    mid_with_new_audio = _tmp_path(_unique_filename("mid_newaudio", "mp4"))

    try:
        (
            ffmpeg
            .input(mid)
            .output(mid_no_audio, vcodec='copy', an=None)
            .overwrite_output()
            .run(quiet=True)
        )

        (
            ffmpeg
            .input(mid_no_audio)
            .input(new_audio_path)
            .output(mid_with_new_audio, vcodec='copy', acodec='aac', strict='-2')
            .overwrite_output()
            .run(quiet=True)
        )

        to_concat = [a, mid_with_new_audio] + ([b] if b else [])
        out_name = output_filename or _unique_filename("replaced_audio", "mp4")
        return concat_videos(to_concat, output_filename=out_name)

    except ffmpeg.Error as e:
        stderr = getattr(e, 'stderr', None)
        if isinstance(stderr, (bytes, bytearray)):
            try:
                stderr_text = stderr.decode('utf-8', errors='ignore')
            except Exception:
                stderr_text = str(stderr)
        else:
            stderr_text = str(stderr) if stderr is not None else None
        logger.error(f"ffmpeg error: {str(e)}")
        if stderr_text:
            logger.error(f"ffmpeg stderr:\n{stderr_text}")
        raise


def add_overlay_text(video_path: str, text: str, x: str = "(w-text_w)/2", y: str = "h-60", fontsize: int = 24, output_filename: Optional[str] = None) -> str:
    if not os.path.exists(video_path):
        raise FileNotFoundError("Video not found")

    _ensure_ffmpeg_available()
    out_name = output_filename or _unique_filename("overlay", "mp4")
    out_path = _tmp_path(out_name)

    try:
        (
            ffmpeg
            .input(video_path)
            .filter('drawtext', text=text, fontsize=fontsize, x=x, y=y, fontcolor='white', box=1, boxcolor='black@0.5')
            .output(out_path, vcodec='libx264', acodec='aac', strict='-2')
            .overwrite_output()
            .run(quiet=True)
        )
        return out_path
    except ffmpeg.Error as e:
        stderr = getattr(e, 'stderr', None)
        if isinstance(stderr, (bytes, bytearray)):
            try:
                stderr_text = stderr.decode('utf-8', errors='ignore')
            except Exception:
                stderr_text = str(stderr)
        else:
            stderr_text = str(stderr) if stderr is not None else None
        logger.error(f"ffmpeg error: {str(e)}")
        if stderr_text:
            logger.error(f"ffmpeg stderr:\n{stderr_text}")
        raise


def transcode_to_h264(video_path: str, output_filename: Optional[str] = None, crf: int = 23) -> str:
    if not os.path.exists(video_path):
        raise FileNotFoundError("Video not found")

    _ensure_ffmpeg_available()
    out_name = output_filename or _unique_filename("transcoded", "mp4")
    out_path = _tmp_path(out_name)

    try:
        (
            ffmpeg
            .input(video_path)
            .output(out_path, vcodec='libx264', crf=crf, preset='veryfast', acodec='aac')
            .overwrite_output()
            .run(quiet=True)
        )
        return out_path
    except ffmpeg.Error as e:
        stderr = getattr(e, 'stderr', None)
        if isinstance(stderr, (bytes, bytearray)):
            try:
                stderr_text = stderr.decode('utf-8', errors='ignore')
            except Exception:
                stderr_text = str(stderr)
        else:
            stderr_text = str(stderr) if stderr is not None else None
        logger.error(f"ffmpeg error: {str(e)}")
        if stderr_text:
            logger.error(f"ffmpeg stderr:\n{stderr_text}")
        raise


def generate_preview(video_path: str, duration: int = 10, output_filename: Optional[str] = None) -> str:
    if not os.path.exists(video_path):
        raise FileNotFoundError("Video not found")

    _ensure_ffmpeg_available()
    out_name = output_filename or _unique_filename("preview", "mp4")
    out_path = _tmp_path(out_name)

    try:
        (
            ffmpeg
            .input(video_path, ss=0, t=duration)
            .filter('scale', -2, 360)
            .output(out_path, vcodec='libx264', acodec='aac', strict='-2')
            .overwrite_output()
            .run(quiet=True)
        )
        return out_path
    except ffmpeg.Error as e:
        logger.error(str(e))
        raise


def cleanup_temp_for_video(video_id: str) -> None:
    folder = os.path.join(os.path.abspath(settings.TEMP_DIR), video_id)
    if os.path.exists(folder):
        shutil.rmtree(folder, ignore_errors=True)
        logger.info(f"Removed temp folder: {folder}")


def move_to_final(src: str, dest: str) -> None:
    dest_dir = os.path.dirname(dest)
    os.makedirs(dest_dir, exist_ok=True)
    shutil.move(src, dest)
    logger.info(f"Moved file {src} → {dest}")
