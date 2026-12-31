<div align="center">
  <img src="assets/logo.png" alt="Meru.ai Logo" width="220" />

  # Meru.ai

  ### Local Guarded Coding-Agent Orchestrator

  **Meru v0.2.0 — koordinasikan CLI coding agent lokal dengan worktree, approval, verifikasi, dan Architecture Firewall.**

  <p>
    <img src="https://img.shields.io/badge/Status-v0.2.0%20Release%20Candidate-orange?style=for-the-badge" alt="Release Candidate" />
    <img src="https://img.shields.io/badge/Version-v0.2.0-blue?style=for-the-badge" alt="Version" />
    <img src="https://img.shields.io/badge/Python-3.10%2B-yellow?style=for-the-badge&logo=python&logoColor=white" alt="Python" />
    <img src="https://img.shields.io/badge/Platforms-Windows%20%7C%20macOS-lightgrey?style=for-the-badge" alt="Platforms" />
  </p>

  <p>
    <b>Coding</b> · <b>Research</b> · <b>Academic</b>
  </p>
</div>

---

## 📦 Repository status (read this first)

This repository contains **two independent systems**:

| Area | Path | Status |
|---|---|---|
| Local guarded coding-agent orchestrator (`meru`) | `meru/` | **v0.2.0** — current focus |
| Original Meru.ai application (Discord bot, billing, SQLite, AI router) | `app/` | Preserved and frozen; existing tests pass |
| Tests | `tests/` (orchestrator tests in `tests/orchestrator/`) | Passing on Windows locally and on Windows/macOS CI |
| Historical code | `legacy/` | Reference only; not part of the supported runtime |

- **No OS sandbox or network isolation.** Meru constrains agent tool
  permissions but does not sandbox the process. Read
  [`docs/SECURITY.md`](docs/SECURITY.md).
- **Windows:** installation, CLI, diagnostics, tests, and a real OpenCode
  end-to-end run were validated locally during v0.1.0; see the historical
  validation log in
  [`docs/CROSS_PLATFORM_VALIDATION.md`](docs/CROSS_PLATFORM_VALIDATION.md).
- **macOS:** installation, CLI entry points, diagnostics, and the test suite
  were validated through the Windows/macOS GitHub Actions matrix during
  v0.1.0. Real provider end-to-end runs on macOS remain a manual tester step.
- Core CLI and orchestration modules in `meru/` are **Python standard
  library-only** and Python 3.10+ compatible. The optional Textual TUI
  requires the `[tui]` extra (`textual`); the core CLI never imports
  `textual`.

New testers can also read
[`docs/FRIEND_TESTING.md`](docs/FRIEND_TESTING.md) and
[`docs/SETUP.md`](docs/SETUP.md).

---

## ⚡ Meru v0.2.0 — quick start

Meru is a **local guarded coding-agent orchestrator**. It does not bundle an AI
model or credentials; it coordinates a coding-agent CLI that you install and
authenticate yourself on your own account.

### Supported local agents

