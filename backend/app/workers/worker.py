import os
import time
import logging
from redis import Redis
from rq import Queue
from rq.worker import Worker
try:
    # SimpleWorker location varies between rq versions; prefer importing from rq.worker
    from rq.worker import SimpleWorker
except Exception:
    SimpleWorker = None
from app.core.config import get_settings
from app.workers.queue import get_redis_connection

settings = get_settings()
logger = logging.getLogger("worker")


class LoggingWorker(Worker):
    def perform_job(self, job, queue, *args, **kwargs):
        logger.info(f"[WORKER] Received job: {job.id} {getattr(job, 'func_name', getattr(job, 'func_name', ''))}")
        start = time.time()
        logger.info("[WORKER] Running task...")
        try:
            result = super().perform_job(job, queue, *args, **kwargs)
            duration = time.time() - start
            logger.info(f"[WORKER] Task finished in {duration:.2f} seconds")
            return result
        except Exception:
            logger.exception("[WORKER] Task failed with exception")
            raise


class LoggingSimpleWorker(SimpleWorker):
    def perform_job(self, job, queue, *args, **kwargs):
        logger.info(f"[WORKER] (simple) Received job: {job.id} {getattr(job, 'func_name', getattr(job, 'func_name', ''))}")
        start = time.time()
        logger.info("[WORKER] (simple) Running task...")
        try:
            result = super().perform_job(job, queue, *args, **kwargs)
            duration = time.time() - start
            logger.info(f"[WORKER] (simple) Task finished in {duration:.2f} seconds")
            return result
        except Exception:
            logger.exception("[WORKER] (simple) Task failed with exception")
            raise


def run_worker(queue_name: str = "default"):
    logger.info("[WORKER] Starting worker...")
    conn = get_redis_connection()

    # import tasks module so functions are available for RQ to resolve
    try:
        import app.workers.tasks  # noqa: F401
    except Exception:
        logger.exception("[WORKER] Failed importing tasks module")

    q = Queue(name=queue_name, connection=conn)

    # On Windows, os.fork is not available; use SimpleWorker (non-forking) when available
    if os.name == "nt":
        if SimpleWorker is not None:
            logger.info("[WORKER] Detected Windows platform — using non-forking SimpleWorker")
            worker = LoggingSimpleWorker([q], connection=conn)
        else:
            logger.warning("[WORKER] SimpleWorker not available in this rq version; using LoggingWorker (may attempt to fork and fail)")
            worker = LoggingWorker([q], connection=conn)
    else:
        worker = LoggingWorker([q], connection=conn)

    try:
        worker.work()
    except KeyboardInterrupt:
        logger.info("[WORKER] Stopped by KeyboardInterrupt")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    run_worker()
