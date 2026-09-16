"""
Script simulasi chat di terminal.
Tujuan: menguji logic AI (Gemini) + Database (SQLite) tanpa aiogram.

Cara pakai:
    python test_cli.py
"""

import uuid
import logging

from dotenv import load_dotenv

# Muat .env lebih awal
load_dotenv()

# Setup logging minimal biar kelihatan kalau ada error DB
logging.basicConfig(
    level=logging.WARNING,
    format="%(asctime)s - %(levelname)s - %(message)s",
)

# Import internal
from database.db_core import init_db
from database.db_queries import get_user, add_user, update_saldo
from services.ai_gemini import generate_answer


# System instruction per mode (sederhana dulu)
SYSTEM_PROMPTS = {
    "general": "Kamu adalah asisten AI ramah yang menjawab dengan singkat dan jelas.",
    "coding":  "Kamu adalah senior programmer. Jawab dengan contoh kode yang rapi.",
    "research": "Kamu adalah peneliti. Jawab dengan referensi/penjelasan mendalam.",
}


def main() -> None:
    # 1. Pastikan tabel sudah dibuat
    init_db()

    # 2. Minta ID Telegram (bebas, buat simulasi)
    raw_id = input("Masukkan ID Telegram (angka, mis. 123456): ").strip()
    try:
        telegram_id = int(raw_id)
    except ValueError:
        print("❌ ID harus berupa angka. Keluar.")
        return

    # 3. Cek & daftarkan user jika belum ada
    user = get_user(telegram_id)
    if user is None:
        session_id = str(uuid.uuid4())
        add_user(telegram_id=telegram_id, username="cli_user", session_id=session_id)
        print(f"✅ User baru terdaftar: {telegram_id} (saldo: 15 koin)")
        user = get_user(telegram_id)
    else:
        print(
            f"👋 Selamat datang kembali, {telegram_id}! "
            f"Saldo: {user['saldo_koin']} koin | Mode: {user['active_mode']}"
        )

    # History percakapan (in-memory, untuk sesi CLI ini)
    history = []
    system_instruction = SYSTEM_PROMPTS.get(user["active_mode"], SYSTEM_PROMPTS["general"])

    print("\n💬 Ketik pesanmu. Ketik 'exit' atau 'quit' untuk keluar.\n")

    # 4. Loop chat
    while True:
        try:
            # Refresh user dari DB tiap iterasi (biar saldo akurat)
            user = get_user(telegram_id)
            if user is None:
                print("❌ User tiba-tiba hilang dari DB. Keluar.")
                break

            # Cek saldo
            if user["saldo_koin"] <= 0:
                print("🪙 Koin habis bang! (Di Telegram: /topup dulu yak.)")
                break

            prompt = input("Kamu > ").strip()
            if not prompt:
                continue
            if prompt.lower() in ("exit", "quit"):
                print("👋 Sampai jumpa!")
                break

            print("⏳ AI sedang berpikir...\n")

            # Panggil AI
            answer = generate_answer(
                prompt=prompt,
                history=history,
                system_instruction=system_instruction,
            )

            print(f"🤖 AI > {answer}\n")

            # Update history untuk konteks berikutnya
            history.append({"role": "user", "parts": [prompt]})
            history.append({"role": "model", "parts": [answer]})

            # Potong 1 koin
            update_saldo(telegram_id, -1)

            # Tampilkan sisa saldo
            user = get_user(telegram_id)
            print(f"--- Sisa koin: {user['saldo_koin']} ---\n")

        except KeyboardInterrupt:
            print("\n👋 Dihentikan oleh user.")
            break
        except Exception as e:
            print(f"❌ Error tak terduga: {e}")
            continue


if __name__ == "__main__":
    main()