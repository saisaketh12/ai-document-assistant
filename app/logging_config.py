
import logging
import os

from contextvars import ContextVar
from logging.handlers import RotatingFileHandler
from pathlib import Path

_logging_configured = False

# Project directories
BASE_DIR = Path(__file__).resolve().parent.parent
LOG_DIR = BASE_DIR / "logs"
LOG_FILE = LOG_DIR / "app.log"


# Request ID available throughout the current request
request_id_context = ContextVar(
    "request_id",
    default="-"
)


class RequestIDFilter(logging.Filter):
    """
    Adds the current request ID to every log record.
    """

    def filter(self, record):
        record.request_id = request_id_context.get()
        return True



def configure_logging():
    """
    Configure application-wide console and file logging.
    """

    global _logging_configured

    if _logging_configured:
        return

    LOG_DIR.mkdir(parents=True, exist_ok=True)

    root_logger = logging.getLogger()

    root_logger.setLevel(
        os.getenv("LOG_LEVEL", "INFO").upper()
    )

    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)s | "
        "%(name)s | request_id=%(request_id)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S"
    )

    request_filter = RequestIDFilter()

    # Console handler
    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    console_handler.addFilter(request_filter)

    # Rotating file handler
    file_handler = RotatingFileHandler(
        LOG_FILE,
        maxBytes=5 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8"
    )

    file_handler.setFormatter(formatter)
    file_handler.addFilter(request_filter)

    root_logger.addHandler(console_handler)
    root_logger.addHandler(file_handler)

    _logging_configured = True

    root_logger.info("Application logging initialized.")
