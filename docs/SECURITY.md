# Security Model and Limitations

Meru coordinates external coding-agent CLIs that already run with the host
user's authority. Meru reduces risk with workspace boundaries, adapter-level
permission rules, explicit approval, filtered environments, timeouts, output
limits, and Git inspection. It is **not** an operating-system sandbox.

## Threat model

Meru assumes:

- The repository may contain hostile instructions (prompt injection).
- The repository may contain secrets that must not reach the agent.
- An agent CLI or model may behave unexpectedly, including trying to escape the
  workspace, run shell commands, or read credentials.
- Verification commands and `.meru/config.json` are trusted operator input.
- The user reviews the plan and report.

Out of scope: a compromised agent binary that exploits the host OS, kernel, or
its own privileged helpers; full network isolation; multi-tenant isolation.

## Workspace boundary

- All Meru-internal path handling goes through `workspace/protection.py`.
- `Workspace.resolve()` canonicalizes paths and raises `PathTraversalError` when
  a resolved path is outside the approved root.
- Scanning excludes heavy/generated directories such as `.git`, `.venv`,
  `node_modules`, build outputs, and `.meru`.
- Symlinks are not followed during metadata snapshots or repository walking.
- Git worktrees are created under the system temp directory from `HEAD`; the
  original dirty checkout is not copied.
- After execution, changed paths are checked for `..` escapes and for
  modifications to protected secret files.

## Secret handling

- Secret files are never included in the repository context sent to an agent.
- Filename-based detection is conservative: `.env*` (except examples), keys,
  certificates, credential stores, SSH/GPG/AWS/Kube directories, and common
  token files.
- Before a file excerpt is added to agent context, Meru also scans eligible text
  content with high-confidence regex patterns (OpenAI/Anthropic keys, GitHub
  tokens, AWS access keys, Google/Slack/Stripe tokens, private-key headers, and
  explicit credential assignments). A detected file is excluded and reported by
  path plus category only; the matched value is never logged.
- High-confidence content scanning reduces but does not eliminate leak risk.
  Regex detection is best-effort and may miss unusual formats or secrets split
  across files.
- Secret files are included in metadata snapshots so Meru can detect an attempt
  to modify or delete them. Their contents are never opened by Meru.
- If a protected secret file is modified or removed, the run is marked `failed`
  with a policy-violation error.
- Child processes receive a filtered environment. Variables matching token,
  password, secret, private-key, and common provider API-key patterns are
  removed, including overrides.
- Reports and captured output pass through pattern-based redaction. Report JSON
  is redacted structurally; Markdown is redacted as a whole. Redaction is
  best-effort and cannot recognize every secret format.
- Meru never reads `.env` files or credential stores for configuration.

## Subprocess execution

- Commands are passed as argument arrays with `shell=False`.
- Every child has an explicit working directory, timeout, captured stdout and
  stderr, and a maximum output size.
- Stdout and stderr are drained concurrently by reader threads and a thread-safe
  queue, so chatty agents cannot deadlock on a full pipe. Streaming callbacks
  receive redacted chunks for verbose mode.
- Prompts are delivered over stdin, not embedded in argv, avoiding shell parsing,
  Windows `.cmd` multi-line truncation, and command-line length limits.
- Processes are terminated on timeout (including the process group on POSIX), and
  Meru records the timeout as a failure.
- Verification commands come from Meru configuration or detection; they are not
  derived from repository text.
- Provider rate-limit indicators (HTTP 429, quota exceeded, too many requests)
  are reported as warnings and are deliberately not retried automatically.

## Approval and Git safety

- `meru build` prints the agent, workspace, worktree, tasks, verification
  commands, and warnings, then requires an interactive `yes` unless `--yes` is
  used.
- Default execution uses an isolated Git worktree.
- In-place execution is refused when the checkout is dirty unless
  `--allow-dirty` is explicit.
- Meru reports the worktree branch and path; it does not merge or delete the
  worktree automatically.
- Git changes are inspected before and after each attempt. `.meru` state paths
  are filtered so Meru's own bookkeeping is never reported as agent work.

