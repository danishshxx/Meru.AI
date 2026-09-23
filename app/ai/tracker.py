import logging
from dataclasses import dataclass
from typing import Optional

from app.ai.base import (
    AIAuthenticationError,
    AIClient,
    AIInvalidResponseError,
    AIProviderError,
    AIRateLimitError,
    AIResponse,
    AITimeoutError,
)
from app.ai.router import (
    InputTooLongError,
    InvalidInputError,
    UnknownWorkflowError,
    get_workflow_config,
    validate_input,
)
from app.core.logger import get_logger
from app.services import billing_service, session_service, usage_service

logger = get_logger(__name__)


# ============================================================
# TRACKER CODES — kontrak internal AI layer
# ============================================================
class TrackerCode:
    """Status orchestration. BUKAN duplikat ServiceCode."""
    # Happy path
    SUCCESS = "success"  # AI sukses + settle sukses

    # Pre-reserve (NO credit taken)
    INVALID_INPUT = "invalid_input"
    UNKNOWN_WORKFLOW = "unknown_workflow"
    USER_NOT_FOUND = "user_not_found"
    INSUFFICIENT_BALANCE = "insufficient_balance"

    # Idempotency
    ALREADY_PROCESSED = "already_processed"
    REQUEST_IN_PROGRESS = "request_in_progress"

    # Post-reserve failures
    AI_FAILED = "ai_failed"                              # AI gagal + refund OK
    AI_FAILED_REFUND_FAILED = "ai_failed_refund_failed"  # CRITICAL
    SETTLE_FAILED = "settle_failed"                      # CRITICAL (no auto-refund)
    BILLING_FAILED = "billing_failed"                    # mark_failed gagal (refund tetap dicoba)

    # Unexpected
    INTERNAL_ERROR = "internal_error"


# ============================================================
# USER-FACING MESSAGES — safe untuk Discord
# ============================================================
_USER_ERRORS = {
    TrackerCode.INVALID_INPUT: "Input tidak valid.",
    TrackerCode.UNKNOWN_WORKFLOW: "Mode tidak dikenal.",
    TrackerCode.USER_NOT_FOUND: "User belum terdaftar.",
    TrackerCode.INSUFFICIENT_BALANCE: "Saldo kredit tidak cukup.",
    TrackerCode.AI_FAILED: "AI service sedang bermasalah. Kredit Anda dikembalikan.",
    TrackerCode.AI_FAILED_REFUND_FAILED: "Terjadi masalah. Silakan hubungi admin.",
    TrackerCode.SETTLE_FAILED: "Terjadi masalah pada sistem billing. Silakan hubungi admin.",
    TrackerCode.BILLING_FAILED: "Terjadi masalah pada sistem. Silakan hubungi admin.",
    TrackerCode.INTERNAL_ERROR: "Terjadi kesalahan internal. Coba lagi nanti.",
}


# ============================================================
# TRACKER RESULT
# ============================================================
@dataclass(frozen=True)
class TrackerResult:
    """
    Hasil orchestration AI layer.

    Caller WAJIB pakai `code` & `ok`. `error` = user-safe. `detail` = internal (sanitized).
    """
    ok: bool
    code: str

    # Content (hanya terisi saat ok=True & code=SUCCESS)
    content: Optional[str] = None
    model: Optional[str] = None
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    latency_ms: int = 0

    # Metadata
    request_id: Optional[str] = None

    # Error surfacing
    error: Optional[str] = None   # user-safe; boleh dikirim ke Discord
    detail: Optional[str] = None  # internal; JANGAN kirim ke user


# ============================================================
# SANITIZER
# ============================================================
def _sanitize_exception(exc: BaseException) -> str:
    """
    Map exception → safe short detail.

    PENTING: JANGAN pernah panggil str(exc) untuk AIProviderError.
    AIClient sudah secret-safe, tapi kita double-layer di sini untuk
    melindungi dari exception provider di masa depan.
    """
    if isinstance(exc, AITimeoutError):
        return "provider timeout"
    if isinstance(exc, AIRateLimitError):
        return "provider rate limited"
    if isinstance(exc, AIAuthenticationError):
        return "provider auth error"
    if isinstance(exc, AIInvalidResponseError):
        return "provider response invalid"
    if isinstance(exc, AIProviderError):
        return "provider error"
    # Unexpected exception — hanya class name, JANGAN message
    return f"unexpected error: {type(exc).__name__}"


def _sanitize_service_message(message: str, limit: int = 200) -> str:
    """
    Sanitasi pesan dari ServiceResult.message untuk dipakai sebagai `detail`.
    Trim + limit length, jangan bocorkan stack trace.
    """
    if not message:
        return ""
    safe = message.strip().replace("\n", " ").replace("\r", " ")
    return safe[:limit]


