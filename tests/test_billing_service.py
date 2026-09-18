"""
Test billing_service: reserve / settle / refund.

Coverage:
- success cases (reserve, settle, refund)
- idempotency (reserve, settle, refund)
- insufficient balance
- invalid input / state machine
- not found
- atomicity & ledger invariant
- race condition duplicate request_id
"""
import sqlite3

from app.core.result import ServiceCode
from app.services import billing_service, wallet_service
from app.database.connection import get_db
from app.database.repositories import ai_request_repository


# ============ SUCCESS ============
def test_reserve_success(registered_user):
    """Reserve mode coding (2 kredit) -> saldo 15 -> 13."""
    r = billing_service.reserve("discord_001", mode="coding", request_id="req_001")
    assert r.ok is True
    assert r.code == ServiceCode.SUCCESS
    assert r.data["credits_reserved"] == 2
    assert r.data["balance"] == 13
    assert r.data["request_id"] == "req_001"


def test_settle_success(registered_user):
    billing_service.reserve("discord_001", mode="coding", request_id="req_settle")
    r = billing_service.settle(
        "req_settle", model="deepseek/chat", input_tokens=100, output_tokens=50, latency_ms=1200
    )
    assert r.ok is True
    assert r.code == ServiceCode.SUCCESS
    assert r.data["credits_charged"] == 2
    assert r.data["total_tokens"] == 150


def test_refund_success(registered_user):
    """Reserve + refund -> saldo kembali ke semula."""
    reserve = billing_service.reserve("discord_001", mode="research", request_id="req_rf")
    bal_after_reserve = reserve.data["balance"]  # 12

    r = billing_service.refund("req_rf", reason="API timeout")
    assert r.ok is True
    assert r.code == ServiceCode.SUCCESS
    assert r.data["credits_refunded"] == 3
    assert r.data["balance"] == 15  # kembali ke 15


# ============ ALREADY_PROCESSED ============
def test_reserve_idempotent_reserved(registered_user):
    """Reserve 2x request_id sama (status masih reserved) -> already_processed, saldo tidak berubah."""
    r1 = billing_service.reserve("discord_001", mode="coding", request_id="dup_req")
    assert r1.code == ServiceCode.SUCCESS
    bal_after_1 = r1.data["balance"]

    r2 = billing_service.reserve("discord_001", mode="coding", request_id="dup_req")
    assert r2.ok is True
    assert r2.code == ServiceCode.ALREADY_PROCESSED
    assert r2.data["status"] == "reserved"
    assert r2.data["credits_reserved"] == 2

    # Verify saldo tidak berubah
    bal = wallet_service.get_balance("discord_001")
    assert bal.data["balance"] == bal_after_1


def test_reserve_idempotent_after_settle(registered_user):
    """Reserve -> settle -> reserve dengan request_id sama -> already_processed."""
    billing_service.reserve("discord_001", mode="coding", request_id="req_s")
    billing_service.settle("req_s")

    r = billing_service.reserve("discord_001", mode="coding", request_id="req_s")
    assert r.ok is True
    assert r.code == ServiceCode.ALREADY_PROCESSED
    assert r.data["status"] == "success"


def test_settle_idempotent(registered_user):
    """Settle 2x -> yang kedua already_processed."""
    billing_service.reserve("discord_001", mode="coding", request_id="req_ss")
    r1 = billing_service.settle("req_ss")
    assert r1.code == ServiceCode.SUCCESS

    r2 = billing_service.settle("req_ss")
    assert r2.ok is True
    assert r2.code == ServiceCode.ALREADY_PROCESSED


def test_refund_idempotent(registered_user):
    """Refund 2x -> yang kedua already_processed, saldo TIDAK dobel."""
    billing_service.reserve("discord_001", mode="coding", request_id="req_rr")
    r1 = billing_service.refund("req_rr")
    assert r1.code == ServiceCode.SUCCESS
    bal_after_1 = r1.data["balance"]  # 15

    r2 = billing_service.refund("req_rr")
    assert r2.ok is True
    assert r2.code == ServiceCode.ALREADY_PROCESSED

    bal = wallet_service.get_balance("discord_001")
    assert bal.data["balance"] == bal_after_1  # tetap 15, tidak 17


# ============ INSUFFICIENT_BALANCE ============
def test_reserve_insufficient_balance(registered_user):
    """Saldo 15, reserve academic (1) berulang sampai habis, lalu gagal."""
    for i in range(15):
        r = billing_service.reserve("discord_001", mode="academic", request_id=f"r{i}")
        assert r.code == ServiceCode.SUCCESS

    # Saldo sekarang 0, request berikutnya harus gagal
    r = billing_service.reserve("discord_001", mode="academic", request_id="r_last")
    assert r.ok is False
    assert r.code == ServiceCode.INSUFFICIENT_BALANCE

    # Verify saldo tetap 0 (tidak negatif)
    bal = wallet_service.get_balance("discord_001")
    assert bal.data["balance"] == 0


