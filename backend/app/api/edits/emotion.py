from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
import os

from app.db.session import get_db
from app.models.video import Video
from app.services.emotion_service import EmotionService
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
    if not os.path.exists(local_path):
        raise HTTPException(400, "Local video file not found. Run upload step first.")

    result_url = service.process_emotion_for_video(local_path, video_id)

    if not result_url:
        raise HTTPException(500, "Emotion analysis failed")

    return {
        "video_id": video_id,
        "emotion_timeline_url": result_url,
        "message": "Emotion analysis completed"
    }
