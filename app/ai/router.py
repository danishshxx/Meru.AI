from dataclasses import dataclass

from app.ai.prompts.academic import SYSTEM_PROMPT as ACADEMIC_SYSTEM
from app.ai.prompts.coding import SYSTEM_PROMPT as CODING_SYSTEM
from app.ai.prompts.research import SYSTEM_PROMPT as RESEARCH_SYSTEM
from app.core.config import settings
from app.core.constants import (
    MODE_ACADEMIC,
    MODE_CODING,
    MODE_RESEARCH,
    VALID_MODES,
)


# ============================================================
# TYPED EXCEPTIONS (workflow layer, bukan provider layer)
# ============================================================
class AIWorkflowError(Exception):
    """Base error untuk AI workflow/routing layer."""


class UnknownWorkflowError(AIWorkflowError):
    """Mode/workflow tidak dikenal atau kosong."""


class InvalidInputError(AIWorkflowError):
    """Input user kosong, whitespace-only, atau bukan string."""


class InputTooLongError(AIWorkflowError):
    """Input user melebihi MERU_AI_MAX_INPUT_CHARS."""


# ============================================================
# CONFIG DATACLASS
# ============================================================
@dataclass(frozen=True)
class WorkflowConfig:
    """
    Konfigurasi lengkap untuk satu workflow.
    Immutable supaya aman dibagikan ke caller.
    """
    mode: str
    model: str
    system_prompt: str
    max_input_chars: int


# ============================================================
# RESOLVERS (lazy — baca settings saat dipanggil)
# ============================================================
def _resolve_model(mode: str) -> str:
    """Map mode → model ID dari settings (bukan hardcoded)."""
    if mode == MODE_CODING:
        return settings.MERU_AI_CODING_MODEL
    if mode == MODE_RESEARCH:
        return settings.MERU_AI_RESEARCH_MODEL
    if mode == MODE_ACADEMIC:
        return settings.MERU_AI_ACADEMIC_MODEL
    # Defensif: harusnya sudah divalidasi sebelum masuk sini
    raise UnknownWorkflowError(f"Model tidak terdefinisi untuk mode: {mode!r}")


def _resolve_prompt(mode: str) -> str:
    """Map mode → system prompt."""
    if mode == MODE_CODING:
        return CODING_SYSTEM
    if mode == MODE_RESEARCH:
        return RESEARCH_SYSTEM
    if mode == MODE_ACADEMIC:
        return ACADEMIC_SYSTEM
    raise UnknownWorkflowError(f"Prompt tidak terdefinisi untuk mode: {mode!r}")


# ============================================================
# PUBLIC API
# ============================================================
def get_workflow_config(mode: str) -> WorkflowConfig:
    """
    Resolve WorkflowConfig untuk mode tertentu.

    Args:
        mode: "coding" | "research" | "academic" (case-insensitive,
              leading/trailing whitespace di-trim).

    Raises:
        UnknownWorkflowError: mode kosong, bukan string, atau tidak dikenal.
    """
    if not isinstance(mode, str):
        raise UnknownWorkflowError(
            f"Mode harus string, dapat {type(mode).__name__}."
        )

    normalized = mode.strip().lower()
    if not normalized:
        raise UnknownWorkflowError("Mode kosong atau hanya whitespace.")

    if normalized not in VALID_MODES:
        raise UnknownWorkflowError(
            f"Workflow tidak dikenal: {mode!r}. "
            f"Pilihan valid: {', '.join(VALID_MODES)}."
        )

    return WorkflowConfig(
        mode=normalized,
        model=_resolve_model(normalized),
        system_prompt=_resolve_prompt(normalized),
        max_input_chars=settings.MERU_AI_MAX_INPUT_CHARS,
    )


def validate_input(text: str) -> str:
    """
    Validasi input user sebelum dikirim ke AI.

    Aturan:
    - Harus string.
    - Tidak boleh kosong / hanya whitespace.
    - Panjang ≤ settings.MERU_AI_MAX_INPUT_CHARS.

    Return: input ASLI (tidak di-strip) untuk preservasi code user.

    Raises:
        InvalidInputError: input bukan string / kosong / whitespace.
        InputTooLongError: input melebihi batas.
    """
    if not isinstance(text, str):
        raise InvalidInputError(
            f"Input harus string, dapat {type(text).__name__}."
        )

    if not text.strip():
        raise InvalidInputError("Input kosong atau hanya whitespace.")

    limit = settings.MERU_AI_MAX_INPUT_CHARS
    if len(text) > limit:
        raise InputTooLongError(
            f"Input melebihi batas {limit} karakter (dapat {len(text)})."
        )

    return text