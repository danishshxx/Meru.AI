"""
Billing service: konsep Reserve → Settle/Refund.
Model: Charge Now, Refund Later.

Flow:
1. reserve(discord_id, workflow)  → potong saldo + catat ai_request status='reserved'
2. settle(request_id, ...)        → status='reserved' → 'success'
3. refund(request_id, reason)     → status='reserved'/'failed' → 'refunded' + kembalikan saldo

Atomicity: SEMUA mutation dalam satu SQLite transaction.
Idempotency: reference_id untuk USAGE/REFUND + request_id untuk ai_request.
"""
import sqlite3
import uuid

from app.core.constants import (
    CREDIT_COST,
    REF_PREFIX_REQUEST,
    REF_PREFIX_REFUND,
    REF_PREFIX_USAGE,
    STATUS_FAILED,
    STATUS_REFUNDED,
    STATUS_RESERVED,
    STATUS_SUCCESS,
    TX_REFUND,
    TX_USAGE,
    VALID_MODES,
)
from app.core.logger import get_logger
from app.core.result import ServiceResult
from app.database.connection import get_db
from app.database.repositories import (
    ai_request_repository,
    session_repository,
    transaction_repository,
    user_repository,
    wallet_repository,
)

logger = get_logger(__name__)

class _DuplicateRequestRace(Exception):
    """Internal: dipakai saat insert ai_request return -1 (race)."""
    def __init__(self, request_id: str, status: str, credits_reserved: int):
        super().__init__(f"Duplicate request_id={request_id}, status={status}")
        self.request_id = request_id
        self.status = status
        self.credits_reserved = credits_reserved


def reserve(
    discord_id: str,
    mode: str,
    session_id: int | None = None,
    request_id: str | None = None,
    is_complex: bool = False,
) -> ServiceResult:
    """
    Reserve kredit untuk AI request (atomic).

    Behavior duplicate request_id:
    - Pre-check via get_by_request_id() -> branch on status (fast path).
    - Post-check: kalau insert ai_request return -1 (race), raise
      _DuplicateRequestRace -> rollback tx + lookup status -> branch.
      Ini menjamin tidak ada "silent success" pada state yang tidak valid.
    """
    discord_id = str(discord_id).strip()
    if mode not in VALID_MODES:
        return ServiceResult.invalid_input(f"Mode tidak valid: {mode}")

    cost = _estimate_credit(mode, is_complex=is_complex)
    req_id = request_id or f"{REF_PREFIX_REQUEST}:{uuid.uuid4()}"
    usage_ref = f"{REF_PREFIX_USAGE}:{req_id}"

    try:
        with get_db() as conn:
            # --- Pre-check duplicate (fast path) ---
            existing_req = ai_request_repository.get_by_request_id(conn, req_id)
            if existing_req:
                status = existing_req["status"]
                if status in (STATUS_RESERVED, STATUS_SUCCESS):
                    return ServiceResult.already_processed(
                        f"Request {req_id} sudah diproses (status={status}).",
                        data={
                            "request_id": req_id,
                            "status": status,
                            "credits_reserved": existing_req["credits_reserved"],
                        },
                    )
                # refunded / failed -> minta request_id baru
                return ServiceResult.invalid_input(
                    f"Request {req_id} sudah final (status={status}). "
                    f"Pakai request_id baru untuk retry."
                )

            # --- Lookup user & wallet ---
            user = user_repository.get_by_discord_id(conn, discord_id)
            if not user:
                return ServiceResult.not_found(f"User {discord_id} tidak ditemukan.")

            wallet = wallet_repository.get_by_user_id(conn, user["id"])
            if not wallet:
                return ServiceResult.error("Wallet tidak ditemukan.")

            # --- Cek saldo ---
            if wallet["balance"] < cost:
                return ServiceResult.insufficient_balance(
                    f"Saldo tidak cukup. Butuh {cost}, punya {wallet['balance']}."
                )

            # --- Insert USAGE tx ---
            tx_id = transaction_repository.insert(
                conn, wallet["id"], TX_USAGE, -cost, usage_ref,
                f"AI request: {mode}" + (" (complex)" if is_complex else ""),
            )
            if tx_id < 0:
                # Duplicate usage_ref -> lookup lagi & branch
                existing = transaction_repository.get_by_reference_id(conn, usage_ref)
                raise _DuplicateRequestRace(
                    req_id,
                    existing["type"] if existing else "unknown",
                    cost,
                )

            # --- Potong saldo ---
            rows = wallet_repository.update_balance(conn, wallet["id"], -cost)
            if rows == 0:
                raise sqlite3.IntegrityError("Wallet update failed.")

            # --- Insert ai_request ---
            req_row_id = ai_request_repository.insert(
                conn,
                request_id=req_id,
                user_id=user["id"],
                session_id=session_id,
                workflow=mode,
                credits_reserved=cost,
                status=STATUS_RESERVED,
            )
            if req_row_id < 0:
                # --- Race condition: duplicate request_id ---
                # Rollback via exception, lalu lookup status di luar transaction.
                existing_req = ai_request_repository.get_by_request_id(conn, req_id)
                raise _DuplicateRequestRace(
                    req_id,
                    existing_req["status"] if existing_req else "unknown",
                    existing_req["credits_reserved"] if existing_req else cost,
                )

        new_balance = wallet["balance"] - cost
        logger.info(f"🔻 RESERVE user={discord_id} req={req_id} cost={cost} balance={new_balance}")
        return ServiceResult.success(
            f"Reserved {cost} kredit untuk mode {mode}.",
            data={
                "request_id": req_id,
                "reference_id": usage_ref,
                "credits_reserved": cost,
                "balance": new_balance,
                "mode": mode,
            },
        )

    except _DuplicateRequestRace as dup:
        # Transaction sudah rollback otomatis. Branch on status.
        logger.info(f"♻️ reserve race: req={dup.request_id} status={dup.status}")
        if dup.status in (STATUS_RESERVED, STATUS_SUCCESS):
            return ServiceResult.already_processed(
                f"Request {dup.request_id} sudah diproses (status={dup.status}).",
                data={
                    "request_id": dup.request_id,
                    "status": dup.status,
                    "credits_reserved": dup.credits_reserved,
                },
            )
        return ServiceResult.invalid_input(
            f"Request {dup.request_id} tidak valid (status={dup.status}). "
            f"Pakai request_id baru."
        )
    except sqlite3.IntegrityError as e:
        logger.error(f"❌ Integrity error reserve({discord_id}): {e}", exc_info=True)
        return ServiceResult.error(f"Integrity error: {e}")
    except sqlite3.Error as e:
        logger.error(f"❌ DB error reserve({discord_id}): {e}", exc_info=True)
        return ServiceResult.error(f"Database error: {e}")

