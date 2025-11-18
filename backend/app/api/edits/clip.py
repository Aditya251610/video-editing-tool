from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.services.clip_service import ClipService

router = APIRouter(prefix="/edits/clip", tags=["Clip Editing"])
service = ClipService()


# ---------------------------------------------------------
# EXTRACT CLIP
# ---------------------------------------------------------
@router.post("/extract")
def extract_clip(
    video_id: str,
    start: float,
    end: float,
    db: Session = Depends(get_db)
):
    result = service.extract_clip(video_id, start, end, db)
    if result.get("error"):
        raise HTTPException(400, result["error"])
    return result


# ---------------------------------------------------------
# INSERT CLIP
# ---------------------------------------------------------
@router.post("/insert")
def insert_clip(
    video_id: str,
    clip_s3_url: str,
    timestamp: float,
    db: Session = Depends(get_db)
):
    result = service.insert_clip(video_id, clip_s3_url, timestamp, db)
    if result.get("error"):
        raise HTTPException(400, result["error"])
    return result


# ---------------------------------------------------------
# MERGE CLIPS
# ---------------------------------------------------------
@router.post("/merge")
def merge_clips(
    video_id: str,
    clip_urls: list[str],
    db: Session = Depends(get_db)
):
    result = service.merge_clips(video_id, clip_urls, db)
    if result.get("error"):
        raise HTTPException(400, result["error"])
    return result
