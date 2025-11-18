import logging
import os
from app.core.config import get_settings

settings = get_settings()

LOG_DIR = settings.TEMP_DIR + "logs"
LOG_FILE = f"{LOG_DIR}/app.log"

if not os.path.exists(LOG_DIR):
    os.makedirs(LOG_DIR, exist_ok=True)


def get_logger(name: str = "app"):
    logger = logging.getLogger(name)

    if logger.handlers:
        return logger

    logger.setLevel(logging.INFO)

    log_format = logging.Formatter(
        "[%(asctime)s] | %(levelname)s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(log_format)

    file_handler = logging.FileHandler(LOG_FILE, encoding="utf-8")
    file_handler.setFormatter(log_format)

    logger.addHandler(console_handler)
    logger.addHandler(file_handler)

    return logger
