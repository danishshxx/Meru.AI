# Meru.ai — Project Context

**Brand:** Meru.ai (Eceran AI = konsep bisnis, Meru.ai = brand/project resmi)
**Model:** AI assistant on-demand dengan sistem kredit (pay-as-you-go)
**Target:** Mahasiswa IT & umum (coding, research, academic)

---

## Status Saat Ini

**Branch aktif:** `alpha/friend-testing-2026-12-03` (HEAD `9bb6a1c`)

- **Sprint 1 — Foundation + Core** ✅ DONE.
- **Sprint 2 — AI Layer + OpenRouter** ✅ DONE.
- **Sprint 3 — Discord Bot** ✅ DONE: `/start`, `/balance`, `/mode`, `/clear`
  sudah diimplementasi dan diuji.
- **Local coding-agent orchestrator (`meru/`)** ✅ POC siap alpha.
- **TUI launcher + live 1-line UX** ✅ Interactive home screen, slash commands,
  live status line (Windows-local verification only).
- **Test suite:** 376 passed (257 test aplikasi + 119 test orchestrator).
- **CI:** Windows & macOS × Python 3.11/3.12 hijau pada commit `9bb6a1c`
  (GitHub Actions run `47154415097`).
- Semua kontrak LOCKED (ServiceResult, billing state machine, DB schema) tetap utuh.
- `main` masih di `ba4d9e9`; seluruh perubahan alpha hanya ada di branch di atas.

---

## Tech Stack

- Language: Python 3.10+ (CI: 3.11 & 3.12)
- Framework: Discord.py 2.x (Sprint 3 selesai)
- Database: SQLite (WAL mode, 5 tabel)
- AI Engine: OpenRouter (async, httpx.AsyncClient)
- Testing: pytest + httpx.MockTransport (no live API)
- Orchestrator (`meru/`): Python standard library only; memanggil CLI coding
  agent lokal (OpenCode / GitHub Copilot CLI)

---

## Arsitektur Folder

Repo ini berisi **dua sistem** yang berdampingan dan tidak saling bergantung.
Jangan mencampur keduanya.

### `app/` — Produk Meru.ai (Discord bot + billing + AI layer)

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
├── ai/                  # AI layer (Sprint 2)
│   ├── base.py          # AIClient ABC, AIResponse, typed exceptions
│   ├── client.py        # OpenRouter adapter (secret-safe)
│   ├── router.py        # workflow → model/prompt + validate_input
│   ├── tracker.py       # orchestrator
│   └── prompts/         # coding, research, academic
└── bot/                 # Discord layer (Sprint 3)
    ├── client.py
    └── commands/        # start, balance, mode, clear
```

### `meru/` — Local Coding-Agent Orchestrator (tooling, stdlib-only)

```
meru/
├── __main__.py          # python -m meru
├── cli.py               # doctor / init / scan / plan / build / report
├── config.py            # .meru/config.json + env overrides
├── adapters/            # opencode, copilot, registry, base
├── core/                # models, exceptions, logger, redaction, events
├── orchestration/       # orchestrator, executor (streaming), planner, verifier, retry, rate_limit
├── reporting/           # report_generator (Markdown + JSON)
├── ui/                  # console theme, live status, summary (stdlib only)
└── workspace/           # scanner, context, protection, git_utils, secret_content
```

`meru/` mengoordinasikan CLI coding agent yang sudah terpasang di mesin. Ia
tidak memanggil cloud API dan tidak bergantung pada `app/`.

### CLI commands (`meru`)

| Command | Fungsi |
|---|---|
| `meru doctor` | Inspeksi Python, OS, Git, agent, auth, dan verification command |
| `meru init` | Membuat `.meru/config.json` + metadata repository |
| `meru scan` | Membuat `.meru/REPO_MAP.md` |
| `meru plan "<task>"` | Membuat plan deterministik tanpa mengubah source |
| `meru build "<task>"` | Plan → approval → execute → verify → retry → report |
| `meru report [--run ID]` | Menampilkan report terakhir atau run tertentu |

Semua command mendukung `--json` (output JSON murni di stdout) dan `--verbose`
(output agent detail). Warna mengikuti TTY dan `NO_COLOR`.

### Interactive launcher (`meru` tanpa argumen)

Pada terminal interaktif (TTY), `meru` tanpa subcommand membuka home screen:

- Banner `MERU` (fallback ASCII penuh pada terminal non-UTF seperti cp1252).
- Metadata `#`: versi, adapter terdeteksi dengan badge `READY`/`MISSING`,
  nama repo dan branch aktif.
- Kotak prompt dengan aksen vertikal kiri (`┃`, ASCII `|`) berisi Mode, Agent,
  dan Verify command.
- Slash commands: `/agent`, `/mode`, `/doctor`, `/scan`, `/report`, `/clear`,
  `/help`, `/exit`. Teks biasa dijalankan sesuai mode aktif (`plan`/`build`);
  mode `build` tetap meminta approval eksplisit.
- Non-TTY atau `--json`: tidak pernah masuk loop interaktif, hanya mencetak
  `--help` lalu exit 0. Ini menjaga scripting dan CI tetap aman.

### Live status line

Saat scan, eksekusi agent, dan verifikasi, Meru menampilkan satu baris status
yang ditulis ulang di tempat (`\r`) berisi spinner ASCII, ringkasan aktivitas
terbaru, dan jam `[MM:SS]`. Output `opencode --format json` diringkas menjadi
aktivitas (`reading meru/cli.py`, `received N tokens`); copilot dan verifikasi
memakai baris terakhir yang dipotong rapi. `--verbose` menonaktifkan penimpaan
dan menampilkan stream mentah.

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

