import os
import traceback
from datetime import datetime
from typing import Generator

from sqlalchemy.orm import Session

# db core
from app.db.session import SessionLocal

# services
from app.services.transcription_service import TranscriptionService
from app.services.timeline_service import TimelineService

# models
from app.models.video import Video
from app.models.job import Job

from app.core.logger import get_logger

logger = get_logger("tasks")

# ------------------------------------------------------------
# HELPER: Get DB session (RQ worker safe)
# ------------------------------------------------------------
def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# ------------------------------------------------------------
# TASK 1: TRANSCRIBE VIDEO
# ------------------------------------------------------------
def task_transcribe_video(video_id: str):
    """
    Background job:
    - Extract audio
    - Transcribe with Gemini
    - Save transcript in DB
    - Update job state
    """
    logger.info(f"🚀 Starting transcription task for video {video_id}")

    db = SessionLocal()
    try:
        video = db.query(Video).filter(Video.id == video_id).first()
        if not video:
            logger.error(f"❌ Video not found: {video_id}")
            return

        job = Job(
            video_id=video_id,
            task_name="transcription",
            status="processing",
            s3_path=video.s3_path,
            started_at=datetime.utcnow(),
        )
        db.add(job)
        db.commit()

        # Run transcription
        service = TranscriptionService()
        result = service.process_transcription(video.local_path)

        transcript = result.get("transcript", "")

        if not transcript:
            job.status = "failed"
            job.error = "Transcription returned empty result"
            job.finished_at = datetime.utcnow()
            db.commit()
            logger.error("❌ Transcription failed (empty output)")
            return

        # Save transcript to DB
        video.transcript = transcript
        video.status = "transcribed"

        job.status = "completed"
        job.finished_at = datetime.utcnow()

        db.commit()
        logger.info(f"✅ Transcription completed for video {video_id}")

    except Exception as e:
        logger.error(f"❌ Error in task_transcribe_video: {e}")
        traceback.print_exc()

        job.status = "failed"
        job.error = str(e)
        job.finished_at = datetime.utcnow()
        db.commit()

    finally:
        db.close()


# ------------------------------------------------------------
# TASK 2: GENERATE TIMELINE
# ------------------------------------------------------------
def task_generate_timeline(video_id: str):
    """
    Background job:
    - Read transcript from DB
    - Generate timeline JSON using Gemini
    - Store timeline + segments in DB
    - Upload JSON to S3
    """
    logger.info(f"🚀 Starting timeline generation task for video {video_id}")

    db = SessionLocal()
    try:
        video = db.query(Video).filter(Video.id == video_id).first()
        if not video:
            logger.error(f"❌ Video not found: {video_id}")
            return

        if not video.transcript:
            logger.error(f"❌ No transcript found for video {video_id}")
            return

        job = Job(
            video_id=video_id,
            task_name="timeline_generation",
            status="processing",
            s3_path=video.s3_path,
            started_at=datetime.utcnow(),
        )
        db.add(job)
        db.commit()

        service = TimelineService()
        result = service.generate_timeline(db, video_id, video.transcript)

        if not result.get("success", True):
            job.status = "failed"
            job.error = result.get("error", "Unknown error")
            job.finished_at = datetime.utcnow()
            db.commit()
            logger.error(f"❌ Timeline failed for video {video_id}")
            return

        job.status = "completed"
        job.finished_at = datetime.utcnow()

        # Update video status
        video.status = "timeline_completed"
        db.commit()

        logger.info(f"✅ Timeline generation completed for video {video_id}")

    except Exception as e:
        logger.error(f"❌ Error in task_generate_timeline: {e}")
        traceback.print_exc()

        job.status = "failed"
        job.error = str(e)
        job.finished_at = datetime.utcnow()
        db.commit()

    finally:
        db.close()


# ------------------------------------------------------------
# OPTIONAL CHAINED TASK
# ------------------------------------------------------------
def task_full_pipeline(video_id: str):
    """
    Runs both tasks in order:
    1. Transcription
    2. Timeline
    """
    logger.info(f"🚀 Running FULL pipeline for video {video_id}")

    task_transcribe_video(video_id)
    task_generate_timeline(video_id)

    logger.info(f"🎉 Full pipeline completed for {video_id}")
