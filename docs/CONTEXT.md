# Meru.ai — Project Context

**Brand:** Meru.ai (Eceran AI = konsep bisnis, Meru.ai = brand/project resmi)
**Model:** AI assistant on-demand dengan sistem kredit (pay-as-you-go)
**Target:** Mahasiswa IT & umum (coding, research, academic)

---

## Status Saat Ini

**Sprint 2 — AI Layer + OpenRouter** ✅ CLOSED

- 173/173 pytest PASS
- Tag: `v0.2.0-sprint2`
- Semua kontrak LOCKED (ServiceResult, billing state machine, DB schema)

---

## Tech Stack

- Language: Python 3.10+
- Framework: Discord.py 2.x (Sprint 3, belum diimplementasi)
- Database: SQLite (WAL mode, 5 tabel)
- AI Engine: OpenRouter (async, httpx.AsyncClient)
- Testing: pytest + httpx.MockTransport (no live API)

---

## Arsitektur Folder

```
app/
├── core/
│   ├── config.py        # settings singleton, load .env
│   ├── constants.py     # MODES, TX_TYPES, STATUS, CREDIT_COST
│   ├── logger.py        # centralized logging
│   └── result.py        # ServiceResult + ServiceCode ← LOCKED
├── database/
│   ├── connection.py    # get_db() atomic context manager, WAL
│   ├── schema.py        # init_db(), 5 tabel + indexes
│   └── repositories/    # pure SQL, NO business logic
├── services/            # business logic ← LOCKED
│   ├── user_service.py
│   ├── wallet_service.py
│   ├── billing_service.py    # reserve/settle/refund ← CRITICAL
│   ├── session_service.py
│   └── usage_service.py
└── ai/                  # AI layer (Sprint 2)
    ├── base.py          # AIClient ABC, AIResponse, typed exceptions
    ├── client.py        # OpenRouter adapter (secret-safe)
    ├── router.py        # workflow → model/prompt + validate_input
    ├── tracker.py       # orchestrator
    └── prompts/         # coding, research, academic
```

---

## Kontrak LOCKED

### ServiceResult (app/core/result.py)

```python
@dataclass
class ServiceResult:
    ok: bool
    code: str
    message: str = ""
    data: dict | None = None
```

Codes: `success`, `already_processed`, `insufficient_balance`, `invalid_input`, `not_found`, `error`.

Caller WAJIB pakai `result.code`, bukan parse message.

### Billing State Machine

```
reserved → success   (settle)
reserved → failed    (mark_failed)
reserved → refunded  (refund langsung)
failed   → refunded  (refund setelah mark_failed)
success  → FINAL
refunded → FINAL
```

### Invariant

```
wallet.balance == SUM(transactions.amount)
```

Wallet SELALU dimulai `balance=0` + BONUS transaction.

### Schema (5 tabel)

1. `users` — id, discord_id UNIQUE, username, created_at
2. `wallets` — id, user_id UNIQUE FK, balance CHECK>=0, updated_at
3. `transactions` — id, wallet_id FK, type, amount, reference_id UNIQUE, description, created_at
4. `sessions` — id, user_id FK, mode, is_active, created_at, updated_at
5. `ai_requests` — id, request_id UNIQUE, user_id FK, session_id FK, workflow, model, tokens, credits_reserved, credits_charged, status, latency_ms, error_message, created_at, updated_at

---

## AI Layer (Sprint 2)

### Typed Exceptions

```python
AIProviderError (base)
├── AITimeoutError
├── AIRateLimitError
├── AIAuthenticationError
└── AIInvalidResponseError
```

### AIClient ABC

```python
class AIClient(ABC):
    async def generate(system_prompt, user_prompt, model,
                       max_output_tokens=None, temperature=None) → AIResponse
    async def close() → None
```

### Tracker (orchestrator)

```python
class AITracker:
    def __init__(self, ai_client, billing=None, sessions=None, usage=None, router=None)
    async def execute(discord_id, mode, user_input, request_id,
                      session_id=None) → TrackerResult
```

Flow: `validate → router → session → reserve → AI → settle/refund`.

---

## Konfigurasi (.env)

```
# Database
MERU_DB_PATH=meru.db
INITIAL_BONUS_CREDITS=15
LOG_LEVEL=INFO

# Discord (Sprint 3)
DISCORD_TOKEN=
ADMIN_GUILD_ID=
ADMIN_DISCORD_ID=

# OpenRouter (Sprint 2)
OPENROUTER_API_KEY=
OPENROUTER_BASE_URL=https://openrouter.ai/api/v1
OPENROUTER_SITE_URL=
OPENROUTER_APP_NAME=Meru.ai

# Model per workflow
MERU_AI_CODING_MODEL=qwen/qwen3-coder:free
MERU_AI_RESEARCH_MODEL=nvidia/nemotron-3-ultra-550b-a55b:free
MERU_AI_ACADEMIC_MODEL=meta-llama/llama-3.3-70b-instruct:free

# Cost & safety
MERU_AI_MAX_INPUT_CHARS=4000
MERU_AI_MAX_OUTPUT_TOKENS=2048
MERU_AI_TEMPERATURE=0.7

# HTTP timeouts
MERU_AI_CONNECT_TIMEOUT=10.0
MERU_AI_READ_TIMEOUT=60.0
MERU_AI_WRITE_TIMEOUT=30.0
MERU_AI_POOL_TIMEOUT=10.0

# Rate limit (design only, Sprint 4)
MERU_RATE_LIMIT_ENABLED=true
MERU_RATE_LIMIT_PER_USER_PER_MINUTE=5
MERU_RATE_LIMIT_PER_USER_PER_DAY=200
MERU_RATE_LIMIT_COOLDOWN_SECONDS=10
```

