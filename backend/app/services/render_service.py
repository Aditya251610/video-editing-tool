import os
import uuid
import logging
from typing import Optional, List

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logger import get_logger
from app.services.ffmpeg_service import concat_videos, insert_clip, replace_audio_segment, _tmp_path, _unique_filename, get_video_duration
from app.services.s3_service import upload_file
from app.models.video import Video
from app.models.job import Job
import requests

settings = get_settings()
logger = get_logger("render_service")

class RenderService:
    """
    RenderService:
      - Takes original video and processing assets (clips, voice-over, timeline segments)
      - Applies edits: merging clips, inserting B-roll, replacing audio, adding voice-over etc.
      - Produces the final rendered video file
      - Uploads final render to S3
      - Updates job status in DB
    """

    def __init__(self):
        self.settings = settings
        self.logger = logger

    def render_final_video(
        self,
        db: Session,
        video_local_path: str,
        video_id: str,
        clip_urls: Optional[List[str]] = None,
        voice_url: Optional[str] = None,
        timeline_segments: Optional[List[dict]] = None
    ) -> Optional[str]:
        """
        Full render pipeline for a given video:
        1. Download any required assets (voice, clips) if needed
        2. Perform video editing operations:
           - if clip_urls provided: fetch, concatenate or merge them
           - if voice_url provided: download and overlay/replace audio
           - if timeline_segments provided: may cut / reorder segments
        3. Save the output file locally
        4. Upload final render to S3
        5. Update Job status in DB
        Returns: S3 URL of final render or None on failure
        """

        try:
            # Step A: Determine working path
            temp_dir = os.path.join(os.path.abspath(self.settings.TEMP_DIR), video_id)
            os.makedirs(temp_dir, exist_ok=True)

            # For simplicity: assume original video or clips selection
            working_video_path = video_local_path

            # If multiple clip URLs: ideally download them, but for now if local clip paths provided, just concat
            if clip_urls:
                local_clip_paths = []
                for i, url in enumerate(clip_urls):
                    out_name = _unique_filename(f"clip{i}", "mp4")
                    out_path = os.path.join(temp_dir, out_name)
                    os.makedirs(os.path.dirname(out_path), exist_ok=True)
                    try:
                        with requests.get(url, stream=True, timeout=60) as r:
                            r.raise_for_status()
                            with open(out_path, "wb") as fh:
                                for chunk in r.iter_content(chunk_size=8192):
                                    if chunk:
                                        fh.write(chunk)
                        local_clip_paths.append(out_path)
                    except Exception as e:
                        self.logger.error(f"Failed to download clip {url}: {e}")
                        return None

                # Concatenate them
                out_filename = _unique_filename("final_concat", "mp4")
                working_video_path = concat_videos(local_clip_paths, output_filename=out_filename)
                self.logger.info(f"Concatenated clips for video {video_id}")

            # If voice_url provided → overlay or replace audio track
            if voice_url:
                # Download voice file (omitted)
                local_voice_path = os.path.join(temp_dir, _unique_filename("voicefile", "wav"))
                try:
                    with requests.get(voice_url, stream=True, timeout=60) as r:
                        r.raise_for_status()
                        with open(local_voice_path, "wb") as fh:
                            for chunk in r.iter_content(chunk_size=8192):
                                if chunk:
                                    fh.write(chunk)
                except Exception as e:
                    self.logger.error(f"Failed to download voice file {voice_url}: {e}")
                    local_voice_path = ""
                # Replace full audio track example
                out_filename = _unique_filename("with_voice", "mp4")
                working_video_path = replace_audio_segment(
                    video_path=working_video_path,
                    new_audio_path=local_voice_path,
                    start=0.0,
                    end=get_video_duration(working_video_path),
                    output_filename=out_filename
                )
                self.logger.info(f"Overlayed voice audio for video {video_id}")

            # At this point, working_video_path is your final file
            s3_key = f"renders/{video_id}/final.mp4"
            final_url = upload_file(working_video_path, s3_key)
            self.logger.info(f"Final video uploaded to S3: {s3_key}")

            # Update job status
            try:
                job = db.query(Job).filter(Job.video_id == video_id, Job.task_name == "render").one_or_none()
                if job:
                    job.status = "completed"
                    db.commit()
                    self.logger.info(f"Job status updated: render for video {video_id}")
            except Exception:
                db.rollback()
                self.logger.warning(f"No render job updated for video {video_id}")

            return final_url

        except Exception as e:
            self.logger.error(f"Render pipeline failed for video {video_id}: {e}")
            return None
