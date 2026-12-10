<div align="center">
  <img src="assets/logo.png" alt="Meru.ai Logo" width="220" />

  # Meru.ai

  ### AI Assistant On-Demand untuk Mahasiswa

  **Powerful AI when you need it. Pay only for what you use.**

  <p>
    <img src="https://img.shields.io/badge/Status-External%20POC%20Testing-orange?style=for-the-badge" alt="External POC Testing" />
    <img src="https://img.shields.io/badge/Version-v0.1.0-blue?style=for-the-badge" alt="Version" />
    <img src="https://img.shields.io/badge/Python-3.10%2B-yellow?style=for-the-badge&logo=python&logoColor=white" alt="Python" />
    <img src="https://img.shields.io/badge/Platforms-Windows%20%7C%20macOS-lightgrey?style=for-the-badge" alt="Platforms" />
  </p>

  <p>
    <b>Coding</b> · <b>Research</b> · <b>Academic</b>
  </p>
</div>

---

## 📦 Repository status (read this first)

This repository contains **two systems that coexist**:

| Area | Path | Status |
|---|---|---|
| Original Meru.ai application (Discord bot, billing, SQLite, AI router) | `app/` | Preserved, existing tests pass; not the current external-testing focus |
| Local coding-agent orchestrator CLI | `meru/` | POC under external testing |
| Tests | `tests/` (orchestrator tests in `tests/orchestrator/`) | Passing on Windows locally and on Windows/macOS CI |
| Historical code | `legacy/` | Reference only; not part of the supported runtime |

- **Windows:** installation, CLI, diagnostics, tests, and a real OpenCode
  end-to-end run were validated locally.
- **macOS:** installation, CLI entry points, diagnostics, and the full test
  suite were validated by the Windows/macOS GitHub Actions matrix. A real
  provider end-to-end run has been validated on Windows only; run it on macOS as
  part of alpha testing.
- **No OS sandbox:** the orchestrator constrains agent tool permissions but does
  not sandbox the process. Read [`docs/SECURITY.md`](docs/SECURITY.md).

New testers should start with
[`docs/FRIEND_TESTING.md`](docs/FRIEND_TESTING.md). Installation details are
in [`docs/SETUP.md`](docs/SETUP.md).

---

## ⚡ Quick Start (local orchestrator)

This is the shortest path for a new developer. Meru does not bundle an AI model;
it coordinates a coding-agent CLI that you install and authenticate yourself.

### 1. Prerequisites

