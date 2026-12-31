# Cross-Platform Validation

> **Historical v0.1.0 validation evidence.** This document records validation
> performed during the v0.1.0 development cycle (including dated local runs from
> 2026-12-03 to 2026-12-10). It is not v0.2.0 validation evidence; the recorded
> historical results below are left unchanged.

This document records what was **actually executed** and what is still pending.
It is deliberately conservative: an item is not marked validated because the code
looks portable.

## Summary

| Area | Windows | macOS |
|---|---|---|
| Clean venv + `pip install -e ".[dev]"` | Validated locally + CI | Validated through CI |
| Full pytest suite | Validated locally + CI | Validated through CI |
| `meru --help` | Validated locally + CI | Validated through CI |
| `python -m meru --help` | Validated locally + CI | Validated through CI |
| `meru doctor` | Validated locally + CI | Validated through CI |
| Streaming execution + CLI UX (unit tests) | Validated locally (2026-12-07) | Not re-run this session |
| Content-based secret scan (unit tests) | Validated locally (2026-12-07) | Not re-run this session |
| Interactive launcher + live 1-line (unit tests) | Validated locally (2026-12-10) | Not run |
| Real provider E2E (`opencode`) | Validated locally (2026-12-03) | Not run in CI (manual alpha step) |
| CI job defined | Yes | Yes |

The macOS rows above are backed by a successful GitHub Actions run on
2026-12-03: <https://github.com/danishshxx/Meru.AI/actions/runs/47153871129>.
Provider authentication and a real agent E2E were not exercised in CI because no
provider credentials are supplied to automated tests.

## Windows validation (executed)

Environment:

| Item | Value |
|---|---|
| OS | Windows 10.0.26300 |
| Python | 3.11.15 (CPython, 64-bit) |
| Git | 2.51.2.windows.1 |
| Shell | Windows PowerShell |
| Fresh venv | `%TEMP%\meru-final-venv` |
| OpenCode CLI | `opencode v2.3.0`, auth `configured` |
| GitHub Copilot CLI | `1.0.108`, auth `unknown` (not inspected) |

### Clean installation

Commands:

```powershell
py -3.11 -m venv <fresh-venv>
<fresh-venv>\Scripts\python.exe -m pip install --upgrade pip
<fresh-venv>\Scripts\python.exe -m pip install -e ".[dev]"
```

Result: **success**. Installed `meru-orchestrator 0.1.0`, `discord.py 2.7.1`,
`python-dotenv`, `httpx`, `pytest`, and transitive dependencies. No build
warnings after the license metadata update.

### CLI entry points

Commands and result:

```text
<fresh-venv>\Scripts\meru.exe --help            -> exit 0
<fresh-venv>\Scripts\python.exe -m meru --help  -> exit 0
```

Both printed the same usage with `doctor`, `init`, `scan`, `plan`, `build`, and
`report`.

### Test suite

Command:

```text
<fresh-venv>\Scripts\python.exe -m pytest -q
```

Exact result:

```text
........................................................................ [ 23%]
........................................................................ [ 47%]
........................................................................ [ 70%]
........................................................................ [ 94%]
..................
============================== warnings summary ===============================
<fresh-venv>\Lib\site-packages\discord\player.py:30
  ... DeprecationWarning: 'audioop' is deprecated and slated for removal in Python 3.13
    import audioop

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
306 passed, 1 warning in 21.90s
```

The single warning comes from the pre-existing `discord.py` dependency, not from
`meru/`.

From the repository's development `.venv` (where the console script is not
installed), the console-script test is skipped by design:

```text
305 passed, 1 skipped, 1 warning
```

### Diagnostic command

```text
<fresh-venv>\Scripts\meru.exe doctor --json
```

Result: exit 0. Reported Meru `0.1.0`, Python `3.11.15`, OS `Windows`, Git repo,
detected pytest verification, and both provider CLIs. `usable_agents` contained
`copilot` and `opencode`. `doctor` works without a provider.

### Real end-to-end workflow

Disposable Git repository:
`%TEMP%\meru-final-e2e-20261203-000805`.

Command:

```text
meru --root <temp-repo> build "Create a file hello.py that prints hello from Meru. Keep it minimal." --yes --agent opencode --timeout 300
```

Observed result:

| Field | Value |
|---|---|
| Run ID | `20261202-170806-e2b334` |
| Status | `SUCCESS` |
| Duration | 34.72s |
| Execution mode | isolated Git worktree |
| Files changed | `hello.py` |
| Verification available | `true` |
| Verification ok | `true` |
| Retries used | `0/2` |
| Original checkout modified | no |
| Worktree branch | `meru/run-20261202-170806-e2b334` |
| Worktree changes | uncommitted (as documented) |

