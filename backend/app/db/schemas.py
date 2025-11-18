from pydantic import BaseModel
from datetime import datetime

class UploadResponse(BaseModel):
    video_id: str
    message: str

class VideoBase(BaseModel):
    id: str
    filename: str
    s3_path: str

class VideoOut(VideoBase):
    uploaded_at: datetime