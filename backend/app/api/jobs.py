from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from typing import List

from app.db.session import get_db
from app.models.job import Job
from pydantic import BaseModel

router = APIRouter(prefix="/jobs", tags=["Jobs"])

# Pydantic response schema
class JobOut(BaseModel):
    id: str
    video_id: str
    task_name: str
    status: str
    created_at: str
    started_at: str | None = None
    finished_at: str | None = None
    result_path: str | None = None

    class Config:
        orm_mode = True

@router.get("/{video_id}", response_model=List[JobOut])
def get_jobs_for_video(video_id: str, db: Session = Depends(get_db)):
    jobs = db.query(Job).filter(Job.video_id == video_id).order_by(Job.created_at.desc()).all()
    if not jobs:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No jobs found for that video")
    return jobs

@router.post("/{video_id}/{task_name}", status_code=status.HTTP_202_ACCEPTED, response_model=JobOut)
def start_job(video_id: str, task_name: str, db: Session = Depends(get_db)):
    job = Job(video_id=video_id, task_name=task_name, status="queued")
    db.add(job)
    db.commit()
    db.refresh(job)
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