def test_reserve_never_negative(registered_user):
    """Reserve research (3) saat saldo 2 -> insufficient, saldo tetap 2."""
    # Habiskan saldo sampai 2: reserve academic (1) 13x
    for i in range(13):
        billing_service.reserve("discord_001", mode="academic", request_id=f"a{i}")
    bal = wallet_service.get_balance("discord_001")
    assert bal.data["balance"] == 2

    r = billing_service.reserve("discord_001", mode="research", request_id="too_much")
    assert r.code == ServiceCode.INSUFFICIENT_BALANCE

    bal = wallet_service.get_balance("discord_001")
    assert bal.data["balance"] == 2  # tidak berkurang


# ============ INVALID_INPUT (state machine) ============
def test_reserve_after_refund_requires_new_request_id(registered_user):
    """
    Reserve -> refund -> reserve dengan request_id SAMA -> invalid_input.
    Harus pakai request_id baru karena yang lama sudah 'refunded'.
    """
    billing_service.reserve("discord_001", mode="coding", request_id="req_done")
    billing_service.refund("req_done")

    r = billing_service.reserve("discord_001", mode="coding", request_id="req_done")
    assert r.ok is False
    assert r.code == ServiceCode.INVALID_INPUT


def test_reserve_invalid_mode(registered_user):
    r = billing_service.reserve("discord_001", mode="invalid_mode")
    assert r.code == ServiceCode.INVALID_INPUT


def test_settle_invalid_state_after_refund(registered_user):
    """Setelah refund, settle harus invalid_input."""
    billing_service.reserve("discord_001", mode="coding", request_id="req_x")
    billing_service.refund("req_x")

    r = billing_service.settle("req_x")
    assert r.ok is False
    assert r.code == ServiceCode.INVALID_INPUT


def test_refund_invalid_state_after_success(registered_user):
    """Setelah settle (success), refund harus invalid_input."""
    billing_service.reserve("discord_001", mode="coding", request_id="req_y")
    billing_service.settle("req_y")

    r = billing_service.refund("req_y")
    assert r.ok is False
    assert r.code == ServiceCode.INVALID_INPUT


# ============ NOT_FOUND ============
def test_settle_not_found(temp_db):
    r = billing_service.settle("req_ghost")
    assert r.code == ServiceCode.NOT_FOUND


def test_refund_not_found(temp_db):
    r = billing_service.refund("req_ghost")
    assert r.code == ServiceCode.NOT_FOUND


def test_reserve_user_not_found(temp_db):
    r = billing_service.reserve("ghost_user", mode="coding", request_id="g1")
    assert r.code == ServiceCode.NOT_FOUND


# ============ ATOMICITY / LEDGER INVARIANT ============
def test_balance_invariant_after_mixed_flow(registered_user):
    """
    Invariant: wallet.balance == SUM(transactions.amount).

    Flow: settle (kredit terpakai) + refund (kredit kembali).
    Start = 15.
      reserve coding  (-2)  -> 13
      settle ok_1     (0)   -> 13  (settle TIDAK mengembalikan saldo)
      reserve research(-3)  -> 10
      refund ok_2     (+3)  -> 13
    Saldo akhir = 13, karena 2 kredit dari ok_1 memang terpakai (sukses).
    """
    billing_service.reserve("discord_001", mode="coding", request_id="ok_1")    # -2
    billing_service.settle("ok_1")                                              # kredit terpakai
    billing_service.reserve("discord_001", mode="research", request_id="ok_2")  # -3
    billing_service.refund("ok_2")                                              # +3

    r = wallet_service.audit_balance("discord_001")
    assert r.data["consistent"] is True
    assert r.data["wallet_balance"] == 13  # 15 - 2 (settled) = 13
    assert r.data["ledger_sum"] == 13


def test_balance_invariant_after_full_refund(registered_user):
    """
    Semua request di-refund -> saldo kembali ke bonus awal (15).

    Start = 15.
      reserve coding  (-2) -> 13
      refund ok_3     (+2) -> 15
      reserve research(-3) -> 12
      refund ok_4     (+3) -> 15
    Saldo akhir = 15.
    """
    billing_service.reserve("discord_001", mode="coding", request_id="ok_3")    # -2
    billing_service.refund("ok_3")                                              # +2
    billing_service.reserve("discord_001", mode="research", request_id="ok_4")  # -3
    billing_service.refund("ok_4")                                              # +3

    r = wallet_service.audit_balance("discord_001")
    assert r.data["consistent"] is True
    assert r.data["wallet_balance"] == 15  # kembali ke bonus awal
    assert r.data["ledger_sum"] == 15


def test_reserve_atomic_on_race_duplicate(temp_db):
    """
    Simulasi: panggil reserve() 2x berturut-turut (single-threaded).
    Yang kedua harusnya already_processed & TIDAK menambah baris transaction.
    """
    from app.services import user_service
    user_service.register_user("d_race", "bob")

    r1 = billing_service.reserve("d_race", mode="coding", request_id="race_1")
    r2 = billing_service.reserve("d_race", mode="coding", request_id="race_1")

    assert r1.code == ServiceCode.SUCCESS
    assert r2.code == ServiceCode.ALREADY_PROCESSED

    # Verify hanya ada 1 USAGE transaction untuk request ini
    with get_db() as conn:
        usage_ref = "usage:race_1"
        rows = conn.execute(
            "SELECT COUNT(*) AS c FROM transactions WHERE reference_id = ?",
            (usage_ref,),
        ).fetchone()
    assert rows["c"] == 1