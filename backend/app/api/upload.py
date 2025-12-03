from fastapi import APIRouter, HTTPException, UploadFile, File, Depends, status
from uuid import uuid4
from pathlib import Path
import shutil
import os
import logging

from sqlalchemy.orm import Session
from sqlalchemy import exc

from app.db.session import get_db
from app.models.video import Video
from app.models.job import Job
from app.db.schemas import UploadResponse
from app.services.s3_service import upload_file, download_file
from app.workers.queue import enqueue_job
from app.workers.tasks import task_transcribe_video
from app.core.config import get_settings
from app.core.logger import get_logger

settings = get_settings()
logger = get_logger("api.upload")
router = APIRouter(prefix="/upload", tags=["Upload"])

ALLOWED_EXTENSIONS = {"mp4", "mov", "webm", "mkv"}
DEFAULT_MAX_UPLOAD = 500 * 1024 * 1024  # 500MB


def _get_max_upload_bytes() -> int:
    return getattr(settings, "MAX_UPLOAD_SIZE_BYTES", DEFAULT_MAX_UPLOAD)


def _validate_extension(filename: str) -> None:
    ext = Path(filename).suffix.lower().lstrip(".")
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unsupported file type.")


def _safe_temp_path(video_id: str) -> Path:
    base = Path(settings.TEMP_DIR).resolve()
    folder = base / video_id
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "input.mp4"


@router.post("/", response_model=UploadResponse, status_code=status.HTTP_201_CREATED)
def upload_video(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    """
    Upload a video file:
      - validate extension and size
      - stream to TEMP_DIR/<video_id>/input.mp4
      - upload to S3
      - create Video row and Job row (transcription)
      - return video_id
    """
    # Validate extension
    try:
        _validate_extension(file.filename)
    except HTTPException:
        raise

    # Optional: check content-length header if provided via UploadFile.headers
    max_bytes = _get_max_upload_bytes()
    content_length = None
    try:
        content_length = int(file.headers.get("content-length", 0)) if file.headers else 0
    except Exception:
        content_length = 0

    if content_length and content_length > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"File too large. Max allowed is {max_bytes} bytes."
        )

    video_id = str(uuid4())
    temp_path = _safe_temp_path(video_id)

    # Stream file to disk in chunks to avoid big memory usage
    try:
        with temp_path.open("wb") as out_f:
            # file.file is a SpooledTemporaryFile / file-like
            chunk_size = 1024 * 1024  # 1MB
            total = 0
            while True:
                chunk = file.file.read(chunk_size)
                if not chunk:
                    break
                out_f.write(chunk)
                total += len(chunk)
                if total > max_bytes:
                    raise HTTPException(
                        status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                        detail=f"File too large (exceeded {max_bytes} bytes limit)."
                    )
    except HTTPException:
        # re-raise size errors
        if temp_path.exists():
            try:
                temp_path.unlink()
            except Exception:
                pass
        raise
    except Exception as e:
        logger.error(f"Failed saving uploaded file to disk for video {video_id}: {e}")
        if temp_path.exists():
            try:
                temp_path.unlink()
            except Exception:
                pass
        raise HTTPException(status_code=500, detail="Failed to save uploaded file")

    # Create DB row: mark uploading -> uploaded after S3 success
    new_video = Video(
        id=video_id,
        filename=file.filename,
        s3_path="",  # fill after upload
        status="uploading"
    )

    try:
        db.add(new_video)
        db.commit()
        db.refresh(new_video)
    except exc.SQLAlchemyError as e:
        logger.error(f"DB error creating video row for {video_id}: {e}")
        # cleanup temp
        try:
            temp_path.unlink()
        except Exception:
            pass
        db.rollback()
        raise HTTPException(status_code=500, detail="DB error while creating video record")

    # Upload to S3
    s3_key = f"videos/{video_id}/input.mp4"
    try:
        s3_url = upload_file(str(temp_path), s3_key)
    except Exception as e:
        logger.error(f"S3 upload failed for {video_id}: {e}")
        # update video status
        try:
            new_video.status = "upload_failed"
            db.add(new_video)
            db.commit()
        except Exception:
            db.rollback()
        # cleanup temp
        try:
            temp_path.unlink()
        except Exception:
            pass
        raise HTTPException(status_code=500, detail="Failed to upload to storage")

    # Update DB video row with s3 url and status
    try:
        new_video.s3_path = s3_url
        new_video.status = "uploaded"
        db.add(new_video)
        db.commit()
        db.refresh(new_video)
    except exc.SQLAlchemyError as e:
        logger.error(f"DB error updating video after upload {video_id}: {e}")
        db.rollback()
        # still proceed, but inform user
        raise HTTPException(status_code=500, detail="DB error after upload")

    # Create a Job row for downstream processing (transcription)
    try:
        job = Job(video_id=video_id, task_name="transcription", status="queued")
        db.add(job)
        db.commit()
        db.refresh(job)
    except exc.SQLAlchemyError as e:
        logger.warning(f"Failed to create job row for video {video_id}: {e}")
        db.rollback()
        # Not fatal — upload succeeded and video row exists.

    # Enqueue the transcription task so the worker picks it up
    try:
        rq_job = enqueue_job(task_transcribe_video, video_id)
        logger.info(f"[API] Enqueued transcription job for video {video_id} (rq_id={getattr(rq_job, 'id', None)})")
        try:
            # mark DB job as enqueued so reenqueue scripts don't duplicate
            if 'job' in locals():
                job.status = 'enqueued'
                db.add(job)
                db.commit()
        except Exception:
            db.rollback()
            logger.debug("Failed to update DB job status to enqueued; continuing")
    except Exception:
        logger.exception(f"[API] Failed to enqueue transcription job for video {video_id}")

    # Optionally: cleanup temp files after upload
    try:
        # remove temp folder for this video
        tmp_folder = temp_path.parent
        if tmp_folder.exists():
            shutil.rmtree(tmp_folder, ignore_errors=True)
    except Exception as e:
        logger.debug(f"Failed to cleanup temp for {video_id}: {e}")

    logger.info(f"Upload completed: video_id={video_id}, s3_key={s3_key}")
    return UploadResponse(video_id=video_id, message="Upload successful")


@router.post("/fetch-local")
def fetch_local(video_id: str, db: Session = Depends(get_db)):
    """Download the uploaded video from S3 into the local TEMP_DIR so edit endpoints can operate.

    This is useful in development since uploads cleanup temp files after a successful S3 upload.
    """
    video = db.query(Video).filter(Video.id == video_id).first()
    if not video:
        raise HTTPException(status_code=404, detail="Video not found")

    temp_path = _safe_temp_path(video_id)
    s3_key = f"videos/{video_id}/input.mp4"

    try:
        download_file(s3_key, str(temp_path))
    except Exception as e:
        logger.error(f"Failed to fetch local from S3 for {video_id}: {e}")
        raise HTTPException(status_code=500, detail="Failed to download from storage")

    return {"video_id": video_id, "local_path": str(temp_path), "message": "Downloaded to temp"}
