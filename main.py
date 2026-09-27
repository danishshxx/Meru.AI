import sys

from app.core.logger import get_logger
from app.database.schema import init_db

logger = get_logger(__name__)


def main() -> None:
    logger.info("Meru.ai — Discord Foundation (Sprint 3 Commit 1)")

    # 1. Init DB (schema siap walau belum dipakai Discord)
    try:
        init_db()
    except Exception as e:
        logger.critical(f"Gagal inisialisasi database: {type(e).__name__}")
        sys.exit(1)

    # 2. Start Discord bot (lazy import supaya error config ter-handle rapi)
    try:
        from app.bot.client import run_bot
        run_bot()
    except KeyboardInterrupt:
        logger.info("Bot dihentikan oleh user.")
    except Exception as e:
        logger.critical(f"Bot berhenti karena error: {type(e).__name__}")
        sys.exit(1)


if __name__ == "__main__":
    main()