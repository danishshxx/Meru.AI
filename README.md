# Meru.ai

> On-demand AI assistant dengan sistem kredit untuk mahasiswa.
> Validation MVP — Discord-only, SQLite, OpenRouter.

## Status

**Sprint 1 — Foundation + Core** ✅ (55/55 pytest PASS)

- [x] Foundation (config, logger, constants, result)
- [x] Database schema (5 tabel, WAL mode)
- [x] Repository layer (pure data access)
- [x] Service layer (business logic + atomic billing)
- [x] ServiceResult contract (LOCKED)
- [x] pytest suite (55 tests)
- [ ] CLI sanity check
- [ ] Sprint 1 closed

## Requirements

- Python 3.10+
- SQLite (built-in)

## Setup

```bash
python -m venv .venv
.venv\Scripts\activate         # Windows
# source .venv/bin/activate     # Linux/Mac

pip install -r requirements.txt
copy .env.example .env         # Windows
# cp .env.example .env         # Linux/Mac
```

## Test

```bash
pytest tests/ -v
```

## Manual CLI check

```bash
python test_cli.py
```

## Architecture

```
app/
├── core/            # config, constants, logger, result
├── database/        # connection, schema, repositories
│   └── repositories/
├── services/        # business logic
└── ai/              # (placeholder Sprint 2)
```

## Billing Model

**Charge Now, Refund Later**:

1. `reserve()` — potong saldo + insert USAGE tx + ai_request `reserved`
2. `settle()` — ai_request `success` (saldo tidak berubah)
3. `refund()` — kembalikan saldo + insert REFUND tx + ai_request `refunded`

## Credit Cost (simulation)

| Mode | Credit |
|---|---|
| Academic | 1 |
| Coding | 2 |
| Research | 3 |
| Complex | 5 |
| Hermes | 8-10 (placeholder) |

## Roadmap

- [x] Sprint 1: Foundation + Core
- [ ] Sprint 2: AI Layer + OpenRouter
- [ ] Sprint 3: Discord Bot
- [ ] Sprint 4: Security + Testing

## License

MIT