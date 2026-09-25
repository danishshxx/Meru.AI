# Sprint 2 — Closing Report

**Status:** ✅ CLOSED
**Tag:** `v0.2.0-sprint2`
**Date:** 2026-09-25
**Baseline:** 173/173 pytest PASS

---

## Acceptance

### ✅ DONE

**Architecture**
- AIClient ABC + typed exceptions (`AIProviderError`, `AITimeoutError`, `AIRateLimitError`, `AIAuthenticationError`, `AIInvalidResponseError`)
- OpenRouter adapter (`app/ai/client.py`) — async, secret-safe, explicit timeout
- AI Router (`app/ai/router.py`) — workflow → model + prompt + input validation
- Workflow prompts (`app/ai/prompts/`) — coding, research, academic
- AITracker (`app/ai/tracker.py`) — orchestrator: validate → reserve → AI → settle/refund
- Dependency injection untuk semua dependency (testable, no global state)

**Security**
- API key hanya dari `.env` (tidak pernah di-log/exception/user message)
- SQL parameterized (100% audit, zero injection risk)
- Input validation + boundary MAX_INPUT_CHARS (test boundary exact)
- Prompt boundary structural: system & user prompt sebagai argumen terpisah
- `.env.example` bebas secret pattern (OpenRouter, Discord, Google)
- Security regression suite (10 test)

**Billing**
- success → settle
- timeout / 429 / 401 / 5xx / malformed → mark_failed + refund
- SETTLE_FAILED → no auto-refund (hindari double-accounting)
- AI_FAILED_REFUND_FAILED → CRITICAL, log + balance tetap terpotong
- No negative balance (CHECK constraint + business logic)
- Ledger invariant `wallet.balance == SUM(transactions.amount)` verified

**Testing**
- Sprint 1 (55 test) — regression: masih PASS
- Sprint 2 (118 test baru) — AI layer + security + integration
- Provider/network di-mock (`httpx.MockTransport` + internal `MockAIClient`)
- Zero live API call di pytest
- Integration test end-to-end: Tracker → Billing → AI → DB

**Cost**
- Model per workflow configurable via env
- Max input/output configurable
- Timeout (connect/read/write/pool) configurable
- Usage tokens dicatat di `ai_requests` table
- No full prompt/response storage

**Documentation**
- `README.md` — arsitektur, billing model, workflow modes, security notes
- `docs/CONTEXT.md` — full handoff (kontrak LOCKED, arsitektur, aturan AI)
- `docs/rate_limit_design.md` — design only (Sprint 4)
- `test_cli.py` — manual demo (mock & live mode)

---

### ⬜ DEFERRED

| Item | Reason | Target |
|---|---|---|
| Rate limiting implementation | Butuh user real dulu | Sprint 4 |
| Prompt injection hard defense | Delimiter wrapping + output validation | Sprint 4 |
| Admin authorization | Server-side ID config | Sprint 4 |
| User isolation hardening | Setiap query wajib filter `user_id` | Sprint 3 |
| Requirements.txt cleanup | Unused legacy deps (aiogram, google-*, discord.py) | Sprint 4 |
| Discord command surface | Sprint 3 |
| Hermes agent integration | Phase 2 |
| VPS + PostgreSQL migration | Setelah validation | Sprint 5+ |

---

## Metrics

| Metric | Value |
|---|---|
| Total tests | **173** |
| Sprint 1 tests | 55 |
| Sprint 2 tests (new) | 118 |
| Pass rate | 100% |
| Test duration | ~10s |
| Production files touched | 3 (`config.py`, `billing_service.py` dead code, `requirements.txt`) |
| New AI layer files | 8 |
| New test files | 6 |

---

## Commits Log

| # | Hash | Description | Tag |
|---|---|---|---|
| 1 | `23b7041` | feat(ai): add AIClient interface & typed response/exceptions | — |
| 2 | `29aea83` | feat(ai): harden OpenRouter adapter with tests & secret-safety | — |
| — | `96f0ae8` | fix(billing): remove duplicate reserve() definition | — |
| 3+4 | `8eb387f` | feat(ai): add AI router & workflow prompts | `v0.2.0-sprint2-commit4` |
| 5 | `de8faa4` | feat(ai): add AITracker orchestrator | `v0.2.0-sprint2-commit5` |
| 6 | `fb288b1` | security: add regression tests + rate limit design | `v0.2.0-sprint2-commit6` |
| 7 | `b713d7c` | test(integration): add end-to-end flow tests | `v0.2.0-sprint2-commit7` |
| 8 | *(ini)* | chore(sprint2): close AI layer + OpenRouter sprint | `v0.2.0-sprint2` |

---

## Next: Sprint 3 — Architecture Review First

Sesuai keputusan Tech Lead: **jangan langsung coding Sprint 3**. Lakukan architecture review dulu untuk menentukan dependency order:
Discord Integration
↓
User Isolation / Authorization
↓
Output & Error Handling
↓
Rate Limiting (implement dari design Sprint 2)
↓
Hermes / Agentic Workflow (Phase 2)

text

**Output review:** `docs/sprint3_architecture_review.md` — keputusan desain sebelum satu baris kode Discord ditulis.