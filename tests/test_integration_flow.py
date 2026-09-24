import asyncio

import pytest

from app.ai.base import AIClient, AIResponse, AITimeoutError
from app.ai.tracker import AITracker, TrackerCode
from app.core.result import ServiceResult
from app.database.connection import get_db
from app.services import (
    billing_service,
    session_service,
    usage_service,
    wallet_service,
)


# ============================================================
# MOCK CLIENTS
# ============================================================
class _CountingMockAIClient(AIClient):
    """Mock yang menghitung jumlah call. Return response atau raise exception."""

    def __init__(self, response=None, exception=None):
        self._response = response
        self._exception = exception
        self.calls = 0

    async def generate(self, system_prompt, user_prompt, model, **kwargs):
        self.calls += 1
        if self._exception is not None:
            raise self._exception
        if self._response is None:
            return AIResponse(
                content="mock answer",
                model=model,
                input_tokens=10,
                output_tokens=20,
                total_tokens=30,
                latency_ms=42,
            )
        return self._response

    async def close(self):
        pass


def _ok_response(model="qwen/qwen3-coder"):
    return AIResponse(
        content="mock answer",
        model=model,
        input_tokens=10,
        output_tokens=20,
        total_tokens=30,
        latency_ms=42,
    )


def _db_usage_tx_count(request_id: str) -> int:
    """Count baris USAGE transaction untuk request_id tertentu."""
    usage_ref = f"usage:{request_id}"
    with get_db() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS c FROM transactions WHERE reference_id = ?",
            (usage_ref,),
        ).fetchone()
    return row["c"]


# ============================================================
# 1. FULL LIFECYCLE HAPPY PATH
# ============================================================
def test_full_lifecycle_happy_path(registered_user):
    """
    Register (bonus 15) → coding request (2) → success.
    Final balance = 13. ai_requests.status = success. Ledger invariant.
    """
    mock = _CountingMockAIClient(response=_ok_response())
    tracker = AITracker(ai_client=mock)

    r = asyncio.run(
        tracker.execute("discord_001", "coding", "fix my code", "lifecycle_1")
    )

    assert r.ok is True
    assert r.code == TrackerCode.SUCCESS
    assert r.content == "mock answer"
    assert r.model == "qwen/qwen3-coder"
    assert r.total_tokens == 30
    assert mock.calls == 1

    # DB: balance
    bal = wallet_service.get_balance("discord_001")
    assert bal.data["balance"] == 13

    # DB: ai_requests status
    req = usage_service.get_request("lifecycle_1")
    assert req.ok is True
    assert req.data["status"] == "success"
    assert req.data["input_tokens"] == 10
    assert req.data["output_tokens"] == 20

    # Ledger invariant
    audit = wallet_service.audit_balance("discord_001")
    assert audit.data["consistent"] is True
    assert audit.data["wallet_balance"] == 13


# ============================================================
# 2. SEQUENTIAL MULTI-REQUEST — DRAIN BALANCE
# ============================================================
def test_sequential_multi_request_drains_balance(registered_user):
    """
    Mulai 15. Konsumsi berturut-turut sampai habis, lalu reject.
    Semua pakai workflow cost existing (tidak invent cost baru).
    """
    mock = _CountingMockAIClient(response=_ok_response())
    tracker = AITracker(ai_client=mock)

    # 5× coding (2) = 10 → balance 5
    for i in range(5):
        r = asyncio.run(tracker.execute("discord_001", "coding", "hi", f"seq_c{i}"))
        assert r.code == TrackerCode.SUCCESS

    # 1× research (3) = 3 → balance 2
    r = asyncio.run(tracker.execute("discord_001", "research", "hi", "seq_r1"))
    assert r.code == TrackerCode.SUCCESS

    # 2× academic (1) = 2 → balance 0
    for i in range(2):
        r = asyncio.run(tracker.execute("discord_001", "academic", "hi", f"seq_a{i}"))
        assert r.code == TrackerCode.SUCCESS

    bal = wallet_service.get_balance("discord_001")
    assert bal.data["balance"] == 0

    # Next request → INSUFFICIENT_BALANCE (no AI call)
    calls_before = mock.calls
    r = asyncio.run(tracker.execute("discord_001", "coding", "hi", "seq_over"))
    assert r.ok is False
    assert r.code == TrackerCode.INSUFFICIENT_BALANCE
    assert mock.calls == calls_before  # AI tidak dipanggil

    # Balance tetap 0
    bal = wallet_service.get_balance("discord_001")
    assert bal.data["balance"] == 0