| Agent CLI | Executable | Notes |
|---|---|---|
| [OpenCode](https://opencode.ai/docs/) | `opencode` | Verified headless mode |
| GitHub Copilot CLI | `copilot` | Verified non-interactive mode with stdin prompt |
| Command Code | `cmdc` | Verified headless `--print` mode (v1.100.3) |

Authenticate each CLI using **its own official instructions**. Never send API
keys or tokens to the project owner. Meru never reads `.env` files and strips
credential-looking environment variables before spawning agents.

### Install

Prerequisites: **Python 3.10+**, **Git**, and at least one supported agent CLI
on your `PATH`.

Install the core CLI (standard-library-only; no Textual required):

```bash
python -m pip install .
```

Install with the optional interactive Textual TUI:

```bash
python -m pip install ".[tui]"
```

Without the `[tui]` extra, `meru` still works as a CLI and, in an interactive
terminal, uses the built-in stdlib launcher. The Textual-only slash popup and
`Ctrl+P` command palette require `python -m pip install ".[tui]"`.

For development and tests:

```bash
python -m pip install -e ".[dev]"
```

If the `meru` console script is not on `PATH`, use `python -m meru`.

### Quickstart 3 menit di proyek baru

> Perintah Git di bawah adalah contoh dokumentasi saja. Jangan menjalankannya
> di repository ini; buat direktori proyek baru terlebih dahulu.

```bash
mkdir my-project
cd my-project
git init
printf '# Demo\n' > README.md   # file nyata sebelum git add
git add README.md
git commit -m "initial commit"

meru init       # buat .meru/config.json + repo map
meru doctor     # cek Python, Git, agent, dan verification command
meru            # buka interactive session (TTY)
```

Dengan `[tui]` terpasang, `meru` membuka **Textual TUI**:

- Ketik `/` untuk membuka **slash command popup**.
- `/agent` membuka picker agent; `/agent on|off <name>` mengaktifkan atau
  menonaktifkan agent di `.meru/config.json`.
- `/mode` membuka picker mode (`plan` atau `build`).
- `Ctrl+P` membuka command palette; `Ctrl+Q` keluar.

Tanpa `[tui]`, atau dengan `meru --no-tui`, `meru` memakai **stdlib launcher**:
slash command tetap bisa diketik langsung (`/agent`, `/mode`, `/doctor`,
`/scan`, `/report`, `/diff`, `/status`, `/apply`, `/clean`, `/clear`, `/help`,
`/exit`), tetapi slash popup dan `Ctrl+P` command palette tidak tersedia. Saat
stdin/stdout bukan TTY atau `--json` dipakai, `meru` mencetak bantuan dan tidak
masuk mode interaktif.

`doctor`, `init`, `scan`, `plan`, `report`, `diff`, `status`, dan `clean
--dry-run` bekerja tanpa memanggil provider AI. `build` membutuhkan minimal satu
agent yang terpasang dan terautentikasi.

### Alur kerja lengkap

```bash
meru scan                                   # perbarui .meru/REPO_MAP.md
meru plan "Add a small health-check command" # rencana deterministik, tidak mengubah source
meru build "Add a small health-check command" # plan -> approval -> execute -> verify -> report
meru diff                                   # diff ter-redaksi dari run terakhir (atau --run ID)
meru apply                                  # merge worktree run ke branch aktif
meru clean --all --dry-run                  # lihat worktree Meru yang akan dibersihkan
meru status                                 # status agent pool, policy, dan worktree/run
```

Detail penting:

- **`build`**: menampilkan plan dan meminta approval eksplisit sebelum
  eksekusi. Secara default eksekusi berjalan di **Git worktree terisolasi** dan
  branch `meru/*`. `--no-worktree` menjalankan di checkout saat ini dan
  diblokir bila checkout kotor kecuali `--allow-dirty`. `--yes` melewati prompt
  approval (gunakan hanya setelah meninjau plan).
- **Verifikasi**: `build` menjalankan `verification_commands` yang dikonfigurasi
  (atau yang terdeteksi aman), dengan maksimal 2 retry. Bila tidak ada
  verifikasi yang tersedia, hasil dilaporkan sebagai `success_unverified`, bukan
  verified success.
- **`diff`**: menampilkan diff ter-redaksi untuk run terakhir atau `--run ID`;
  `--stat` menampilkan ringkasan stat.
- **`apply`**: memeriksa branch aktif (menolak **detached HEAD**), mewajibkan
  checkout utama bersih, memvalidasi worktree terdaftar dan branch cocok,
  melakukan auto-commit perubahan worktree bila perlu, lalu merge `--no-ff` ke
  branch aktif. Setelah sukses, worktree dan branch `meru/*` dihapus kecuali
  `--keep-worktree`. Prompt konfirmasi memakai teks ter-redaksi; `--yes`
  melewati prompt.
- **`clean`**: `meru clean --run ID` atau `meru clean --all` (dengan `--dry-run`
  untuk melihat target). Hanya worktree terdaftar dan branch `meru/*` yang
  tervalidasi yang dihapus; branch aktif, branch terproteksi, dan branch
  non-Meru tidak dihapus.
- **`status`**: menampilkan agent pool (`READY`/`DISABLED`/`COOLDOWN`/`MISSING`),
  status policy (`.meru/policy.toml` `loaded` atau `none`, path-nya, serta
  ringkasan di JSON), serta run dan worktree terakhir. Mendukung `--json`.
- **Agent pool**: `/agent off <name>` di TUI (atau `disabled_agents` di config)
  menonaktifkan agent. Mode `auto` fail-closed: agent disabled tidak pernah
  dieksekusi.

### Commands

| Command | Purpose |
|---|---|
| `meru doctor` | Inspect Python, OS, Git, agents, auth, verification |
| `meru init` | Create `.meru/config.json` and repository metadata |
| `meru scan` | Generate `.meru/REPO_MAP.md` |
| `meru plan "<task>"` | Generate a deterministic plan without modifying source |
| `meru build "<task>"` | Plan, approve, execute, verify, retry, and report |
| `meru report [--run ID]` | Show the latest or a specific run report |
| `meru diff [--run ID] [--stat]` | Show the redacted diff for a run |
| `meru apply [--run ID] [--keep-worktree] [--yes]` | Merge a run worktree into the current branch |
| `meru clean --run ID \| --all [--dry-run] [--yes]` | Remove Meru worktrees safely |
| `meru status` | Show agent pool, policy, latest run, and worktree status |

Most commands accept `--json` for machine-readable, redacted output.

### `.meru/policy.toml` — Architecture Firewall

Opsional. Jika file ini ada, Meru memvalidasi aturannya secara ketat dan
mengevaluasi changed files + diff setelah setiap attempt agent. Pelanggaran
menggagalkan attempt dan masuk ke laporan/retry context.

```toml
# .meru/policy.toml — Architecture Firewall (opsional)
frozen_paths = ["app/", "legacy/", "docs/spec"]
max_files_changed = 10
max_diff_lines = 500

# Modul Python yang tidak boleh diimpor oleh file yang diubah
forbid_imports = ["subprocess"]  # contoh; sesuaikan dengan proyek

# [prefix_sumber, modul_terlarang]
forbid_cross_imports = [["meru", "app"]]
```

Catatan jujur: `policy.toml` memakai `tomllib` dari stdlib sehingga memerlukan
**Python 3.11+** saat file policy benar-benar dimuat. Proyek Python 3.10 tetap
bisa memakai core Meru tanpa file policy.

### `.meru/config.json` dan `verification_commands`

Contoh untuk proyek Python:

```json
{
  "use_worktree": true,
  "allow_agent_shell": false,
  "max_retries": 2,
  "agent_timeout_seconds": 900,
  "verification_commands": [
    ["python", "-m", "pytest", "-q"]
  ],
  "disabled_agents": []
}
```

Contoh untuk proyek Node:

```json
{
  "use_worktree": true,
  "allow_agent_shell": false,
  "verification_commands": [
    ["npm", "test"]
  ]
}
```

`verification_commands` wajib berupa array argumen, bukan shell string. Untuk
proyek Node, `package.json` `scripts.test` dianggap input yang dikontrol repo dan
tidak dijalankan otomatis kecuali Anda mengaturnya eksplisit
(`allow_package_json_test_script: true` atau `verification_commands`). Jika tidak
ada command yang tersedia, run dilaporkan `success_unverified`.

### Fitur keamanan utama

- **Worktree fail-closed**: `build` default di worktree terisolasi; `apply`
  menolak detached HEAD, checkout utama kotor, worktree tidak terdaftar, branch
  tidak cocok, dan branch terproteksi; `clean` memvalidasi worktree + branch dan
  hanya menghapus branch `meru/*`; path symlink/escape ditolak.
- **`SecretRedactor`**: meredaksi pola secret yang dikenal (API key, token,
  private key, nilai env sensitif) secara best-effort dari output CLI/JSON/TUI
  yang melewati redaksi, payload error, dan prompt konfirmasi `apply`/`clean`.
  Ini bukan jaminan universal: stream agent mentah dengan `--verbose` dan file
  yang ditulis agent tidak otomatis ter-redaksi.
- **No default `--yolo`**: adapter menjalankan agent dalam mode headless yang
  dibatasi; `allow_agent_shell=false` secara default dan shell hanya aktif
  dengan opt-in eksplisit. Prompt dikirim lewat stdin untuk menghindari masalah
  argumen `.cmd` di Windows.
- **Environment bersih**: `safe_subprocess_env` memakai allow-list/prefix
  environment dan membuang variabel yang terlihat seperti kredensial; modul
  orchestrator tidak membaca file `.env`. Ini bukan isolasi OS atau jaringan.
- **Bukan OS sandbox**: agent tetap berjalan dengan izin user dan dapat
  mengakses network sesuai izin prosesnya. Jangan uji pada repository penuh
  kredensial nyata.

### Troubleshooting

| Symptom | Fix |
|---|---|
| `meru: command not found` | Jalankan `python -m pip install .` (atau `".[tui]"`), lalu buka terminal baru atau pakai `python -m meru` |
| `No compatible coding agent` | Pasang/autentikasi `opencode`, `copilot`, atau `cmdc`, lalu jalankan `meru doctor` |
| Agent auth `unknown` | Jalankan `meru build` untuk konfirmasi; Meru tidak memeriksa credential store |
| Build blocked dirty checkout | Commit/stash, gunakan default worktree, atau `--no-worktree --allow-dirty` |
| `apply` ditolak | Pastikan berada di branch aktif (bukan detached HEAD) dan checkout utama bersih |
| Policy error Python 3.10 | Gunakan Python 3.11+ untuk `policy.toml` atau hapus file policy |
| Verification unavailable | Tambahkan `verification_commands` di `.meru/config.json` |
| Symlink tidak bisa dibuat di test Windows | Test symlink di-skip di lingkungan tanpa hak symlink; test non-symlink tetap berjalan |

### Known limitations

- **No OS sandbox or network isolation.** Agent berjalan dengan izin user.
- Secret filename policy dan content-based regex scanning bersifat best-effort,
  bukan jaminan.
- Rate limit (HTTP 429/quota) dilaporkan tetapi tidak di-retry otomatis.
- `cmdc` dan adapter lain hanya mengklaim mode headless yang terverifikasi;
  autentikasi dan kualitas hasil tetap bergantung pada CLI/akun Anda.
- Real provider E2E di macOS masih langkah manual alpha; CI memvalidasi install,
  CLI, diagnostics, dan test suite.

### Capabilities and status

| Capability | Status |
|---|---|
| `doctor`, `init`, `scan`, `plan`, `build`, `report`, `diff`, `apply`, `clean`, `status` | Implemented |
| Verified OpenCode, GitHub Copilot CLI, dan `cmdc` adapters | Implemented; see table below |
| Deterministic planning | Implemented (no AI planning model) |
| Isolated Git worktree execution + `apply`/`clean` lifecycle | Implemented |
| Agent pool control (`/agent on\|off`, `disabled_agents`) | Implemented |
| Architecture Firewall (`policy.toml`) | Implemented (Python 3.11+ required) |
| Verification from real exit codes + bounded retries (max 2) | Implemented |
| Streaming output, live status, Textual TUI + stdlib fallback | Implemented (`[tui]` optional) |
| Content-based secret exclusion/redaction | Implemented (best-effort regex) |
| Rate-limit detection without auto-retry | Implemented |
| Markdown/JSON reports in `.meru/` | Implemented |
| OS sandbox / network isolation | **Not implemented** |
| New providers, multi-agent, GUI, cloud | **Not implemented** |

### Verified agents

Only CLIs whose non-interactive mode was probed locally get an adapter:

| Agent | Status |
|---|---|
| OpenCode `v2.3.0` | verified (`run --standalone --agent meru --format json`) |
| GitHub Copilot CLI `1.0.108` | verified (non-interactive mode with stdin prompt) |
| Command Code `cmdc` `1.100.3` | verified headless flags (`--print`, `--output-format`, `--skip-onboarding`, `--safe-mode`); auth only confirmed by a real run |

Other installed CLIs are shown by `meru doctor` as “no verified adapter” and
cannot be selected.

### Further documentation

- [`docs/SETUP.md`](docs/SETUP.md) — Windows/macOS installation and troubleshooting
- [`docs/FRIEND_TESTING.md`](docs/FRIEND_TESTING.md) — shortest tester workflow
- [`docs/CROSS_PLATFORM_VALIDATION.md`](docs/CROSS_PLATFORM_VALIDATION.md) — historical v0.1.0 validation evidence
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — orchestrator design
- [`docs/SECURITY.md`](docs/SECURITY.md) — security model and limitations
- [`docs/POC_RESULTS.md`](docs/POC_RESULTS.md)

---

## 🚀 Original Meru.ai application (`app/`)

The remainder of this README documents the preserved original Meru.ai
application in `app/`. It is **independent** from `meru/`; the two systems do not
import each other, and `app/` is frozen for v0.2.0.

**Meru.ai** adalah platform AI assistant **on-demand** dengan sistem **AI
Credits** dan model bisnis **pay-as-you-go**.

Konsepnya sederhana: pengguna tidak harus berlangganan paket AI bulanan ketika
mereka hanya membutuhkan AI berkualitas pada waktu tertentu.

Meru.ai dirancang untuk membantu mahasiswa, terutama mahasiswa IT, dalam tiga
workflow utama:

| Mode | Fokus |
|---|---|
| 💻 **Coding** | Debugging, penjelasan kode, code review, refactoring, dan problem solving |
| 📚 **Research** | Ringkasan, analisis literatur, research gap, perbandingan sumber, dan sintesis |
| 🎓 **Academic** | Penjelasan konsep, brainstorming, rewriting, dan bantuan belajar |

> **Meru.ai bukan sekadar chatbot.** Tujuannya adalah membangun layanan AI yang
> terukur, hemat biaya, dan cocok untuk kebutuhan mahasiswa yang penggunaannya
> tidak selalu setiap hari.

### Core concept

**On-demand AI + Credit-based billing + Student-focused workflows**

### Current features

- **Coding Mode**: debugging, explain code, code review, refactoring,
  generate/fix code, root-cause analysis. Sistem tidak boleh mengklaim kode
  sudah dieksekusi/dites bila belum.
- **Research Mode**: summarization, literature analysis, research gap and
  research question brainstorming, source comparison, analysis of
  user-provided documents/sources. Tidak boleh membuat paper, author, DOI, atau
  citation palsu.
- **Academic Mode**: concept explanation, brainstorming, summarization,
  rewriting, study assistance, problem solving.

### AI Credit System

Meru.ai menggunakan **AI Credit** sebagai unit billing internal. Credit bukan
representasi langsung token provider; credit digunakan untuk mengontrol biaya
dan menyederhanakan pengalaman pengguna.

| Workflow | Credit Cost |
|---|---:|
| 🎓 Academic | 1 |
| 💻 Coding | 2 |
| 📚 Research | 3 |
| 🧠 Complex | 5 |
| 🤖 Hermes | 8–10 *(future placeholder)* |

**Billing principle — Charge Now, Refund Later:**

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

Credit dipotong ketika request di-reserve. Jika proses AI gagal, credit dapat
dikembalikan melalui transaksi refund.

### Database

Meru.ai menggunakan SQLite dengan **WAL mode** untuk validation MVP.

| Table | Purpose |
|---|---|
| `users` | Data pengguna Discord |
| `wallets` | Saldo credit pengguna |
| `transactions` | Ledger seluruh perubahan credit |
| `sessions` | Context/session pengguna |
| `ai_requests` | Tracking setiap AI request dan usage |

**Financial invariant:**

```text
wallet.balance == SUM(transactions.amount)
```

Setiap perubahan saldo **wajib memiliki transaksi ledger**; wallet tidak boleh
berubah diam-diam tanpa record transaksi.

### ServiceResult contract

Semua service menggunakan contract yang sama:

```python
@dataclass
class ServiceResult:
    ok: bool
    code: str
    message: str
    data: dict | None = None
```

| Code | Meaning |
|---|---|
| `success` | Operasi berhasil |
| `already_processed` | Operasi idempotent / sudah pernah diproses |
| `insufficient_balance` | Credit tidak mencukupi |
| `invalid_input` | Input atau state tidak valid |
| `not_found` | Data tidak ditemukan |
| `error` | Database/internal error |

Caller menggunakan **`result.code`**, bukan melakukan parsing terhadap
`result.message`.

### Idempotency

Operasi penting aman terhadap request yang dikirim ulang. Contoh: topup dengan
`reference_id` yang sama menghasilkan `already_processed` dan tidak menambah
saldo. Identity keys utama: `reference_id` pada `transactions` dan `request_id`
pada `ai_requests`. Tujuannya mencegah double charge, double refund, dan double
top-up.

### Architecture

Meru.ai memakai pendekatan **modular monolith**:

- Application layer → User, Wallet, dan Session services.
- Service layer → SQLite DB (WAL mode) dan billing flow
  `reserve → success / failed / refunded`.
- Billing flow: `billing.reserve` → Balance OK / Balance Low → Deduct +
  Ledger / Reject → AI Request → Settle / Refund.

### Project structure (`app/` and repository)

```text
app/
├── core/          # config, constants, logger, result
├── database/      # connection, schema, repositories
├── services/      # user, wallet, billing, session, usage
└── ai/            # prompts and adapters
meru/              # local guarded coding-agent orchestrator (v0.2.0)
tests/             # tests for app + meru
docs/              # setup, architecture, security, validation
legacy/            # historical reference only
```

### Original application testing

```bash
python -m pytest -q      # full repository test suite
python test_cli.py       # manual sanity check for the original app
```

`pytest` collects from `tests/`. Orchestrator tests use fake adapters and do not
call paid AI APIs or start the Discord bot. Historical v0.1.0 validation
evidence from a local run (Windows, Python 3.11.15) is recorded in
[`docs/CROSS_PLATFORM_VALIDATION.md`](docs/CROSS_PLATFORM_VALIDATION.md); it is
not v0.2.0 validation evidence.

### Tech stack

| Layer | Technology |
|---|---|
| Language | Python 3.10+ |
| Database | SQLite (WAL mode) |
| Testing | pytest |
| Bot | Discord.py 2.x |
| AI Provider | OpenRouter |
| Orchestrator | Python stdlib + optional Textual TUI |

### Development status (original app)

```text
Current release: v0.2.0
Application:     Original app preserved and frozen; existing test suite passes
Orchestrator:    v0.2.0 local guarded coding-agent orchestrator (OpenCode + Copilot + cmdc)
Windows:         Validated locally + CI
macOS:           Validated through CI (install, CLI, tests, doctor)
```

### Roadmap (original app)

- ✅ Sprint 1 — Foundation, SQLite schema, repository/service layers, atomic
  billing, idempotency, ServiceResult contract, test suite.
- ✅ Sprint 2 — AI layer, OpenRouter adapter, AI router, usage tracking, coding
  /research/academic prompts, end-to-end AI billing flow.
- ✅ Sprint 3 — Discord bot client, `/mode`, `/clear`, `/balance` (pending:
  `/ask`, `/history`, admin `/addsaldo`).
- ⏳ Sprint 4 — Security + testing: rate limiting, input validation, admin
  whitelist, audit logging, extended integration testing.
- ⏳ Sprint 5 — Product validation: testers, feedback collection, usage
  analytics, manual payment validation, repeat purchase testing.
- 🔮 Phase 2 — Hermes integration, agent workflow, agent cost tracking, more
  complex research workflows.

### Development principles

1. Business logic stays in services.
2. Repositories handle data access, not business decisions.
3. Financial operations must be atomic.
4. No negative wallet balance.
5. Every balance mutation requires a ledger transaction.
6. Idempotency is a feature, not an error.
7. Tests are part of the feature, not an afterthought.
8. Do not over-engineer before product validation.

---

## 📄 License

Belum ditentukan. Metadata paket saat ini memakai `LicenseRef-Proprietary`.

---

<div align="center">

  **Meru.ai**

  *AI when you need it. Pay for what you use.*

</div>