def _estimate_credit(mode: str, is_complex: bool = False) -> int:
    """Business rule: biaya kredit berdasarkan mode."""
    if is_complex:
        return 5
    return CREDIT_COST.get(mode, 1)


def reserve(
    discord_id: str,
    mode: str,
    session_id: int | None = None,
    request_id: str | None = None,
    is_complex: bool = False,
) -> ServiceResult:
    """
    Reserve kredit untuk AI request.

    ATOMIC: dalam satu `with get_db()` block:
    1. Cek user & wallet.
    2. Cek saldo cukup.
    3. Insert USAGE transaction (reference_id unik).
    4. Update saldo (-cost).
    5. Insert ai_request status='reserved'.

    IDEMPOTENCY:
    - Kalau request_id sudah ada:
      - status='reserved' atau 'success' → already_processed (jangan double charge)
      - status='failed' atau 'refunded' → reject (harus pakai request_id baru)
    """
    discord_id = str(discord_id).strip()
    if mode not in VALID_MODES:
        return ServiceResult.invalid_input(f"Mode tidak valid: {mode}")

    cost = _estimate_credit(mode, is_complex=is_complex)
    req_id = request_id or f"{REF_PREFIX_REQUEST}:{uuid.uuid4()}"
    usage_ref = f"{REF_PREFIX_USAGE}:{req_id}"  # deterministic per request_id

    try:
        with get_db() as conn:
            # 0. Cek duplicate request_id (idempotency)
            existing_req = ai_request_repository.get_by_request_id(conn, req_id)
            if existing_req:
                status = existing_req["status"]
                if status in (STATUS_RESERVED, STATUS_SUCCESS):
                    logger.info(f"♻️ reserve idempotent: request_id={req_id} status={status}")
                    return ServiceResult.already_processed(
                        f"Request {req_id} sudah diproses (status={status}).",
                        data={
                            "request_id": req_id,
                            "status": status,
                            "credits_reserved": existing_req["credits_reserved"],
                        },
                    )
                else:
                    # failed/refunded → reject, minta request_id baru
                    return ServiceResult.invalid_input(
                        f"Request {req_id} sudah final (status={status}). "
                        f"Pakai request_id baru untuk retry."
                    )

            # 1. Cari user & wallet
            user = user_repository.get_by_discord_id(conn, discord_id)
            if not user:
                return ServiceResult.not_found(f"User {discord_id} tidak ditemukan.")

            wallet = wallet_repository.get_by_user_id(conn, user["id"])
            if not wallet:
                return ServiceResult.error("Wallet tidak ditemukan.")

            # 2. Cek saldo
            if wallet["balance"] < cost:
                logger.info(
                    f"⚠️ Saldo tidak cukup: user={discord_id} "
                    f"butuh={cost} punya={wallet['balance']}"
                )
                return ServiceResult.insufficient_balance(
                    f"Saldo tidak cukup. Butuh {cost}, punya {wallet['balance']}."
                )

            # 3. Insert USAGE transaction (idempotent by deterministic ref)
            tx_id = transaction_repository.insert(
                conn, wallet["id"], TX_USAGE, -cost, usage_ref,
                f"AI request: {mode}" + (" (complex)" if is_complex else ""),
            )
            if tx_id < 0:
                # Duplicate usage_ref → ada anomaly (request_id unique check di atas harusnya catch)
                # Tapi kalau race, treat as idempotent.
                logger.warning(f"♻️ Duplicate usage_ref={usage_ref}")
                return ServiceResult.already_processed(
                    "Usage transaction sudah tercatat.",
                    data={"request_id": req_id, "reference_id": usage_ref},
                )

            # 4. Potong saldo (CHECK balance >= 0 menjaga invariant)
            rows = wallet_repository.update_balance(conn, wallet["id"], -cost)
            if rows == 0:
                # Aneh: wallet exist tapi tidak ke-update → rollback via exception
                raise sqlite3.IntegrityError("Wallet update failed.")

            # 5. Insert ai_request
            req_row_id = ai_request_repository.insert(
                conn,
                request_id=req_id,
                user_id=user["id"],
                session_id=session_id,
                workflow=mode,
                credits_reserved=cost,
                status=STATUS_RESERVED,
            )
            if req_row_id < 0:
                # Duplicate request_id (race) → rollback
                raise sqlite3.IntegrityError(f"Duplicate request_id={req_id}")

        new_balance = wallet["balance"] - cost
        logger.info(
            f"🔻 RESERVE user={discord_id} req={req_id} cost={cost} "
            f"balance={new_balance}"
        )
        return ServiceResult.success(
            f"Reserved {cost} kredit untuk mode {mode}.",
            data={
                "request_id": req_id,
                "reference_id": usage_ref,
                "credits_reserved": cost,
                "balance": new_balance,
                "mode": mode,
            },
        )

    except sqlite3.IntegrityError as e:
        # CHECK balance >= 0 gagal (mis. race) atau constraint lain
        logger.error(f"❌ Integrity error reserve({discord_id}): {e}", exc_info=True)
        return ServiceResult.error(f"Integrity error: {e}")
    except sqlite3.Error as e:
        logger.error(f"❌ DB error reserve({discord_id}): {e}", exc_info=True)
        return ServiceResult.error(f"Database error: {e}")


