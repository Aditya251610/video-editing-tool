"""Clean, minimal worker tasks implementing proper job lifecycle and logging.

Each task:
- creates a fresh DB session
- creates/updates a Job row and sets `started_at`
- sets `status` to `in_progress` when work begins
- on success: sets `status` to `completed`, `finished_at`, `result_path`
- on failure: sets `status` to `failed`, `error`, `finished_at`

Logging follows the spec prefixes: [TASK] for task-level logs.
"""

import os
import time
import traceback
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.core.config import get_settings
from app.core.logger import get_logger

from app.services.transcription_service import TranscriptionService
from app.services.timeline_service import TimelineService
from app.services.emotion_service import EmotionService
from app.services.clip_service import ClipService
from app.services.voice_service import VoiceService
from app.services.s3_service import download_file, upload_file
from app.workers.queue import get_queue, enqueue_in

from app.models.video import Video
from app.models.job import Job

settings = get_settings()
logger = get_logger("tasks")


def _ensure_local_video(video: Video, video_id: str) -> Optional[str]:
    """Ensure the local input.mp4 exists for a video. Returns local path or None."""
    temp_dir = os.path.join(os.path.abspath(settings.TEMP_DIR), str(video_id))
    local_video = os.path.join(temp_dir, "input.mp4")
    os.makedirs(os.path.dirname(local_video), exist_ok=True)

    if os.path.exists(local_video):
        logger.info(f"[TASK] Local video exists: {local_video}")
        return local_video

    # Try S3 helper first
    s3_key = f"videos/{video_id}/input.mp4"
    try:
        logger.info(f"[TASK] Downloading from S3: {s3_key} -> {local_video}")
        download_file(s3_key, local_video)
        return local_video
    except Exception:
        logger.debug("[TASK] download_file failed, will try presigned URL streaming")

    # Fallback: stream from video.s3_path (presigned URL)
    if getattr(video, "s3_path", None):
        try:
            from app.services.s3_service import stream_presigned_url

            logger.info(f"[TASK] Streaming video from URL to local path: {video.s3_path}")
            stream_presigned_url(video.s3_path, local_video, timeout=120, retries=3)
            return local_video
        except Exception as e:
            logger.exception(f"[TASK] Failed streaming presigned URL: {e}")
            return None

    logger.error("[TASK] No S3 path available to fetch video")
    return None


def _start_job(db: Session, video_id: str, task_name: str, s3_path: Optional[str] = None) -> Job:
    """Create or update a Job row and mark it as in_progress/started.

    Returns the Job ORM instance (attached to the session passed in).
    """
    # Prefer to update an existing enqueued/queued job row so the DB lifecycle
    # remains: queued -> enqueued -> in_progress -> completed/failed.
    job = (
        db.query(Job)
        .filter(Job.video_id == video_id, Job.task_name == task_name, Job.status.in_(["enqueued", "queued", "retrying"]))
        .order_by(Job.created_at.asc())
        .first()
    )

    if job:
        job.status = "in_progress"
        job.started_at = datetime.utcnow()
        if s3_path:
            job.s3_path = s3_path
        db.add(job)
        db.commit()
        logger.info(f"[TASK] Updated job {job.id} to in_progress for {task_name}")
        return job

    # No existing enqueued job found — create a fresh run record.
    job = Job(
        video_id=video_id,
        task_name=task_name,
        status="in_progress",
        s3_path=s3_path,
        started_at=datetime.utcnow(),
    )
    db.add(job)
    db.commit()
    logger.info(f"[TASK] Created job {job.id} for {task_name}")
    return job


def _finish_job_success(db: Session, job: Job, result_path: Optional[str]):
    job.status = "completed"
    job.result_path = result_path
    job.finished_at = datetime.utcnow()
    db.add(job)
    db.commit()
    logger.info(f"[TASK] Job {job.id} completed, result_path={result_path}")


def _finish_job_failure(db: Session, job: Job, error: str):
    try:
        job.status = "failed"
        job.error = error[:2000]
        job.finished_at = datetime.utcnow()
        db.add(job)
        db.commit()
        logger.info(f"[TASK] Job {job.id} failed: {error}")
    except Exception:
        db.rollback()
        logger.exception("[TASK] Failed to record job failure")


