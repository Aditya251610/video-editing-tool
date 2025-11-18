from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.services.voice_service import VoiceService

router = APIRouter(prefix="/edits/voice", tags=["Voice Editing"])
service = VoiceService()


@router.post("/clone")
def clone_voice(video_id: str, db: Session = Depends(get_db)):
    """
    Generates a cloned voice model from the video’s audio.
    """
    result = service.clone_voice(video_id, db)
    if result.get("error"):
        raise HTTPException(400, result["error"])
    return result


@router.post("/replace")
def replace_voice_segment(
    video_id: str,
    segment_id: str,
    new_text: str,
    db: Session = Depends(get_db)
):
    """
    Replace the audio in a timeline segment with newly generated AI voice.
    """
    result = service.replace_voice_segment_by_id(video_id, segment_id, new_text, db)
    if result.get("error"):
        raise HTTPException(400, result["error"])
    return result
