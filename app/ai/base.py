from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional


# ============================================================
# TYPED RESPONSE
# ============================================================
@dataclass
class AIResponse:
    """
    Response internal AI layer.
    BUKAN pengganti ServiceResult — ServiceResult tetap kontrak service layer.
    """
    content: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    latency_ms: int = 0
    provider_request_id: Optional[str] = None


# ============================================================
# TYPED EXCEPTIONS
# ============================================================
class AIProviderError(Exception):
    """Base error untuk AI provider layer."""


class AITimeoutError(AIProviderError):
    """Request timeout / connect timeout."""


class AIRateLimitError(AIProviderError):
    """HTTP 429."""


class AIAuthenticationError(AIProviderError):
    """HTTP 401 / 403 — API key invalid atau tidak punya akses."""


class AIInvalidResponseError(AIProviderError):
    """Response malformed / tidak bisa diparse."""


# ============================================================
# INTERFACE
# ============================================================
class AIClient(ABC):
    """
    Interface provider-agnostic.

    Implementasi konkret: OpenRouterClient (client.py).

    Catatan signature:
    - `max_output_tokens` & `temperature` default None → adapter resolve
      dari settings. Ini memisahkan caller dari detail config global.
    """

    @abstractmethod
    async def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        model: str,
        max_output_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
    ) -> AIResponse:
        """
        Kirim prompt ke provider, return AIResponse.

        Raise:
            AITimeoutError / AIRateLimitError / AIAuthenticationError
            / AIInvalidResponseError / AIProviderError
        """
        ...

    @abstractmethod
    async def close(self) -> None:
        """Tutup shared HTTP client. Dipanggil saat shutdown."""
        ...