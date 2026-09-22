import time
from typing import Any, Optional

import httpx

from app.ai.base import (
    AIClient,
    AIAuthenticationError,
    AIInvalidResponseError,
    AIProviderError,
    AIRateLimitError,
    AIResponse,
    AITimeoutError,
)
from app.core.config import settings
from app.core.logger import get_logger

logger = get_logger(__name__)


class OpenRouterClient(AIClient):
    """
    Implementasi AIClient menggunakan OpenRouter HTTP API.

    Lifecycle:
        client = OpenRouterClient()
        response = await client.generate(...)
        await client.close()   # saat shutdown
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ):
        """
        Args:
            api_key: opsional override. Default: settings.OPENROUTER_API_KEY.
            base_url: opsional override. Default: settings.OPENROUTER_BASE_URL.
            transport: opsional — hanya untuk testing (httpx.MockTransport).
                       Production tidak perlu set ini.
        """
        self.api_key = api_key if api_key is not None else settings.OPENROUTER_API_KEY
        self.base_url = (base_url or settings.OPENROUTER_BASE_URL).rstrip("/")

        if not self.api_key:
            # PENTING: pesan tidak boleh mengandung key apapun (ini kan justru kosong)
            raise AIAuthenticationError(
                "OPENROUTER_API_KEY belum diset. Isi di file .env."
            )

        # Timeout eksplisit dari config
        timeout = httpx.Timeout(
            connect=settings.MERU_AI_CONNECT_TIMEOUT,
            read=settings.MERU_AI_READ_TIMEOUT,
            write=settings.MERU_AI_WRITE_TIMEOUT,
            pool=settings.MERU_AI_POOL_TIMEOUT,
        )

        # Headers — JANGAN log dict ini!
        self._headers: dict[str, str] = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if settings.OPENROUTER_SITE_URL:
            self._headers["HTTP-Referer"] = settings.OPENROUTER_SITE_URL
        if settings.OPENROUTER_APP_NAME:
            self._headers["X-Title"] = settings.OPENROUTER_APP_NAME

        # Shared client (reuse connection pool). Satu instance per proses.
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            headers=self._headers,
            timeout=timeout,
            transport=transport,
        )

        # Log TANPA key sama sekali
        logger.info(f"🌐 OpenRouterClient siap. base_url={self.base_url}")

    # ============================================================
    # PUBLIC API
    # ============================================================
    async def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        model: str,
        max_output_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
    ) -> AIResponse:
        """
        Kirim chat completion request ke OpenRouter.

        `max_output_tokens` & `temperature` default None → di-resolve dari
        settings (bukan hardcode di caller, bukan hardcode di adapter).
        """
        if not system_prompt:
            raise AIProviderError("system_prompt kosong.")
        if not user_prompt:
            raise AIProviderError("user_prompt kosong.")
        if not model:
            raise AIProviderError("model kosong.")

        # Resolve config default di sini (bukan di caller)
        resolved_max = (
            max_output_tokens
            if max_output_tokens is not None
            else settings.MERU_AI_MAX_OUTPUT_TOKENS
        )
        resolved_temp = (
            temperature
            if temperature is not None
            else settings.MERU_AI_TEMPERATURE
        )

        payload: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "max_tokens": resolved_max,
            "temperature": resolved_temp,
        }

        start = time.monotonic()

        try:
            response = await self._client.post("/chat/completions", json=payload)
        except httpx.TimeoutException as e:
            logger.warning(f"⏱ AI timeout (model={model}): {type(e).__name__}")
            raise AITimeoutError("AI request timeout.") from e
        except httpx.RequestError as e:
            logger.warning(f"🔌 AI network error (model={model}): {type(e).__name__}")
            raise AIProviderError("AI network error.") from e

        latency_ms = int((time.monotonic() - start) * 1000)

        # ============================================================
        # MAP HTTP STATUS → TYPED EXCEPTION
        # ============================================================
        status = response.status_code

        if status == 429:
            logger.warning(f"🚦 AI rate limited (model={model})")
            raise AIRateLimitError("AI rate limit tercapai.")

        if status in (401, 403):
            # JANGAN log response body — bisa mengandung hint key
            logger.error(f"🔐 AI auth error (HTTP {status}, model={model})")
            raise AIAuthenticationError("AI provider menolak autentikasi.")

        if 500 <= status < 600:
            logger.warning(f"💥 AI provider 5xx (HTTP {status}, model={model})")
            raise AIProviderError(f"AI provider error (HTTP {status}).")

        if status >= 400:
            logger.warning(f"⚠️ AI request rejected (HTTP {status}, model={model})")
            raise AIProviderError(f"AI request ditolak (HTTP {status}).")

        # ============================================================
        # PARSE RESPONSE
        # ============================================================
        try:
            data = response.json()
        except ValueError as e:
            logger.error(f"❌ AI response bukan JSON valid (model={model})")
            raise AIInvalidResponseError("AI response malformed.") from e

        content = self._extract_content(data)
        usage = data.get("usage") or {}
        input_tokens = int(usage.get("prompt_tokens", 0) or 0)
        output_tokens = int(usage.get("completion_tokens", 0) or 0)
        total_tokens = int(usage.get("total_tokens", input_tokens + output_tokens) or 0)

        provider_request_id = data.get("id") or response.headers.get("x-request-id")
        actual_model = data.get("model") or model

        logger.info(
            f"✅ AI OK model={actual_model} latency={latency_ms}ms "
            f"tokens={input_tokens}+{output_tokens}={total_tokens}"
        )

        return AIResponse(
            content=content,
            model=actual_model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
            latency_ms=latency_ms,
            provider_request_id=provider_request_id,
        )

    async def close(self) -> None:
        """Tutup shared HTTP client. Idempotent."""
        try:
            await self._client.aclose()
            logger.info("🔌 OpenRouterClient ditutup.")
        except Exception as e:
            logger.warning(f"⚠️ Gagal close OpenRouterClient: {type(e).__name__}")

    # ============================================================
    # INTERNAL HELPERS
    # ============================================================
    @staticmethod
    def _extract_content(data: dict) -> str:
        """
        Ambil teks jawaban dari response OpenRouter (OpenAI-compatible).
        Raise AIInvalidResponseError jika struktur tidak sesuai.
        """
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise AIInvalidResponseError("Response tidak punya 'choices'.")

        first = choices[0]
        message = first.get("message") if isinstance(first, dict) else None
        if not isinstance(message, dict):
            raise AIInvalidResponseError("Response tidak punya 'message'.")

        content = message.get("content")
        if content is None or not isinstance(content, str) or not content.strip():
            raise AIInvalidResponseError("Response 'content' kosong / tidak valid.")

        return content.strip()