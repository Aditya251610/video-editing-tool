from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
import os

from app.db.session import get_db
from app.models.video import Video
from app.services.emotion_service import EmotionService
from app.services.s3_service import download_file
from app.core.config import get_settings

router = APIRouter(prefix="/edits/emotion", tags=["Emotion Analysis"])
service = EmotionService()
settings = get_settings()


@router.post("/analyze")
def emotion_analysis(video_id: str, db: Session = Depends(get_db)):
    """
    Analyze emotional tone of a video's audio track.
    Steps:
    - fetch video from DB
    - load local temp file
    - run emotion analysis
    - upload JSON to S3
    """

    video = db.query(Video).filter(Video.id == video_id).first()
    if not video:
        raise HTTPException(404, "Video not found")

    local_path = f"{settings.TEMP_DIR}/{video_id}/input.mp4"
    # If the local temp file was removed after upload, attempt to download from S3
    if not os.path.exists(local_path):
        s3_key = f"videos/{video_id}/input.mp4"
        try:
            download_file(s3_key, local_path)
        except Exception as e:
            raise HTTPException(500, "Local video not present and failed to download from storage")

    result_url = service.process_emotion_for_video(local_path, video_id)

    if not result_url:
        raise HTTPException(500, "Emotion analysis failed")

    return {
        "video_id": video_id,
        "emotion_timeline_url": result_url,
        "message": "Emotion analysis completed"
    }
