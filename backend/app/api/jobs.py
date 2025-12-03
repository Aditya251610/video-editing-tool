from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from typing import List, Optional
from uuid import UUID
from datetime import datetime

from app.db.session import get_db
from app.models.job import Job
from pydantic import BaseModel
from sqlalchemy.exc import ProgrammingError, DatabaseError
from app.core.logger import get_logger
from app.workers.queue import enqueue_job

# import known task entrypoints
try:
    from app.workers.tasks import (
        task_transcribe_video,
        task_generate_timeline,
        task_full_pipeline,
    )
except Exception:
    # tasks may not be importable in some test contexts; we'll handle at runtime
    task_transcribe_video = None
    task_generate_timeline = None
    task_full_pipeline = None

logger = get_logger("api.jobs")

router = APIRouter(prefix="/jobs", tags=["Jobs"])

# Pydantic response schema
class JobOut(BaseModel):
    id: UUID
    video_id: UUID
    task_name: str
    status: str
    created_at: datetime
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None
    result_path: Optional[str] = None

    class Config:
        orm_mode = True

@router.get("/{video_id}", response_model=List[JobOut])
def get_jobs_for_video(video_id: str, db: Session = Depends(get_db)):
    try:
        jobs = db.query(Job).filter(Job.video_id == video_id).order_by(Job.created_at.desc()).all()
    except ProgrammingError as e:
        # Likely the jobs table (or migrations) haven't been applied yet.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Database schema missing or not migrated: jobs table not found. "
                "Run your migrations (e.g. `alembic upgrade head`) and restart the server."
            ),
        )
    except DatabaseError as e:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(e))

    if not jobs:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No jobs found for that video")
    return jobs

@router.post("/{video_id}/{task_name}", status_code=status.HTTP_202_ACCEPTED, response_model=JobOut)
def start_job(video_id: str, task_name: str, db: Session = Depends(get_db)):
    job = Job(video_id=video_id, task_name=task_name, status="queued")
    db.add(job)
    db.commit()
    db.refresh(job)

    # Attempt to enqueue a corresponding worker task when possible
    try:
        task_map = {
            "transcription": task_transcribe_video,
            "timeline_generation": task_generate_timeline,
            "full_pipeline": task_full_pipeline,
        }

        task_fn = task_map.get(task_name)
        if task_fn:
            rq_job = enqueue_job(task_fn, video_id)
            logger.info(f"[API] Enqueued task {task_name} for video {video_id} (rq_id={getattr(rq_job, 'id', None)})")
            try:
                job.status = 'enqueued'
                db.add(job)
                db.commit()
            except Exception:
                db.rollback()
                logger.debug("Failed to update DB job status to enqueued; continuing")
        else:
            logger.debug(f"[API] No worker mapping for task '{task_name}'; created DB job only")
    except Exception:
        logger.exception("[API] Failed to enqueue background task")

    return job

@router.patch("/{job_id}", response_model=JobOut)
def update_job(job_id: str, status: str, result_path: str | None = None, db: Session = Depends(get_db)):
    job = db.query(Job).filter(Job.id == job_id).one_or_none()
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    job.status = status
    if result_path is not None:
        job.result_path = result_path
    db.commit()
    db.refresh(job)
    return job
