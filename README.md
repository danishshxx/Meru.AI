<div align="center">
  <img src="assets/logo.png" alt="Meru.ai Logo" width="220" />

  # Meru.ai

  ### AI Assistant On-Demand untuk Mahasiswa

  **Powerful AI when you need it. Pay only for what you use.**

  <p>
    <img src="https://img.shields.io/badge/Status-Sprint%201%20Complete-success?style=for-the-badge" alt="Sprint 1 Complete" />
    <img src="https://img.shields.io/badge/Version-v0.1.0--sprint1-blue?style=for-the-badge" alt="Version" />
    <img src="https://img.shields.io/badge/Python-3.10%2B-yellow?style=for-the-badge&logo=python&logoColor=white" alt="Python" />
    <img src="https://img.shields.io/badge/Tests-55%2F55%20PASS-success?style=for-the-badge&logo=pytest&logoColor=white" alt="Tests" />
  </p>

  <p>
    <b>Coding</b> · <b>Research</b> · <b>Academic</b>
  </p>
</div>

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

Sprint 1 ditutup dengan:

```text
55 / 55 pytest PASS
```

Coverage mencakup:

- User service
- Wallet service
- Billing service
- Session service
- Usage service
- Idempotency
- Insufficient balance
- Invalid state
- Financial invariant
- Atomic operations

Menjalankan test:

```bash
pytest
```

Manual sanity check:

```bash
python test_cli.py
```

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

### 🔄 Sprint 2 — AI Layer + OpenRouter

- [ ] `AIClient` interface
- [ ] OpenRouter adapter
- [ ] AI router
- [ ] Usage/token tracking
- [ ] Coding prompt
- [ ] Research prompt
- [ ] Academic prompt
- [ ] End-to-end AI billing flow

### ⏳ Sprint 3 — Discord Bot

- [ ] Discord client
- [ ] `/ask`
- [ ] `/mode`
- [ ] `/clear`
- [ ] `/balance`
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
Current release: v0.1.0-sprint1
Status:          Sprint 1 CLOSED ✅
Tests:           55/55 PASS ✅
Next milestone: Sprint 2 — AI Layer + OpenRouter 🚀
```

---

## 📄 License

Belum ditentukan.

---

<div align="center">

  **Meru.ai**

  *AI when you need it. Pay for what you use.*

</div>