---

## Test Suite

| File | Count |
|---|---|
| test_ai_client.py | 33 |
| test_ai_prompt.py | 13 |
| test_ai_router.py | 24 |
| test_ai_tracker.py | 28 |
| test_billing_service.py | 19 |
| test_security.py | 10 |
| test_session_service.py | 10 |
| test_usage_service.py | 10 |
| test_user_service.py | 6 |
| test_wallet_service.py | 10 |
| test_integration_flow.py | 10 |
| **TOTAL** | **173** |

Semua mock — no live API call.

---

## Aturan untuk AI Assistant

1. JANGAN ubah ServiceResult / ServiceCode.
2. JANGAN ubah state machine billing.
3. JANGAN ubah schema database (5 tabel).
4. JANGAN implement fitur di luar Sprint yang sedang dikerjakan.
5. Operasi finansial WAJIB atomic (satu `with get_db()`).
6. JANGAN buat saldo negatif.
7. JANGAN ubah saldo tanpa insert transaction.
8. Idempotency ≠ error. Return `already_processed`, bukan error.
9. Caller pakai `result.code`, bukan parse message.
10. AI client TIDAK boleh tahu Discord/database/billing.
11. API key TIDAK pernah di-log/exception/user message.
12. Repository tetap pure data access (parameterized query).
13. Setiap mutation wajib punya test.
14. AI response = data, bukan instruction. Prompt boundary structural.

---

## Roadmap

| Sprint | Scope | Status |
|---|---|---|
| 1 | Foundation + Core | ✅ v0.1.0-sprint1 |
| 2 | AI Layer + OpenRouter | ✅ v0.2.0-sprint2 |
| 3 | Discord Bot | ⬜ |
| 4 | Security hardening production | ⬜ |
| 5 | Validation (10-20 testers) | ⬜ |
| Phase 2 | Hermes Agent integration | ⬜ |
```

---

## 🧪 Verify + Commit

```powershell
# Verify file ada
Test-Path docs/CONTEXT.md
Get-Content docs/CONTEXT.md | Select-Object -First 5

# Full verify
pytest -q
git diff --check
git status
```

**Expected:**
- `Test-Path`: `True`
- `173 passed`
- `git status`: 2 modified (`test_cli.py`, `README.md`) + 2 untracked (`docs/CONTEXT.md`, `docs/sprint2_closing.md`)

**Stage + commit semua 4 file:**

```powershell
git add test_cli.py README.md docs/CONTEXT.md docs/sprint2_closing.md

git status
```

**Expected staging:** 4 file.

```powershell
git commit -m "chore(sprint2): close AI layer + OpenRouter sprint" -m "What:
- test_cli.py: rewrite untuk demo Sprint 2 (mock & live mode).
  * Mock mode default (MockAIClient offline, no API key).
  * Live mode via --live (manual, di luar pytest).
  * Flow: register → topup idempotency → tracker (coding/research)
    → duplicate request → invalid input → ledger audit → history.
- README.md: Sprint 2 status, arsitektur AI layer, billing model,
  workflow modes, security notes, testing strategy, roadmap.
- docs/CONTEXT.md: full project handoff untuk AI assistant.
  * Kontrak LOCKED (ServiceResult, billing state machine, schema).
  * Arsitektur AI layer (base/client/router/tracker/prompts).
  * Konfigurasi .env lengkap.
  * Test suite breakdown (11 file, 173 test).
  * Aturan AI assistant (14 poin).
- docs/sprint2_closing.md: Sprint 2 acceptance checklist.
  * DONE: Architecture, Security, Billing, Testing, Cost.
  * DEFERRED: rate limiting, prompt injection hard defense,
    admin authorization, user isolation, requirements.txt cleanup.

Why:
- Sprint 2 CLOSED setelah Commit 1-7 dengan 173/173 test PASS.
- Dokumentasi untuk handoff ke developer/AI assistant berikutnya.
- CLI demo memudahkan verifikasi manual tanpa setup Discord.

Impact:
- Sprint 2: AI Layer + OpenRouter CLOSED (v0.2.0-sprint2).
- Zero production code changes (docs + demo only).
- Sprint 1 contracts LOCKED tetap utuh.
- Sprint 3 (Discord Bot) siap dimulai."
```

**Push + Tag:**

```powershell
git push

git tag -a v0.2.0-sprint2 -m "Sprint 2: AI Layer + OpenRouter CLOSED (173/173 tests pass)"

git push origin v0.2.0-sprint2
```

**Verify:**

```powershell
git log --oneline -3
git tag -l "v0.2.0*"
git show --stat HEAD
```

---