The worktree contained `hello.py`:

```python
print("hello from Meru")
```

The report was written to `<temp-repo>/.meru/last_report.md` and
`<temp-repo>/.meru/last_report.json`.

## Alpha stabilization re-validation (Windows, 2026-12-10)

This section records the local verification of the interactive launcher and the
live 1-line status. It is a **local Windows run only**; no CI run and no macOS
run were performed for these changes.

Environment: repository development `.venv` on Windows 10.0.26300,
Python 3.11.15, pytest 9.1.1.

Full suite:

```text
........................................................................ [ 76%]
........................................................................ [ 95%]
................                                                         [100%]
============================== warnings summary ===============================
.venv\Lib\site-packages\discord\player.py:30
  ... DeprecationWarning: 'audioop' is deprecated and slated for removal in Python 3.13
    import audioop

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
376 passed, 1 warning in 27.52s
```

Split: 257 application tests + 119 orchestrator tests. The single warning is the
pre-existing `discord.py` `audioop` deprecation.

Subcommand exit codes re-checked after the parser change (`required=False`):

```text
python -m meru --help          -> exit 0
python -m meru                 -> exit 0 (non-TTY prints help, no loop)
python -m meru doctor          -> exit 0
python -m meru doctor --json   -> exit 0
python -m meru scan --json     -> exit 0
python -m meru plan "..." --json -> exit 0
python -m meru report --json   -> exit 0
```

Launcher screen rendered from a UTF-8 stream (verbatim excerpt):

```text
██      ██  ██████████  ████████    ██      ██
████  ████  ██          ██      ██  ██      ██
██  ██  ██  ████████    ████████    ██      ██
██      ██  ██          ██    ██    ██      ██
██      ██  ██████████  ██      ██    ██████

Meru 0.1.0 · local coding-agent orchestrator
# repo    · alpha/friend-testing-2026-12-03
# agent  ...

┃ Mode    plan
┃ Agent   opencode
┃ Verify  auto-detect

/agent /mode /doctor /scan /report /help /exit
```

New orchestrator test coverage:

- Launcher: slash-command classification, agent/mode switching, unknown
  command, EOF exit, non-TTY fallback to `--help`, ASCII banner, cp1252
  degradation, and that `build` dispatch never auto-approves.
- Live line: `format_clock` `[MM:SS]`, truncation width/ellipsis, in-place `\r`
  redraw, no ANSI when colour is disabled or `NO_COLOR` is set, non-TTY dedupe,
  and activity parsing for OpenCode JSON plus plain-text fallback.

The interactive TTY loop itself is exercised through injected fake streams; a
human-driven TTY session is still a manual step.

### Previous stabilization pass (Windows, 2026-12-07)

This section records the additional local verification performed after the
streaming executor, CLI presentation, structured events, rate-limit handling, and
content-based secret scanning were added. It is a **local Windows run only**; no
new CI run and no macOS run were performed for these changes.

Environment: repository development `.venv` on Windows 10.0.26300,
Python 3.11.15, pytest 9.1.1.

Full suite:

```text
........................................................................ [ 21%]
........................................................................ [ 43%]
........................................................................ [ 65%]
........................................................................ [ 87%]
...........................................                              [100%]
============================== warnings summary ===============================
.venv\Lib\site-packages\discord\player.py:30
  ... DeprecationWarning: 'audioop' is deprecated and slated for removal in Python 3.13
    import audioop

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
331 passed, 1 warning in 56.75s
```

Split: 257 application tests + 74 orchestrator tests (49 original + 25 new). The
single warning is the pre-existing `discord.py` `audioop` deprecation.

CLI entry points observed (both exit 0):

```text
.venv\Scripts\python.exe -m meru --help   -> exit 0
.venv\Scripts\python.exe -m meru doctor   -> exit 0
```

`meru build "..." --dry-run` also produced a plan without writing source or
executing an agent. The console-script form `meru ...` was not re-run in this
session because the console script is installed by the editable install rather
than by the development `.venv` state used here.

New orchestrator test coverage added in this batch:

- Streaming subprocess: concurrent stdout/stderr drain, timeout with partial
  output, output cap, stdin delivery, cleanup, callback-exception isolation.
- CLI rendering: non-TTY and `NO_COLOR` emit no ANSI, forced colour emits ANSI,
  ASCII fallback, elapsed formatting, non-TTY live-status lines, verbose agent
  output on stderr, summary labels for verified/unverified results.
