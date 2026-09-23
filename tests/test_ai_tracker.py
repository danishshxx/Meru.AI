import asyncio

import pytest

from app.ai.base import (
    AIAuthenticationError,
    AIClient,
    AIInvalidResponseError,
    AIProviderError,
    AIRateLimitError,
    AIResponse,
    AITimeoutError,
)
from app.ai.tracker import (
    AITracker,
    TrackerCode,
)
from app.services import billing_service, session_service, user_service, wallet_service


# ============================================================
# MOCKS
# ============================================================
class MockAIClient(AIClient):
    """Mock AIClient — configurable success / exception."""

    def __init__(self, response=None, exception=None):
        self._response = response
        self._exception = exception
        self.calls = 0

    async def generate(
        self,
        system_prompt,
        user_prompt,
        model,
        max_output_tokens=None,
        temperature=None,
    ):
        self.calls += 1
        if self._exception is not None:
            raise self._exception
        if self._response is None:
            return AIResponse(
                content="mocked content",
                model=model,
                input_tokens=10,
                output_tokens=20,
                total_tokens=30,
                latency_ms=100,
            )
        return self._response

    async def close(self):
        pass


def _ok_ai_response(model="qwen/qwen3-coder"):
    return AIResponse(
        content="mock answer",
        model=model,
        input_tokens=10,
        output_tokens=20,
        total_tokens=30,
        latency_ms=120,
    )


@pytest.fixture
def tracker_success():
    return AITracker(ai_client=MockAIClient(response=_ok_ai_response()))


# ============================================================
# PRE-RESERVE FAILURES — NO CREDIT TAKEN
# ============================================================
def test_invalid_input_empty(registered_user):
    tracker = AITracker(ai_client=MockAIClient())
    r = asyncio.run(tracker.execute("discord_001", "coding", "", "req_x"))
    assert r.ok is False
    assert r.code == TrackerCode.INVALID_INPUT
    assert r.error  # user-safe message
    # Balance tidak berubah
    bal = wallet_service.get_balance("discord_001")
    assert bal.data["balance"] == 15


def test_invalid_input_whitespace(registered_user):
    tracker = AITracker(ai_client=MockAIClient())
    r = asyncio.run(tracker.execute("discord_001", "coding", "   \t\n ", "req_x"))
    assert r.code == TrackerCode.INVALID_INPUT


def test_invalid_input_too_long(registered_user, monkeypatch):
    monkeypatch.setattr(
        "app.core.config.settings.MERU_AI_MAX_INPUT_CHARS", 10, raising=False
    )
    tracker = AITracker(ai_client=MockAIClient())
    r = asyncio.run(tracker.execute("discord_001", "coding", "a" * 20, "req_x"))
    assert r.code == TrackerCode.INVALID_INPUT
    assert r.detail == "unexpected error: InputTooLongError"


def test_unknown_workflow(registered_user):
    tracker = AITracker(ai_client=MockAIClient())
    r = asyncio.run(tracker.execute("discord_001", "musik", "hello", "req_x"))
    assert r.code == TrackerCode.UNKNOWN_WORKFLOW


def test_user_not_found(temp_db):
    """User belum terdaftar → USER_NOT_FOUND, no reserve."""
    tracker = AITracker(ai_client=MockAIClient())
    r = asyncio.run(tracker.execute("ghost", "coding", "hello", "req_x"))
    assert r.code == TrackerCode.USER_NOT_FOUND


# ============================================================
# RESERVE FAILURES
# ============================================================
def test_insufficient_balance(registered_user):
    """Saldo 15, tapi drain dulu via reserve langsung, lalu tracker gagal."""
    # Drain balance pakai reserve langsung (bypass tracker)
    for i in range(15):
        billing_service.reserve("discord_001", mode="academic", request_id=f"drain_{i}")
    bal = wallet_service.get_balance("discord_001")
    assert bal.data["balance"] == 0

    tracker = AITracker(ai_client=MockAIClient())
    r = asyncio.run(tracker.execute("discord_001", "coding", "hello", "req_insuff"))
    assert r.code == TrackerCode.INSUFFICIENT_BALANCE
    assert r.error
    # Balance tetap 0
    bal = wallet_service.get_balance("discord_001")
    assert bal.data["balance"] == 0


