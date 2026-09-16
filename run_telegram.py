import asyncio
import logging
import os
import sys
from dotenv import load_dotenv

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage

# Inisialisasi database
from database.db_core import init_db

# Router dari tiap modul handler
from handlers.commands import router as commands_router
from handlers.callbacks import router as callbacks_router
from handlers.messages import router as messages_router

# ==================== SETUP AWAL ====================
load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
if not BOT_TOKEN:
    sys.exit("❌ BOT_TOKEN tidak ditemukan di .env. Pastikan file .env sudah benar.")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)


# ==================== FUNGSI UTAMA ====================
async def main() -> None:
    """
    Entry point bot Telegram.
    Urutan:
    1. Inisialisasi tabel database.
    2. Setup Bot & Dispatcher.
    3. Daftarkan semua router (commands, callbacks, messages).
    4. Hapus webhook & mulai polling.
    """
    # 1. Database
    try:
        init_db()
        logger.info("✅ Database siap.")
    except Exception as e:
        logger.critical(f"❌ Gagal inisialisasi database: {e}")
        sys.exit(1)

    # 2. Bot & Dispatcher
    bot = Bot(
        token=BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher(storage=MemoryStorage())

    # 3. Daftarkan router
    #    PENTING: commands didaftarkan lebih dulu agar pesan "/..." tidak
    #    ditangkap oleh handler F.text di messages.py
    dp.include_router(commands_router)
    dp.include_router(callbacks_router)
    dp.include_router(messages_router)

    # 4. Mulai polling
    try:
        await bot.delete_webhook(drop_pending_updates=True)
        logger.info("🤖 Bot mulai polling... Tekan Ctrl+C untuk stop.")
        await dp.start_polling(bot)
    except Exception as e:
        logger.critical(f"❌ Error saat polling: {e}", exc_info=True)
    finally:
        await bot.session.close()
        logger.info("🔌 Sesi bot ditutup.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("🛑 Bot dihentikan oleh user.")
    except Exception as e:
        logger.critical(f"💥 Error fatal: {e}", exc_info=True)