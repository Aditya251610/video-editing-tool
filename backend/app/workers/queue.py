from redis import Redis
from rq import Queue
from app.core.config import get_settings
import logging
import ssl

settings = get_settings()
logger = logging.getLogger("queue")


def get_redis_connection():
    """Return a Redis connection. Try to connect using the configured URL.

    If the initial connection fails due to an SSL handshake error (common when
    the URL uses `rediss://` but the server expects plain TCP), retry using a
    non-SSL `redis://` URL as a fallback and log a warning.
    """
    url = getattr(settings, "REDIS_URL", None)
    if not url:
        raise RuntimeError("REDIS_URL not configured in settings")

    # First attempt: use the URL as-provided (supports rediss://)
    try:
        # RQ expects raw bytes for some operations (it may call .decode()), so
        # ensure we do NOT set decode_responses=True here. Use binary responses.
        conn = Redis.from_url(url, decode_responses=False)
        # quick health check
        conn.ping()
        logger.info("[QUEUE] Connected to Redis")
        return conn
    except Exception as e:
        logger.exception(f"[QUEUE] Redis connection failed (initial): {e}")

    # If the URL used TLS (rediss://), try a non-SSL fallback
    if url.startswith("rediss://"):
        try:
            fallback_url = url.replace("rediss://", "redis://", 1)
            logger.warning("[QUEUE] Retrying Redis connection without SSL (fallback to redis://)")
            conn2 = Redis.from_url(fallback_url, decode_responses=False)
            conn2.ping()
            logger.warning("[QUEUE] Connected to Redis using non-SSL fallback. Verify your REDIS_URL scheme.")
            return conn2
        except Exception as e2:
            logger.exception(f"[QUEUE] Redis non-SSL fallback failed: {e2}")

    # No fallback succeeded
    raise RuntimeError("Failed to connect to Redis (see logs for details)")


def get_queue(queue_name: str = "default"):
    conn = get_redis_connection()
    return Queue(name=queue_name, connection=conn)


def enqueue_job(func, *args, queue_name: str = "default", **kwargs):
    queue = get_queue(queue_name)
    job = queue.enqueue(func, *args, **kwargs)
    try:
        logger.info(f"[QUEUE] Enqueued job {job.id} for task {getattr(func, '__name__', str(func))}")
    except Exception:
        logger.info(f"[QUEUE] Enqueued job {getattr(job, 'id', '<unknown>')}")
    return job


def enqueue_in(func, *args, delay_seconds: int = 60, queue_name: str = "default", **kwargs):
    """Enqueue `func` to run after `delay_seconds` seconds."""
    from datetime import timedelta

    queue = get_queue(queue_name)
    job = queue.enqueue_in(timedelta(seconds=delay_seconds), func, *args, **kwargs)
    try:
        logger.info(f"[QUEUE] Scheduled job {job.id} for task {getattr(func, '__name__', str(func))} in {delay_seconds}s")
    except Exception:
        logger.info(f"[QUEUE] Scheduled job {getattr(job, 'id', '<unknown>')}")
    return job
