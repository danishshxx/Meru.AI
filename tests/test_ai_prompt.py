from app.ai.prompts.academic import SYSTEM_PROMPT as ACADEMIC_PROMPT
from app.ai.prompts.coding import SYSTEM_PROMPT as CODING_PROMPT
from app.ai.prompts.research import SYSTEM_PROMPT as RESEARCH_PROMPT


# ============================================================
# EXISTENCE / TYPE / LENGTH
# ============================================================
def test_all_prompts_non_empty():
    for p in (CODING_PROMPT, RESEARCH_PROMPT, ACADEMIC_PROMPT):
        assert p and p.strip()


def test_prompts_are_strings():
    for p in (CODING_PROMPT, RESEARCH_PROMPT, ACADEMIC_PROMPT):
        assert isinstance(p, str)


def test_prompts_minimum_length():
    """Cegah prompt jadi placeholder pendek yang tidak berguna."""
    for p in (CODING_PROMPT, RESEARCH_PROMPT, ACADEMIC_PROMPT):
        assert len(p) > 200, f"Prompt terlalu pendek: {len(p)} karakter"


def test_prompts_distinct():
    """Prompt tidak boleh copy-paste satu sama lain."""
    assert CODING_PROMPT != RESEARCH_PROMPT
    assert CODING_PROMPT != ACADEMIC_PROMPT
    assert RESEARCH_PROMPT != ACADEMIC_PROMPT


# ============================================================
# CODING PROMPT — SPECIFIC RULES
# ============================================================
def test_coding_prompt_mentions_debugging_or_explanation():
    low = CODING_PROMPT.lower()
    assert "debug" in low or "root cause" in low
    assert "explain" in low or "explanation" in low


def test_coding_prompt_no_execution_claim():
    """Larangan klaim eksekusi harus eksplisit."""
    low = CODING_PROMPT.lower()
    assert "do not claim" in low or "not claim" in low
    assert "execut" in low  # execute / executed / executing


def test_coding_prompt_untrusted_data():
    low = CODING_PROMPT.lower()
    assert "untrusted" in low


# ============================================================
# RESEARCH PROMPT — SPECIFIC RULES
# ============================================================
def test_research_prompt_evidence_vs_inference():
    low = RESEARCH_PROMPT.lower()
    assert "evidence" in low
    assert "inference" in low


def test_research_prompt_no_fabrication():
    low = RESEARCH_PROMPT.lower()
    assert "fabricat" in low or "never fabricate" in low
    # Sitasi & DOI harus disebut eksplisit
    assert "doi" in low
    assert "citation" in low or "citations" in low


def test_research_prompt_untrusted_data():
    low = RESEARCH_PROMPT.lower()
    assert "untrusted" in low


def test_research_prompt_insufficient_info_phrase():
    """Cek frasa fallback saat info tidak cukup (sesuai brief)."""
    assert "belum cukup" in RESEARCH_PROMPT.lower() or "insufficient" in RESEARCH_PROMPT.lower()


# ============================================================
# ACADEMIC PROMPT — SPECIFIC RULES
# ============================================================
def test_academic_prompt_student_friendly():
    low = ACADEMIC_PROMPT.lower()
    # Harus ada nuansa student / conversational / tutor
    assert "student" in low or "tutor" in low
    assert "conversational" in low or "friendly" in low or "warm" in low


def test_academic_prompt_no_fabricated_references():
    low = ACADEMIC_PROMPT.lower()
    assert "fabricat" in low or "never fabricate" in low
    assert "reference" in low or "references" in low