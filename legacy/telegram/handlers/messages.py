import logging

from aiogram import Router, F
from aiogram.types import Message

from database.db_queries import get_user, update_saldo
from services.ai_gemini import generate_answer

logger = logging.getLogger(__name__)

router = Router(name="messages")


# System instruction per mode (sinkron dengan active_mode di DB)
SYSTEM_PROMPTS = {
    "general": (
        "Kamu adalah asisten AI yang ramah, santai, dan jelas. "
        "Jawab dengan singkat tapi informatif."
    ),
    "coding": (
        "Kamu adalah senior software engineer. "
        "Jawab dengan penjelasan teknis + contoh kode yang rapi. "
        "Selalu bungkus kode dalam blok kode."
    ),
    "research": (
        "Kamu adalah seorang peneliti. "
        "Jawab dengan penjelasan mendalam, terstruktur, dan sebutkan konteks/rujukan bila perlu."
    ),
}


# ============================================================
# Handler chat teks biasa (semua teks yang bukan command)
# ============================================================
@router.message(F.text)
async def handle_chat(message: Message) -> None:
    """
    Handler utama untuk chat dari user.
    Alur:
    1. Cek user terdaftar & saldo koin.
    2. Kirim pesan sementara "⏳ Sedang memproses...".
    3. Panggil Gemini API via generate_answer().
    4. Potong 1 koin.
    5. Edit pesan sementara jadi jawaban AI.
    """
    telegram_id = message.from_user.id
    user_text = message.text.strip() if message.text else ""

    if not user_text:
        await message.answer("Kirim pertanyaan dalam bentuk teks ya 🙏")
        return

    # Pesan sementara yang nanti akan di-edit
    processing_msg: Message | None = None

    try:
        # 1. Cek user terdaftar
        user = get_user(telegram_id)
        if user is None:
            await message.answer("Kamu belum terdaftar. Ketik /start dulu ya 🙏")
            return

        # 2. Cek saldo koin
        if user["saldo_koin"] <= 0:
            await message.answer(
                "🪙 <b>Saldo koin habis.</b>\n\n"
                "Silakan topup dulu yak biar bisa lanjut ngobrol. 😄"
            )
            return

        # 3. Kirim pesan "sedang memproses"
        processing_msg = await message.answer("⏳ <i>Sedang memproses...</i>")

        # 4. Siapkan system instruction sesuai mode aktif
        active_mode = user["active_mode"] or "general"
        system_instruction = SYSTEM_PROMPTS.get(active_mode, SYSTEM_PROMPTS["general"])

        # 5. Panggil AI
        #    Catatan: history belum disimpan ke DB di MVP ini,
        #    jadi kita kirim prompt tunggal. (Bisa dikembangkan nanti
        #    dengan menyimpan riwayat per session_id.)
        answer = generate_answer(
            prompt=user_text,
            history=[],
            system_instruction=system_instruction,
        )

        # 6. Potong 1 koin setelah AI berhasil merespon
        update_saldo(telegram_id, -1)

        # 7. Edit pesan "sedang memproses" -> jawaban AI
        #    Gunakan try-except khusus untuk error formatting Telegram
        #    (kalau AI ngasih teks dengan karakter HTML yang aneh).
        try:
            await processing_msg.edit_text(answer)
        except Exception as fmt_err:
            logger.warning(f"⚠️ Gagal edit pesan (kemungkinan format): {fmt_err}")
            # Fallback: kirim sebagai plain text tanpa parse mode
            try:
                await processing_msg.edit_text(
                    answer,
                    parse_mode=None  # nonaktifkan HTML parsing
                )
            except Exception as fallback_err:
                logger.error(f"❌ Fallback edit juga gagal: {fallback_err}")
                await message.answer(
                    "⚠️ Jawaban AI terlalu panjang/kompleks untuk ditampilkan. "
                    "Coba pertanyaan lain ya."
                )
                return

        # 8. Info sisa saldo kalau sudah menipis
        sisa = user["saldo_koin"] - 1
        if 0 < sisa <= 3:
            await message.answer(
                f"⚠️ Sisa koin kamu tinggal <b>{sisa}</b>. Ketik /topup untuk isi ulang."
            )

    except Exception as e:
        logger.error(f"❌ Error di handle_chat untuk {telegram_id}: {e}", exc_info=True)
        # Kalau pesan processing sudah terkirim, edit jadi pesan error
        if processing_msg is not None:
            try:
                await processing_msg.edit_text(
                    "⚠️ Terjadi kesalahan saat memproses pesanmu. Coba lagi ya."
                )
            except Exception:
                await message.answer("⚠️ Terjadi kesalahan. Coba lagi ya.")
        else:
            await message.answer("⚠️ Terjadi kesalahan. Coba lagi ya.")