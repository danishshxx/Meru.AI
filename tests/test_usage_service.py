from app.core.result import ServiceCode
from app.services import usage_service


# ============ SUCCESS ============
def test_log_request_success(registered_user):
    r = usage_service.log_request(
        request_id="req_log_1",
        discord_id="discord_001",
        workflow="coding",
        session_id=None,
        credits_reserved=2,
    )
    assert r.ok is True
    assert r.code == ServiceCode.SUCCESS
    assert r.data["request_id"] == "req_log_1"


def test_get_request_success(registered_user):
    usage_service.log_request("req_get", "discord_001", "coding", credits_reserved=2)
    r = usage_service.get_request("req_get")
    assert r.ok is True
    assert r.code == ServiceCode.SUCCESS
    assert r.data["request_id"] == "req_get"
    assert r.data["status"] == "reserved"


def test_mark_failed_success(registered_user):
    usage_service.log_request("req_mf", "discord_001", "coding", credits_reserved=2)
    r = usage_service.mark_failed("req_mf", "connection timeout")
    assert r.ok is True
    assert r.code == ServiceCode.SUCCESS


# ============ ALREADY_PROCESSED ============
def test_log_request_idempotent(registered_user):
    r1 = usage_service.log_request("req_dup", "discord_001", "coding", credits_reserved=2)
    assert r1.code == ServiceCode.SUCCESS

    r2 = usage_service.log_request("req_dup", "discord_001", "coding", credits_reserved=2)
    assert r2.ok is True
    assert r2.code == ServiceCode.ALREADY_PROCESSED


def test_mark_failed_idempotent(registered_user):
    usage_service.log_request("req_mf2", "discord_001", "coding", credits_reserved=2)
    r1 = usage_service.mark_failed("req_mf2", "err")
    assert r1.code == ServiceCode.SUCCESS

    r2 = usage_service.mark_failed("req_mf2", "err2")
    assert r2.ok is True
    assert r2.code == ServiceCode.ALREADY_PROCESSED


# ============ INVALID_INPUT ============
def test_log_request_empty_id(registered_user):
    r = usage_service.log_request("", "discord_001", "coding")
    assert r.code == ServiceCode.INVALID_INPUT


def test_get_request_empty_id(temp_db):
    r = usage_service.get_request("")
    assert r.code == ServiceCode.INVALID_INPUT


# ============ NOT_FOUND ============
def test_get_request_not_found(temp_db):
    r = usage_service.get_request("req_ghost")
    assert r.code == ServiceCode.NOT_FOUND


def test_log_request_user_not_found(temp_db):
    r = usage_service.log_request("req_x", "ghost_user", "coding")
    assert r.code == ServiceCode.NOT_FOUND


def test_mark_failed_not_found(temp_db):
    r = usage_service.mark_failed("req_ghost", "err")
    assert r.code == ServiceCode.NOT_FOUND