def task_transcribe_video(video_id: str):
    """Task: transcribe a video and upload transcript to S3."""
    t0 = time.time()
    logger.info(f"[TASK] Starting task transcription for video_id={video_id}")

    db = SessionLocal()
    try:
        video = db.query(Video).filter(Video.id == video_id).first()
        if not video:
            logger.error(f"[TASK] Video not found: {video_id}")
            return

        job = _start_job(db, video_id, "transcription", s3_path=getattr(video, "s3_path", None))

        logger.info("[TASK] Ensuring local video exists (download if missing)")
        local_video = _ensure_local_video(video, video_id)
        if not local_video:
            _finish_job_failure(db, job, "failed to fetch video")
            return

        try:
            logger.info("[TASK] Running TranscriptionService.process_transcription...")
            service = TranscriptionService()
            result = service.process_transcription(local_video)
            logger.info(f"[TASK] TranscriptionService returned: keys={list(result.keys()) if isinstance(result, dict) else 'unknown'}")

            transcript = result.get("transcript") if isinstance(result, dict) else None
            transcript_url = result.get("transcript_url") if isinstance(result, dict) else None

            if not transcript:
                # Empty transcript — could be a transient Gemini overload or a real empty file.
                # If the result contains an error key, consider this transient and retry.
                # Re-enqueue with backoff in such cases.
                raise RuntimeError("empty transcript")

            # ensure transcript_url exists (upload if not provided)
            if not transcript_url:
                try:
                    logger.info("[TASK] Uploading transcript to S3...")
                    temp_dir = os.path.dirname(local_video) or settings.TEMP_DIR
                    os.makedirs(temp_dir, exist_ok=True)
                    transcript_path = os.path.join(temp_dir, "transcript.txt")
                    with open(transcript_path, "w", encoding="utf-8") as fh:
                        fh.write(transcript)
                    s3_key = f"transcripts/{video_id}.txt"
                    transcript_url = upload_file(transcript_path, s3_key)
                except Exception as e:
                    logger.exception(f"[TASK] Failed uploading transcript: {e}")
                    transcript_url = None

            if not transcript_url:
                raise RuntimeError("failed to upload transcript to S3")

            # persist transcript into video row
            try:
                video.transcript = transcript
                db.add(video)
                db.commit()
            except Exception:
                db.rollback()
                logger.exception("[TASK] Failed saving transcript into video row")

            _finish_job_success(db, job, transcript_url)
            logger.info(f"[TASK] Completed task transcription, result_path={transcript_url}")
        except Exception as e:
            logger.exception(f"[TASK] Transcription task error: {e}")

            # detect transient Gemini overloads / network issues and schedule retry
            msg = str(e).lower()
            transient = False
            for token in ("503", "unavailable", "overload", "timeout", "temporar"):
                if token in msg:
                    transient = True
                    break

            if transient:
                try:
                    # mark job as retrying and schedule it to run again after a delay
                    job.status = "queued"
                    db.add(job)
                    db.commit()
                    # schedule re-enqueue after 60s
                    q = get_queue()
                    q.enqueue_in(timedelta(seconds=60), task_transcribe_video, video_id)
                    logger.info(f"[TASK] Detected transient error; scheduled retry for video {video_id} in 60s")
                except Exception:
                    db.rollback()
                    logger.exception("[TASK] Failed to schedule retry; recording failure")
                    _finish_job_failure(db, job, str(e))
            else:
                _finish_job_failure(db, job, str(e))
    finally:
        db.close()
        logger.info(f"[TASK] Transcription task duration: {time.time() - t0:.2f}s")


def task_generate_timeline(video_id: str):
    """Task: generate timeline from transcript and upload JSON to S3."""
    t0 = time.time()
    logger.info(f"[TASK] Starting task timeline for video_id={video_id}")

    db = SessionLocal()
    job = None
    try:
        job = _start_job(db, video_id, "timeline_generation", s3_path=None)  # s3_path will be set if video found

        video = db.query(Video).filter(Video.id == video_id).first()
        if not video:
            logger.error(f"[TASK] Video not found: {video_id}")
            _finish_job_failure(db, job, "video not found")
            return

        # Update job s3_path
        job.s3_path = getattr(video, "s3_path", None)
        db.add(job)
        db.commit()

        if not getattr(video, "transcript", None):
            logger.error(f"[TASK] No transcript available for video {video_id}")
            _finish_job_failure(db, job, "no transcript available")
            return

        try:
            logger.info("[TASK] Running TimelineService.generate_timeline...")
            service = TimelineService()
            result = service.generate_timeline(db, video_id, video.transcript)
            logger.info(f"[TASK] TimelineService returned success={result.get('success')}")

            if not result.get("success", False):
                raise RuntimeError(result.get("error", "timeline generation failed"))

            timeline_url = result.get("timeline_url")
            _finish_job_success(db, job, timeline_url)
            logger.info(f"[TASK] Completed timeline task, result_path={timeline_url}")
        except Exception as e:
            logger.exception(f"[TASK] Timeline task error: {e}")

            # detect transient Gemini overloads / network issues and schedule retry
            msg = str(e).lower()
            transient = False
            for token in ("503", "unavailable", "overload", "timeout", "temporar"):
                if token in msg:
                    transient = True
                    break

            if transient:
                try:
                    # mark job as retrying and schedule it to run again after a delay
                    job.status = "queued"
                    db.add(job)
                    db.commit()
                    # schedule re-enqueue after 60s
                    q = get_queue()
                    q.enqueue_in(timedelta(seconds=60), task_generate_timeline, video_id)
                    logger.info(f"[TASK] Detected transient error; scheduled retry for timeline {video_id} in 60s")
                except Exception:
                    db.rollback()
                    logger.exception("[TASK] Failed to schedule retry; recording failure")
                    _finish_job_failure(db, job, str(e))
            else:
                _finish_job_failure(db, job, str(e))
    finally:
        db.close()
        logger.info(f"[TASK] Timeline task duration: {time.time() - t0:.2f}s")