Total saat ini: **376 passed** (257 test aplikasi + 119 test orchestrator), plus
1 warning deprecation `audioop` dari `discord.py` (pre-existing, bukan bug kita).

| Kelompok | Jumlah |
|---|---|
| Test aplikasi (`tests/*.py`) | 257 |
| Test orchestrator (`tests/orchestrator/`) | 119 |
| **TOTAL** | **376** |

Semua test memakai mock/fake — tidak ada live API call dan tidak menyalakan bot
Discord. CI menjalankan suite yang sama di Windows & macOS × Python 3.11/3.12.

Cakupan tambahan orchestrator: streaming subprocess (stdout/stderr concurrent,
timeout, output limit, stdin, cleanup), rendering CLI (TTY/non-TTY/NO_COLOR/
ASCII/summary), event orchestration, deteksi rate limit, content-based
secret scanning beserta regression false-positive, interactive launcher
(parsing slash command, non-TTY fallback, degradasi encoding cp1252), dan
live 1-line formatter (clock `[MM:SS]`, truncation, parsing aktivitas opencode).

---

## Security Model & Limitations

- **Bukan OS sandbox.** Agent berjalan dengan otoritas user host. Meru hanya
  membatasi tool permission di level adapter dan workspace path.
- **Secret filename policy** (`is_secret_file`) tetap berlaku: `.env`, key,
  credential store, dan direktori sensitif tidak pernah dibaca.
- **Content-based secret scanning** berjalan sebelum file masuk context agent.
  File yang terdeteksi dikeluarkan; laporan hanya memuat path + kategori.
- **Regex scanning bersifat best-effort**, bukan jaminan semua secret terdeteksi.
  Ia tidak menggantikan secret manager, credential rotation, atau isolasi OS.
- **Tidak ada provider pool / round-robin.** Rate limit (HTTP 429, quota) hanya
  diberi warning dan tidak di-retry otomatis.
- Output agent dan report diredaksi dengan pola credential yang dikenal, tetapi
  redaksi juga best-effort.
- Worktree tidak di-merge atau dihapus otomatis; review manusia tetap wajib.

---

## Alpha Release Scope

Alpha ini mencakup:

- Instalasi editable resmi (`python -m pip install -e ".[dev]"`).
- Windows dan macOS (CI) untuk install, CLI, diagnostics, dan test suite.
- `doctor`, `init`, `scan`, `plan`, `build`, `report`.
- OpenCode dan GitHub Copilot CLI adapter yang sudah diverifikasi.
- Worktree isolation, approval eksplisit, verifikasi dari exit code, retry maks. 2.
- CLI UX dengan PREPARE / PLAN & APPROVAL / EXECUTE & VERIFY / SUMMARY.
- Interactive home launcher (`meru` tanpa argumen pada TTY) dengan slash commands.
- Streaming output, live 1-line status (spinner + elapsed), dan anti-freeze.
- Content-based secret exclusion sebelum context delivery.
- Laporan Markdown + JSON di `.meru/`.

Di luar scope alpha: GUI, cloud relay, multi-agent orchestration, provider pool,
dan jaminan keamanan tingkat produksi.

---

## Deferred v0.2 Roadmap

- macOS real-provider E2E (bukan hanya CI install/test).
- Security hardening lanjutan dan rate limiting tingkat aplikasi (Sprint 4).
- Worktree garbage collection.
- Adapter/provider baru setelah probe non-interactive mode.
- Opsi retry manual setelah rate limit, tanpa loop otomatis.
- Peningkatan heuristik secret scanning dan false-positive tuning.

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

| Sprint / Area | Scope | Status |
|---|---|---|
| 1 | Foundation + Core | ✅ v0.1.0-sprint1 |
| 2 | AI Layer + OpenRouter | ✅ v0.2.0-sprint2 |
| 3 | Discord Bot (`/start`, `/balance`, `/mode`, `/clear`) | ✅ selesai + tested |
| — | Local coding-agent orchestrator (`meru/`) | ✅ POC alpha |
| — | Streaming execution, CLI UX, content secret scan | ✅ alpha stabilization |
| 4 | Security hardening production | ⬜ |
| 5 | Validation (10-20 testers) | ⬜ |
| Phase 2 | Hermes Agent integration | ⬜ |

---

## 🧪 Verifikasi

```powershell
# Install editable resmi — ini yang membuat console script `meru` tersedia
python -m pip install -e ".[dev]"

# Full verify
python -m pytest -q          # harapan: 331 passed
meru doctor                  # Python, OS, Git, agent, command verifikasi
python -m meru doctor        # fallback jika console script belum di PATH
git diff --check
git status
```

**Perilaku git yang benar:** jangan commit, push, merge, switch branch, reset,
clean, atau membuat tag tanpa instruksi eksplisit dari manager. Jangan pernah
memakai `git add .` atau `git add -A`.

Jika `meru` tidak dikenali (PowerShell `CommandNotFoundException`), jalankan
`python -m pip install -e ".[dev]"` dari root repo. Akarnya adalah project belum
di-install editable ke venv — bukan bug entry point. `python -m meru ...` juga
bekerja dari root tanpa mengandalkan console script.

---
