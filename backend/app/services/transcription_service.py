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
            prompt = """
                    You are a world-class speech-to-text transcription engine for AetherEdit,
                    a professional AI-driven video editing system.

                    Your task:
                    - Convert the provided audio into an accurate and clean transcript.
                    - Correct grammar only when it does not alter meaning.
                    - Preserve filler words ("um", "uh") only if they contribute to emotion.
                    - Detect speaker changes and annotate as "Speaker 1:", "Speaker 2:" etc.
                    - Fix stutters and repeated words automatically.
                    - Remove background noise artifacts or misheard phonetic fragments.
                    - Keep timestamps aligned to the true spoken order.

                    Formatting rules:
                    1. Return ONLY the transcript, no Markdown, no explanations.
                    2. Each speech block MUST contain a timestamp range in seconds:
                    [start_time → end_time] Speaker: text
                    3. Use natural punctuation.
                    4. Avoid hallucinating content—if unclear, write “[inaudible]”.
                    5. If speaker identity is uncertain, use “Speaker ?”.

                    Example Output Format:
                    [0.0 → 3.2] Speaker 1: Hey everyone, welcome back.
                    [3.2 → 6.1] Speaker 1: Today we're going to talk about productivity tips.
                    [6.1 → 9.0] Speaker 2: Yeah, and I’ll jump in with some ideas later.

                    Return only the transcript in this exact format.
                    """

            response = self.gemini.client.generate_content(
                model="gemini-2.5-pro",
                contents=[
                    prompt,
                    types.Part.from_file(audio_path)
                ]
            )

            return response.text

        except Exception as e:
            self.logger.error(f"Transcription failed: {e}")
            return ""

    def process_transcription(self, video_local_path: str) -> dict:
        """
        1. Extract audio
        2. Transcribe
        3. Return transcript dict
        """
        try:
            audio_path = self.extract_audio(video_local_path)
            transcript = self.transcribe_audio(audio_path)

            return {"transcript": transcript}

        except Exception as e:
            self.logger.error(f"Pipeline transcription failed: {e}")
            return {"transcript": ""}