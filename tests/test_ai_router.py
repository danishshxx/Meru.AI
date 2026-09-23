import pytest

from app.ai.router import (
    AIWorkflowError,
    InputTooLongError,
    InvalidInputError,
    UnknownWorkflowError,
    WorkflowConfig,
    get_workflow_config,
    validate_input,
)
from app.core.config import settings
from app.core.constants import MODE_ACADEMIC, MODE_CODING, MODE_RESEARCH


# ============================================================
# GET_WORKFLOW_CONFIG — SUCCESS
# ============================================================
def test_get_config_coding():
    cfg = get_workflow_config(MODE_CODING)
    assert isinstance(cfg, WorkflowConfig)
    assert cfg.mode == MODE_CODING
    assert cfg.model  # non-empty
    assert cfg.system_prompt  # non-empty
    assert cfg.max_input_chars > 0


def test_get_config_research():
    cfg = get_workflow_config(MODE_RESEARCH)
    assert cfg.mode == MODE_RESEARCH
    assert cfg.model
    assert cfg.system_prompt
    assert cfg.max_input_chars > 0


def test_get_config_academic():
    cfg = get_workflow_config(MODE_ACADEMIC)
    assert cfg.mode == MODE_ACADEMIC
    assert cfg.model
    assert cfg.system_prompt
    assert cfg.max_input_chars > 0


# ============================================================
# GET_WORKFLOW_CONFIG — UNKNOWN / INVALID
# ============================================================
def test_unknown_workflow():
    with pytest.raises(UnknownWorkflowError):
        get_workflow_config("musik")


def test_empty_workflow():
    with pytest.raises(UnknownWorkflowError):
        get_workflow_config("")


def test_whitespace_workflow():
    with pytest.raises(UnknownWorkflowError):
        get_workflow_config("   \t\n  ")


def test_none_workflow():
    with pytest.raises(UnknownWorkflowError):
        get_workflow_config(None)


def test_non_string_workflow():
    with pytest.raises(UnknownWorkflowError):
        get_workflow_config(123)


# ============================================================
# GET_WORKFLOW_CONFIG — NORMALIZATION
# ============================================================
def test_case_insensitive():
    assert get_workflow_config("CODING").mode == MODE_CODING
    assert get_workflow_config("Research").mode == MODE_RESEARCH
    assert get_workflow_config("Academic").mode == MODE_ACADEMIC


def test_leading_trailing_whitespace_mode():
    assert get_workflow_config("  coding  ").mode == MODE_CODING


# ============================================================
# RESOLUTION — MODEL / PROMPT / LIMIT
# ============================================================
def test_model_resolution_matches_settings(monkeypatch):
    monkeypatch.setattr(settings, "MERU_AI_CODING_MODEL", "test/model-x", raising=False)
    monkeypatch.setattr(settings, "MERU_AI_RESEARCH_MODEL", "test/model-y", raising=False)
    monkeypatch.setattr(settings, "MERU_AI_ACADEMIC_MODEL", "test/model-z", raising=False)

    assert get_workflow_config(MODE_CODING).model == "test/model-x"
    assert get_workflow_config(MODE_RESEARCH).model == "test/model-y"
    assert get_workflow_config(MODE_ACADEMIC).model == "test/model-z"


def test_prompt_resolution_non_empty():
    for mode in (MODE_CODING, MODE_RESEARCH, MODE_ACADEMIC):
        cfg = get_workflow_config(mode)
        assert isinstance(cfg.system_prompt, str)
        assert len(cfg.system_prompt) > 50


def test_max_input_chars_matches_settings(monkeypatch):
    monkeypatch.setattr(settings, "MERU_AI_MAX_INPUT_CHARS", 123, raising=False)
    cfg = get_workflow_config(MODE_CODING)
    assert cfg.max_input_chars == 123


# ============================================================
# VALIDATE_INPUT
# ============================================================
def test_validate_valid():
    assert validate_input("hello world") == "hello world"


def test_validate_preserves_whitespace():
    """Input dikembalikan AS-IS (tidak di-strip) untuk preservasi code."""
    text = "  code with indent\n  line 2  "
    assert validate_input(text) == text


def test_validate_empty():
    with pytest.raises(InvalidInputError):
        validate_input("")


def test_validate_whitespace():
    with pytest.raises(InvalidInputError):
        validate_input("   \t\n  ")


def test_validate_not_string():
    with pytest.raises(InvalidInputError):
        validate_input(None)
    with pytest.raises(InvalidInputError):
        validate_input(123)


def test_validate_at_boundary():
    limit = settings.MERU_AI_MAX_INPUT_CHARS
    text = "a" * limit
    assert validate_input(text) == text


def test_validate_over_limit():
    limit = settings.MERU_AI_MAX_INPUT_CHARS
    text = "a" * (limit + 1)
    with pytest.raises(InputTooLongError):
        validate_input(text)


# ============================================================
# EXCEPTION HIERARCHY
# ============================================================
def test_exception_hierarchy():
    assert issubclass(UnknownWorkflowError, AIWorkflowError)
    assert issubclass(InvalidInputError, AIWorkflowError)
    assert issubclass(InputTooLongError, AIWorkflowError)
    assert issubclass(AIWorkflowError, Exception)
    
    
def test_workflow_coding_uses_coding_model_and_prompt(monkeypatch):
    """Integration: mode coding harus resolve ke coding model & coding prompt."""
    from app.ai.prompts.coding import SYSTEM_PROMPT as CODING_PROMPT
    monkeypatch.setattr(settings, "MERU_AI_CODING_MODEL", "unique-coding-model", raising=False)

    cfg = get_workflow_config("coding")
    assert cfg.model == "unique-coding-model"
    assert cfg.system_prompt == CODING_PROMPT


def test_workflow_research_uses_research_model_and_prompt(monkeypatch):
    from app.ai.prompts.research import SYSTEM_PROMPT as RESEARCH_PROMPT
    monkeypatch.setattr(settings, "MERU_AI_RESEARCH_MODEL", "unique-research-model", raising=False)

    cfg = get_workflow_config("research")
    assert cfg.model == "unique-research-model"
    assert cfg.system_prompt == RESEARCH_PROMPT


def test_workflow_academic_uses_academic_model_and_prompt(monkeypatch):
    from app.ai.prompts.academic import SYSTEM_PROMPT as ACADEMIC_PROMPT
    monkeypatch.setattr(settings, "MERU_AI_ACADEMIC_MODEL", "unique-academic-model", raising=False)

    cfg = get_workflow_config("academic")
    assert cfg.model == "unique-academic-model"
    assert cfg.system_prompt == ACADEMIC_PROMPT