# ============================================================
# HAPPY PATH
# ============================================================
def test_success_coding(registered_user):
    """Coding = 2 credit. Balance 15 → 13."""
    tracker = AITracker(ai_client=MockAIClient(response=_ok_ai_response()))
    r = asyncio.run(tracker.execute("discord_001", "coding", "fix my code", "req_ok"))
    assert r.ok is True
    assert r.code == TrackerCode.SUCCESS
    assert r.content == "mock answer"
    assert r.model == "qwen/qwen3-coder"
    assert r.input_tokens == 10
    assert r.output_tokens == 20
    assert r.total_tokens == 30
    assert r.request_id == "req_ok"

    bal = wallet_service.get_balance("discord_001")
    assert bal.data["balance"] == 13


def test_success_research(registered_user):
    """Research = 3 credit. Balance 15 → 12."""
    tracker = AITracker(ai_client=MockAIClient(response=_ok_ai_response("research-model")))
    r = asyncio.run(tracker.execute("discord_001", "research", "analyze paper", "req_r"))
    assert r.ok is True
    assert r.code == TrackerCode.SUCCESS
    bal = wallet_service.get_balance("discord_001")
    assert bal.data["balance"] == 12


def test_success_academic(registered_user):
    """Academic = 1 credit. Balance 15 → 14."""
    tracker = AITracker(ai_client=MockAIClient(response=_ok_ai_response("academic-model")))
    r = asyncio.run(tracker.execute("discord_001", "academic", "explain X", "req_a"))
    assert r.ok is True
    assert r.code == TrackerCode.SUCCESS
    bal = wallet_service.get_balance("discord_001")
    assert bal.data["balance"] == 14


# ============================================================
# IDEMPOTENCY — DUPLICATE REQUEST
# ============================================================
def test_duplicate_request_reserved(registered_user):
    """Reserve langsung (state=reserved), lalu tracker dengan request_id sama."""
    billing_service.reserve("discord_001", mode="coding", request_id="dup_reserved")

    tracker = AITracker(ai_client=MockAIClient())
    r = asyncio.run(tracker.execute("discord_001", "coding", "hello", "dup_reserved"))
    assert r.ok is False
    assert r.code == TrackerCode.REQUEST_IN_PROGRESS
    assert r.detail and "reserved" in r.detail


def test_duplicate_request_success(registered_user):
    """Reserve + settle dulu → state=success, lalu tracker."""
    billing_service.reserve("discord_001", mode="coding", request_id="dup_succ")
    billing_service.settle("dup_succ")

    tracker = AITracker(ai_client=MockAIClient())
    r = asyncio.run(tracker.execute("discord_001", "coding", "hello", "dup_succ"))
    assert r.ok is True
    assert r.code == TrackerCode.ALREADY_PROCESSED
    assert "success" in (r.detail or "")


def test_duplicate_request_refunded(registered_user):
    """Reserve + refund → state=refunded, lalu tracker."""
    billing_service.reserve("discord_001", mode="coding", request_id="dup_ref")
    billing_service.refund("dup_ref")

    tracker = AITracker(ai_client=MockAIClient())
    r = asyncio.run(tracker.execute("discord_001", "coding", "hello", "dup_ref"))
    assert r.ok is True
    assert r.code == TrackerCode.ALREADY_PROCESSED
    assert "refunded" in (r.detail or "")


def test_duplicate_request_failed(registered_user):
    """
    Reserve + mark_failed (state=failed, belum refund).
    GPT adjustment #3: JANGAN label REQUEST_IN_PROGRESS.
    Perlakukan sebagai ALREADY_PROCESSED dengan detail state=failed.
    """
    billing_service.reserve("discord_001", mode="coding", request_id="dup_fail")
    from app.services import usage_service
    usage_service.mark_failed("dup_fail", "some error")

    tracker = AITracker(ai_client=MockAIClient())
    r = asyncio.run(tracker.execute("discord_001", "coding", "hello", "dup_fail"))
    assert r.ok is True
    assert r.code == TrackerCode.ALREADY_PROCESSED
    assert "failed" in (r.detail or "")


