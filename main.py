"""
Entry point Meru.ai.

Placeholder untuk Sprint 1.
Akan diisi Discord bot di Sprint 3.
"""
from app.core.logger import get_logger
from app.database.schema import init_db

logger = get_logger(__name__)


def main() -> None:
    logger.info("Meru.ai — Sprint 1 (Foundation + Core)")
    init_db()
    logger.info("✅ Database ready. Jalankan `pytest tests/ -v` untuk verifikasi.")


if __name__ == "__main__":
    main()