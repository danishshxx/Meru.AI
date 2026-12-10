# Meru Local Coding-Agent Orchestrator — Architecture

This document describes the `meru/` POC package: a local-first, provider-agnostic
orchestrator that coordinates coding-agent CLIs that are already installed on the
machine. It does not bundle, download, or emulate an agent.

## Goals

- Turn a natural-language request into a small, reviewable plan.
- Execute that plan with a real installed coding-agent CLI.
- Verify the result with real commands and real exit codes.
- Retry a bounded number of times using the actual failure output.
- Keep every file operation inside an approved workspace.
- Produce an honest report of what happened, including limitations.

## Non-goals

- No cloud planning model is bundled. The planner is a deterministic heuristic.
- No agent adapter is written for a CLI that was not actually verified.
- No claim of correctness based on an agent's self-report.
- No OS-level sandbox. Meru constrains the agent through adapters, permissions,
  workspace boundaries, and post-hoc Git inspection; the agent process still runs
  with the host user's authority.

## Package layout

```text
meru/
├── __main__.py                 # python -m meru
├── cli.py                      # doctor / init / scan / plan / build / report
├── config.py                   # .meru/config.json + env overrides
├── adapters/
│   ├── base.py                 # AgentAdapter contract, AgentOptions
│   ├── opencode.py             # verified OpenCode CLI adapter
│   ├── copilot.py              # verified GitHub Copilot CLI adapter
│   └── registry.py             # detection, selection, unsupported agents
├── core/
│   ├── models.py               # serializable dataclasses
│   ├── events.py               # structured progress events
│   ├── exceptions.py
│   ├── logger.py
│   └── redaction.py            # secret redaction for logs/reports/streams
├── orchestration/
│   ├── orchestrator.py         # end-to-end run flow + event emission
│   ├── executor.py             # streaming SubprocessRunner + filtered environment
│   ├── planner.py              # deterministic planner + plan validation
│   ├── verifier.py             # verification detection and execution
│   ├── rate_limit.py           # HTTP 429/quota detection (no auto retry)
│   └── retry_policy.py         # failure classification and retry limits
├── reporting/
│   └── report_generator.py     # Markdown + JSON reports (redacted)
├── ui/
│   ├── console.py              # colours, TTY/NO_COLOR, ASCII fallback, glyphs
│   ├── launcher.py             # interactive home screen + slash commands
│   ├── live.py                 # 1-line spinner + [MM:SS] clock
│   ├── activity.py             # agent chunk -> short activity summary
│   └── summary.py              # final RESULT/DURATION/... summary
└── workspace/
    ├── scanner.py              # bounded repository scan
    ├── context_builder.py      # task-relevant, size-limited context
    ├── secret_content.py       # content-based secret detection
    ├── protection.py           # workspace boundary, secret policy, snapshots
    └── git_utils.py            # read-only Git helpers, worktree creation
```

## Run flow

```text
request
  │
  ├─ load .meru/config.json
  ├─ choose execution root:
  │    default → isolated Git worktree (when the repo has a commit)
  │    --no-worktree → current checkout (dirty repo blocked unless --allow-dirty)
  ├─ scan repository (gitignore-aware, secrets/binaries excluded)
  ├─ build bounded context (content secret scan before delivery)
  ├─ generate deterministic plan
  ├─ validate plan (task count, required fields, risk labels)
  ├─ detect verification commands
  ├─ show approval summary ──► user approves or aborts
  └─ for each task:
       ├─ render prompt (task + context + previous failure)
       ├─ execute via selected adapter (streamed stdout/stderr)
       ├─ snapshot Git/state
       ├─ run verification commands (unless --no-verify)
       └─ on failure: retry up to 2 times with actual failure context
  └─ final snapshots, secret-change check, report
```

## Planner

`meru/orchestration/planner.py` is deterministic. It extracts file-like tokens
from the request, ranks relevant repository files, groups work into at most
`max_tasks` tasks, and records the planner mode explicitly:

```text
Planner mode: deterministic heuristic. No AI planning model was invoked.
```

A reviewed `plan.json` can be loaded with `meru build --plan-file`, which is the
manual escape hatch when a richer plan is needed. Plan loading validates the
schema and task count before anything runs.

## Adapters

Adapters exist only for CLIs whose non-interactive mode was probed locally.

| Adapter | Verified CLI | Non-interactive mode |
|---|---|---|
| `opencode` | `opencode v2.3.0` | `opencode run --standalone --agent meru --format json` |
| `copilot` | GitHub Copilot CLI `1.0.108` (CLI-reported) | `copilot -C <workspace> --output-format text --silent ...` |

Prompts are sent over stdin rather than argv. This avoids command-line length
limits and a Windows-specific problem where npm `.cmd` shims truncate multi-line
arguments.

Any other installed CLI is reported by `meru doctor` as installed but
“no verified adapter”; selecting it raises `UnsupportedAgentError`. No adapter
fakes a successful execution.

Each adapter declares an `AgentCapabilities` matrix (non-interactive, file
editing, permission control, exit codes, usage reporting, and so on) that is
surfaced by `meru doctor`.

