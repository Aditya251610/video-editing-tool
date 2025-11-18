import os
import json
import logging
from typing import Dict, Any, Optional

from google import genai

from app.core.config import get_settings
from app.core.logger import get_logger
from app.services.ffmpeg_service import extract_audio
from app.services.s3_service import upload_file

settings = get_settings()
logger = get_logger("emotion_service")


class EmotionService:
    """
    EmotionService:
      - Extract audio from video
      - Send audio → Gemini for emotion timeline detection
      - Save JSON locally + upload to S3
    """

    def __init__(self):
        try:
            self.client = genai.Client(api_key=settings.GEMINI_API_KEY)
            logger.info("✓ Gemini Emotion Client initialized")
        except Exception as e:
            logger.error(f"Failed to init Gemini Emotion client: {e}")
            raise

    def analyze_emotions_from_audio(self, audio_path: str) -> Optional[Dict[str, Any]]:
        """
        Send audio file to Gemini for emotion analysis.
        Returns parsed JSON or None.
        """

        if not os.path.exists(audio_path):
            logger.error(f"Audio file missing: {audio_path}")
            return None

        prompt = """
You are an AI engine performing emotional analysis on spoken audio.
Return ONLY valid JSON.

Schema:
{
  "emotions": [
    {
      "start_time": float,
      "end_time": float,
      "emotion": "happy|sad|excited|angry|neutral|fearful|surprised",
      "intensity": "low|medium|high"
    }
  ]
}
"""

        try:
            # Upload audio file
            uploaded = self.client.files.upload(file=audio_path)

            response = self.client.models.generate_content(
                model="gemini-2.5-pro",
                contents=[prompt, uploaded]
            )

            text = response.text
            data = json.loads(text)
            logger.info("✓ Emotion timeline JSON received")
            return data

        except Exception as e:
            logger.error(f"Emotion analysis failed: {e}")
            return None

    def process_emotion_for_video(self, video_local_path: str, video_id: str) -> Optional[str]:
        """
        Full pipeline:
         - Extract audio
         - Analyze emotions
         - Save JSON locally
         - Upload to S3
        """
        try:
            # Step 1 — extract audio
            audio_path = extract_audio(video_local_path)

            # Step 2 — analyze emotions
            analysis = self.analyze_emotions_from_audio(audio_path)
            if analysis is None:
                return None

            # Step 3 — save JSON locally
            local_dir = os.path.join(settings.TEMP_DIR, video_id)
            os.makedirs(local_dir, exist_ok=True)

            json_path = os.path.join(local_dir, "emotion_timeline.json")
            with open(json_path, "w", encoding="utf-8") as f:
                json.dump(analysis, f, indent=2)

            # Step 4 — upload to S3
            s3_key = f"emotions/{video_id}/emotion_timeline.json"
            url = upload_file(json_path, s3_key)

            logger.info(f"Emotion timeline uploaded to S3: {url}")
            return url

        except Exception as e:
            logger.error(f"Emotion pipeline failed: {e}")
            return None
