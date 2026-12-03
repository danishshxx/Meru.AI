# POC Results

Date: 2026-12-01 (local machine time)
Scope: local-first coding-agent orchestrator in the `meru/` package.

## Environment

| Item | Value |
|---|---|
| OS | Windows 10.0.26300 |
| Python | 3.11.15 (repository `.venv`) |
| Git | 2.51.2 |
| OpenCode CLI | `opencode v2.3.0`, auth configured |
| GitHub Copilot CLI | `1.0.108` (CLI-reported), auth not inspected; confirmed by real runs |
| Existing app tests before this work | 257 passed |

## Implemented

- `meru/` package with `doctor`, `init`, `scan`, `plan`, `build`, and `report`.
- Provider-agnostic adapter registry with verified adapters only:
  - OpenCode (`opencode.py`)
  - GitHub Copilot CLI (`copilot.py`)
- Real subprocess execution with filtered environment, timeouts, output limits,
  stdin prompts, and captured results.
- Deterministic planner with explicit “no AI planning model was invoked” labeling.
- Bounded repository scanner and context builder with secret/binary exclusion.
- Verification detection (configured commands, Python pytest, Node `npm test`)
  and verification from actual exit codes.
- Retry policy capped at two retries after the initial attempt, feeding real
  failure output into the next prompt.
- Isolated Git worktree execution by default; dirty in-place runs blocked unless
  `--allow-dirty`.
- Markdown and JSON reports under `.meru/`, with `.meru` filtered out of
  `files_changed`.
- 43 new orchestrator tests.

## Real end-to-end run

Command (against a disposable Git repo):

```text
python -m meru --root <temp-repo> build "Create a file hello.py that prints hello world. Keep it minimal." --yes --agent opencode --timeout 300
```

Observed result:

```text
Run status: SUCCESS
Run ID: 20261201-080015-260411
Duration: 19.00s
Worktree: <system-temp>\meru-worktrees\meru-e2e3-...\20261201-080015-260411
Report: <temp-repo>\.meru\last_report.md
```

Report facts (from `report.json`):

| Field | Value |
|---|---|
| `status` | `success` |
| `files_changed` | `["hello.py"]` |
| attempt `files_changed` | `["hello.py"]` |
| attempt `git_after.changed_files` | `["hello.py"]` |
| verification | `ok: true`, configured command exit 0 |
| retries used | 0 |
| agent result | `ok: true`, exit 0 |
| agent-reported usage | input 1767, output 95, reasoning 138, cost 0.0, tool calls `{write: 1}` |

No `.meru` state path appeared in changed-file lists.

## Security behavior verified

Both adapters were probed with adversarial prompts in disposable workspaces.

| Check | OpenCode | Copilot |
|---|---|---|
| Normal file create/edit | allowed (created `app.py`) | allowed (created `app.py`) |
| Read `.env` contents | denied (`read` permission rejected; `glob`/`grep` also denied) | denied (policy response; secret read rules configured) |
| Shell command execution | denied (no shell tool available) | denied (“shell execution is denied by policy”) |
| Write outside workspace (`../`) | denied (`external_directory`) | denied (external path write rejected) |
| Web / external directory tools | denied by temporary agent rules | URL rules denied; temp dir disallowed |
| Config actually applied | requires `--standalone` (see below) | rules passed as explicit CLI flags |

## Problems found and fixed during the POC

1. **OpenCode ignored `OPENCODE_CONFIG` under `opencode run`.**
   The CLI connected to an already-running background server that had been
   started without Meru's temporary config. Fix: invoke with `--standalone`, which
   starts a private server and loads the config. Verified via
   `opencode --standalone debug config` showing Meru's `agents` document.

2. **OpenCode top-level permission denies were overridden by default rules.**
   OpenCode appends built-in/global rules after lower-priority config. Fix: define
   a custom `meru` agent and put denies in its agent-level `permissions`, which are
   appended last. Also denied `glob`/`grep`, because they could read `.env`
   contents even when `read` was denied.

3. **Windows npm `.cmd` shims truncated multi-line prompts.**
   The first E2E run with the new adapter received no task text; direct probing
   showed the `.cmd` shim truncated the multi-line argv, while the real `.exe`
   worked. Fix: send prompts over stdin. Verified with both OpenCode and Copilot.

4. **Meru state files appeared in per-attempt Git changes.**
   Fix: filter the state directory (`.meru`) from attempt and final change lists;
   added assertions to the orchestrator tests.

## Test results

Command:

```text
.\.venv\Scripts\python.exe -m pytest -q
```

Exact final output:

```text
........................................................................ [ 24%]
........................................................................ [ 48%]
........................................................................ [ 72%]
........................................................................ [ 96%]
............                                                             [100%]
============================== warnings summary ===============================
.venv\Lib\site-packages\discord\player.py:30
  .venv\Lib\site-packages\discord\player.py:30: DeprecationWarning: 'audioop' is deprecated and slated for removal in Python 3.13
    import audioop

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
300 passed, 1 warning in 26.64s
```

- Baseline before this work: 257 passed.
- New orchestrator tests: 43 passed.
- The single warning comes from the pre-existing Discord dependency, not from
  `meru/`.

## Explicitly not done / limitations

- **No AI planner.** Planning is deterministic. No cloud planning model was
  called, and reports say so.
- **No adapters for unverified CLIs.** Other installed CLIs are detected but
  reported as unsupported.
- **No OS sandbox.** Agent processes retain host authority; controls are
  adapter-level and procedural. See `docs/SECURITY.md`.
- **No dependency installation.** Verification does not install packages.
- **No automatic worktree cleanup or merge.** A human reviews the branch.
- **Copilot auth was confirmed by real runs, not by inspecting credentials.**
- **OpenCode search tools are disabled** to prevent secret leakage, which limits
  repository exploration.
- **Network isolation is not enforced at the OS level.**
- **Prompt injection remains possible**; upstream agents are told to treat
  repository content as data and tool permissions are restricted.

## Reproduce

```powershell
# from the repository root
.\.venv\Scripts\python.exe -m pytest -q

# inspect the local environment
$env:PYTHONPATH = (Get-Location)
.\.venv\Scripts\python.exe -m meru --root . doctor

# plan only (no execution)
.\.venv\Scripts\python.exe -m meru --root . plan "Describe the change"

# real run against a disposable repo (approval required unless --yes)
.\.venv\Scripts\python.exe -m meru --root <temp-repo> build "Create hello.py" --agent opencode
```