- Python 3.10 or newer, and Git.
- One supported coding-agent CLI on your `PATH`:
  - [OpenCode](https://opencode.ai/docs/) (`opencode`), or
  - GitHub Copilot CLI (`copilot`).
- Authenticate that CLI using **its own official instructions** before running
  `meru build`. Never send API keys or tokens to the project owner.

### 2. Install

Windows PowerShell:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

macOS Terminal:

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

The editable install creates the `meru` console script. If an already-open
terminal still reports `meru: command not found`, open a new terminal or use
`python -m meru`.

### 3. Check your environment

```bash
meru doctor
```

This reports Python, OS, Git, detected languages, verification commands, and
which coding agents are installed/usable. Fix any warning before continuing.

### 4. Basic workflow

```bash
meru                                      # interactive home launcher (TTY only)
meru init                                  # create .meru/config.json + repo map
meru scan                                  # regenerate .meru/REPO_MAP.md
meru plan "Add a small health-check command"   # review only, no code changes
meru build "Add a small health-check command"  # plan -> approve -> execute -> verify
meru report                                # show the latest run report
```

Running `meru` with no subcommand on an interactive terminal opens a home screen
with the `MERU` banner, detected adapters (`READY`/`MISSING`), the active repo
and branch, and a prompt. Type a task to run the active mode, or use slash
commands: `/agent`, `/mode`, `/doctor`, `/scan`, `/report`, `/clear`, `/help`,
`/exit`. When stdin/stdout is not a TTY (or `--json` is used), `meru` prints
`--help` and exits 0 instead of starting a loop.

`doctor`, `init`, `scan`, `plan`, and `report` work without a provider.
`build` requires OpenCode or Copilot CLI, installed and authenticated.

### 5. Approval and worktree safety

- `build` displays the plan and waits for explicit approval. `--yes` exists for
  automation, but review the plan first.
- By default, execution happens in an isolated Git worktree/branch. Meru never
  commits, merges, or deletes that worktree; review the changes and merge them
  yourself.
- `--no-worktree` runs in the current checkout. A dirty checkout is blocked
  unless you pass `--allow-dirty`.
- If verification was not performed, the result is reported as
  `success_unverified`, never as verified success.

### 6. Troubleshooting

| Symptom | Fix |
|---|---|
| `meru: command not found` | Run `python -m pip install -e ".[dev]"`, then open a new terminal |
| `No compatible coding agent` | Install/authenticate OpenCode or Copilot CLI and re-run `meru doctor` |
| Agent auth `unknown` | Run a real `meru build`; Meru never inspects credential stores |
| Build blocked by dirty repo | Commit/stash, use the default worktree, or pass `--allow-dirty` |
| Verification unavailable | Add `verification_commands` to `.meru/config.json` |

### 7. Known limitations

- **No OS sandbox or network isolation.** The agent runs with your user
  permissions.
- Secret filename policy and content-based regex scanning are best-effort, not a
  guarantee. Do not test on a repository full of real credentials.
- Rate limits (HTTP 429/quota) are reported but not retried automatically.
- Real provider E2E on macOS is still a manual alpha step; CI validates install,
  CLI, diagnostics, and the test suite only.

---

## 🚀 What is Meru.ai?

**Meru.ai** adalah platform AI assistant **on-demand** dengan sistem **AI Credits** dan model bisnis **pay-as-you-go**.

Konsepnya sederhana: pengguna tidak harus berlangganan paket AI bulanan ketika mereka hanya membutuhkan AI berkualitas pada waktu tertentu.

Meru.ai dirancang untuk membantu mahasiswa, terutama mahasiswa IT, dalam tiga workflow utama:

| Mode | Fokus |
|---|---|
| 💻 **Coding** | Debugging, penjelasan kode, code review, refactoring, dan problem solving |
| 📚 **Research** | Ringkasan, analisis literatur, research gap, perbandingan sumber, dan sintesis |
| 🎓 **Academic** | Penjelasan konsep, brainstorming, rewriting, dan bantuan belajar |

> **Meru.ai bukan sekadar chatbot.** Tujuannya adalah membangun layanan AI yang terukur, hemat biaya, dan cocok untuk kebutuhan mahasiswa yang penggunaannya tidak selalu setiap hari.

---

## 💡 The Idea

Banyak pengguna membutuhkan AI yang kuat **sesekali**, tetapi belum tentu membutuhkan subscription bulanan.

Meru.ai mencoba menjawab kebutuhan tersebut melalui sistem kredit:

```text
User
  ↓
Choose Workflow
  ↓
Use AI Credits
  ↓
Get AI Assistance
  ↓
Pay Only for Usage
```

### Core concept

**On-demand AI + Credit-based billing + Student-focused workflows**

---

## ✨ Current Features

### 💻 Coding Mode

Membantu pengguna memahami dan menyelesaikan masalah pemrograman.

- Debugging
- Explain code
- Code review
- Refactoring
- Generate/fix code
- Root-cause analysis

Meru.ai juga mengikuti prinsip bahwa sistem **tidak boleh mengklaim kode sudah dieksekusi atau dites apabila memang belum dieksekusi**.

### 📚 Research Mode

Dirancang untuk membantu proses analisis dan sintesis informasi yang diberikan pengguna.

- Summarization
- Literature analysis
- Research gap brainstorming
- Research question brainstorming
- Source comparison
- Analysis of user-provided documents/sources

> Research Mode tidak boleh membuat paper, author, DOI, atau citation palsu.

### 🎓 Academic Mode

Untuk kebutuhan belajar dan akademik sehari-hari.

- Concept explanation
- Brainstorming
- Summarization
- Rewriting
- Study assistance
- Problem solving

---

## 🪙 AI Credit System

Meru.ai menggunakan **AI Credit** sebagai unit billing internal.

Credit bukan representasi langsung token provider. Credit digunakan untuk mengontrol biaya dan menyederhanakan pengalaman pengguna.

### Current simulation

| Workflow | Credit Cost |
|---|---:|
| 🎓 Academic | 1 |
| 💻 Coding | 2 |
| 📚 Research | 3 |
| 🧠 Complex | 5 |
| 🤖 Hermes | 8–10 *(future placeholder)* |

### Billing principle

Meru.ai menggunakan model **Charge Now, Refund Later**.

```text
Request
   ↓
Check Balance
   ↓
Reserve Credit
   ↓
AI Processing
   ├── Success → Settle
   └── Failure → Refund
```

Jadi credit dipotong ketika request di-reserve. Jika proses AI gagal, credit dapat dikembalikan melalui transaksi refund.

---

## 🏗️ Architecture

Meru.ai saat ini menggunakan pendekatan **modular monolith** untuk menjaga MVP tetap sederhana dan mudah dikembangkan.

```text
                    ┌──────────────────┐
                    │      User        │
                    └────────┬─────────┘
                             │
                             ▼
                    ┌──────────────────┐
                    │   Application    │
                    │      Layer       │
                    └────────┬─────────┘
                             │
              ┌──────────────┼──────────────┐
              ▼              ▼              ▼
        ┌──────────┐   ┌──────────┐   ┌──────────┐
        │   User   │   │  Wallet  │   │ Session  │
        │ Service  │   │ Service  │   │ Service  │
        └────┬─────┘   └────┬─────┘   └────┬─────┘
             │              │              │
             └──────────────┼──────────────┘
                            ▼
                     ┌─────────────┐
                     │  SQLite DB  │
                     │  WAL Mode   │
                     └─────────────┘
```

### Billing flow

```text
             ┌─────────────────┐
             │   User Request  │
             └────────┬────────┘
                      ▼
             ┌─────────────────┐
             │ billing.reserve │
             └────────┬────────┘
                      │
              ┌───────┴────────┐
              │                │
          Balance OK       Balance Low
              │                │
              ▼                ▼
       Deduct + Ledger      Reject
              │
              ▼
          AI Request
              │
        ┌─────┴─────┐
        │           │
      Success     Failure
        │           │
        ▼           ▼
     Settle       Refund
```

---

## 🧱 Project Structure

```text
app/
├── core/
│   ├── config.py
│   ├── constants.py
│   ├── logger.py
│   └── result.py
│
├── database/
│   ├── connection.py
│   ├── schema.py
│   └── repositories/
│       ├── user_repository.py
│       ├── wallet_repository.py
│       ├── transaction_repository.py
│       ├── session_repository.py
│       └── ai_request_repository.py
│
├── services/
│   ├── user_service.py
│   ├── wallet_service.py
│   ├── billing_service.py
│   ├── session_service.py
│   └── usage_service.py
│
└── ai/
    └── prompts/

 tests/
 main.py
 test_cli.py
 .env.example
 README.md
```

---

## 🗃️ Database

Meru.ai menggunakan SQLite dengan **WAL mode** untuk validation MVP.

### Tables

| Table | Purpose |
|---|---|
| `users` | Data pengguna Discord |
| `wallets` | Saldo credit pengguna |
| `transactions` | Ledger seluruh perubahan credit |
| `sessions` | Context/session pengguna |
| `ai_requests` | Tracking setiap AI request dan usage |

### Financial invariant

Salah satu prinsip paling penting di Meru.ai:

```text
wallet.balance == SUM(transactions.amount)
```

Setiap perubahan saldo **wajib memiliki transaksi ledger**.

Wallet tidak boleh berubah secara diam-diam tanpa record transaksi.

---

## 🔐 ServiceResult Contract

Semua service menggunakan contract yang sama:

```python
@dataclass
class ServiceResult:
    ok: bool
    code: str
    message: str
    data: dict | None = None
```

### Result codes

| Code | Meaning |
|---|---|
| `success` | Operasi berhasil |
| `already_processed` | Operasi idempotent / sudah pernah diproses |
| `insufficient_balance` | Credit tidak mencukupi |
| `invalid_input` | Input atau state tidak valid |
| `not_found` | Data tidak ditemukan |
| `error` | Database/internal error |

Caller menggunakan **`result.code`**, bukan melakukan parsing terhadap `result.message`.

---

## 🔁 Idempotency

Meru.ai dirancang agar operasi penting aman terhadap request yang dikirim ulang.

Contoh:

```text
Topup dengan reference_id yang sama
            ↓
     already_processed
            ↓
 Tidak ada saldo tambahan
```

Identity keys utama:

- `reference_id` pada `transactions`
- `request_id` pada `ai_requests`

Tujuannya untuk mencegah double charge, double refund, dan double top-up.

---

## 🧪 Testing

The repository test suite covers the original application and the orchestrator.

```bash
python -m pytest -q
```

`pytest` collects from `tests/` (configured in `pyproject.toml`). Orchestrator
tests use fake adapters, so the suite passes without an external coding-agent CLI
or provider credentials.

Manual sanity check for the original application:

```bash
python test_cli.py
```

Current local result (Windows, Python 3.11.15): see
[`docs/CROSS_PLATFORM_VALIDATION.md`](docs/CROSS_PLATFORM_VALIDATION.md).

---

## 🛠️ Tech Stack

| Layer | Technology |
|---|---|
| Language | Python 3.10+ |
| Database | SQLite |
| Database Mode | WAL |
| Testing | pytest |
| Bot | Discord.py 2.x *(Sprint 3)* |
| AI Provider | OpenRouter *(Sprint 2)* |
| Agent | Hermes *(Phase 2)* |

---

## 🗺️ Roadmap

### ✅ Sprint 1 — Foundation + Core

- [x] Project foundation
- [x] Configuration
- [x] SQLite schema
- [x] Repository layer
- [x] Service layer
- [x] Atomic billing
- [x] Idempotency
- [x] ServiceResult contract
- [x] Test suite

### ✅ Sprint 2 — AI Layer + OpenRouter

- [x] `AIClient` interface
- [x] OpenRouter adapter
- [x] AI router
- [x] Usage/token tracking
- [x] Coding prompt
- [x] Research prompt
- [x] Academic prompt
- [x] End-to-end AI billing flow

### ✅ Sprint 3 — Discord Bot

- [x] Discord client
- [ ] `/ask`
- [x] `/mode`
- [x] `/clear`
- [x] `/balance`
- [ ] `/history`
- [ ] Admin `/addsaldo`

### ⏳ Sprint 4 — Security + Testing

- [ ] Rate limiting
- [ ] Input validation
- [ ] Admin whitelist
- [ ] Audit logging
- [ ] Extended integration testing

### ⏳ Sprint 5 — Product Validation

- [ ] 10–20 testers
- [ ] Feedback collection
- [ ] Usage analytics
- [ ] Manual payment validation
- [ ] Repeat purchase testing

### 🔮 Phase 2 — Agentic AI

- [ ] Hermes integration
- [ ] Agent workflow
- [ ] Agent cost tracking
- [ ] More complex research workflows

---

## 🎯 Product Direction

Meru.ai tidak dibangun untuk menjadi "AI yang bisa melakukan semuanya".

Fokus awalnya adalah:

> **Memberikan bantuan AI yang berguna, terukur, dan affordable untuk kebutuhan mahasiswa.**

Produk akan berkembang berdasarkan penggunaan nyata, bukan sekadar menambah fitur sebanyak mungkin.

---

## 📌 Development Principles

Meru.ai mengikuti beberapa prinsip utama selama development:

1. **Business logic stays in services.**
2. **Repositories handle data access, not business decisions.**
3. **Financial operations must be atomic.**
4. **No negative wallet balance.**
5. **Every balance mutation requires a ledger transaction.**
6. **Idempotency is a feature, not an error.**
7. **Tests are part of the feature, not an afterthought.**
8. **Do not over-engineer before product validation.**

---

## 👨‍💻 Development Status

```text
Current release: v0.1.0
Application:     Original app preserved; existing test suite passes
Orchestrator:    POC under external testing (OpenCode + Copilot adapters)
Windows:         Validated locally + CI
macOS:           Validated through CI (install, CLI, tests, doctor)
```

---

## 🧭 Local Coding-Agent Orchestrator (POC)

Di samping aplikasi Meru.ai, repository ini berisi POC **local-first coding-agent
orchestrator** di package `meru/`. Orchestrator ini mengoordinasikan CLI coding
agent yang sudah terpasang di mesin (bukan agent bawaan atau tiruan).

Fitur utama:

- Deteksi agent yang benar-benar terpasang dan terverifikasi.
- Planner deterministik yang jujur (tidak memanggil model AI untuk planning).
- Eksekusi di Git worktree terisolasi secara default.
- Approval eksplisit sebelum eksekusi.
- Verifikasi dari exit code command nyata, dengan maksimal 2 retry.
- Streaming output agent + live status line (tanpa terminal freeze).
- CLI hierarchy: PREPARE / PLAN & APPROVAL / EXECUTE & VERIFY / SUMMARY.
- Content-based secret scanning sebelum file masuk context agent.
- Rate-limit detection (HTTP 429 / quota) tanpa retry loop otomatis.
- Laporan Markdown/JSON di `.meru/`.
- Batas workspace, exclusion secret, environment filtering, timeout, dan output limit.

### Installation

```bash
# Windows PowerShell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"

# macOS Terminal
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

Full prerequisites and troubleshooting:
[`docs/SETUP.md`](docs/SETUP.md).

### Quick start

```bash
# from the repository root
meru doctor
meru init
meru scan
meru plan "Create a small CLI command"
meru build "Create a small CLI command"   # needs an installed provider
meru report

# equivalent fallback if the console script is not on PATH
python -m meru doctor
```

`doctor`, `init`, `scan`, `plan`, and `report` work without a provider.
`build` requires OpenCode or GitHub Copilot CLI, installed and authenticated by
the tester using the provider's official instructions. Meru does not bundle
credentials or proxy an account.

`build` meminta approval interaktif. Gunakan `--yes` hanya setelah meninjau plan,
dan `--no-worktree` hanya jika memang ingin mengeksekusi di checkout saat ini
(checkout kotor akan diblokir kecuali `--allow-dirty`).

### Commands

| Command | Purpose |
|---|---|
| `meru doctor` | Inspect Python, OS, Git, agents, auth, and verification commands |
| `meru init` | Create `.meru/config.json` and repository metadata |
| `meru scan` | Generate `.meru/REPO_MAP.md` |
| `meru plan "<task>"` | Generate a deterministic plan without modifying source |
| `meru build "<task>"` | Plan, approve, execute, verify, retry, and report |
| `meru report [--run ID]` | Show the latest or a specific run report |

### Configuration

`.meru/config.json` (created by `meru init`):

```json
{
  "use_worktree": true,
  "allow_agent_shell": false,
  "max_retries": 2,
  "agent_timeout_seconds": 900,
  "verification_commands": [
    ["python", "-m", "pytest", "-q"]
  ]
}
```

Verification commands must be argument arrays, not shell strings. When no
verification command is available, the run is reported as `success_unverified`,
never as a verified success.

### Capabilities and status

| Capability | Status |
|---|---|
| `doctor`, `init`, `scan`, `plan`, `build`, `report` | Implemented |
| Verified OpenCode adapter | Implemented, locally tested |
| Verified GitHub Copilot CLI adapter | Implemented, locally tested |
| Deterministic planning | Implemented (no AI planning model) |
| Isolated Git worktree execution | Implemented, default |
| Verification from real exit codes | Implemented |
| Bounded retries (max 2) | Implemented |
| Streaming subprocess output + live status | Implemented |
| Interactive launcher with slash commands | Implemented (TTY only) |
| Live 1-line spinner + `[MM:SS]` clock | Implemented |
| Content-based secret exclusion before context | Implemented (best-effort regex) |
| Rate-limit detection without auto-retry | Implemented |
| Markdown/JSON reports in `.meru/` | Implemented |
| Workspace/secret/environment controls | Implemented, adapter-level |
| OS sandbox / network isolation | **Not implemented** |
| New providers, multi-agent, GUI, cloud | **Not implemented** |

### Verified agents

Only CLIs whose non-interactive mode was probed locally get an adapter:

| Agent | Status |
|---|---|
| OpenCode `v2.3.0` | verified (`run --standalone --agent meru --format json`) |
| GitHub Copilot CLI `1.0.108` | verified (non-interactive mode with stdin prompt) |

Other installed CLIs are shown by `meru doctor` as “no verified adapter” and
cannot be selected.

### Security notes

- Default `allow_agent_shell=false`: shell is denied by the adapter.
- Web tools, external directories, subagents, and secret paths are denied.
- Prompts are sent over stdin to avoid Windows `.cmd` argument truncation.
- Agent processes are **not** OS-sandboxed; see the limitations document.
- Use a disposable Git repository without secrets.
- Review the isolated worktree/branch and report before merging.

Read more:

- [`docs/SETUP.md`](docs/SETUP.md) — Windows/macOS installation
- [`docs/FRIEND_TESTING.md`](docs/FRIEND_TESTING.md) — shortest tester workflow
- [`docs/CROSS_PLATFORM_VALIDATION.md`](docs/CROSS_PLATFORM_VALIDATION.md) — what was actually validated
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)
- [`docs/SECURITY.md`](docs/SECURITY.md)
- [`docs/POC_RESULTS.md`](docs/POC_RESULTS.md)

Test status and exact commands are recorded in
[`docs/CROSS_PLATFORM_VALIDATION.md`](docs/CROSS_PLATFORM_VALIDATION.md).

---

## 📄 License

Belum ditentukan.

---

<div align="center">

  **Meru.ai**

  *AI when you need it. Pay for what you use.*

</div>
