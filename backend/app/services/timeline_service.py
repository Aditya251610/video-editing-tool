import os
import json
import logging
from datetime import datetime
from typing import Dict, Any, List, Optional

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logger import get_logger
from app.core.gemini_client import GeminiClient

from app.services.s3_service import upload_file
from app.services.ffmpeg_service import get_video_duration

from app.models.video import Video
from app.models.timeline import Timeline, TimelineSegment
from app.models.job import Job

settings = get_settings()
logger = get_logger("timeline_service")


class TimelineService:
    """
    TimelineService:
      - Calls Gemini to analyze a transcript into a structured timeline JSON
      - Persists timeline JSON to S3
      - Creates Timeline and TimelineSegment rows in DB
      - Exposes helper to fetch timeline from DB
    """

    def __init__(self):
        self.settings = settings
        self.gemini = GeminiClient()
        self.logger = logger

    # --------------------------------------------------------
    # High-level AI call
    # --------------------------------------------------------
    def analyze_transcript(self, transcript: str) -> Optional[Dict[str, Any]]:
        """
        Send transcript to Gemini and return parsed JSON timeline.
        Returns None on failure.
        """
        try:
            self.logger.info("Sending transcript to Gemini for timeline analysis")
            timeline_json = self.gemini.video_timeline_summary(transcript)
            if not isinstance(timeline_json, dict):
                self.logger.error("Gemini returned non-dict timeline")
                return None
            self.logger.info("Received timeline JSON from Gemini")
            return timeline_json
        except Exception as e:
            self.logger.error(f"Timeline analysis failed: {e}")
            return None

    # --------------------------------------------------------
    # DB persistence
    # --------------------------------------------------------
    def create_timeline_in_db(self, db: Session, video_id: str, timeline_json: Dict[str, Any]) -> Timeline:
        """
        Insert a Timeline row and TimelineSegment rows for `timeline_json`.
        Expects `timeline_json` to follow the schema:
        {
          "overall_summary": "...",
          "key_themes": [...],
          "segments": [
            { "start_time": float, "end_time": float, "summary": "...", "emotion": "...", "keywords": [...], "suggested_broll":[...], "priority": int }
          ]
        }
        Returns the Timeline ORM instance.
        """
        try:
            now = datetime.utcnow()
            timeline_row = Timeline(
                video_id=video_id,
                created_at=now,
                updated_at=now,
                status="completed",
                error=None,
                ai_summary=timeline_json.get("overall_summary", None)
            )
            db.add(timeline_row)
            db.flush()  # get timeline_row.id (if DB assigns on flush)

            segments = timeline_json.get("segments", [])
            for seg in segments:
                try:
                    seg_row = TimelineSegment(
                        timeline_id=timeline_row.id,
                        start_time=float(seg.get("start_time", 0.0)),
                        end_time=float(seg.get("end_time", 0.0)),
                        segment_type=seg.get("summary", "")[:64],  # short label
                        payload={
                            "summary": seg.get("summary"),
                            "emotion": seg.get("emotion"),
                            "keywords": seg.get("keywords", []),
                            "suggested_broll": seg.get("suggested_broll", []),
                            "priority": seg.get("priority", 1)
                        }
                    )
                    db.add(seg_row)
                except Exception as seg_e:
                    self.logger.warning(f"Skipping invalid segment payload: {seg} — {seg_e}")
                    continue

            db.commit()
            db.refresh(timeline_row)
            self.logger.info(f"Timeline and {len(segments)} segments saved for video {video_id}")
            return timeline_row

        except Exception as e:
            db.rollback()
            self.logger.error(f"DB timeline creation failed: {e}")
            raise

    # --------------------------------------------------------
    # Save JSON to S3
    # --------------------------------------------------------
    def save_timeline_json_to_s3(self, video_id: str, json_data: Dict[str, Any]) -> str:
        """
        Saves the timeline JSON to S3 under `timelines/{video_id}/timeline.json`.
        Returns the presigned URL to the JSON.
        """
        try:
            temp_dir = os.path.join(os.path.abspath(self.settings.TEMP_DIR), video_id)
            os.makedirs(temp_dir, exist_ok=True)
            local_path = os.path.join(temp_dir, "timeline.json")

            with open(local_path, "w", encoding="utf-8") as fh:
                json.dump(json_data, fh, ensure_ascii=False, indent=2)

            s3_key = f"timelines/{video_id}/timeline.json"
            url = upload_file(local_path, s3_key)
            self.logger.info(f"Uploaded timeline JSON to S3: {s3_key}")
            return url
        except Exception as e:
            self.logger.error(f"Failed to save timeline JSON to S3: {e}")
            raise

    # --------------------------------------------------------
    # Full generate pipeline
    # --------------------------------------------------------
    def generate_timeline(self, db: Session, video_id: str, transcript: str) -> Dict[str, Any]:
        """
        Full pipeline:
          1. Analyze transcript with Gemini
          2. Save JSON to S3
          3. Persist Timeline + segments to DB
          4. Optionally update Job status
        Returns dict with keys: success(bool), timeline_url, timeline_id, data
        """
        result = {"success": False, "timeline_url": None, "timeline_id": None, "data": None, "error": None}
        try:
            # 1) Run AI
            timeline_json = self.analyze_transcript(transcript)
            if not timeline_json:
                result["error"] = "AI returned no timeline"
                return result

            # 2) Save JSON to S3
            timeline_url = self.save_timeline_json_to_s3(video_id, timeline_json)

            # 3) Persist to DB
            timeline_row = self.create_timeline_in_db(db, video_id, timeline_json)

            # 4) (optional) update job row(s) for this video
            try:
                job_rows = db.query(Job).filter(Job.video_id == video_id).all()
                for j in job_rows:
                    j.status = "timeline_generated"
                db.commit()
            except Exception:
                db.rollback()
                self.logger.debug("No job rows updated or job update failed; continuing.")

            result.update({
                "success": True,
                "timeline_url": timeline_url,
                "timeline_id": str(timeline_row.id) if getattr(timeline_row, "id", None) else None,
                "data": timeline_json
            })
            return result

        except Exception as e:
            self.logger.error(f"generate_timeline failed: {e}")
            result["error"] = str(e)
            return result

    # --------------------------------------------------------
    # Fetch timeline
    # --------------------------------------------------------
    def fetch_timeline(self, db: Session, video_id: str) -> Optional[Dict[str, Any]]:
        """
        Fetch a timeline and segments for a video from DB and return structured dict:
        {
            "video_id": "...",
            "ai_summary": "...",
            "segments": [ {...} ]
        }
        """
        try:
            timeline_row = db.query(Timeline).filter(Timeline.video_id == video_id).order_by(Timeline.created_at.desc()).first()
            if not timeline_row:
                self.logger.info(f"No timeline found for video {video_id}")
                return None

            segments = db.query(TimelineSegment).filter(TimelineSegment.timeline_id == timeline_row.id).order_by(TimelineSegment.start_time).all()

            segs_out: List[Dict[str, Any]] = []
            for s in segments:
                payload = s.payload or {}
                segs_out.append({
                    "id": str(s.id),
                    "start_time": float(s.start_time),
                    "end_time": float(s.end_time),
                    "summary": payload.get("summary"),
                    "emotion": payload.get("emotion"),
                    "keywords": payload.get("keywords", []),
                    "suggested_broll": payload.get("suggested_broll", []),
                    "priority": payload.get("priority", 1)
                })

            return {
                "video_id": str(timeline_row.video_id),
                "ai_summary": timeline_row.ai_summary,
                "created_at": timeline_row.created_at.isoformat() if timeline_row.created_at else None,
                "segments": segs_out
            }

        except Exception as e:
            self.logger.error(f"fetch_timeline failed: {e}")
            return None