def settle(
    request_id: str,
    model: str = "",
    input_tokens: int = 0,
    output_tokens: int = 0,
    latency_ms: int = 0,
) -> ServiceResult:
    """
    Tandai request sukses. Saldo TIDAK berubah (sudah dipotong saat reserve).
    Idempotent: kalau sudah 'success', return already_processed.
    """
    if not request_id:
        return ServiceResult.invalid_input("request_id wajib diisi.")

    try:
        with get_db() as conn:
            req = ai_request_repository.get_by_request_id(conn, request_id)
            if not req:
                return ServiceResult.not_found(f"Request {request_id} tidak ditemukan.")

            if req["status"] == STATUS_SUCCESS:
                return ServiceResult.already_processed(
                    f"Request {request_id} sudah settle.",
                    data={"request_id": request_id, "status": STATUS_SUCCESS},
                )

            if req["status"] != STATUS_RESERVED:
                return ServiceResult.invalid_input(
                    f"Request {request_id} tidak bisa di-settle (status={req['status']})."
                )

            rows = ai_request_repository.mark_success(
                conn,
                request_id=request_id,
                model=model,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                latency_ms=latency_ms,
                credits_charged=req["credits_reserved"],  # final charge = reserved
            )
            if rows == 0:
                return ServiceResult.error("Gagal update status settle.")

        logger.info(f"✅ SETTLE req={request_id} tokens={input_tokens}+{output_tokens}")
        return ServiceResult.success(
            f"Request {request_id} settle.",
            data={
                "request_id": request_id,
                "credits_charged": req["credits_reserved"],
                "total_tokens": input_tokens + output_tokens,
            },
        )
    except sqlite3.Error as e:
        logger.error(f"❌ DB error settle({request_id}): {e}", exc_info=True)
        return ServiceResult.error(f"Database error: {e}")


