import sqlite3
import logging
from typing import Optional

from database.db_core import get_db

logger = logging.getLogger(__name__)


# ============================================================
# FUNGSI AMBIL DATA USER
# ============================================================
def get_user(telegram_id: int) -> Optional[sqlite3.Row]:
    """
    Mengambil data user berdasarkan telegram_id.
    Return sqlite3.Row jika ketemu, atau None jika belum terdaftar.
    Akses kolom seperti dict: user['saldo_koin']
    """
    try:
        with get_db() as conn:
            cursor = conn.execute(
                "SELECT * FROM users WHERE telegram_id = ?",
                (telegram_id,)
            )
            return cursor.fetchone()
    except sqlite3.Error as e:
        logger.error(f"❌ Gagal get_user({telegram_id}): {e}")
        return None


# ============================================================
# FUNGSI TAMBAH USER BARU
# ============================================================
def add_user(telegram_id: int, username: Optional[str], session_id: str) -> bool:
    """
    Menambahkan user baru ke database dengan saldo default 15 koin.
    Return True jika berhasil, False jika gagal (misal user sudah ada).

    Session_id wajib diisi (UUID) -> dipakai sebagai penanda percakapan.
    """
    try:
        with get_db() as conn:
            conn.execute(
                """
                INSERT INTO users (telegram_id, username, session_id)
                VALUES (?, ?, ?)
                """,
                (telegram_id, username, session_id)
            )
        logger.info(f"👤 User baru terdaftar: {telegram_id} (@{username})")
        return True
    except sqlite3.IntegrityError:
        # User sudah ada (PRIMARY KEY duplicate) -> bukan error fatal
        logger.warning(f"⚠️ User {telegram_id} sudah terdaftar, skip add_user.")
        return False
    except sqlite3.Error as e:
        logger.error(f"❌ Gagal add_user({telegram_id}): {e}")
        return False


# ============================================================
# FUNGSI UPDATE SALDO KOIN
# ============================================================
def update_saldo(telegram_id: int, amount: int) -> bool:
    """
    Mengubah saldo koin user.
    - amount NEGATIF (mis. -1) -> potong koin setelah user pakai AI.
    - amount POSITIF (mis. +50) -> topup koin.

    Menggunakan `saldo_koin + ?` agar operasi atomic di level SQL.
    Mencegah saldo jadi minus: klausa WHERE menolak jika hasil < 0.
    """
    try:
        with get_db() as conn:
            cursor = conn.execute(
                """
                UPDATE users
                SET saldo_koin = saldo_koin + ?
                WHERE telegram_id = ?
                  AND (saldo_koin + ?) >= 0
                """,
                (amount, telegram_id, amount)
            )
            if cursor.rowcount == 0:
                logger.warning(
                    f"⚠️ update_saldo({telegram_id}, {amount}) tidak mengubah baris "
                    f"(user tidak ada atau saldo tidak cukup)."
                )
                return False
        return True
    except sqlite3.Error as e:
        logger.error(f"❌ Gagal update_saldo({telegram_id}, {amount}): {e}")
        return False


# ============================================================
# FUNGSI RESET SESSION (untuk command /clear)
# ============================================================
def reset_session(telegram_id: int, new_session_id: str) -> bool:
    """
    Mengganti session_id user dengan UUID baru.
    Efeknya: riwayat percakapan lama "hilang" karena AI tidak lagi
    menerima konteks dari session lama.
    """
    try:
        with get_db() as conn:
            cursor = conn.execute(
                "UPDATE users SET session_id = ? WHERE telegram_id = ?",
                (new_session_id, telegram_id)
            )
            if cursor.rowcount == 0:
                logger.warning(f"⚠️ reset_session: user {telegram_id} tidak ditemukan.")
                return False
        logger.info(f"🔄 Session user {telegram_id} berhasil di-reset.")
        return True
    except sqlite3.Error as e:
        logger.error(f"❌ Gagal reset_session({telegram_id}): {e}")
        return False
    
# ============================================================
# FUNGSI UPDATE MODE AKTIF
# ============================================================
def update_mode(telegram_id: int, mode: str) -> bool:
    """
    Mengubah kolom active_mode user.
    Mode valid: 'general', 'coding', 'research'.
    Return True jika berhasil, False jika user tidak ditemukan / error.
    """
    VALID_MODES = {"general", "coding", "research"}
    if mode not in VALID_MODES:
        logger.warning(f"⚠️ Mode tidak valid: {mode}")
        return False

    try:
        with get_db() as conn:
            cursor = conn.execute(
                "UPDATE users SET active_mode = ? WHERE telegram_id = ?",
                (mode, telegram_id)
            )
            if cursor.rowcount == 0:
                logger.warning(f"⚠️ update_mode: user {telegram_id} tidak ditemukan.")
                return False
        logger.info(f"🎛 Mode user {telegram_id} diubah ke '{mode}'.")
        return True
    except sqlite3.Error as e:
        logger.error(f"❌ Gagal update_mode({telegram_id}, {mode}): {e}")
        return False
    
# ============================================================
# FUNGSI TAMBAH SALDO (khusus admin topup)
# ============================================================
def add_saldo(user_id: int, amount: int) -> bool:
    """
    Menambah saldo user (khusus admin).
    Berbeda dengan update_saldo() yang mengizinkan angka negatif,
    fungsi ini HANYA menerima amount positif dan tidak peduli
    apakah user terdaftar atau tidak (bisa dipakai untuk topup massal).

    Return True jika berhasil, False jika gagal (mis. user tidak ada).
    """
    if amount <= 0:
        logger.warning(f"⚠️ add_saldo: amount harus positif, dapat {amount}")
        return False

    try:
        with get_db() as conn:
            cursor = conn.execute(
                "UPDATE users SET saldo_koin = saldo_koin + ? WHERE telegram_id = ?",
                (amount, user_id),
            )
            if cursor.rowcount == 0:
                logger.warning(f"⚠️ add_saldo: user {user_id} tidak ditemukan.")
                return False
        logger.info(f"💰 Saldo user {user_id} ditambah {amount} koin.")
        return True
    except sqlite3.Error as e:
        logger.error(f"❌ Gagal add_saldo({user_id}, {amount}): {e}")
        return False