# ============================================================
# TRACKER
# ============================================================
class AITracker:
    """
    Orchestrator: input validation → reserve → AI → settle / refund.

    Dependency Injection:
        tracker = AITracker(ai_client=OpenRouterClient())
        tracker = AITracker(ai_client=MockAIClient())     # testing
    """

    def __init__(
        self,
        ai_client: AIClient,
        billing=None,
        sessions=None,
        usage=None,
        router=None,
    ):
        self._ai_client = ai_client
        # Default: real service modules. Caller bisa override untuk testing.
        self._billing = billing if billing is not None else billing_service
        self._sessions = sessions if sessions is not None else session_service
        self._usage = usage if usage is not None else usage_service
        self._router = router if router is not None else None  # pakai module-level functions

    # ============================================================
    # PUBLIC
    # ============================================================
    async def execute(
        self,
        discord_id: str,
        mode: str,
        user_input: str,
        request_id: str,
        session_id: Optional[int] = None,
    ) -> TrackerResult:
        """
        Jalankan full flow: validate → reserve → AI → settle/refund.

        Input validation dilakukan SEBELUM reserve — kalau invalid,
        credit user TIDAK dipotong.
        """
        # === 1. VALIDATE INPUT (no reserve) ===
        try:
            validate_input(user_input)
        except (InvalidInputError, InputTooLongError) as e:
            return self._fail(TrackerCode.INVALID_INPUT, detail=_sanitize_exception(e))

        # === 2. RESOLVE WORKFLOW (no reserve) ===
        try:
            cfg = get_workflow_config(mode)
        except UnknownWorkflowError as e:
            return self._fail(TrackerCode.UNKNOWN_WORKFLOW, detail=_sanitize_exception(e))

        # === 3. RESOLVE SESSION (auto-create kalau None) ===
        if session_id is None:
            sr = self._sessions.get_or_create_active_session(discord_id, cfg.mode)
            if not sr.ok:
                if sr.code == "not_found":
                    return self._fail(
                        TrackerCode.USER_NOT_FOUND,
                        detail=_sanitize_service_message(sr.message),
                    )
                return self._fail(
                    TrackerCode.INTERNAL_ERROR,
                    detail=_sanitize_service_message(sr.message),
                )
            session_id = sr.data.get("session_id")

        # === 4. RESERVE (no AI if fail) ===
        rr = self._billing.reserve(
            discord_id=discord_id,
            mode=cfg.mode,
            session_id=session_id,
            request_id=request_id,
        )

        if not rr.ok:
            # Map ServiceCode → TrackerCode (business rule failures)
            if rr.code == "insufficient_balance":
                return self._fail(TrackerCode.INSUFFICIENT_BALANCE, request_id=request_id)
            if rr.code == "not_found":
                return self._fail(TrackerCode.USER_NOT_FOUND, request_id=request_id)
            if rr.code == "invalid_input":
                # billing_service.reserve() return 'invalid_input' untuk
                # request_id yang sudah FINAL (refunded / failed) karena
                # Sprint 1 melarang reuse request_id di state final.
                # Kita perlu lookup untuk konfirmasi apakah ini duplicate
                # atau benar-benar input invalid sejati.
                ur = self._usage.get_request(request_id)
                if ur.ok:
                    state = ur.data.get("status", "unknown")
                    return TrackerResult(
                        ok=True,
                        code=TrackerCode.ALREADY_PROCESSED,
                        request_id=request_id,
                        detail=f"state={state}",
                    )
                # Bukan duplicate → invalid_input sejati
                return self._fail(
                    TrackerCode.INVALID_INPUT,
                    request_id=request_id,
                    detail=_sanitize_service_message(rr.message),
                )
            # error / unexpected
            return self._fail(
                TrackerCode.INTERNAL_ERROR,
                request_id=request_id,
                detail=_sanitize_service_message(rr.message),
            )

        if rr.code == "already_processed":
            # billing_service.reserve() return 'already_processed' untuk
            # state reserved / success. Branch sesuai state machine.
            state = (rr.data or {}).get("status", "unknown")
            if state == "reserved":
                return self._fail(
                    TrackerCode.REQUEST_IN_PROGRESS,
                    request_id=request_id,
                    detail=f"state={state}",
                )
            # success → idempotent-friendly
            return TrackerResult(
                ok=True,
                code=TrackerCode.ALREADY_PROCESSED,
                request_id=request_id,
                detail=f"state={state}",
            )

        # rr.ok && rr.code == "success" → lanjut ke AI

        # === 5. AI CALL ===
        try:
            ai_resp = await self._ai_client.generate(
                system_prompt=cfg.system_prompt,
                user_prompt=user_input,
                model=cfg.model,
            )
        except Exception as e:
            # Semua exception dari AI layer di-handle di sini.
            return await self._handle_ai_failure(request_id=request_id, exc=e)

        # === 6. SETTLE ===
        settle_r = self._billing.settle(
            request_id=request_id,
            model=ai_resp.model,
            input_tokens=ai_resp.input_tokens,
            output_tokens=ai_resp.output_tokens,
            latency_ms=ai_resp.latency_ms,
        )

        if settle_r.ok:
            # SUCCESS = AI sukses + settle sukses
            return TrackerResult(
                ok=True,
                code=TrackerCode.SUCCESS,
                content=ai_resp.content,
                model=ai_resp.model,
                input_tokens=ai_resp.input_tokens,
                output_tokens=ai_resp.output_tokens,
                total_tokens=ai_resp.total_tokens,
                latency_ms=ai_resp.latency_ms,
                request_id=request_id,
            )

        # SETTLE_FAILED: JANGAN auto-refund.
        # AI sudah sukses (biaya provider sudah keluar). Kalau kita refund,
        # kita bisa masuk double-accounting kalau settle sebenarnya berhasil
        # di retry berikutnya. Recovery manual via job terpisah.
        logger.critical(
            f"🚨 SETTLE_FAILED req={request_id} "
            f"settle_code={settle_r.code} "
            f"detail={_sanitize_service_message(settle_r.message)}"
        )
        return self._fail(
            TrackerCode.SETTLE_FAILED,
            request_id=request_id,
            detail=f"settle_code={settle_r.code}",
        )

    # ============================================================
    # INTERNAL — AI FAILURE HANDLING
    # ============================================================
    async def _handle_ai_failure(
        self,
        request_id: str,
        exc: BaseException,
    ) -> TrackerResult:
        """
        Flow:
          1. Coba mark_failed. Kalau gagal → tetap coba refund (jangan stop).
          2. Coba refund.
          3. Tentukan code final.

        Ini menjamin: tidak ada request yang ditinggal di state 'reserved'
        karena exception tak tertangani.
        """
        detail = _sanitize_exception(exc)

        # ---- Step 1: mark_failed (failure di sini TIDAK menghentikan refund) ----
        billing_failed = False
        try:
            mf = self._usage.mark_failed(request_id, detail)
            if not mf.ok:
                billing_failed = True
                logger.error(
                    f"❌ mark_failed gagal req={request_id} "
                    f"code={mf.code} detail={_sanitize_service_message(mf.message)}"
                )
        except Exception as e:
            billing_failed = True
            logger.error(
                f"❌ mark_failed exception req={request_id} "
                f"type={type(e).__name__}"
            )

        # ---- Step 2: refund (SELALU dicoba, terlepas dari mark_failed) ----
        refund_failed = False
        try:
            rf = self._billing.refund(request_id, reason="AI failure")
            if not rf.ok and rf.code != "already_processed":
                refund_failed = True
                logger.critical(
                    f"🚨 refund gagal req={request_id} "
                    f"code={rf.code} detail={_sanitize_service_message(rf.message)}"
                )
        except Exception as e:
            refund_failed = True
            logger.critical(
                f"🚨 refund exception req={request_id} type={type(e).__name__}"
            )

        # ---- Step 3: determine code ----
        if refund_failed:
            # CRITICAL: saldo user tetap terpotong, butuh intervensi admin.
            return self._fail(
                TrackerCode.AI_FAILED_REFUND_FAILED,
                request_id=request_id,
                detail=detail,
            )

        if billing_failed:
            # Refund berhasil, tapi mark_failed gagal.
            # Balance sudah kembali, tapi state ai_request mungkin masih 'reserved'.
            logger.error(
                f"⚠️ BILLING_FAILED (refund OK) req={request_id} detail={detail}"
            )
            return self._fail(
                TrackerCode.BILLING_FAILED,
                request_id=request_id,
                detail=detail,
            )

        # Refund OK + mark_failed OK → clean failure
        logger.info(f"↩️ AI failed & refunded req={request_id} detail={detail}")
        return self._fail(
            TrackerCode.AI_FAILED,
            request_id=request_id,
            detail=detail,
        )

    # ============================================================
    # INTERNAL — HELPERS
    # ============================================================
    @staticmethod
    def _fail(
        code: str,
        request_id: Optional[str] = None,
        detail: Optional[str] = None,
    ) -> TrackerResult:
        return TrackerResult(
            ok=False,
            code=code,
            request_id=request_id,
            error=_USER_ERRORS.get(code),
            detail=detail,
        )