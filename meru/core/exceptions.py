"""Typed exceptions used by the orchestrator."""

from __future__ import annotations


class MeruError(Exception):
    """Base class for expected, user-facing Meru failures."""


class ConfigError(MeruError):
    """Configuration is invalid or unsafe."""


class WorkspaceError(MeruError):
    """The target workspace is missing, invalid or not usable."""


class PathTraversalError(WorkspaceError):
    """A path resolved outside the approved workspace."""


class SecretFileError(WorkspaceError):
    """An operation attempted to read or modify a protected secret file."""


class AgentError(MeruError):
    """Base class for agent discovery/execution failures."""


class AgentNotFoundError(AgentError):
    """No compatible, installed coding agent is available."""


class UnsupportedAgentError(AgentError):
    """The requested agent is installed but has no verified adapter."""


class AgentExecutionError(AgentError):
    """The coding agent process failed."""


class ApprovalRequiredError(MeruError):
    """Execution requires explicit approval that was not granted."""


class PlanValidationError(MeruError):
    """A plan is structurally invalid or exceeds safety limits."""


class VerificationError(MeruError):
    """Verification could not be executed safely."""


class BudgetExceededError(MeruError):
    """A configured task/attempt/time limit was exceeded."""
