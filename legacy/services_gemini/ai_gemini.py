import os
import logging
from typing import List, Dict, Optional

import google.generativeai as genai
from dotenv import load_dotenv

logger = logging.getLogger(__name__)

# Muat .env (kalau dipanggil dari script CLI, env belum tentu ke-load)
load_dotenv()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
if not GEMINI_API_KEY:
    raise RuntimeError("❌ GEMINI_API_KEY tidak ditemukan di .env")

# Konfigurasi global SDK
genai.configure(api_key=GEMINI_API_KEY)

# Model yang dipakai (bisa diganti ke "gemini-1.5-flash" kalau 2.5 tidak tersedia)
DEFAULT_MODEL = "gemini-2.5-flash"


# ============================================================
# FUNGSI UTAMA: generate_answer
# ============================================================
def generate_answer(
    prompt: str,
    history: Optional[List[Dict]] = None,
    system_instruction: str = "",
) -> str:
    """
    Mengirim prompt ke Gemini dan mengembalikan teks jawaban.

    Parameter:
    - prompt (str)             : pertanyaan / pesan terbaru dari user.
    - history (list of dict)   : riwayat percakapan, format:
                                 [{"role": "user"|"model", "parts": ["..."]}, ...]
    - system_instruction (str) : instruksi sistem (misal "Kamu adalah AI coding").

    Return:
    - str jawaban AI, atau pesan error yang ramah jika gagal.
    """
    if history is None:
        history = []

    try:
        # Bangun model dengan system_instruction (opsional)
        model_kwargs = {"model_name": DEFAULT_MODEL}
        if system_instruction.strip():
            model_kwargs["system_instruction"] = system_instruction

        model = genai.GenerativeModel(**model_kwargs)

        # Sanitasi history -> format yang diterima Gemini SDK
        # Pastikan tiap item punya "role" dan "parts" (list of str)
        cleaned_history = []
        for item in history:
            role = item.get("role")
            parts = item.get("parts")
            if role in ("user", "model") and parts:
                # parts bisa str atau list, normalisasi ke list
                if isinstance(parts, str):
                    parts = [parts]
                cleaned_history.append({"role": role, "parts": parts})

        # Mulai sesi chat dengan history
        chat = model.start_chat(history=cleaned_history)

        # Kirim prompt
        response = chat.send_message(prompt)

        # Ambil teks jawaban
        answer = getattr(response, "text", None)
        if not answer:
            # Fallback: ambil manual dari candidates
            try:
                answer = response.candidates[0].content.parts[0].text
            except Exception:
                answer = "(AI tidak mengembalikan teks.)"

        return answer.strip()

    except Exception as e:
        logger.error(f"❌ Gemini API error: {e}", exc_info=True)
        return f"⚠️ Maaf, terjadi kendala saat menghubungi AI: {e}"