## Adapter-level controls

### OpenCode (`opencode v2.3.0`)

Meru writes a temporary `OPENCODE_CONFIG` defining a custom primary agent named
`meru` and invokes:

```text
opencode run --standalone --agent meru --format json
```

`--standalone` is required. Without it, `opencode run` connects to an existing
background server that ignores the per-invocation `OPENCODE_CONFIG`; this was
verified during the POC. OpenCode appends agent-level permission rules last, so
the custom agent's denies win over built-in/global rules.

The `meru` agent denies:

- `read`/`edit` of secret filename globs;
- `glob` and `grep` entirely (they can expose secret file contents even when
  `read` is denied);
- `webfetch`, `websearch`, `external_directory`, `subagent`, `skill`,
  `question`, and Code Mode `execute`;
- `shell`, unless the operator explicitly enables `allow_agent_shell`.

`--auto` is added only when shell is explicitly enabled. Verified behavior:
shell execution denied, `../` writes denied, secret reads denied, normal
workspace writes and reads allowed.

### GitHub Copilot CLI (`1.0.108`)

Meru runs Copilot non-interactively with the prompt on stdin and passes explicit
tool rules:

- allow `read` and `write`;
- deny `shell` (unless explicitly enabled), `url(*)`, secret read/write globs;
- `--disallow-temp-dir` so the system temp directory is not implicitly allowed;
- `--disable-builtin-mcps` to remove built-in GitHub MCP tools;
- `--no-custom-instructions` to ignore repository instruction files.

Meru deliberately does **not** pass `--trust-folder`, so a `-p` run in an
untrusted folder skips workspace MCP servers and repository hooks. Copilot's
documented tool-rule semantics give `--deny-tool` precedence over allow rules.

Verified behavior: normal file creation/editing allowed; shell denied; external
`../` write denied; secret reads denied by policy/prompt.

## Known limitations

1. **No OS sandbox.** Agent processes retain the host user's filesystem, process,
   and network authority. Adapter permissions constrain normal tool use, not a
   malicious binary.
2. **OpenCode shared-server pitfall.** The adapter must keep `--standalone`;
   removing it silently weakens permissions.
3. **OpenCode search is disabled.** Denying `glob`/`grep` is intentional to stop
   secret leakage, but it reduces the agent's ability to explore large repos.
   Meru supplies bounded context instead.
4. **Copilot telemetry.** `--disable-client-telemetry` disables client-owned
   telemetry; server-side telemetry or OpenTelemetry configuration may still
   apply outside Meru's control.
5. **Content secret detection is best-effort.** Meru now scans eligible text
   excerpts with high-confidence regex patterns, but an unusually formatted
   secret, an unsupported provider format, or a secret in a binary file may still
   be missed. This is not a secret manager and not a guarantee.
6. **Prompt injection is mitigated, not eliminated.** Agents are told to treat
   repository content as untrusted data, and permissions restrict tools, but a
   model can still be influenced by hostile content.
7. **Redaction is best-effort.** Reports can contain model output, tool output,
   and diffs. Review reports before sharing them.
8. **Verification commands are trusted input.** They execute with host authority.
   Protect `.meru/config.json` like a build script.
9. **Network is not blocked at the OS level.** Web tools are denied, but a user
   who enables agent shell access grants the agent shell/network authority.
10. **Worktrees persist.** Meru does not garbage-collect worktrees or branches.
11. **Agent CLIs keep their own logs/sessions.** Meru cannot guarantee deletion
    of data stored by the external CLI (for example, session history).
12. **Windows npm shims.** Prompts over stdin work around `.cmd` argument
    truncation; this behavior was verified on the local Windows installation.

## Recommended operation

- Keep the default `use_worktree=true` and `allow_agent_shell=false`.
- Review the plan and approval summary before typing `yes`.
- Keep secrets outside the repository or in names Meru recognizes.
- Use `--agent` explicitly when multiple CLIs are installed.
- Treat every report and worktree as untrusted until reviewed.
- Run agents under a dedicated OS account or VM when working with sensitive
  code.
