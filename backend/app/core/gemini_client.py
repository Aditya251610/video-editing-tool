import json
import logging
from google import genai
from google.genai import types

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
            resp = self._with_retries(lambda: self.client.generate_content(model="gemini-2.5-pro", contents=prompt))
            return getattr(resp, "text", None)
        except Exception as e:
            return self.error_handler(e, "generate_text")

    def _try_parse_json(self, text: str):
        """Attempt to clean and parse JSON from text that may contain markdown fences or extra text.

        Returns parsed object on success or None.
        """
        if not text:
            return None
        # Remove common markdown code fences ```json ... ``` or ``` ... ```
        try:
            cleaned = text.strip()
            # Remove surrounding triple backticks blocks
            if cleaned.startswith("```") and cleaned.endswith("```"):
                # strip first and last fence
                cleaned = cleaned[3:-3].strip()
                # if it starts with 'json' after fence, remove that prefix
                if cleaned.lower().startswith("json"):
                    cleaned = cleaned[4:].strip()

            # If still contains fenced blocks inside, remove them
            if "```" in cleaned:
                parts = []
                segments = cleaned.split("```")
                for seg in segments:
                    # keep segments that look like JSON (start with {)
                    segs = seg.strip()
                    if segs.startswith("{"):
                        parts.append(segs)
                if parts:
                    cleaned = parts[0]

            # Try direct json loads
            try:
                return json.loads(cleaned)
            except Exception:
                # Attempt to extract first {...} block with a simple scan
                start = cleaned.find("{")
                end = cleaned.rfind("}")
                if start != -1 and end != -1 and end > start:
                    sub = cleaned[start:end+1]
                    try:
                        return json.loads(sub)
                    except Exception:
                        return None
                return None
        except Exception:
            return None

    def transcribe_audio_file(self, audio_path: str) -> str:
        """Upload an audio file and request a transcription from Gemini.

        Returns the transcript string (raw text) or raises on failure.
        """
        try:
            prompt = (
                "You are a world-class speech-to-text transcription engine. "
                "Return a clean transcript with timestamps in this format: "
                "[start_time -> end_time] Speaker X: text\n"
            )

            # Upload and generate with retries
            uploaded = self._with_retries(lambda: self.client.files.upload(file=audio_path))
            response = self._with_retries(lambda: self.client.models.generate_content(model="gemini-2.5-pro", contents=[prompt, uploaded]))

            # Try to parse/clean text if it's JSON-wrapped or fenced
            text = getattr(response, "text", None)
            parsed = self._try_parse_json(text) if text else None
            if parsed is not None:
                if isinstance(parsed, dict):
                    return parsed.get("transcript", text)
            return text
        except Exception as e:
            return self.error_handler(e, "transcribe_audio_file")

    def generate_tts(self, text: str, voice_name: str = "Kore") -> bytes:
        """Generate TTS audio bytes for `text` using Gemini speech model.

        Returns raw bytes. Raises on failure.
        """
        try:
            response = self.client.models.generate_content(
                model="gemini-2.5-flash-tts",
                contents=text,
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

            # Try common shapes for audio bytes
            audio_bytes = None
            try:
                candidate = response.candidates[0]
                part = candidate.content.parts[0]
                if hasattr(part, "inline_data") and getattr(part.inline_data, "data", None):
                    audio_bytes = part.inline_data.data
                elif getattr(part, "binary", None):
                    audio_bytes = part.binary
            except Exception:
                pass

            if audio_bytes is None:
                audio_bytes = getattr(response, "binary", None) or getattr(response, "data", None)

            if not audio_bytes:
                raise RuntimeError("Gemini TTS returned no audio bytes")

            return audio_bytes

        except Exception as e:
            return self.error_handler(e, "generate_tts")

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

            text = getattr(response, "text", None)
            parsed = self._try_parse_json(text)
            if parsed is not None:
                return parsed
            # fall back to direct parse to raise a helpful error
            return json.loads(text)

        except Exception as e:
            return self.error_handler(e, "analyze_audio_transcript")

    def analyze_audio_file(self, audio_path: str):
        """
        Upload an audio file to Gemini and request emotion/scene/highlight analysis.
        Returns parsed JSON on success or error dict on failure.
        """
        try:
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
    ],
    "highlights": [
        {"start_time": float, "end_time": float, "reason": "string"}
    ]
}
"""

            uploaded = self._with_retries(lambda: self.client.files.upload(file=audio_path))
            response = self._with_retries(lambda: self.client.models.generate_content(model="gemini-2.5-pro", contents=[prompt, uploaded]))

            # Attempt several parsing strategies to handle SDK response shape variations
            tried_texts = []

            # 1) Direct text attribute
            text = getattr(response, "text", None)
            if text:
                tried_texts.append(("response.text", text))

            # 2) Candidates -> content -> text / parts
            try:
                candidates = getattr(response, "candidates", []) or []
                for ci, cand in enumerate(candidates):
                    # candidate may have direct text
                    if getattr(cand, "text", None):
                        tried_texts.append((f"candidates[{ci}].text", cand.text))

                    content = getattr(cand, "content", None)
                    if content is None:
                        continue

                    if getattr(content, "text", None):
                        tried_texts.append((f"candidates[{ci}].content.text", content.text))

                    parts = getattr(content, "parts", None) or []
                    for pi, part in enumerate(parts):
                        if getattr(part, "text", None):
                            tried_texts.append((f"candidates[{ci}].content.parts[{pi}].text", part.text))
                        # inline_data may contain textual content in some SDKs
                        inline = getattr(part, "inline_data", None)
                        if inline and getattr(inline, "data", None):
                            # data might be bytes or str
                            data = inline.data
                            if isinstance(data, (bytes, bytearray)):
                                try:
                                    data_s = data.decode("utf-8", errors="ignore")
                                except Exception:
                                    data_s = str(data)
                            else:
                                data_s = str(data)
                            tried_texts.append((f"candidates[{ci}].content.parts[{pi}].inline_data", data_s))
            except Exception:
                # best-effort; don't fail parsing here
                pass

            # 3) Fallback to other attributes
            for attr in ("binary", "data"):
                val = getattr(response, attr, None)
                if val:
                    if isinstance(val, (bytes, bytearray)):
                        try:
                            val_s = val.decode("utf-8", errors="ignore")
                        except Exception:
                            val_s = str(val)
                    else:
                        val_s = str(val)
                    tried_texts.append((f"response.{attr}", val_s))

            # Try to parse any collected strings as JSON
            for src, candidate_text in tried_texts:
                if not candidate_text:
                    continue
                parsed = self._try_parse_json(candidate_text)
                if parsed is not None:
                    return parsed
                # as a last resort try direct loads
                try:
                    parsed = json.loads(candidate_text)
                    return parsed
                except Exception:
                    continue

            # If nothing parsed as JSON, provide a safe fallback so downstream
            # pipelines can proceed. Include raw text snippets for debugging.
            debug_summary = {"tried_count": len(tried_texts), "sources": [t[0] for t in tried_texts]}
            debug_snapshot = {t[0]: (t[1][:2000] + "..." if isinstance(t[1], str) and len(t[1]) > 2000 else t[1]) for t in tried_texts}

            # Try to assemble a reasonable fallback payload containing the raw text
            raw_texts = [t[1] for t in tried_texts if isinstance(t[1], str) and t[1].strip()]
            raw_join = "\n---\n".join(raw_texts)[:5000] if raw_texts else ""

            fallback = {
                "emotions": [],
                "highlights": [],
                "raw_text": raw_join,
                "raw_sources": [t[0] for t in tried_texts],
                "debug_summary": debug_summary,
            }

            logger.warning(f"Gemini returned non-JSON response; returning fallback payload. Sources: {debug_summary}")
            return fallback

        except Exception as e:
            return self.error_handler(e, "analyze_audio_file")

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
            response = self._with_retries(lambda: self.client.generate_content(model="gemini-2.5-pro", contents=prompt))

            text = getattr(response, "text", None)
            parsed = self._try_parse_json(text)
            if parsed is not None:
                return parsed
            return json.loads(text)

        except Exception as e:
            return self.error_handler(e, "video_timeline_summary")

    def safe_generate_json(self, prompt: str, retries: int = 3):
        for attempt in range(retries):
            try:
                response = self._with_retries(lambda: self.client.generate_content(model="gemini-2.5-pro", contents=prompt))
                text = getattr(response, "text", None)
                parsed = self._try_parse_json(text)
                if parsed is not None:
                    return parsed
                return json.loads(text)
            except Exception:
                logger.warning(f"⚠ Invalid JSON attempt {attempt + 1}, retrying...")

        logger.error("❌ Failed: Gemini returned invalid JSON after retries")
        return None

    def _with_retries(self, fn, max_attempts: int = 4, base_delay: float = 1.0):
        """Call `fn()` with retries and exponential backoff for transient errors.

        Retries on Exception; logs attempt and backs off with jitter.
        """
        import random

        attempt = 0
        while True:
            try:
                attempt += 1
                return fn()
            except Exception as e:
                # For some API libraries the exception may contain status code info; try to detect 4xx client errors
                msg = str(e)
                transient = True
                if attempt >= max_attempts:
                    logger.error(f"❌ Gemini failed after {attempt} attempts: {e}")
                    raise

                delay = base_delay * (2 ** (attempt - 1))
                # jitter
                delay = delay + random.uniform(0, 0.5 * delay)
                logger.warning(f"[GEMINI] Transient error (attempt {attempt}) - will retry after {delay:.1f}s: {msg}")
                import time

                time.sleep(delay)

    def error_handler(self, e: Exception, context: str):
        logger.error(f"❌ Gemini Error in {context}: {str(e)}")
        return {
            "error": True,
            "context": context,
            "message": "Gemini processing failed",
            "details": str(e)
        }
