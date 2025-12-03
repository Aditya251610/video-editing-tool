"""Utility: re-enqueue DB 'queued' jobs into RQ.

Run as: `python -m app.workers.reenqueue_jobs`
It will scan the `jobs` table for rows with status 'queued' and attempt to
enqueue the corresponding worker task (transcription/timeline/full_pipeline).
"""
import logging

from app.db.session import SessionLocal
from app.models.job import Job
from app.core.logger import get_logger
from app.workers.queue import enqueue_job

try:
    from app.workers.tasks import (
        task_transcribe_video,
        task_generate_timeline,
        task_full_pipeline,
    )
except Exception:
    task_transcribe_video = None
    task_generate_timeline = None
    task_full_pipeline = None

logger = get_logger("reenqueue")


def main():
    db = SessionLocal()
    try:
        queued = db.query(Job).filter(Job.status == "queued").all()
        if not queued:
            logger.info("No queued jobs found")
            return

        task_map = {
            "transcription": task_transcribe_video,
            "timeline": task_generate_timeline,
            "timeline_generation": task_generate_timeline,
            "full_pipeline": task_full_pipeline,
        }

        for j in queued:
            fn = task_map.get(j.task_name)
            if not fn:
                logger.warning(f"No task mapping for job {j.id} (task={j.task_name})")
                continue
            try:
                job_obj = enqueue_job(fn, str(j.video_id))
                logger.info(f"Enqueued job {j.id} -> {j.task_name} for video {j.video_id}")
                # Mark the DB row so we don't re-enqueue it repeatedly.
                try:
                    j.status = "enqueued"
                    db.add(j)
                    db.commit()
                except Exception:
                    db.rollback()
                    logger.exception(f"Failed updating DB status for job {j.id} after enqueue")
            except Exception:
                logger.exception(f"Failed to enqueue job {j.id}")

    finally:
        db.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
