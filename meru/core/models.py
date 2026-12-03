"""Serializable data models shared across Meru's components."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Optional


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if hasattr(value, "to_dict"):
        return value.to_dict()
    return value


class ModelMixin:
    def to_dict(self) -> dict[str, Any]:
        return _jsonable(asdict(self))  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Agents
# ---------------------------------------------------------------------------


@dataclass
class AgentCapabilities(ModelMixin):
    non_interactive: bool = False
    text_output: bool = False
    json_output: bool = False
    file_editing: bool = False
    working_directory: bool = False
    permission_control: bool = False
    exit_codes: bool = False
    session_continuation: bool = False
    auth_check: bool = False
    notes: str = ""

    @property
    def executable(self) -> bool:
        return self.non_interactive and self.file_editing and self.exit_codes


@dataclass
class AgentInfo(ModelMixin):
    name: str
    executable: str | None = None
    installed: bool = False
    version: str = ""
    auth_status: str = "unknown"  # configured | not_configured | unknown | not_checked
    capabilities: AgentCapabilities = field(default_factory=AgentCapabilities)
    adapter_available: bool = False
    notes: str = ""

    @property
    def usable(self) -> bool:
        return (
            self.installed
            and self.adapter_available
            and self.capabilities.non_interactive
            and self.auth_status != "not_configured"
        )

    def auth_label(self) -> str:
        return {
            "configured": "configured",
            "not_configured": "not configured",
            "unknown": "unknown (not inspected)",
            "not_checked": "not checked",
        }.get(self.auth_status, self.auth_status)


@dataclass
class AgentExecutionResult(ModelMixin):
    agent: str
    ok: bool
    exit_code: Optional[int]
    stdout: str = ""
    stderr: str = ""
    duration_seconds: float = 0.0
    timed_out: bool = False
    error: str = ""
    final_output: str = ""
    usage: Optional[dict[str, Any]] = None
    command_display: str = ""
    policy_notes: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Workspace scanning / context
# ---------------------------------------------------------------------------


@dataclass
class RepoFile(ModelMixin):
    path: str
    size: int
    kind: str = "other"  # source|test|manifest|doc|config|other
    language: str = ""
    binary: bool = False


@dataclass
class ScanResult(ModelMixin):
    root: str
    generated_at: str
    files: list[RepoFile] = field(default_factory=list)
    languages: dict[str, int] = field(default_factory=dict)
    manifests: list[str] = field(default_factory=list)
    tests: list[str] = field(default_factory=list)
    docs: list[str] = field(default_factory=list)
    source_files: list[str] = field(default_factory=list)
    git: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    excluded_count: int = 0
    truncated: bool = False


@dataclass
class ContextBundle(ModelMixin):
    request: str
    text: str
    files: list[str] = field(default_factory=list)
    total_chars: int = 0
    truncated: bool = False
    notes: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Planning
# ---------------------------------------------------------------------------


@dataclass
class Task(ModelMixin):
    task_id: str
    description: str
    objective: str
    relevant_files: list[str] = field(default_factory=list)
    dependencies: list[str] = field(default_factory=list)
    expected_modifications: list[str] = field(default_factory=list)
    verification_criteria: list[str] = field(default_factory=list)
    risk_level: str = "medium"  # low|medium|high


@dataclass
class Plan(ModelMixin):
    request: str
    planner_mode: str
    repo_root: str
    generated_at: str
    tasks: list[Task] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Execution / verification
# ---------------------------------------------------------------------------


@dataclass
class CommandResult(ModelMixin):
    argv: list[str]
    cwd: str
    exit_code: Optional[int]
    stdout: str = ""
    stderr: str = ""
    duration_seconds: float = 0.0
    timed_out: bool = False
    error: str = ""
    truncated: bool = False
    command_display: str = ""


@dataclass
class VerificationCommand(ModelMixin):
    argv: list[str]
    description: str
    source: str = "detected"


@dataclass
class VerificationResult(ModelMixin):
    ok: bool
    available: bool
    commands: list[CommandResult] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass
class GitSnapshot(ModelMixin):
    is_repo: bool = False
    branch: str = ""
    commit: str = ""
    dirty: bool = False
    status_entries: list[str] = field(default_factory=list)
    changed_files: list[str] = field(default_factory=list)
    diff_stat: str = ""
    error: str = ""


@dataclass
class AttemptRecord(ModelMixin):
    number: int
    started_at: str
    duration_seconds: float
    agent_result: Optional[AgentExecutionResult] = None
    verification: Optional[VerificationResult] = None
    failure_kind: str = ""
    failure_summary: str = ""
    prompt_path: str = ""
    files_changed: list[str] = field(default_factory=list)
    git_after: Optional[GitSnapshot] = None


@dataclass
class TaskRun(ModelMixin):
    task: Task
    status: str = "pending"  # success|success_unverified|failed|skipped
    attempts: list[AttemptRecord] = field(default_factory=list)
    failure_summary: str = ""


@dataclass
class RunReport(ModelMixin):
    run_id: str
    request: str
    status: str  # success|success_unverified|failed|aborted|blocked
    started_at: str
    finished_at: str
    duration_seconds: float
    repo_root: str
    workspace_root: str
    state_dir: str
    agent: Optional[AgentInfo] = None
    plan: Optional[Plan] = None
    task_runs: list[TaskRun] = field(default_factory=list)
    git_before: Optional[GitSnapshot] = None
    git_after: Optional[GitSnapshot] = None
    files_changed: list[str] = field(default_factory=list)
    verification: Optional[VerificationResult] = None
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    manual_work: list[str] = field(default_factory=list)
    worktree: Optional[dict[str, Any]] = None
    environment: dict[str, Any] = field(default_factory=dict)
    retries_used: int = 0
    notes: list[str] = field(default_factory=list)


@dataclass
class ApprovalRequest(ModelMixin):
    request: str
    plan: Plan
    agent: AgentInfo
    workspace_root: str
    verification_commands: list[VerificationCommand] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    worktree: Optional[dict[str, Any]] = None
