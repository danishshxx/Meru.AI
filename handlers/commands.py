import uuid
import logging

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

from database.db_queries import get_user, add_user, reset_session
from keyboards.inline import get_mode_keyboard

logger = logging.getLogger(__name__)

# Router khusus command (pesan yang diawali "/")
router = Router(name="commands")


# ============================================================
# /start  -> registrasi user baru + pesan sambutan
# ============================================================
@router.message(Command("start"))
async def cmd_start(message: Message) -> None:
    """
    Handler untuk command /start.
    Alur:
    1. Ambil telegram_id & username dari objek Message.
    2. Cek database: jika user belum ada -> daftarkan dengan session_id UUID baru.
       (Fungsi add_user otomatis memberi saldo default 15 koin.)
    3. Kirim pesan sambutan.
    """
    telegram_id = message.from_user.id
    username = message.from_user.username  # bisa None

    try:
        user = get_user(telegram_id)

        if user is None:
            # User baru -> generate session_id & daftarkan
            session_id = str(uuid.uuid4())
            add_user(
                telegram_id=telegram_id,
                username=username,
                session_id=session_id,
            )
            logger.info(f"👤 Registrasi user baru: {telegram_id}")

            welcome_text = (
                f"Halo <b>{message.from_user.full_name}</b>! 👋\n\n"
                "Selamat datang di <b>AI Bot</b>.\n"
                "Kamu mendapatkan <b>15 koin gratis</b> untuk mencoba. 🎁\n\n"
                "<b>Perintah yang tersedia:</b>\n"
                "• /mode  — ganti mode AI (General/Coding/Riset)\n"
                "• /clear — reset sesi obrolan\n"
                "• /topup — isi ulang koin\n\n"
                "Langsung kirim pertanyaanmu ya! 🚀"
            )
        else:
            # User lama -> sapa kembali, tampilkan sisa saldo
            welcome_text = (
                f"Halo lagi, <b>{message.from_user.full_name}</b>! 👋\n"
                f"Sisa koin kamu: <b>{user['saldo_koin']}</b> 🪙\n"
                f"Mode aktif: <b>{user['active_mode']}</b>\n\n"
                "Kirim pertanyaanmu atau ketik /mode untuk ganti mode."
            )

        await message.answer(welcome_text)

    except Exception as e:
        logger.error(f"❌ Error di /start untuk {telegram_id}: {e}", exc_info=True)
        await message.answer("⚠️ Terjadi kesalahan saat memproses /start. Coba lagi ya.")


# ============================================================
# /clear  -> reset session_id (AI "lupa" obrolan sebelumnya)
# ============================================================
@router.message(Command("clear"))
async def cmd_clear(message: Message) -> None:
    """
    Handler untuk command /clear.
    Mengganti session_id user dengan UUID baru sehingga konteks
    percakapan sebelumnya tidak lagi dikirim ke AI.
    """
    telegram_id = message.from_user.id

    try:
        # Pastikan user sudah terdaftar
        user = get_user(telegram_id)
        if user is None:
            await message.answer(
                "Kamu belum terdaftar. Ketik /start dulu ya 🙏"
            )
            return

        new_session_id = str(uuid.uuid4())
        success = reset_session(telegram_id, new_session_id)

        if success:
            await message.answer(
                "🧹 <b>Memori AI telah di-reset.</b>\n"
                "AI sudah melupakan obrolan sebelumnya dan siap memulai topik baru."
            )
        else:
            await message.answer("⚠️ Gagal reset sesi. Coba beberapa saat lagi.")

    except Exception as e:
        logger.error(f"❌ Error di /clear untuk {telegram_id}: {e}", exc_info=True)
        await message.answer("⚠️ Terjadi kesalahan saat reset sesi.")


# ============================================================
# /mode  -> tampilkan inline keyboard pilihan mode AI
# ============================================================
@router.message(Command("mode"))
async def cmd_mode(message: Message) -> None:
    """
    Handler untuk command /mode.
    Menampilkan 3 tombol inline untuk memilih mode AI.
    Logika penggantian mode ada di handlers/callbacks.py.
    """
    telegram_id = message.from_user.id

    try:
        user = get_user(telegram_id)
        if user is None:
            await message.answer(
                "Kamu belum terdaftar. Ketik /start dulu ya 🙏"
            )
            return

        await message.answer(
            f"🎛 <b>Pilih mode AI yang ingin kamu gunakan:</b>\n\n"
            f"Mode saat ini: <b>{user['active_mode']}</b>",
            reply_markup=get_mode_keyboard(),
        )

    except Exception as e:
        logger.error(f"❌ Error di /mode untuk {telegram_id}: {e}", exc_info=True)
        await message.answer("⚠️ Terjadi kesalahan saat menampilkan mode.")