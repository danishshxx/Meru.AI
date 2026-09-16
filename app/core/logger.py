import logging
import sys

from app.core.config import settings

# Format log
_LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

_configured = False


def _configure_root() -> None:
    """Setup root logger sekali saja."""
    global _configured
    if _configured:
        return

    logging.basicConfig(
        level=getattr(logging, settings.LOG_LEVEL, logging.INFO),
        format=_LOG_FORMAT,
        datefmt=_DATE_FORMAT,
        stream=sys.stdout,
    )
    _configured = True


def get_logger(name: str) -> logging.Logger:
    """
    Ambil logger untuk modul tertentu.
    Contoh: logger = get_logger(__name__)
    """
    _configure_root()
    return logging.getLogger(name)