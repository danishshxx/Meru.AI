"""
Usage service: tracking AI request (model, tokens, latency, dll).
Dipakai Sprint 2 untuk log actual usage & hitung HPP.
"""
import sqlite3

from app.core.constants import VALID_AI_STATUSES
from app.core.logger import get_logger
from app.core.result import ServiceResult
from app.database.connection import get_db
from app.database.repositories import ai_request_repository, user_repository

logger = get_logger(__name__)


def log_request(
    request_id: str,
    discord_id: str,
    workflow: str,
    session_id: int | None = None,
    credits_reserved: int = 0,
) -> ServiceResult:
    """
    Insert ai_request baru dengan status='reserved'.
    Idempotent: kalau request_id sudah ada, return already_processed.

    Catatan: biasanya dipanggil oleh billing_service.reserve()
    (yang sudah insert dalam transaction atomic). Fungsi ini untuk
    use case standalone (mis. job terpisah).
    """
    discord_id = str(discord_id).strip()
    if not request_id:
        return ServiceResult.invalid_input("request_id wajib diisi.")

    try:
        with get_db() as conn:
            user = user_repository.get_by_discord_id(conn, discord_id)
            if not user:
                return ServiceResult.not_found(f"User {discord_id} tidak ditemukan.")

            row_id = ai_request_repository.insert(
                conn,
                request_id=request_id,
                user_id=user["id"],
                session_id=session_id,
                workflow=workflow,
                credits_reserved=credits_reserved,
                status="reserved",
            )
            if row_id < 0:
                return ServiceResult.already_processed(
                    f"Request {request_id} sudah tercatat.",
                    data={"request_id": request_id},
                )

        return ServiceResult.success(
            "Request tercatat.",
            data={"request_id": request_id, "id": row_id},
        )
    except sqlite3.Error as e:
        logger.error(f"❌ DB error log_request({request_id}): {e}", exc_info=True)
        return ServiceResult.error(f"Database error: {e}")


def mark_failed(request_id: str, error_message: str) -> ServiceResult:
    """Tandai request gagal (belum refund)."""
    if not request_id:
        return ServiceResult.invalid_input("request_id wajib diisi.")

    try:
        with get_db() as conn:
            req = ai_request_repository.get_by_request_id(conn, request_id)
            if not req:
                return ServiceResult.not_found(f"Request {request_id} tidak ditemukan.")
            if req["status"] == "failed":
                return ServiceResult.already_processed(f"Request {request_id} sudah 'failed'.")

            rows = ai_request_repository.mark_failed(conn, request_id, error_message)
            if rows == 0:
                return ServiceResult.error("Gagal mark_failed.")

        return ServiceResult.success(f"Request {request_id} ditandai failed.")
    except sqlite3.Error as e:
        logger.error(f"❌ DB error mark_failed({request_id}): {e}")
        return ServiceResult.error(f"Database error: {e}")


def get_request(request_id: str) -> ServiceResult:
    """Ambil detail ai_request untuk audit/debug."""
    if not request_id:
        return ServiceResult.invalid_input("request_id wajib diisi.")
    try:
        with get_db() as conn:
            req = ai_request_repository.get_by_request_id(conn, request_id)
        if not req:
            return ServiceResult.not_found(f"Request {request_id} tidak ditemukan.")
        return ServiceResult.success(data=dict(req))
    except sqlite3.Error as e:
        logger.error(f"❌ DB error get_request({request_id}): {e}")
        return ServiceResult.error(f"Database error: {e}")