# ============================================================
# AI FAILURE — ALL TYPES REFUND
# ============================================================
@pytest.mark.parametrize(
    "exc, expected_detail",
    [
        (AITimeoutError("x"), "provider timeout"),
        (AIRateLimitError("x"), "provider rate limited"),
        (AIAuthenticationError("x"), "provider auth error"),
        (AIInvalidResponseError("x"), "provider response invalid"),
        (AIProviderError("x"), "provider error"),
    ],
)
def test_ai_failure_refunds(registered_user, exc, expected_detail):
    tracker = AITracker(ai_client=MockAIClient(exception=exc))
    r = asyncio.run(tracker.execute("discord_001", "coding", "hello", "req_fail"))
    assert r.ok is False
    assert r.code == TrackerCode.AI_FAILED
    assert r.detail == expected_detail
    assert r.error  # user-safe message

    # Balance kembali ke 15 (refund)
    bal = wallet_service.get_balance("discord_001")
    assert bal.data["balance"] == 15


def test_ai_failure_unexpected_exception(registered_user):
    """Exception tak terduga (bukan AIProviderError) → tetap refund, code AI_FAILED."""
    tracker = AITracker(ai_client=MockAIClient(exception=RuntimeError("boom")))
    r = asyncio.run(tracker.execute("discord_001", "coding", "hello", "req_unexp"))
    assert r.code == TrackerCode.AI_FAILED
    assert r.detail == "unexpected error: RuntimeError"
    # Tidak bocorkan message "boom"
    assert "boom" not in (r.detail or "")
    # Balance tetap kembali
    bal = wallet_service.get_balance("discord_001")
    assert bal.data["balance"] == 15


# ============================================================
# CRITICAL: mark_failed FAILURE (GPT adjustment #1 & #2)
# ============================================================
def test_mark_failed_failure_still_refunds(registered_user, monkeypatch):
    """
    mark_failed() gagal → tracker TETAP mencoba refund.
    Refund sukses → code=BILLING_FAILED (bukan AI_FAILED).
    Balance kembali.
    """
    from app.services import usage_service
    from app.core.result import ServiceResult

    def _fake_mark_failed(request_id, error_message):
        return ServiceResult.error("simulated mark_failed failure")

    monkeypatch.setattr(usage_service, "mark_failed", _fake_mark_failed)

    tracker = AITracker(ai_client=MockAIClient(exception=AITimeoutError("x")))
    r = asyncio.run(tracker.execute("discord_001", "coding", "hello", "req_mf_fail"))
    assert r.ok is False
    assert r.code == TrackerCode.BILLING_FAILED
    assert r.detail == "provider timeout"

    # Refund TETAP terjadi → balance kembali 15
    bal = wallet_service.get_balance("discord_001")
    assert bal.data["balance"] == 15

    # Ledger invariant tetap
    audit = wallet_service.audit_balance("discord_001")
    assert audit.data["consistent"] is True


# ============================================================
# CRITICAL: refund FAILURE
# ============================================================
def test_refund_failure_leaves_balance_charged(registered_user, monkeypatch):
    """
    Refund gagal → code=AI_FAILED_REFUND_FAILED.
    Balance TETAP terpotong (2 credit) — butuh intervensi admin.
    """
    from app.services import billing_service as bs
    from app.core.result import ServiceResult

    def _fake_refund(request_id, reason="AI request failed"):
        return ServiceResult.error("simulated refund failure")

    monkeypatch.setattr(bs, "refund", _fake_refund)

    tracker = AITracker(ai_client=MockAIClient(exception=AITimeoutError("x")))
    r = asyncio.run(tracker.execute("discord_001", "coding", "hello", "req_rf_fail"))
    assert r.ok is False
    assert r.code == TrackerCode.AI_FAILED_REFUND_FAILED

    # Balance tetap 13 (2 credit terpotong, tidak dikembalikan)
    bal = wallet_service.get_balance("discord_001")
    assert bal.data["balance"] == 13