## Streaming execution

`SubprocessRunner.run` uses `subprocess.Popen` with binary pipes, one reader
thread per stream, and a thread-safe queue. The main thread drains the queue,
enforces the timeout, and forwards optional redacted chunks to the UI. Output is
accumulated up to `max_output_chars`; the pipes keep draining after the limit so
a chatty agent cannot deadlock. On timeout, Meru kills the process (and its
process group on POSIX), joins the readers, and returns a `CommandResult` with
`timed_out=True`. The existing adapter interface and `CommandResult` fields are
preserved.

## CLI presentation

`meru/ui/` provides a standard-library terminal identity:

- ANSI colour only on a TTY, disabled by `NO_COLOR` or `TERM=dumb`.
- Windows virtual-terminal mode enabled through `ctypes` when available.
- ASCII fallback for non-UTF terminals, including a `UnicodeEncodeError` guard
  that degrades box/block glyphs to ASCII instead of crashing.
- A live 1-line status on stderr for interactive terminals, and readable
  periodic lines for non-TTY output.
- Sections: PREPARE, PLAN & APPROVAL, EXECUTE & VERIFY, SUMMARY.
- Final summary: RESULT, DURATION, CHANGED FILES, VERIFICATION, REPORT, WORKTREE.

The orchestrator emits `ProgressEvent` objects; the CLI consumes them without
changing the orchestrator's programmatic `progress` callback.

### Interactive launcher

`meru` with no subcommand opens an interactive home screen only when both
stdin and stdout are TTYs and `--json` is absent. Otherwise it prints `--help`
and exits 0, so scripts and CI never block.

`meru/ui/launcher.py` keeps dispatch pure (`parse_command`), so slash-command
behaviour is unit-tested without a terminal:

| Input | Action |
|---|---|
| `/agent <opencode\|copilot>` | switch adapter for the current session |
| `/mode <plan\|build>` | choose what plain text runs |
| `/doctor`, `/scan`, `/report` | reuse the existing subcommand handlers |
| `/clear` | redraw the home screen |
| `/help`, `/exit` (or `/quit`) | help / leave |
| plain text | `meru plan` or `meru build` per active mode |

`build` dispatch never sets `--yes`, so approval stays explicit.

### Live status line

`LiveStatus` renders `spinner <stage> · <activity> [MM:SS]` and rewrites it in
place with `\r` plus a clear-to-end-of-line escape when colour/ANSI is usable.
Without ANSI it pads over the previous line. `meru/ui/activity.py` turns agent
chunks into a short summary: OpenCode JSON events (`text`, `tool_use`,
`step_finish`, `error`) become `reading meru/cli.py` / `received N tokens`,
while copilot and verification fall back to the last non-empty line. Activity
is truncated to the terminal width; `--verbose` bypasses the live line and
prints the raw redacted stream instead.

`format_elapsed` (`1m 05s`) is still used by the final summary; `format_clock`
(`[MM:SS]`) is separate so summary output and its tests are unchanged.

## Rate limits

`orchestration/rate_limit.py` recognizes common indicators (HTTP 429, "rate
limit", quota exceeded, too many requests). A rate-limited attempt is classified
as `rate_limited`, which is not in the retryable set, so Meru does not enter an
automatic retry loop. The CLI prints a clear warning.

## Execution isolation

- Default mode creates a temporary Git worktree from `HEAD` and runs there.
- Uncommitted work in the original checkout is never included in the worktree.
- `--no-worktree` runs in place; a dirty checkout is blocked unless
  `--allow-dirty` is passed explicitly.
- Meru never removes the worktree automatically. The report contains the branch
  and path so a human can review and merge.

## Verification and retries

Verification uses configured commands first, then detected Python `pytest` and
Node `npm test` commands. Meru does not install dependencies and does not treat
agent claims as test results. A run with no verification command is marked
`success_unverified`, not `success`.

Failure classification (`retry_policy.py`):

- `agent_error`
- `timeout`
- `verification_failed`
- `policy_violation`
- `budget_exceeded`
- `rate_limited` (never retried automatically)

The retry budget is capped at two retries after the initial attempt, including
when configured higher. The previous attempt's real verification output is fed
back into the next prompt.

## State and reports

State lives in `<repo>/.meru/` (added to `.gitignore`):

```text
.meru/
├── config.json
├── REPO_MAP.md
├── repo_metadata.json
├── PLAN.md
├── plan.json
├── last_report.md
├── last_report.json
├── executions/            # per-subprocess captured output
└── runs/<run-id>/
    ├── PLAN.md
    ├── plan.json
    ├── prompts/
    ├── report.md
    └── report.json
```

Reports record the request, plan, agent/version/auth, workspace, worktree,
per-attempt command results, Git snapshots, verification, retry count, warnings,
errors, and manual follow-up. State-directory paths are filtered out of
`files_changed` so Meru's own bookkeeping does not look like agent work.

## Extension points

- Add an adapter only after probing the CLI's non-interactive mode.
- Add verification commands through `.meru/config.json`.
- Use `--plan-file` for externally produced plans.
- The registry is the single place where new adapters are registered.