# ============================================================
# 3. MIXED SUCCESS + AI FAILURE
# ============================================================
def test_mixed_success_and_ai_failure(registered_user):
    """
    Request 1 sukses (coding, 2).
    Request 2 AI failure (research, 3) → mark_failed + refund.
    Net balance = 15 - 2 = 13.
    """
    # Request 1: sukses
    mock1 = _CountingMockAIClient(response=_ok_response())
    tracker1 = AITracker(ai_client=mock1)
    r1 = asyncio.run(
        tracker1.execute("discord_001", "coding", "hello", "mix_1")
    )
    assert r1.code == TrackerCode.SUCCESS

    # Request 2: AI failure
    mock2 = _CountingMockAIClient(exception=AITimeoutError("x"))
    tracker2 = AITracker(ai_client=mock2)
    r2 = asyncio.run(
        tracker2.execute("discord_001", "research", "hello", "mix_2")
    )
    assert r2.ok is False
    assert r2.code == TrackerCode.AI_FAILED

    # Balance: hanya 2 credit terpakai (coding), research direfund
    bal = wallet_service.get_balance("discord_001")
    assert bal.data["balance"] == 13

    # DB statuses
    assert usage_service.get_request("mix_1").data["status"] == "success"
    assert usage_service.get_request("mix_2").data["status"] == "refunded"

    # Ledger invariant
    audit = wallet_service.audit_balance("discord_001")
    assert audit.data["consistent"] is True


# ============================================================
# 4. SESSION LIFECYCLE
# ============================================================
def test_session_lifecycle(registered_user):
    """
    Tracker auto-creates session → clear_session → next tracker new session.
    Old session inactive, new active.
    """
    mock = _CountingMockAIClient(response=_ok_response())
    tracker = AITracker(ai_client=mock)

    # Tracker 1: auto-create session
    r1 = asyncio.run(tracker.execute("discord_001", "coding", "hi", "sess_1"))
    assert r1.code == TrackerCode.SUCCESS

    s1 = session_service.get_or_create_active_session("discord_001", "coding")
    assert s1.ok is True
    assert s1.data["created"] is False  # session sudah dibuat oleh tracker
    session_id_1 = s1.data["session_id"]

    # Clear session
    cr = session_service.clear_session("discord_001")
    assert cr.ok is True

    # Tracker 2: bikin session baru
    r2 = asyncio.run(tracker.execute("discord_001", "coding", "hi", "sess_2"))
    assert r2.code == TrackerCode.SUCCESS

    s2 = session_service.get_or_create_active_session("discord_001", "coding")
    session_id_2 = s2.data["session_id"]

    assert session_id_2 != session_id_1

    # Verify is_active state di DB
    with get_db() as conn:
        old = conn.execute(
            "SELECT is_active FROM sessions WHERE id = ?", (session_id_1,)
        ).fetchone()
        new = conn.execute(
            "SELECT is_active FROM sessions WHERE id = ?", (session_id_2,)
        ).fetchone()
    assert old["is_active"] == 0
    assert new["is_active"] == 1


