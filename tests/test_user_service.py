from app.core.result import ServiceCode
from app.services import user_service


# ============ SUCCESS ============
def test_register_success(temp_db):
    r = user_service.register_user("d_001", "alice")
    assert r.ok is True
    assert r.code == ServiceCode.SUCCESS
    assert r.data["balance"] == 15  # bonus
    assert r.data["user_id"] > 0
    assert r.data["wallet_id"] > 0


def test_get_user_success(registered_user):
    r = user_service.get_user(registered_user["discord_id"])
    assert r.ok is True
    assert r.code == ServiceCode.SUCCESS
    assert r.data["discord_id"] == "discord_001"
    assert r.data["username"] == "alice"


# ============ ALREADY_PROCESSED (idempotency) ============
def test_register_idempotent(registered_user):
    """Register 2x dengan discord_id sama -> already_processed, TIDAK double bonus."""
    r = user_service.register_user("discord_001", "alice")
    assert r.ok is True
    assert r.code == ServiceCode.ALREADY_PROCESSED
    assert r.data["user_id"] == registered_user["user_id"]

    # Verify balance tidak bertambah
    from app.services import wallet_service
    bal = wallet_service.get_balance("discord_001")
    assert bal.data["balance"] == 15  # tetap 15, bukan 30


# ============ NOT_FOUND ============
def test_get_user_not_found(temp_db):
    r = user_service.get_user("d_999")
    assert r.ok is False
    assert r.code == ServiceCode.NOT_FOUND


# ============ INVALID_INPUT ============
def test_register_empty_discord_id(temp_db):
    r = user_service.register_user("", "alice")
    assert r.ok is False
    assert r.code == ServiceCode.INVALID_INPUT

    r2 = user_service.register_user("   ", "alice")
    assert r2.code == ServiceCode.INVALID_INPUT


def test_get_user_empty_id(temp_db):
    r = user_service.get_user("")
    assert r.ok is False
    assert r.code == ServiceCode.INVALID_INPUT