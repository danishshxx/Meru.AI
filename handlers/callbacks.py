import logging

from aiogram import Router, F
from aiogram.types import CallbackQuery

from database.db_queries import get_user, update_mode

logger = logging.getLogger(__name__)

router = Router(name="callbacks")


# Mapping callback_data -> (nama mode di DB, label tampilan)
MODE_MAP = {
    "mode_general":  ("general",  "💬 Chat Biasa"),
    "mode_coding":   ("coding",   "💻 Mode Coding"),
    "mode_research": ("research", "🔬 Mode Riset"),
}


# ============================================================
# Handler klik tombol mode (mode_general, mode_coding, mode_research)
# ============================================================
@router.callback_query(F.data.startswith("mode_"))
async def handle_mode_callback(callback: CallbackQuery) -> None:
    """
    Menangkap klik tombol inline untuk memilih mode AI.
    Alur:
    1. Ambil telegram_id dari callback.from_user.
    2. Map callback_data ke nama mode internal.
    3. Update kolom active_mode di DB.
    4. Jawab callback & edit pesan lama.
    """
    telegram_id = callback.from_user.id
    callback_data = callback.data

    # Validasi callback_data
    if callback_data not in MODE_MAP:
        await callback.answer("❌ Mode tidak dikenali.", show_alert=True)
        return

    mode_db, mode_label = MODE_MAP[callback_data]

    try:
        # Pastikan user sudah terdaftar
        user = get_user(telegram_id)
        if user is None:
            await callback.answer(
                "Kamu belum terdaftar. Ketik /start dulu ya.",
                show_alert=True
            )
            return

        # Update mode di DB
        success = update_mode(telegram_id, mode_db)

        if not success:
            await callback.answer("⚠️ Gagal mengubah mode. Coba lagi.", show_alert=True)
            return

        # Jawab callback (toast kecil di atas layar user)
        await callback.answer("Mode berhasil diubah! ✅")

        # Edit pesan sebelumnya jadi info mode aktif
        try:
            await callback.message.edit_text(
                f"🎛 <b>Mode aktif:</b> {mode_label}\n\n"
                f"Kirim pertanyaanmu sekarang, AI akan menyesuaikan gaya jawabannya."
            )
        except Exception as edit_err:
            # Kadang Telegram nolak edit kalau teks sama persis -> abaikan
            logger.warning(f"⚠️ Gagal edit pesan callback: {edit_err}")

    except Exception as e:
        logger.error(f"❌ Error di handle_mode_callback untuk {telegram_id}: {e}", exc_info=True)
        await callback.answer("⚠️ Terjadi kesalahan.", show_alert=True)