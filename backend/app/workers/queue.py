from redis import Redis
from rq import Queue
from app.core.config import get_settings
import logging

settings = get_settings()
logger = logging.getLogger("queue")


def get_redis_connection():
    try:
        conn = Redis.from_url(
            settings.REDIS_URL,
            decode_responses=True,
            ssl=True,              
            ssl_cert_reqs=None     
        )
        logger.info("✓ Connected to Redis")
        return conn
    except Exception as e:
        logger.error(f"❌ Redis connection failed: {e}")
        raise


def get_queue(queue_name: str = "video-tasks"):
    conn = get_redis_connection()
    return Queue(name=queue_name, connection=conn)


def enqueue_job(func, *args, queue_name: str = "video-tasks", **kwargs):
    queue = get_queue(queue_name)
    job = queue.enqueue(func, *args, **kwargs)
    logger.info(f"✓ Job enqueued: {job.id}")
    return job
