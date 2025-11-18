from sqlalchemy import Column, String, DateTime, ForeignKey, JSON, Float
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship
from uuid import uuid4
from datetime import datetime
from app.db.base import Base

class Timeline(Base):
    __tablename__ = "timelines"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    video_id = Column(UUID(as_uuid=True), ForeignKey("videos.id"), nullable=False)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    status = Column(String, default="processing")      
    error = Column(String, nullable=True)
    ai_summary = Column(String, nullable=True)        

    video = relationship("Video", back_populates="timeline")
    segments = relationship("TimelineSegment", back_populates="timeline", cascade="all, delete")


class TimelineSegment(Base):
    __tablename__ = "timeline_segments"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    timeline_id = Column(UUID(as_uuid=True), ForeignKey("timelines.id"), nullable=False)

    start_time = Column(Float, nullable=False)
    end_time = Column(Float, nullable=False)
    segment_type = Column(String, nullable=False)  # e.g., emotion, voice_shift, highlight
    payload = Column(JSON, nullable=True)           # optional AI metadata

    timeline = relationship("Timeline", back_populates="segments")