# ============================================================
# 5. CONCURRENT DUPLICATE REQUEST
# ============================================================
def test_concurrent_duplicate_request_single_ai_call(registered_user):
    """
    Dua tracker.execute() dengan request_id sama secara concurrent.
    Deterministic pakai asyncio.Event (no sleep).

    Expected:
    - AI dipanggil EXACTLY 1 kali.
    - USAGE transaction EXACTLY 1 baris.
    - Task pertama SUCCESS, task kedua REQUEST_IN_PROGRESS.
    """
    async def scenario():
        started = asyncio.Event()
        release = asyncio.Event()

        class CoordinatedMock(AIClient):
            def __init__(self):
                self.calls = 0

            async def generate(self, system_prompt, user_prompt, model, **kwargs):
                self.calls += 1
                started.set()
                await release.wait()
                return AIResponse(
                    content="ok",
                    model=model,
                    input_tokens=1,
                    output_tokens=1,
                    total_tokens=2,
                    latency_ms=1,
                )

            async def close(self):
                pass

        mock = CoordinatedMock()
        tracker = AITracker(ai_client=mock)

        # Task A: akan reserve lalu masuk ke AI call (blocked di release.wait)
        task_a = asyncio.create_task(
            tracker.execute("discord_001", "coding", "hello", "race_id")
        )

        # Tunggu sampai A benar-benar sudah di dalam AI call
        await started.wait()

        # Task B: request_id sama, dijalankan sekararang.
        # State ai_requests = 'reserved' → harus REQUEST_IN_PROGRESS.
        r_b = await tracker.execute("discord_001", "coding", "hello", "race_id")

        # Release A supaya selesai
        release.set()
        r_a = await task_a

        return mock, r_a, r_b

    mock, r_a, r_b = asyncio.run(scenario())

    # Task A sukses
    assert r_a.ok is True
    assert r_a.code == TrackerCode.SUCCESS

    # Task B: state reserved → REQUEST_IN_PROGRESS
    assert r_b.ok is False
    assert r_b.code == TrackerCode.REQUEST_IN_PROGRESS

    # AI dipanggil exactly 1×
    assert mock.calls == 1

    # USAGE transaction exactly 1 baris
    assert _db_usage_tx_count("race_id") == 1

    # Balance: cuma 1× coding charge
    bal = wallet_service.get_balance("discord_001")
    assert bal.data["balance"] == 13


# ============================================================
# 6. LEDGER INVARIANT AFTER MIXED FLOW
# ============================================================
def test_ledger_invariant_after_mixed_flow(registered_user):
    """
    Campuran success + failure + refund.
    Invariant akhir: wallet.balance == SUM(transactions.amount).
    """
    # Success × 3 (coding, research, academic) = 2 + 3 + 1 = 6
    mock_ok = _CountingMockAIClient(response=_ok_response())
    tracker_ok = AITracker(ai_client=mock_ok)
    for i, mode in enumerate(["coding", "research", "academic"]):
        r = asyncio.run(tracker_ok.execute("discord_001", mode, "hi", f"mx_ok{i}"))
        assert r.code == TrackerCode.SUCCESS

    # Failure × 2 (timeout & 429-ish via AIProviderError)
    from app.ai.base import AIProviderError
    mock_fail1 = _CountingMockAIClient(exception=AITimeoutError("x"))
    mock_fail2 = _CountingMockAIClient(exception=AIProviderError("x"))
    tracker_f1 = AITracker(ai_client=mock_fail1)
    tracker_f2 = AITracker(ai_client=mock_fail2)
    r1 = asyncio.run(tracker_f1.execute("discord_001", "coding", "hi", "mx_f1"))
    r2 = asyncio.run(tracker_f2.execute("discord_001", "research", "hi", "mx_f2"))
    assert r1.code == TrackerCode.AI_FAILED
    assert r2.code == TrackerCode.AI_FAILED

    # Balance final: 15 - 6 = 9
    bal = wallet_service.get_balance("discord_001")
    assert bal.data["balance"] == 9

    # Ledger invariant
    audit = wallet_service.audit_balance("discord_001")
    assert audit.data["consistent"] is True
    assert audit.data["wallet_balance"] == 9
    assert audit.data["ledger_sum"] == 9


# ============================================================
# 7. TOPUP MID-FLOW
# ============================================================
def test_topup_mid_flow(registered_user):
    """
    Konsumsi → topup → lanjut konsumsi.
    Final balance & ledger konsisten.
    """
    mock = _CountingMockAIClient(response=_ok_response())
    tracker = AITracker(ai_client=mock)

    # -2 → balance 13
    r = asyncio.run(tracker.execute("discord_001", "coding", "hi", "tf_1"))
    assert r.code == TrackerCode.SUCCESS

    # -3 → balance 10
    r = asyncio.run(tracker.execute("discord_001", "research", "hi", "tf_2"))
    assert r.code == TrackerCode.SUCCESS

    # Topup +20 → balance 30
    tr = wallet_service.topup("discord_001", 20, reference_id="mid_topup_1")
    assert tr.ok is True
    assert tr.data["balance"] == 30

    # -1 → balance 29
    r = asyncio.run(tracker.execute("discord_001", "academic", "hi", "tf_3"))
    assert r.code == TrackerCode.SUCCESS

    bal = wallet_service.get_balance("discord_001")
    assert bal.data["balance"] == 29

    audit = wallet_service.audit_balance("discord_001")
    assert audit.data["consistent"] is True
    assert audit.data["wallet_balance"] == 29


