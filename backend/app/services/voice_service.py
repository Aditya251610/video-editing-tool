# app/services/voice_service.py
import os
import logging
from typing import Tuple, Optional

from google import genai
from google.genai import types

from app.core.config import get_settings
from app.core.logger import get_logger
from app.services.s3_service import upload_file
from app.services.ffmpeg_service import (
    _tmp_path,
    _unique_filename,
    replace_audio_segment,
)
from app.models.video import Video
from app.models.timeline import TimelineSegment
from app.models.job import Job
from sqlalchemy.orm import Session
import requests

settings = get_settings()
logger = get_logger("voice_service")


class VoiceService:
    """
    VoiceService - production-ready:
      - generate_voice_from_text -> returns (local_path, s3_url)
      - replace_voice_in_segment -> replace audio in a timestamp range with generated TTS,
                                     returns (local_video_path, s3_url)
    """

    def __init__(self):
        try:
            self.client = genai.Client(api_key=settings.GEMINI_API_KEY)
            logger.info("✓ Gemini Client (TTS) initialized")
        except Exception as e:
            logger.error(f"❌ Failed to initialize Gemini Client for TTS: {e}")
            raise

    def _save_audio_bytes_to_file(self, audio_bytes: bytes, ext: str = "wav") -> str:
        """
        Save raw audio bytes to a deterministic temp path and return the path.
        """
        filename = _unique_filename("voice", ext)
        local_path = _tmp_path(filename)
        os.makedirs(os.path.dirname(local_path), exist_ok=True)
        with open(local_path, "wb") as fh:
            fh.write(audio_bytes)
        logger.info(f"Voice file written: {local_path}")
        return local_path

    def generate_voice_from_text(
        self,
        text: str,
        voice_name: str = "Kore",
        output_ext: str = "wav",
        upload: bool = True
    ) -> Tuple[str, Optional[str]]:
        """
        Generate TTS for `text`. Returns (local_path, s3_url_or_None).
        - local_path: path to generated audio on disk
        - s3_url_or_None: presigned URL if upload=True, else None
        """
        try:
            prompt = text  # you can extend with voice/style instructions

            # SDK call: request audio modality
            response = self.client.models.generate_content(
                model="gemini-2.5-flash-tts",
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_modalities=["AUDIO"],
                    speech_config=types.SpeechConfig(
                        voice_config=types.VoiceConfig(
                            prebuilt_voice_config=types.PrebuiltVoiceConfig(
                                voice_name=voice_name
                            )
                        )
                    )
                ),
            )

            # Extract audio bytes from response.
            # SDK shapes vary — this tries common places. Adjust if your SDK differs.
            audio_bytes = None
            try:
                candidate = response.candidates[0]
                # Some SDKs: candidate.content.parts[0].inline_data.data holds bytes
                part = candidate.content.parts[0]
                if hasattr(part, "inline_data") and getattr(part.inline_data, "data", None):
                    audio_bytes = part.inline_data.data
                elif getattr(part, "binary", None):
                    audio_bytes = part.binary
            except Exception:
                logger.debug("Could not parse TTS response structure via candidates/parts; attempting fallback.")

            # Last-resort fallback: response.binary or response.data
            if audio_bytes is None:
                audio_bytes = getattr(response, "binary", None) or getattr(response, "data", None)

            if not audio_bytes:
                raise RuntimeError("Gemini TTS returned no audio bytes")

            # Save locally
            local_path = self._save_audio_bytes_to_file(audio_bytes, ext=output_ext)

            s3_url = None
            if upload:
                key = f"voices/{os.path.basename(local_path)}"
                s3_url = upload_file(local_path, key)
                logger.info(f"Voice uploaded to S3: {key}")

            return local_path, s3_url

        except Exception as e:
            logger.error(f"Voice generation failed: {e}")
            raise

    def replace_voice_in_segment(
        self,
        video_local_path: str,
        start: float,
        end: float,
        tts_text: str,
        voice_name: str = "Kore",
        output_ext: str = "wav",
        upload_result: bool = True,
    ) -> Tuple[str, Optional[str]]:
        """
        Replace audio in a segment [start, end] of `video_local_path` using TTS:
          1. Generate TTS audio locally
          2. Use ffmpeg_service.replace_audio_segment to stitch TTS into the video segment
          3. Optionally upload the resulting video to S3 and return its URL
        Returns (local_video_path, s3_url_or_None)
        """
        if not os.path.exists(video_local_path):
            raise FileNotFoundError(f"Video not found: {video_local_path}")

        # 1) Generate voice (local file)
        local_tts_path, _ = self.generate_voice_from_text(
            text=tts_text, voice_name=voice_name, output_ext=output_ext, upload=False
        )

        # 2) Replace audio in the target segment
        try:
            out_filename = _unique_filename("voice_replaced", "mp4")
            out_local_path = _tmp_path(out_filename)
            os.makedirs(os.path.dirname(out_local_path), exist_ok=True)

            # replace_audio_segment handles cutting and stitching audio/video
            replaced_path = replace_audio_segment(
                video_path=video_local_path,
                new_audio_path=local_tts_path,
                start=start,
                end=end,
                output_filename=os.path.basename(out_local_path),
            )

            # replace_audio_segment returns a path in TEMP_DIR (per our ffmpeg_service)
            final_local = replaced_path if os.path.exists(replaced_path) else out_local_path

            s3_url = None
            if upload_result:
                s3_key = f"videos/{os.path.splitext(os.path.basename(video_local_path))[0]}/replaced_{os.path.basename(final_local)}"
                s3_url = upload_file(final_local, s3_key)
                logger.info(f"Replaced video uploaded to S3: {s3_key}")

            # Cleanup TTS audio file (keep replaced video for debugging)
            try:
                os.remove(local_tts_path)
            except Exception:
                logger.debug("Failed to remove local tts file; continuing.")

            return final_local, s3_url

        except Exception as e:
            logger.error(f"replace_voice_in_segment failed: {e}")
            # attempt to cleanup generated tts
            try:
                if os.path.exists(local_tts_path):
                    os.remove(local_tts_path)
            except Exception:
                pass
            raise

    # ---------------------------------------------------------
    # DB-aware helpers used by APIs
    # ---------------------------------------------------------
    def _download_s3_to_local(self, s3_url: str, dest_path: str) -> str:
        """Download an http(s) URL to dest_path (streaming). Returns dest_path."""
        os.makedirs(os.path.dirname(dest_path), exist_ok=True)
        try:
            # streaming download
            with requests.get(s3_url, stream=True, timeout=60) as r:
                r.raise_for_status()
                with open(dest_path, "wb") as f:
                    for chunk in r.iter_content(chunk_size=8192):
                        if chunk:
                            f.write(chunk)
            return dest_path
        except Exception as e:
            logger.error(f"Failed to download {s3_url}: {e}")
            raise

    def clone_voice(self, video_id: str, db: Session) -> dict:
        """Create a voice cloning asset by extracting the video's audio and uploading it to S3.

        Returns: {"success": True, "audio_url": s3_url} or {"error": msg}
        """
        try:
            video = db.query(Video).filter(Video.id == video_id).one_or_none()
            if not video:
                return {"error": "Video not found"}

            temp_dir = os.path.join(os.path.abspath(settings.TEMP_DIR), str(video_id))
            os.makedirs(temp_dir, exist_ok=True)
            local_video = os.path.join(temp_dir, "input.mp4")

            # download from S3 if local not present
            if not os.path.exists(local_video):
                if not video.s3_path:
                    return {"error": "No s3 path for video"}
                self._download_s3_to_local(video.s3_path, local_video)

            # extract audio
            from app.services.ffmpeg_service import extract_audio
            audio_path = extract_audio(local_video)

            s3_key = f"voices/{video_id}/source_audio_{os.path.basename(audio_path)}"
            s3_url = upload_file(audio_path, s3_key)

            # create a Job row to track cloning
            try:
                job = Job(video_id=video_id, task_name="voice_clone", status="completed", result_path=s3_url)
                db.add(job)
                db.commit()
            except Exception:
                db.rollback()
                logger.debug("Failed to create voice_clone job; continuing")

            return {"success": True, "audio_url": s3_url}
        except Exception as e:
            logger.error(f"clone_voice failed: {e}")
            return {"error": str(e)}

    def replace_voice_segment_by_id(self, video_id: str, segment_id: str, tts_text: str, db: Session) -> dict:
        """Find the timeline segment by id, download video, perform TTS replacement, upload result, and create job.

        Returns: {"success": True, "s3_url": url} or {"error": msg}
        """
        try:
            video = db.query(Video).filter(Video.id == video_id).one_or_none()
            if not video:
                return {"error": "Video not found"}

            segment = db.query(TimelineSegment).filter(TimelineSegment.id == segment_id).one_or_none()
            if not segment:
                return {"error": "Segment not found"}

            start = float(segment.start_time)
            end = float(segment.end_time)

            temp_dir = os.path.join(os.path.abspath(settings.TEMP_DIR), str(video_id))
            os.makedirs(temp_dir, exist_ok=True)
            local_video = os.path.join(temp_dir, "input.mp4")

            if not os.path.exists(local_video):
                if not video.s3_path:
                    return {"error": "No s3 path for video"}
                self._download_s3_to_local(video.s3_path, local_video)

            # Call lower-level replace method which returns (local_path, s3_url)
            final_local, s3_url = self.replace_voice_in_segment(
                video_local_path=local_video,
                start=start,
                end=end,
                tts_text=tts_text,
                upload_result=True,
            )

            # Track job
            try:
                job = Job(video_id=video_id, task_name="voice_replace", status="completed", result_path=s3_url)
                db.add(job)
                db.commit()
            except Exception:
                db.rollback()
                logger.debug("Failed to create voice_replace job; continuing")

            return {"success": True, "s3_url": s3_url, "local_path": final_local}

        except Exception as e:
            logger.error(f"replace_voice_segment_by_id failed: {e}")
            return {"error": str(e)}