def refund(
    request_id: str,
    reason: str = "AI request failed",
) -> ServiceResult:
    """
    Refund kredit karena request gagal.

    ATOMIC dalam satu transaction:
    1. Cek ai_request ada & statusnya 'reserved' atau 'failed'.
    2. Insert REFUND transaction (ref = f"refund:{request_id}" → deterministic & idempotent).
    3. Tambah saldo (+credits_reserved).
    4. Update ai_request status='refunded'.

    Idempotent: kalau sudah 'refunded', return already_processed.
    """
    if not request_id:
        return ServiceResult.invalid_input("request_id wajib diisi.")

    refund_ref = f"{REF_PREFIX_REFUND}:{request_id}"

    try:
        with get_db() as conn:
            req = ai_request_repository.get_by_request_id(conn, request_id)
            if not req:
                return ServiceResult.not_found(f"Request {request_id} tidak ditemukan.")

            # Idempotency: sudah refunded → OK
            if req["status"] == STATUS_REFUNDED:
                return ServiceResult.already_processed(
                    f"Request {request_id} sudah di-refund sebelumnya.",
                    data={"request_id": request_id, "reference_id": refund_ref},
                )

            # Hanya boleh refund kalau status 'reserved' atau 'failed'
            if req["status"] not in (STATUS_RESERVED, STATUS_FAILED):
                return ServiceResult.invalid_input(
                    f"Request {request_id} tidak bisa di-refund (status={req['status']})."
                )

            amount = req["credits_reserved"]
            if amount <= 0:
                # Anomaly: request tanpa reserve. Mark refunded tanpa ubah saldo.
                ai_request_repository.mark_refunded(conn, request_id, reason)
                return ServiceResult.already_processed(
                    f"Request {request_id} tidak ada kredit untuk di-refund."
                )

            # Cari wallet user
            wallet = wallet_repository.get_by_user_id(conn, req["user_id"])
            if not wallet:
                return ServiceResult.error("Wallet user tidak ditemukan.")

            # Insert REFUND transaction (idempotent by ref)
            tx_id = transaction_repository.insert(
                conn, wallet["id"], TX_REFUND, amount, refund_ref,
                f"Refund: {reason}",
            )
            if tx_id < 0:
                # Duplicate refund_ref → race condition, treat as already processed
                logger.warning(f"♻️ Duplicate refund_ref={refund_ref}")
                ai_request_repository.mark_refunded(conn, request_id, reason)
                return ServiceResult.already_processed(
                    f"Refund untuk {request_id} sudah tercatat.",
                    data={"request_id": request_id, "reference_id": refund_ref},
                )

            # Kembalikan saldo
            rows = wallet_repository.update_balance(conn, wallet["id"], amount)
            if rows == 0:
                raise sqlite3.IntegrityError("Wallet update failed saat refund.")

            # Update status ai_request
            ai_request_repository.mark_refunded(conn, request_id, reason)

        new_balance = wallet["balance"] + amount
        logger.info(
            f"↩️ REFUND user_id={req['user_id']} req={request_id} +{amount} "
            f"balance={new_balance}"
        )
        return ServiceResult.success(
            f"Refund +{amount} kredit berhasil.",
            data={
                "request_id": request_id,
                "reference_id": refund_ref,
                "credits_refunded": amount,
                "balance": new_balance,
            },
        )

    except sqlite3.Error as e:
        logger.error(f"❌ DB error refund({request_id}): {e}", exc_info=True)
        return ServiceResult.error(f"Database error: {e}")