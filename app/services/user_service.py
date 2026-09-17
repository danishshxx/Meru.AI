"""
User service: registrasi & lookup user.
"""
import sqlite3

from app.core.constants import DEFAULT_MODE
from app.core.logger import get_logger
from app.core.result import ServiceResult
from app.core.config import settings
from app.database.connection import get_db
from app.database.repositories import user_repository, wallet_repository, transaction_repository
from app.core.constants import TX_BONUS, REF_PREFIX_BONUS

logger = get_logger(__name__)


def register_user(discord_id: str, username: str = "") -> ServiceResult:
    """
    Register user baru: create user + wallet + bonus kredit.
    Idempotent: kalau user sudah ada, return already_processed.

    Semua operasi dalam SATU atomic transaction.
    """
    discord_id = str(discord_id).strip()
    if not discord_id:
        return ServiceResult.invalid_input("discord_id tidak boleh kosong.")

    try:
        with get_db() as conn:
            # Cek existing dulu (di dalam transaction)
            existing = user_repository.get_by_discord_id(conn, discord_id)
            if existing:
                return ServiceResult.already_processed(
                    f"User {discord_id} sudah terdaftar.",
                    data={"user_id": existing["id"]},
                )

            # 1. Insert user
            user_id = user_repository.insert(conn, discord_id, username)
            if user_id < 0:
                # -1 dari insert user = duplicate (race condition)
                return ServiceResult.already_processed(f"User {discord_id} sudah terdaftar.")

            # 2. Insert wallet
            wallet_id = wallet_repository.insert(conn, user_id, initial_balance=0)
            if wallet_id < 0:
                # Aneh: user baru tapi wallet duplicate. Rollback via exception.
                raise sqlite3.IntegrityError(f"Wallet duplicate untuk user_id={user_id}")

            # 3. Bonus kredit (kalau > 0)
            bonus = settings.INITIAL_BONUS_CREDITS
            if bonus > 0:
                # Bonus ref_id deterministic per user → idempotent by design
                ref_id = f"{REF_PREFIX_BONUS}:{discord_id}"
                tx_id = transaction_repository.insert(
                    conn, wallet_id, TX_BONUS, bonus, ref_id,
                    f"Free trial bonus ({bonus} credits)",
                )
                if tx_id < 0:
                    # Duplicate bonus ref → race condition, tapi wallet baru pasti belum ada. Rollback.
                    raise sqlite3.IntegrityError(f"Bonus duplicate ref={ref_id}")

                # Update saldo
                wallet_repository.update_balance(conn, wallet_id, bonus)

        logger.info(f"👤 User baru: discord_id={discord_id}, user_id={user_id}, bonus={bonus}")
        return ServiceResult.success(
            f"Registrasi berhasil. Bonus {bonus} kredit.",
            data={"user_id": user_id, "wallet_id": wallet_id, "balance": bonus},
        )

    except sqlite3.Error as e:
        logger.error(f"❌ DB error register_user({discord_id}): {e}", exc_info=True)
        return ServiceResult.error(f"Database error: {e}")


def get_user(discord_id: str) -> ServiceResult:
    """Ambil user berdasarkan discord_id."""
    discord_id = str(discord_id).strip()
    if not discord_id:
        return ServiceResult.invalid_input("discord_id kosong.")

    try:
        with get_db() as conn:
            user = user_repository.get_by_discord_id(conn, discord_id)
        if not user:
            return ServiceResult.not_found(f"User {discord_id} tidak ditemukan.")
        return ServiceResult.success(data=dict(user))
    except sqlite3.Error as e:
        logger.error(f"❌ DB error get_user({discord_id}): {e}")
        return ServiceResult.error(f"Database error: {e}")