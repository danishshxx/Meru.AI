# Cross-Platform Validation

This document records what was **actually executed** and what is still pending.
It is deliberately conservative: an item is not marked validated because the code
looks portable.

## Summary

| Area | Windows | macOS |
|---|---|---|
| Clean venv + `pip install -e ".[dev]"` | Validated locally | Pending CI |
| Full pytest suite | Validated locally | Pending CI |
| `meru --help` | Validated locally | Pending CI |
| `python -m meru --help` | Validated locally | Pending CI |
| `meru doctor` | Validated locally | Pending CI |
| Real provider E2E (`opencode`) | Validated locally | Pending CI |
| CI job defined | Yes | Yes |

**macOS must not be described as fully validated until a real macOS GitHub
Actions run succeeds.** The workflow is configured but has not been run in this
environment.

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

## macOS validation (pending)

Not executed locally. The implementation environment is Windows only.

The CI workflow `.github/workflows/ci.yml` defines `macos-latest` jobs with Python
3.11 and 3.12 that run:

1. `python -m pip install -e ".[dev]"`
2. `meru --help`
3. `python -m meru --help`
4. `python -m pytest -q`
5. `meru doctor --json`

Until that workflow runs successfully on GitHub Actions, macOS status is
**pending verification**, not validated.

Status as of 2026-12-03:

- The workflow file exists only in the uncommitted working tree.
- Remote `main` is still at `ba4d9e9`, so no workflow run for this configuration
  can exist yet.
- GitHub CLI (`gh`) is not installed in this environment, and pushing is outside
  this task's approval.
- Workflow page to check after pushing:
  <https://github.com/danishshxx/Meru.AI/actions/workflows/ci.yml>

The first real macOS result must be recorded here before macOS is called
validated.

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
| Environment | filtered allow-list; secret-looking variables removed |
| Encoding | explicit UTF-8 with replacement for captured output |
| Git worktrees | platform-independent `git worktree` argument arrays |
| Symlinks | not followed during scans/snapshots |

## Known platform-specific issues

1. **macOS is unverified at runtime.** CI must pass before claiming support.
2. **Windows npm shims** truncate multi-line argv values; Meru avoids this by
   sending prompts over stdin. This was verified on Windows only.
3. **Copilot auth status** cannot be detected safely; `doctor` reports
   `unknown` and a real run is required.
4. **Verification interpreter** now falls back to the running Python instead of a
   bare `python`, fixing macOS setups where only `python3` is on PATH.
5. **No OS sandbox.** This is platform-independent: Windows and macOS agent
   processes retain host authority.

## Remaining limitations

- No macOS runtime validation yet.
- No OS-level sandbox or network isolation.
- No adapters for providers other than OpenCode and GitHub Copilot CLI.
- Verification depends on the target repository having a runnable test command
  or an explicit `verification_commands` entry.
- Worktrees are not merged or deleted automatically.
- Secret redaction is best-effort and filename-based detection is not exhaustive.