def task_full_pipeline(video_id: str):
    """Run transcription -> timeline -> emotion -> highlights sequentially."""
    t0 = time.time()
    logger.info(f"[TASK] Starting FULL pipeline for video_id={video_id}")

    db = SessionLocal()
    job = None
    try:
        job = _start_job(db, video_id, "full_pipeline", s3_path=None)  # s3_path will be set if video found

        video = db.query(Video).filter(Video.id == video_id).first()
        if not video:
            logger.error(f"[TASK] Video not found: {video_id}")
            _finish_job_failure(db, job, "video not found")
            return

        # Update job s3_path
        job.s3_path = getattr(video, "s3_path", None)
        db.add(job)
        db.commit()

        # Run transcription
        task_transcribe_video(video_id)

        # Run timeline
        task_generate_timeline(video_id)

        # Run emotion analysis and highlight extraction under their own DB sessions
        db_inner = SessionLocal()
        try:
            logger.info("[TASK] Running emotion analysis...")
            try:
                local_video = _ensure_local_video(video, video_id)
                if not local_video:
                    logger.error("[TASK] Missing local video for emotion analysis")
                else:
                    # Create a DB job row for emotion analysis
                    emo_job = _start_job(db_inner, video_id, "emotion_analysis", s3_path=getattr(video, "s3_path", None))
                    try:
                        emo_service = EmotionService()
                        emo_url = emo_service.process_emotion_for_video(local_video, video_id)
                        if emo_url:
                            _finish_job_success(db_inner, emo_job, emo_url)
                            logger.info(f"[TASK] Emotion result: {emo_url}")
                        else:
                            _finish_job_failure(db_inner, emo_job, "emotion analysis returned no result")
                    except Exception as e:
                        logger.exception("[TASK] Emotion step failed")
                        _finish_job_failure(db_inner, emo_job, str(e))
            except Exception:
                logger.exception("[TASK] Emotion step failed")

            logger.info("[TASK] Extracting highlight clips...")
            try:
                clip_service = ClipService()
                timeline_service = TimelineService()
                timeline = timeline_service.fetch_timeline(db_inner, video_id)
                if timeline and timeline.get("segments"):
                    for seg in timeline.get("segments", []):
                        try:
                            if seg.get("priority", 1) >= 4:
                                start = float(seg.get("start_time", 0.0))
                                end = float(seg.get("end_time", start + 5.0))
                                # Create a DB job row per clip extraction
                                clip_job = _start_job(db_inner, video_id, "clip_extraction", s3_path=getattr(video, "s3_path", None))
                                try:
                                    res = clip_service.extract_clip(video_id, start, end, db_inner)
                                    logger.info(f"[TASK] Extracted highlight clip: {res}")
                                    if isinstance(res, dict) and res.get("success"):
                                        clip_url = res.get("clip_url") or res.get("output_url")
                                        _finish_job_success(db_inner, clip_job, clip_url)
                                    else:
                                        _finish_job_failure(db_inner, clip_job, str(res))
                                except Exception as e:
                                    logger.exception("[TASK] Failed to extract highlight clip")
                                    _finish_job_failure(db_inner, clip_job, str(e))
                        except Exception:
                            logger.exception("[TASK] Failed to extract highlight clip")
            except Exception:
                logger.exception("[TASK] Clip extraction step failed")

        finally:
            db_inner.close()

        _finish_job_success(db, job, None)
        logger.info(f"[TASK] Completed full pipeline")
    except Exception as e:
        logger.exception(f"[TASK] Full pipeline error: {e}")

        # detect transient errors and retry
        msg = str(e).lower()
        transient = False
        for token in ("503", "unavailable", "overload", "timeout", "temporar"):
            if token in msg:
                transient = True
                break

        if transient and job:
            try:
                job.status = "queued"
                db.add(job)
                db.commit()
                q = get_queue()
                q.enqueue_in(timedelta(seconds=60), task_full_pipeline, video_id)
                logger.info(f"[TASK] Detected transient error; scheduled retry for full pipeline {video_id} in 60s")
            except Exception:
                db.rollback()
                logger.exception("[TASK] Failed to schedule retry; recording failure")
                _finish_job_failure(db, job, str(e))
        else:
            if job:
                _finish_job_failure(db, job, str(e))
    finally:
        db.close()
        logger.info(f"[TASK] Full pipeline duration: {time.time() - t0:.2f}s")
