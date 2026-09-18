"""Test wallet_service: topup, balance, history, audit."""
from app.core.result import ServiceCode
from app.services import wallet_service


# ============ SUCCESS ============
def test_topup_success(registered_user):
    r = wallet_service.topup("discord_001", 50, reference_id="topup_001")
    assert r.ok is True
    assert r.code == ServiceCode.SUCCESS
    assert r.data["balance"] == 65  # 15 + 50


def test_get_balance_success(registered_user):
    r = wallet_service.get_balance("discord_001")
    assert r.ok is True
    assert r.code == ServiceCode.SUCCESS
    assert r.data["balance"] == 15


def test_history_success(registered_user):
    wallet_service.topup("discord_001", 20, reference_id="t1")
    wallet_service.topup("discord_001", 30, reference_id="t2")
    r = wallet_service.get_history("discord_001", limit=10)
    assert r.ok is True
    assert r.code == ServiceCode.SUCCESS
    assert len(r.data["transactions"]) >= 3  # bonus + 2 topup


def test_audit_balance_consistent(registered_user):
    """Invariant: wallet.balance == SUM(transactions.amount)."""
    wallet_service.topup("discord_001", 50, reference_id="t1")
    wallet_service.topup("discord_001", 25, reference_id="t2")
    r = wallet_service.audit_balance("discord_001")
    assert r.ok is True
    assert r.data["consistent"] is True
    assert r.data["wallet_balance"] == r.data["ledger_sum"]


# ============ ALREADY_PROCESSED (idempotency) ============
def test_topup_idempotent_same_reference(registered_user):
    """Topup 2x dengan reference_id sama -> saldo hanya bertambah SEKALI."""
    r1 = wallet_service.topup("discord_001", 50, reference_id="dup_ref")
    assert r1.ok is True
    assert r1.code == ServiceCode.SUCCESS
    bal_after_1 = r1.data["balance"]

    r2 = wallet_service.topup("discord_001", 50, reference_id="dup_ref")
    assert r2.ok is True                              # idempotent = sukses
    assert r2.code == ServiceCode.ALREADY_PROCESSED   # <-- kode khusus
    assert r2.data["balance"] == bal_after_1          # saldo tidak berubah


def test_topup_idempotent_different_amount_same_ref(registered_user):
    """Ref sama, amount beda -> tetap treated as already processed (defensive)."""
    wallet_service.topup("discord_001", 50, reference_id="fixed_ref")
    r = wallet_service.topup("discord_001", 100, reference_id="fixed_ref")
    assert r.code == ServiceCode.ALREADY_PROCESSED
    # Balance = 15 (bonus) + 50 = 65, bukan 15+50+100


# ============ INVALID_INPUT ============
def test_topup_zero_amount(registered_user):
    r = wallet_service.topup("discord_001", 0, reference_id="z")
    assert r.ok is False
    assert r.code == ServiceCode.INVALID_INPUT


def test_topup_negative_amount(registered_user):
    r = wallet_service.topup("discord_001", -10, reference_id="n")
    assert r.code == ServiceCode.INVALID_INPUT


# ============ NOT_FOUND ============
def test_topup_user_not_found(temp_db):
    r = wallet_service.topup("ghost_user", 10, reference_id="g")
    assert r.code == ServiceCode.NOT_FOUND


def test_get_balance_not_found(temp_db):
    r = wallet_service.get_balance("ghost")
    assert r.code == ServiceCode.NOT_FOUND
