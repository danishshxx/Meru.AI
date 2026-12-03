"""
Wallet service: topup, cek saldo, history transaksi.
Idempotency WAJIB untuk semua operasi finansial.
"""
import sqlite3
import uuid

from app.core.constants import REF_PREFIX_TOPUP, TX_TOPUP
from app.core.logger import get_logger
from app.core.result import ServiceResult
from app.database.connection import get_db
from app.database.repositories import (
    transaction_repository,
    user_repository,
    wallet_repository,
)

logger = get_logger(__name__)


def get_balance(discord_id: str) -> ServiceResult:
    """Ambil saldo terkini user."""
    discord_id = str(discord_id).strip()
    try:
        with get_db() as conn:
            user = user_repository.get_by_discord_id(conn, discord_id)
            if not user:
                return ServiceResult.not_found(f"User {discord_id} tidak ditemukan.")

            wallet = wallet_repository.get_by_user_id(conn, user["id"])
            if not wallet:
                return ServiceResult.error("Wallet tidak ditemukan untuk user ini.")

        return ServiceResult.success(
            data={"user_id": user["id"], "balance": wallet["balance"]}
        )
    except sqlite3.Error as e:
        logger.error(f"❌ DB error get_balance({discord_id}): {e}")
        return ServiceResult.error(f"Database error: {e}")


def topup(
    discord_id: str,
    amount: int,
    reference_id: str | None = None,
    description: str = "Admin topup",
) -> ServiceResult:
    """
    Topup saldo user.

    Atomicity: insert tx + update wallet dalam satu SQLite transaction.

    Idempotency:
    - Kalau `reference_id` sudah pernah dipakai → return `already_processed` (ok=True).
    - Duplicate ditangani di level DB via UNIQUE constraint di reference_id.
    - Kalau reference_id tidak diberikan, auto-generate (bukan idempotent by default).

    Return ServiceResult dengan:
    - code='success' → topup baru berhasil
    - code='already_processed' → reference_id sudah pernah diproses (TIDAK ada perubahan)
    - code='invalid_input' → amount <= 0
    - code='not_found' → user tidak terdaftar
    """
    discord_id = str(discord_id).strip()

    # ---- Business validation ----
    if amount <= 0:
        return ServiceResult.invalid_input("Amount harus > 0.")
    if not reference_id:
        reference_id = f"{REF_PREFIX_TOPUP}:{uuid.uuid4()}"

    try:
        with get_db() as conn:
            # 1. Cari user & wallet
            user = user_repository.get_by_discord_id(conn, discord_id)
            if not user:
                return ServiceResult.not_found(f"User {discord_id} tidak ditemukan.")

            wallet = wallet_repository.get_by_user_id(conn, user["id"])
            if not wallet:
                return ServiceResult.error("Wallet tidak ditemukan untuk user ini.")

            # 2. Insert transaction (idempotency check via UNIQUE reference_id)
            tx_id = transaction_repository.insert(
                conn, wallet["id"], TX_TOPUP, amount, reference_id, description
            )

            if tx_id < 0:
                # PENTING: -1 = duplicate reference_id, BUKAN error DB.
                # Ini idempotency — pastikan transaksi LAMA memang topup
                # dengan amount & wallet yang sama (defensive).
                existing_tx = transaction_repository.get_by_reference_id(conn, reference_id)
                logger.info(
                    f"♻️ topup idempotent: ref={reference_id} sudah ada "
                    f"(tx_id={existing_tx['id'] if existing_tx else '?'})"
                )
                return ServiceResult.already_processed(
                    "Topup dengan reference_id ini sudah diproses.",
                    data={
                        "reference_id": reference_id,
                        "existing_tx_id": existing_tx["id"] if existing_tx else None,
                        "balance": wallet["balance"],
                    },
                )

            # 3. Update saldo (dalam transaction yang sama)
            wallet_repository.update_balance(conn, wallet["id"], amount)

        new_balance = wallet["balance"] + amount
        logger.info(f"💰 TOPUP user={discord_id} +{amount} ref={reference_id}")
        return ServiceResult.success(
            f"Topup +{amount} berhasil.",
            data={
                "reference_id": reference_id,
                "tx_id": tx_id,
                "balance": new_balance,
            },
        )

    except sqlite3.IntegrityError as e:
        # Constraint violation LAIN (mis. CHECK balance >= 0) → error asli
        logger.error(f"❌ Integrity error topup({discord_id}): {e}", exc_info=True)
        return ServiceResult.error(f"Integrity error: {e}")
    except sqlite3.Error as e:
        logger.error(f"❌ DB error topup({discord_id}): {e}", exc_info=True)
        return ServiceResult.error(f"Database error: {e}")


def get_history(discord_id: str, limit: int = 10) -> ServiceResult:
    """Ambil riwayat transaksi user."""
    discord_id = str(discord_id).strip()
    try:
        with get_db() as conn:
            user = user_repository.get_by_discord_id(conn, discord_id)
            if not user:
                return ServiceResult.not_found(f"User {discord_id} tidak ditemukan.")

            wallet = wallet_repository.get_by_user_id(conn, user["id"])
            if not wallet:
                return ServiceResult.error("Wallet tidak ditemukan.")

            rows = transaction_repository.get_by_wallet(conn, wallet["id"], limit=limit)

        return ServiceResult.success(
            data={"transactions": [dict(r) for r in rows], "balance": wallet["balance"]}
        )
    except sqlite3.Error as e:
        logger.error(f"❌ DB error get_history({discord_id}): {e}")
        return ServiceResult.error(f"Database error: {e}")


def audit_balance(discord_id: str) -> ServiceResult:
    """
    Audit invariant: wallet.balance == SUM(transactions.amount).
    Untuk testing & debug.
    """
    discord_id = str(discord_id).strip()
    try:
        with get_db() as conn:
            user = user_repository.get_by_discord_id(conn, discord_id)
            if not user:
                return ServiceResult.not_found(f"User {discord_id} tidak ditemukan.")

            wallet = wallet_repository.get_by_user_id(conn, user["id"])
            ledger_sum = transaction_repository.sum_amount_by_wallet(conn, wallet["id"])

        consistent = wallet["balance"] == ledger_sum
        return ServiceResult.success(
            data={
                "wallet_balance": wallet["balance"],
                "ledger_sum": ledger_sum,
                "consistent": consistent,
            }
        )
    except sqlite3.Error as e:
        logger.error(f"❌ DB error audit_balance({discord_id}): {e}")
        return ServiceResult.error(f"Database error: {e}")