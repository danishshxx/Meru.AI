from app.core.result import ServiceCode
from app.services import session_service


# ============ SUCCESS ============
def test_get_or_create_new_session(registered_user):
    r = session_service.get_or_create_active_session("discord_001", mode="coding")
    assert r.ok is True
    assert r.code == ServiceCode.SUCCESS
    assert r.data["created"] is True
    assert r.data["mode"] == "coding"
    assert r.data["session_id"] > 0


def test_get_or_create_existing_session(registered_user):
    """Panggil 2x -> yang kedua re-use session, tidak create baru."""
    r1 = session_service.get_or_create_active_session("discord_001", mode="coding")
    r2 = session_service.get_or_create_active_session("discord_001", mode="coding")
    assert r2.ok is True
    assert r2.data["created"] is False
    assert r2.data["session_id"] == r1.data["session_id"]


def test_create_new_session(registered_user):
    r1 = session_service.get_or_create_active_session("discord_001", mode="coding")
    r2 = session_service.create_new_session("discord_001", mode="research")

    assert r2.ok is True
    assert r2.code == ServiceCode.SUCCESS
    assert r2.data["session_id"] != r1.data["session_id"]
    assert r2.data["mode"] == "research"


def test_clear_session_success(registered_user):
    session_service.get_or_create_active_session("discord_001", mode="coding")
    r = session_service.clear_session("discord_001")
    assert r.ok is True
    assert r.code == ServiceCode.SUCCESS


def test_clear_then_new_request_creates_new_session(registered_user):
    """Setelah clear, request berikutnya harus bikin session baru."""
    r1 = session_service.get_or_create_active_session("discord_001", mode="coding")
    session_service.clear_session("discord_001")
    r2 = session_service.get_or_create_active_session("discord_001", mode="coding")

    assert r2.data["created"] is True
    assert r2.data["session_id"] != r1.data["session_id"]


# ============ ALREADY_PROCESSED ============
def test_clear_session_idempotent(registered_user):
    """Clear 2x -> kedua already_processed."""
    session_service.get_or_create_active_session("discord_001", mode="coding")
    r1 = session_service.clear_session("discord_001")
    r2 = session_service.clear_session("discord_001")

    assert r1.code == ServiceCode.SUCCESS
    assert r2.ok is True
    assert r2.code == ServiceCode.ALREADY_PROCESSED


# ============ INVALID_INPUT ============
def test_get_or_create_invalid_mode(registered_user):
    r = session_service.get_or_create_active_session("discord_001", mode="invalid")
    assert r.code == ServiceCode.INVALID_INPUT


def test_create_new_session_invalid_mode(registered_user):
    r = session_service.create_new_session("discord_001", mode="invalid")
    assert r.code == ServiceCode.INVALID_INPUT


# ============ NOT_FOUND ============
def test_get_or_create_user_not_found(temp_db):
    r = session_service.get_or_create_active_session("ghost", mode="coding")
    assert r.code == ServiceCode.NOT_FOUND


def test_clear_session_user_not_found(temp_db):
    r = session_service.clear_session("ghost")
    assert r.code == ServiceCode.NOT_FOUND