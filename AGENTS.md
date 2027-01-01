# AGENTS.md — Meru.ai workspace

Guidance for any AI coding agent working in this repository. This file is
vendor-neutral: it applies to every agent/tool that reads `AGENTS.md`, so the
manager model can change without rewriting project instructions.

## One repository, two systems

| Path | What it is | Notes |
|---|---|---|
| `app/` | Original Meru.ai product: Discord bot, wallet, billing, SQLite, AI router | Production contracts are LOCKED; do not change behavior unless explicitly asked |
| `meru/` | Local coding-agent orchestrator (CLI: `meru`) | Python standard library only; coordinates locally installed agent CLIs |
| `tests/` | Tests for both systems; orchestrator tests in `tests/orchestrator/` | No live API calls, no Discord bot startup |
| `docs/` | Architecture, setup, security, validation | `README.md` is the primary entry point |
| `legacy/` | Historical code | Not part of the supported runtime; do not migrate or run |

The two systems coexist and do not depend on each other. Do not merge, relocate,
or "unify" them beyond keeping the workspace clean.

## Locked contracts (`app/`)

Do not change these without explicit instruction:

- `ServiceResult` and `ServiceCode` in `app/core/result.py`.
- Billing state machine: `reserved → success / failed / refunded`.
- Wallet invariant: `wallet.balance == SUM(transactions.amount)`.
- The 5-table SQLite schema.
- Atomic financial operations and the pure-data-access repository pattern.
- Existing Discord behavior: `/start`, `/balance`, `/mode`, `/clear`.

## Security rules

- There is **no OS sandbox**. Do not claim one exists. See `docs/SECURITY.md`.
- Never log, print, commit, or report API keys, tokens, credentials, or raw
  secret values. Report paths and detection categories only.
- Content-based secret scanning is best-effort regex protection, not a
  guarantee.
- Tests must not call paid AI APIs or start the Discord bot.
- `meru/` must not read `.env` files or forward credential-looking environment
  variables to child processes.
- Never use `shell=True` for subprocess execution.
- Do not claim macOS runtime validation unless a real macOS run succeeded.
  CI install/test success is not the same as real provider E2E.

## Python requirements

- `meru/` uses the Python standard library only. Do not add third-party
  dependencies.
- `app/` keeps its existing runtime dependencies (`discord.py`, `python-dotenv`,
  `httpx`).
- Keep `app/` and `meru/` independent; never import one from the other.

## Install and verify

Supported install path, from the repository root:

```powershell
python -m pip install -e ".[dev]"
```

This creates the `meru` console script. Then verify:

```powershell
python -m pytest -q      # all app + orchestrator tests
meru --help
meru doctor
python -m meru --help    # fallback if the console script is not on PATH
python -m meru doctor
git diff --check
```

`requirements.txt` is a historical pinned environment (contains legacy packages).
Do not use it as the primary install path and do not delete it without approval.

## Git safety

- Do NOT commit, push, merge, switch branches, reset, clean, or create tags
  without explicit instruction.
- Never use `git add .` or `git add -A`.
- Never stage or modify: `.env`, `meru.db`, `.meru/`, `.venv/`, `legacy/`.
- Preserve existing uncommitted user changes. Inspect `git status` before editing.
- Leave changes in the working tree for human review unless told otherwise.

## Where to read next

- `README.md` — project overview, Quick Start, current status
- `docs/SETUP.md` — Windows/macOS setup and troubleshooting
- `docs/ARCHITECTURE.md` — orchestrator design (planner, streaming, events, UI)
- `docs/SECURITY.md` — security model and limitations
- `docs/CONTEXT.md` — project context, LOCKED contracts, current status
- `docs/FRIEND_TESTING.md` — minimal tester workflow
- `docs/CROSS_PLATFORM_VALIDATION.md` — what was actually validated
