import sqlite3

from app.core.constants import DEFAULT_MODE, VALID_MODES
from app.core.logger import get_logger
from app.core.result import ServiceResult
from app.database.connection import get_db
from app.database.repositories import (
    session_repository,
    user_repository,
)

logger = get_logger(__name__)


def get_or_create_active_session(discord_id: str, mode: str | None = None) -> ServiceResult:
    """
    Ambil session aktif user. Kalau tidak ada, buat baru.
    Ini yang dipanggil saat user ngirim request ke AI.
    """
    discord_id = str(discord_id).strip()
    mode = mode or DEFAULT_MODE
    if mode not in VALID_MODES:
        return ServiceResult.invalid_input(f"Mode tidak valid: {mode}")

    try:
        with get_db() as conn:
            user = user_repository.get_by_discord_id(conn, discord_id)
            if not user:
                return ServiceResult.not_found(f"User {discord_id} tidak ditemukan.")

            session = session_repository.get_active(conn, user["id"])
            if session:
                return ServiceResult.success(
                    data={
                        "session_id": session["id"],
                        "mode": session["mode"],
                        "created": False,
                    }
                )

            session_id = session_repository.insert(conn, user["id"], mode)

        logger.info(f"🆕 Session baru user={discord_id} mode={mode} id={session_id}")
        return ServiceResult.success(
            data={"session_id": session_id, "mode": mode, "created": True}
        )
    except sqlite3.Error as e:
        logger.error(f"❌ DB error get_or_create_active_session({discord_id}): {e}")
        return ServiceResult.error(f"Database error: {e}")


def create_new_session(discord_id: str, mode: str) -> ServiceResult:
    """
    Paksa buat session baru (menonaktifkan yang lama).
    """
    discord_id = str(discord_id).strip()
    if mode not in VALID_MODES:
        return ServiceResult.invalid_input(f"Mode tidak valid: {mode}")

    try:
        with get_db() as conn:
            user = user_repository.get_by_discord_id(conn, discord_id)
            if not user:
                return ServiceResult.not_found(f"User {discord_id} tidak ditemukan.")

            session_repository.deactivate_all_for_user(conn, user["id"])
            session_id = session_repository.insert(conn, user["id"], mode)

        logger.info(f"🆕 Session baru (paksa) user={discord_id} mode={mode} id={session_id}")
        return ServiceResult.success(data={"session_id": session_id, "mode": mode})
    except sqlite3.Error as e:
        logger.error(f"❌ DB error create_new_session({discord_id}): {e}")
        return ServiceResult.error(f"Database error: {e}")


def clear_session(discord_id: str) -> ServiceResult:
    """
    Nonaktifkan session aktif (untuk /clear).
    Idempotent: kalau memang tidak ada session aktif, return already_processed.
    """
    discord_id = str(discord_id).strip()
    try:
        with get_db() as conn:
            user = user_repository.get_by_discord_id(conn, discord_id)
            if not user:
                return ServiceResult.not_found(f"User {discord_id} tidak ditemukan.")

            affected = session_repository.deactivate_all_for_user(conn, user["id"])

        if affected == 0:
            return ServiceResult.already_processed("Tidak ada session aktif untuk di-clear.")

        logger.info(f"🧹 Clear session user={discord_id} ({affected} session dinonaktifkan)")
        return ServiceResult.success(f"{affected} session dinonaktifkan.")
    except sqlite3.Error as e:
        logger.error(f"❌ DB error clear_session({discord_id}): {e}")
        return ServiceResult.error(f"Database error: {e}")