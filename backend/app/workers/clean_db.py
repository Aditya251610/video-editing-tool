"""Interactive DB cleanup utility.

Usage:
  python -m app.workers.clean_db

This will show the number of rows in these tables and require typing
`DELETE` (all caps) to proceed. It's deliberately interactive to avoid
accidental data loss.
"""
import logging
import sqlalchemy.exc as sa_exc
from app.db.session import SessionLocal
from app.models.job import Job
from app.models.timeline import Timeline, TimelineSegment
from app.models.video import Video


def main():
    logging.basicConfig(level=logging.INFO)
    logger = logging.getLogger("clean_db")

    db = SessionLocal()
    try:
        def safe_count(model):
            try:
                return db.query(model).count()
            except sa_exc.ProgrammingError as e:
                logger.warning(
                    "Table for %s missing or not migrated: %s; treating count as 0",
                    getattr(model, "__name__", str(model)),
                    e,
                )
                db.rollback()
                return 0
            except Exception:
                logger.exception("Error counting rows for %s", getattr(model, "__name__", model))
                db.rollback()
                return 0

        jobs_count = safe_count(Job)
        segments_count = safe_count(TimelineSegment)
        timelines_count = safe_count(Timeline)
        videos_count = safe_count(Video)

        logger.info("Database cleanup preview:")
        logger.info(f"  Jobs: {jobs_count}")
        logger.info(f"  TimelineSegments: {segments_count}")
        logger.info(f"  Timelines: {timelines_count}")
        logger.info(f"  Videos: {videos_count}")

        confirm = input("Type DELETE to permanently remove these rows (or anything else to cancel): ")
        if confirm != "DELETE":
            logger.info("Cancelled. No changes made.")
            return

        # Delete in an order that avoids foreign key problems. Each delete is
        # guarded so if the underlying table doesn't exist we log and continue.
        def safe_delete(model, friendly_name=None):
            friendly = friendly_name or getattr(model, "__name__", str(model))
            try:
                logger.info("Deleting %s...", friendly)
                db.query(model).delete(synchronize_session=False)
                db.commit()
            except sa_exc.ProgrammingError as e:
                logger.warning("Could not delete %s: table missing or not migrated: %s", friendly, e)
                db.rollback()
            except Exception:
                logger.exception("Unexpected error deleting %s", friendly)
                db.rollback()

        safe_delete(Job, "jobs")
        safe_delete(TimelineSegment, "timeline segments")
        safe_delete(Timeline, "timelines")
        safe_delete(Video, "videos")

        logger.info("DB cleanup attempt complete.")
    finally:
        db.close()


if __name__ == "__main__":
    main()
