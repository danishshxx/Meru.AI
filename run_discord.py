"""
Entry point untuk bot Discord.
Jalankan dengan: python run_discord.py
"""

import asyncio
import logging
import os
import sys

from dotenv import load_dotenv

# Muat .env lebih awal
load_dotenv()

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)


# Cek token Discord
DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
if not DISCORD_TOKEN:
    sys.exit("❌ DISCORD_TOKEN tidak ditemukan di .env")


async def main():
    # Import di dalam fungsi agar .env & logging sudah siap sebelum modul lain di-load
    from database.db_core import init_db
    from discord_app.discord_bot import bot

    # Inisialisasi database (kalau belum ada tabelnya)
    try:
        init_db()
        logger.info("✅ Database siap.")
    except Exception as e:
        logger.critical(f"❌ Gagal inisialisasi database: {e}")
        sys.exit(1)

    try:
        logger.info("🤖 Bot Discord mulai berjalan...")
        await bot.start(DISCORD_TOKEN)
    except KeyboardInterrupt:
        logger.info("🛑 Bot Discord dihentikan oleh user.")
    except Exception as e:
        logger.critical(f"❌ Error fatal Discord bot: {e}", exc_info=True)
    finally:
        await bot.close()
        logger.info("🔌 Sesi Discord ditutup.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        pass