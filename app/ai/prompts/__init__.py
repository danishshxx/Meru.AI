"""
Prompt layer Meru.ai.

Setiap workflow punya system prompt sendiri di submodule-nya:
- coding.py    → SYSTEM_PROMPT
- research.py  → SYSTEM_PROMPT
- academic.py  → SYSTEM_PROMPT

File ini sengaja TIDAK re-export apapun — hindari circular import.
Import langsung dari submodule saat butuh:
    from app.ai.prompts.coding import SYSTEM_PROMPT as CODING_PROMPT
"""