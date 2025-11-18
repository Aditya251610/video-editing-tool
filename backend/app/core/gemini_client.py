import json
import logging
from google import genai

from app.core.config import get_settings
from app.core.logger import get_logger

settings = get_settings()
logger = get_logger("gemini")
 


class GeminiClient:
    def __init__(self):
        try:
            self.client = genai.Client(api_key=settings.GEMINI_API_KEY)
            logger.info("✓ Gemini Client initialized")
        except Exception as e:
            logger.error(f"❌ Failed to initialize Gemini Client: {e}")
            raise

    def generate_text(self, prompt: str):
        try:
            response = self.client.generate_content(
                model="gemini-2.5-pro",
                contents=prompt
            )
            return response.text
        except Exception as e:
            return self.error_handler(e, "generate_text")

    def analyze_audio_transcript(self, transcript: str):
        try:
            prompt = f"""
You are an AI assistant for AetherEdit — an AI-driven video-editing engine.

Your task: Analyze the provided audio transcript and return STRICT JSON describing:
1. Emotion timeline
2. Scene segmentation
3. Key highlights
4. Speaker changes
5. Overall summary
6. Technical notes for editing

RULES:
- Your output MUST be valid JSON.
- No explanation or text outside JSON.
- Time boundaries must be float seconds.
- If unsure, return empty arrays.

SCHEMA:
{{
    "summary": "string",
    "scenes": [
        {{
            "id": "string",
            "start_time": float,
            "end_time": float,
            "description": "string"
        }}
    ],
    "emotions": [
        {{
            "start_time": float,
            "end_time": float,
            "emotion": "happy | sad | excited | angry | neutral | fear | surprise",
            "intensity": "low | medium | high"
        }}
    ],
    "highlights": [
        {{
            "start_time": float,
            "end_time": float,
            "reason": "string"
        }}
    ],
    "speakers": [
        {{
            "start_time": float,
            "end_time": float,
            "speaker": "Speaker 1 | Speaker 2 | Unknown"
        }}
    ],
    "technical": {{
        "pace": "slow | medium | fast",
        "tone": "conversational | formal | emotional | narrative",
        "keywords": ["string"]
    }}
}}

TRANSCRIPT:
{transcript}
"""
            response = self.client.generate_content(
                model="gemini-2.5-pro",
                contents=prompt
            )

            return json.loads(response.text)

        except Exception as e:
            return self.error_handler(e, "analyze_audio_transcript")

    def video_timeline_summary(self, transcript: str):
        try:
            prompt = f"""
                You are an AI Video Analysis Engine for a professional editing pipeline.
                Analyze the *full transcript* and return a structured JSON timeline.

                RULES:
                - NO text outside JSON.
                - DO NOT hallucinate.
                - Segments must be chronological & non-overlapping.
                - Keep summaries crisp & meaningful.

                SCHEMA:
                {{
                "overall_summary": "string",
                "key_themes": ["string"],
                "segments": [
                    {{
                        "start_time": float,
                        "end_time": float,
                        "summary": "string",
                        "emotion": "neutral | happy | excited | sad | angry | surprised | tense | inspirational",
                        "keywords": ["string"],
                        "suggested_broll": ["string"],
                        "priority": int
                    }}
                ]
                }}

                TRANSCRIPT:
                {transcript}
            """
            response = self.client.generate_content(
                model="gemini-2.5-pro",
                contents=prompt
            )

            return json.loads(response.text)

        except Exception as e:
            return self.error_handler(e, "video_timeline_summary")

    def safe_generate_json(self, prompt: str, retries: int = 3):
        for attempt in range(retries):
            try:
                response = self.client.generate_content(
                    model="gemini-2.5-pro",
                    contents=prompt
                )
                return json.loads(response.text)

            except Exception:
                logger.warning(f"⚠ Invalid JSON attempt {attempt + 1}, retrying...")

        logger.error("❌ Failed: Gemini returned invalid JSON after retries")
        return None

    def error_handler(self, e: Exception, context: str):
        logger.error(f"❌ Gemini Error in {context}: {str(e)}")
        return {
            "error": True,
            "context": context,
            "message": "Gemini processing failed",
            "details": str(e)
        }
