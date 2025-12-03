import os
import json
import logging
from pathlib import Path

from app.core.config import get_settings
from app.core.logger import get_logger
from app.core.gemini_client import GeminiClient

from app.services.s3_service import get_s3_client, upload_file
from app.services.ffmpeg_service import extract_audio

from app.db.session import get_db
from app.models.video import Video
from app.models.timeline import Timeline, TimelineSegment
from app.models.job import Job

from sqlalchemy.orm import Session

from google.genai import types

class TranscriptionService:

    def __init__(self):
        self.settings = get_settings()
        self.logger = get_logger("transcription")
        self.gemini = GeminiClient()

    def extract_audio(self, video_local_path: str) -> str:
        """
        Extract audio from video using FFmpeg (WAV 16k mono)
        """
        return extract_audio(video_local_path)

    def transcribe_audio(self, audio_path: str) -> str:
        """
        Send audio to Gemini and return transcript.
        """
        try:
            # Use GeminiClient wrapper which centralizes upload & prompt
            result = self.gemini.transcribe_audio_file(audio_path)
            # If the Gemini client returned an error dict, raise so callers can handle/retry
            if isinstance(result, dict) and result.get("error"):
                self.logger.error(f"Gemini transcription error: {result}")
                raise RuntimeError(f"Gemini transcription error: {result}")
            return result or ""

        except Exception as e:
            self.logger.error(f"Transcription failed: {e}")
            # propagate exception to allow tasks/worker to decide retry behavior
            raise

    def process_transcription(self, video_local_path: str) -> dict:
        """
        1. Extract audio
        2. Transcribe
        3. Return transcript dict
        """
        # Extract audio
        audio_path = self.extract_audio(video_local_path)

        # Transcribe (may raise on Gemini errors)
        transcript = None
        try:
            transcript = self.transcribe_audio(audio_path)
        except Exception:
            # propagate to caller; tasks will decide retry/failure
            raise

        # save transcript locally and upload to S3
        transcript_url = None
        try:
            tmp_dir = os.path.dirname(audio_path) or self.settings.TEMP_DIR
            os.makedirs(tmp_dir, exist_ok=True)
            transcript_path = os.path.join(tmp_dir, "transcript.txt")
            with open(transcript_path, "w", encoding="utf-8") as fh:
                fh.write(transcript or "")

            # upload transcript to S3
            s3_key = f"transcripts/{os.path.basename(transcript_path)}"
            try:
                transcript_url = upload_file(transcript_path, s3_key)
            except Exception:
                transcript_url = None
        except Exception as e:
            self.logger.debug(f"Failed saving/uploading transcript: {e}")
            transcript_url = None

        return {"transcript": transcript or "", "transcript_url": transcript_url}