import sys
import asyncio
import os
from loguru import logger

_db = None

LOG_FORMAT = "[{time:YYYY-MM-DD HH:mm:ss}] [{level}] [{extra[module]}] {message}"


def setup_logger(log_dir: str = "logs", db=None) -> None:
    global _db
    _db = db

    os.makedirs(log_dir, exist_ok=True)

    logger.remove()

    logger.add(
        sys.stderr,
        level="INFO",
        format=LOG_FORMAT,
    )

    logger.add(
        f"{log_dir}/app.log",
        level="DEBUG",
        format=LOG_FORMAT,
        rotation="10 MB",
        retention="7 days",
        encoding="utf-8",
    )

    if db is not None:
        logger.add(_db_sink, level="INFO", format="{message}")


def _db_sink(message) -> None:
    if _db is None:
        return
    record = message.record
    level = record["level"].name
    module = record["extra"].get("module", "unknown")
    msg = record["message"]
    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            asyncio.create_task(_db.log(level, module, msg))
    except RuntimeError:
        pass


def get_logger(module_name: str):
    return logger.bind(module=module_name)