- Events and rate limits: stage/task events emitted, callback exceptions do not
  break a run, HTTP 429/quota is classified `rate_limited` and not retried.
- Secret scanning: high-confidence token families detected, ordinary code not
  flagged, secret-bearing files excluded from context with path + category only,
  report JSON structurally redacted.

These results are unit/integration tests with fake agents. They do **not**
constitute a new real-provider E2E run on either platform.

## macOS validation (executed through CI)

macOS was not available locally; validation ran on GitHub Actions.

Workflow run:

- URL: <https://github.com/danishshxx/Meru.AI/actions/runs/47153871129>
- Branch: `alpha/friend-testing-2026-12-03`
- Commit: `8549c23`
- Result: **success**

Per-job results:

| Job | Result | Tests |
|---|---|---|
| `macos-latest / Python 3.11` | success | `306 passed, 1 warning in 5.65s` |
| `macos-latest / Python 3.12` | success | `306 passed, 1 warning in 5.22s` |
| `windows-latest / Python 3.11` | success | `306 passed, 1 warning in 29.26s` |
| `windows-latest / Python 3.12` | success | `306 passed, 1 warning in 29.66s` |

Each macOS job completed:

1. `python -m pip install -e ".[dev]"`
2. `meru --help`
3. `python -m meru --help`
4. `python -m pytest -q`
5. `meru doctor --json`

The first CI run (commit `6728f63`) failed on both operating systems because Git
tracked `app/services/wallet_Service.py` while imports used lowercase
`wallet_service`. The file was renamed to `wallet_service.py` in commit
`8549c23`, and the rerun passed on all four jobs.

macOS provider authentication and a real agent E2E were **not** run in CI. Those
remain manual alpha-testing steps.

## CI workflow

`.github/workflows/ci.yml` runs a matrix of:

- `windows-latest`, Python 3.11
- `windows-latest`, Python 3.12
- `macos-latest`, Python 3.11
- `macos-latest`, Python 3.12

Each job installs the editable package with the `dev` extra and runs the full
test suite. The workflow does not require provider credentials; real provider
runs are a manual tester step.

## Platform-sensitive behavior reviewed

| Area | Handling |
|---|---|
| Executable lookup | `shutil.which` resolves Windows `.cmd`/`.exe` and macOS binaries |
| Prompt delivery | stdin, avoiding Windows npm `.cmd` multi-line truncation |
| Shell invocation | none; `shell=False` with argument arrays |
| Python interpreter for verification | repo `.venv`/`venv` (Windows `Scripts`, POSIX `bin`), then `sys.executable` fallback |
| Paths | `pathlib.Path`, `.resolve()`, explicit workspace containment |
| Temp directories | `tempfile`, worktrees under the system temp directory |
| Process termination | timeout + `kill`, new process group/session where supported |
| Subprocess streaming | reader thread per pipe + queue; main thread enforces timeout |
| Environment | filtered allow-list; secret-looking variables removed |
| Encoding | explicit UTF-8 with replacement for captured output |
| Terminal output | ANSI only on TTY, `NO_COLOR` respected, ASCII fallback, non-TTY line mode |
| Git worktrees | platform-independent `git worktree` argument arrays |
| Symlinks | not followed during scans/snapshots |

## Known platform-specific issues

1. **macOS provider E2E was not run in CI.** Install, CLI, tests, and doctor are
   validated on macOS; a real authenticated agent run is still a manual alpha
   step.
2. **Windows npm shims** truncate multi-line argv values; Meru avoids this by
   sending prompts over stdin. This was verified on Windows only.
3. **Copilot auth status** cannot be detected safely; `doctor` reports
   `unknown` and a real run is required.
4. **Verification interpreter** now falls back to the running Python instead of a
   bare `python`, fixing macOS setups where only `python3` is on PATH.
5. **No OS sandbox.** This is platform-independent: Windows and macOS agent
   processes retain host authority.

## Remaining limitations

- No macOS provider E2E yet (CI validates install/CLI/tests/doctor only).
- The 2026-12-07 streaming/UI/secret-scan verification was Windows-local only; it
  has not been executed on macOS.
- No OS-level sandbox or network isolation.
- No adapters for providers other than OpenCode and GitHub Copilot CLI.
- Verification depends on the target repository having a runnable test command
  or an explicit `verification_commands` entry.
- Worktrees are not merged or deleted automatically.
- Secret protection is best-effort: filename policy plus high-confidence content
  regex. It is not a secret manager and does not guarantee detection.
