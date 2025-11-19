import os
import uuid
import logging
from typing import List, Optional

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logger import get_logger
from app.services.ffmpeg_service import (
    cut_video_segment,
    concat_videos,
    insert_clip as ffmpeg_insert_clip,
    _unique_filename,
)
from app.services.s3_service import upload_file
from app.models.video import Video
from app.models.job import Job
import requests

settings = get_settings()
logger = get_logger("clip_service")


class ClipService:
    """
    ClipService:
      - Extract segments
      - Insert clips at timeline positions
      - Merge multiple clips
      - Upload results to S3
    """

    def __init__(self):
        self.settings = settings

    # ---------------------------------------------------------
    # EXTRACT CLIP
    # ---------------------------------------------------------
    def extract_clip(self, video_id: str, start: float, end: float, db: Session):
        try:
            video = db.query(Video).filter(Video.id == video_id).first()
            if not video:
                return {"error": "Video not found"}

            local_video_path = f"{self.settings.TEMP_DIR}/{video_id}/input.mp4"
            if not os.path.exists(local_video_path):
                # Try to download from S3 using our helper (expects S3 key)
                s3_key = f"videos/{video_id}/input.mp4"
                try:
                    from app.services.s3_service import download_file
                    os.makedirs(os.path.dirname(local_video_path), exist_ok=True)
                    download_file(s3_key, local_video_path)
                except Exception:
                    # fallback: if video.s3_path is a presigned URL, stream it
                    if getattr(video, "s3_path", None):
                        try:
                            import requests
                            os.makedirs(os.path.dirname(local_video_path), exist_ok=True)
                            with requests.get(video.s3_path, stream=True, timeout=60) as r:
                                r.raise_for_status()
                                with open(local_video_path, "wb") as fh:
                                    for chunk in r.iter_content(chunk_size=8192):
                                        if chunk:
                                            fh.write(chunk)
                        except Exception as e:
                            logger.error(f"Failed to fetch local video for clipping: {e}")
                            return {"error": "Local video file not found. Upload first."}
                    else:
                        return {"error": "Local video file not found. Upload first."}

            output_name = _unique_filename("clip", "mp4")
            local_clip = cut_video_segment(local_video_path, start, end, output_filename=output_name)

            s3_key = f"clips/{video_id}/{output_name}"
            s3_url = upload_file(local_clip, s3_key)

            return {"success": True, "clip_url": s3_url}

        except Exception as e:
            logger.error(f"Extract clip failed: {e}")
            return {"error": str(e)}

    # ---------------------------------------------------------
    # INSERT CLIP
    # ---------------------------------------------------------
    def insert_clip(self, video_id: str, clip_s3_url: str, timestamp: float, db: Session):
        try:
            video = db.query(Video).filter(Video.id == video_id).first()
            if not video:
                return {"error": "Video not found"}

            local_video_path = f"{self.settings.TEMP_DIR}/{video_id}/input.mp4"
            if not os.path.exists(local_video_path):
                return {"error": "Local video file not found. Upload first."}

            # Download clip for insertion
            clip_local = f"{self.settings.TEMP_DIR}/{video_id}/insert_clip.mp4"
            os.makedirs(os.path.dirname(clip_local), exist_ok=True)
            try:
                with requests.get(clip_s3_url, stream=True, timeout=60) as r:
                    r.raise_for_status()
                    with open(clip_local, "wb") as fh:
                        for chunk in r.iter_content(chunk_size=8192):
                            if chunk:
                                fh.write(chunk)
            except Exception as e:
                logger.error(f"Failed to download clip for insertion: {e}")
                return {"error": "Failed to download clip"}

            output_name = _unique_filename("inserted", "mp4")
            local_output = ffmpeg_insert_clip(local_video_path, clip_local, timestamp, output_filename=output_name)

            s3_key = f"clips/{video_id}/{output_name}"
            s3_url = upload_file(local_output, s3_key)

            return {"success": True, "output_url": s3_url}

        except Exception as e:
            logger.error(f"Insert clip failed: {e}")
            return {"error": str(e)}

    # ---------------------------------------------------------
    # MERGE MULTIPLE CLIPS
    # ---------------------------------------------------------
    def merge_clips(self, video_id: str, clip_ids: List[str], db: Session):
        """
        clip_ids = list of S3 URLs
        """
        try:
            local_paths = []
            for url in clip_ids:
                out_name = _unique_filename("mergeclip", "mp4")
                out_path = f"{self.settings.TEMP_DIR}/{video_id}/{out_name}"
                os.makedirs(os.path.dirname(out_path), exist_ok=True)
                try:
                    with requests.get(url, stream=True, timeout=60) as r:
                        r.raise_for_status()
                        with open(out_path, "wb") as fh:
                            for chunk in r.iter_content(chunk_size=8192):
                                if chunk:
                                    fh.write(chunk)
                except Exception as e:
                    logger.error(f"Failed to download clip {url}: {e}")
                    return {"error": f"Failed to download clip: {url}"}
                local_paths.append(out_path)

            output_name = _unique_filename("merged", "mp4")
            merged_path = concat_videos(local_paths, output_filename=output_name)

            s3_key = f"clips/{video_id}/{output_name}"
            s3_url = upload_file(merged_path, s3_key)

            return {"success": True, "merged_url": s3_url}

        except Exception as e:
            logger.error(f"Merge clips failed: {e}")
            return {"error": str(e)}