# ============================================================
# 8. RECOVERY EDGE — mark_failed FAILS, refund SUCCEEDS
# ============================================================
def test_mark_failed_failure_then_refund_success(registered_user, monkeypatch):
    """
    AI fails → mark_failed() fails → refund() succeeds.
    Contract: TrackerResult.code = BILLING_FAILED (bukan AI_FAILED).
    Credit tetap dikembalikan.
    """
    from app.services import usage_service as us

    def _fake_mark_failed(request_id, error_message):
        return ServiceResult.error("simulated mark_failed failure")

    monkeypatch.setattr(us, "mark_failed", _fake_mark_failed)

    mock = _CountingMockAIClient(exception=AITimeoutError("x"))
    tracker = AITracker(ai_client=mock)
    r = asyncio.run(
        tracker.execute("discord_001", "coding", "hi", "rec_1")
    )

    assert r.ok is False
    assert r.code == TrackerCode.BILLING_FAILED

    # Credit restored
    bal = wallet_service.get_balance("discord_001")
    assert bal.data["balance"] == 15

    # Ledger invariant tetap
    audit = wallet_service.audit_balance("discord_001")
    assert audit.data["consistent"] is True


# ============================================================
# 9. AI FAILURE + REFUND FAILURE → CRITICAL
# ============================================================
def test_ai_failure_and_refund_failure(registered_user, monkeypatch):
    """
    AI fails → refund() fails.
    Contract: TrackerResult.code = AI_FAILED_REFUND_FAILED.
    Credit TIDAK kembali (balance tetap terpotong).
    Ledger tetap konsisten dengan state aktual (bukan silent success).
    """
    from app.services import billing_service as bs

    def _fake_refund(request_id, reason="AI request failed"):
        return ServiceResult.error("simulated refund failure")

    monkeypatch.setattr(bs, "refund", _fake_refund)

    mock = _CountingMockAIClient(exception=AITimeoutError("x"))
    tracker = AITracker(ai_client=mock)
    r = asyncio.run(
        tracker.execute("discord_001", "coding", "hi", "crit_1")
    )

    assert r.ok is False
    assert r.code == TrackerCode.AI_FAILED_REFUND_FAILED

    # Balance tetap 13 (2 credit terpotong, tidak dikembalikan)
    bal = wallet_service.get_balance("discord_001")
    assert bal.data["balance"] == 13

    # Ledger tetap konsisten dengan state aktual
    audit = wallet_service.audit_balance("discord_001")
    assert audit.data["consistent"] is True
    assert audit.data["wallet_balance"] == 13


# ============================================================
# 10. TOKEN & MODEL PERSISTENCE
# ============================================================
def test_ai_request_metadata_persisted(registered_user):
    """Verify token & model tersimpan ke ai_requests setelah settle."""
    mock = _CountingMockAIClient(
        response=AIResponse(
            content="persisted",
            model="custom-model-x",
            input_tokens=100,
            output_tokens=200,
            total_tokens=300,
            latency_ms=500,
        )
    )
    tracker = AITracker(ai_client=mock)
    r = asyncio.run(
        tracker.execute("discord_001", "coding", "hi", "meta_1")
    )
    assert r.code == TrackerCode.SUCCESS

    req = usage_service.get_request("meta_1")
    assert req.data["status"] == "success"
    assert req.data["model"] == "custom-model-x"
    assert req.data["input_tokens"] == 100
    assert req.data["output_tokens"] == 200
    assert req.data["total_tokens"] == 300
    assert req.data["latency_ms"] == 500
    assert req.data["credits_charged"] == 2