# ============================================================
# CRITICAL: settle FAILURE (no auto-refund)
# ============================================================
def test_settle_failure_no_auto_refund(registered_user, monkeypatch):
    """
    AI sukses, settle gagal → SETTLE_FAILED, JANGAN auto-refund.
    Balance TETAP terpotong (karena AI benar-benar sukses & provider dibayar).
    """
    from app.services import billing_service as bs
    from app.core.result import ServiceResult

    def _fake_settle(*args, **kwargs):
        return ServiceResult.error("simulated settle failure")

    monkeypatch.setattr(bs, "settle", _fake_settle)

    tracker = AITracker(ai_client=MockAIClient(response=_ok_ai_response()))
    r = asyncio.run(tracker.execute("discord_001", "coding", "hello", "req_st_fail"))
    assert r.ok is False
    assert r.code == TrackerCode.SETTLE_FAILED

    # Balance TETAP 13 (tidak direfund)
    bal = wallet_service.get_balance("discord_001")
    assert bal.data["balance"] == 13

    # ai_request status masih 'reserved' (bukan success, bukan refunded)
    from app.services import usage_service
    ur = usage_service.get_request("req_st_fail")
    assert ur.ok is True
    assert ur.data["status"] == "reserved"


# ============================================================
# LEDGER INVARIANT
# ============================================================
def test_ledger_invariant_after_success(registered_user):
    tracker = AITracker(ai_client=MockAIClient(response=_ok_ai_response()))
    asyncio.run(tracker.execute("discord_001", "coding", "hello", "inv_ok"))
    audit = wallet_service.audit_balance("discord_001")
    assert audit.data["consistent"] is True
    assert audit.data["wallet_balance"] == audit.data["ledger_sum"]


def test_ledger_invariant_after_ai_failure(registered_user):
    tracker = AITracker(ai_client=MockAIClient(exception=AITimeoutError("x")))
    asyncio.run(tracker.execute("discord_001", "research", "hello", "inv_fail"))
    audit = wallet_service.audit_balance("discord_001")
    assert audit.data["consistent"] is True
    assert audit.data["wallet_balance"] == 15


# ============================================================
# SESSION
# ============================================================
def test_session_auto_resolved(registered_user):
    """Tracker tanpa session_id → auto-create via session_service."""
    tracker = AITracker(ai_client=MockAIClient(response=_ok_ai_response()))
    r = asyncio.run(tracker.execute("discord_001", "coding", "hello", "sess_auto"))
    assert r.ok is True
    # Session aktif harus ada
    active = session_service.get_or_create_active_session("discord_001", "coding")
    assert active.ok is True
    assert active.data["session_id"] > 0


def test_session_provided_explicitly(registered_user):
    """Tracker dengan session_id eksplisit → tidak auto-create."""
    sr = session_service.get_or_create_active_session("discord_001", "coding")
    sid = sr.data["session_id"]

    tracker = AITracker(ai_client=MockAIClient(response=_ok_ai_response()))
    r = asyncio.run(tracker.execute("discord_001", "coding", "hello", "sess_x", session_id=sid))
    assert r.ok is True


# ============================================================
# SECURITY / SANITIZATION
# ============================================================
def test_error_user_safe(registered_user):
    """`error` tidak boleh mengandung info internal."""
    tracker = AITracker(ai_client=MockAIClient(exception=AITimeoutError("secret payload")))
    r = asyncio.run(tracker.execute("discord_001", "coding", "hello", "sec_x"))
    assert r.error is not None
    assert "secret" not in r.error
    assert "payload" not in r.error


def test_detail_does_not_leak_raw_exception(registered_user):
    """`detail` dipetakan ke kategori, JANGAN str(exc)."""
    fake_key = "sk-or-v1-FAKE-KEY-SHOULD-NOT-LEAK"
    tracker = AITracker(ai_client=MockAIClient(exception=RuntimeError(f"crash {fake_key}")))
    r = asyncio.run(tracker.execute("discord_001", "coding", "hello", "sec_y"))
    assert r.detail == "unexpected error: RuntimeError"
    assert fake_key not in (r.detail or "")
    assert fake_key not in (r.error or "")