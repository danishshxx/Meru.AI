"""Architecture firewall loaded from ``.meru/policy.toml``.

The policy file is optional.  When it is absent every check is a no-op so
existing repositories keep working unchanged.  When present it is validated
strictly (malformed TOML or wrong types raise :class:`ConfigError`) and
evaluated against the changed files and diff of the active workspace after
each agent attempt.

Only the Python standard library is used (``tomllib`` and ``ast``).
"""

from __future__ import annotations

import ast
import fnmatch
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from typing import Any, Optional

from meru.core.exceptions import ConfigError

_ALLOWED_KEYS = {
    "frozen_paths",
    "max_files_changed",
    "max_diff_lines",
    "forbid_imports",
    "forbid_cross_imports",
}


def _normalise_path(value: str) -> str:
    text = value.strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    return text.strip("/")


@dataclass
class PolicyConfig:
    """Validated architecture firewall rules (empty by default)."""

    frozen_paths: list[str] = field(default_factory=list)
    max_files_changed: Optional[int] = None
    max_diff_lines: Optional[int] = None
    forbid_imports: list[str] = field(default_factory=list)
    forbid_cross_imports: list[list[str]] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not (
            self.frozen_paths
            or self.max_files_changed is not None
            or self.max_diff_lines is not None
            or self.forbid_imports
            or self.forbid_cross_imports
        )


@dataclass
class PolicyResult:
    passed: bool = True
    violations: list[str] = field(default_factory=list)


def _ensure_str_list(value: Any, name: str) -> list[str]:
    if not isinstance(value, list):
        raise ConfigError(f"policy.toml: {name} must be a list of strings")
    result: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ConfigError(f"policy.toml: {name} entries must be non-empty strings")
        result.append(item.strip())
    return result


def _ensure_positive_optional_int(value: Any, name: str) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"policy.toml: {name} must be a positive integer")
    if value <= 0:
        raise ConfigError(f"policy.toml: {name} must be greater than 0")
    return value


def parse_policy(data: Any) -> PolicyConfig:
    """Validate a decoded TOML mapping and return a PolicyConfig."""
    if not isinstance(data, dict):
        raise ConfigError("policy.toml must contain a TOML table")
    unknown = sorted(set(data) - _ALLOWED_KEYS)
    if unknown:
        raise ConfigError(f"policy.toml: unknown key(s): {', '.join(unknown)}")

    frozen_raw = _ensure_str_list(data.get("frozen_paths", []), "frozen_paths")
    frozen = []
    for item in frozen_raw:
        normalised = _normalise_path(item)
        if not normalised:
            raise ConfigError("policy.toml: frozen_paths entries must not be empty")
        frozen.append(normalised)

    max_files = _ensure_positive_optional_int(
        data.get("max_files_changed"), "max_files_changed"
    )
    max_lines = _ensure_positive_optional_int(data.get("max_diff_lines"), "max_diff_lines")

    forbid_imports = _ensure_str_list(data.get("forbid_imports", []), "forbid_imports")

    raw_cross = data.get("forbid_cross_imports", [])
    if not isinstance(raw_cross, list):
        raise ConfigError(
            "policy.toml: forbid_cross_imports must be a list of [source_prefix, forbidden_module] pairs"
        )
    cross: list[list[str]] = []
    for entry in raw_cross:
        if (
            not isinstance(entry, list)
            or len(entry) != 2
            or not all(isinstance(part, str) and part.strip() for part in entry)
        ):
            raise ConfigError(
                "policy.toml: forbid_cross_imports entries must be [source_prefix, forbidden_module] string pairs"
            )
        source_prefix = _normalise_path(entry[0])
        if not source_prefix:
            raise ConfigError("policy.toml: forbid_cross_imports source prefix must not be empty")
        cross.append([source_prefix, entry[1].strip()])

    return PolicyConfig(
        frozen_paths=frozen,
        max_files_changed=max_files,
        max_diff_lines=max_lines,
        forbid_imports=forbid_imports,
        forbid_cross_imports=cross,
    )


def _import_tomllib():
    """Import ``tomllib`` lazily so Python 3.10 can run without a policy file."""
    try:
        import tomllib  # type: ignore[import-not-found]
    except (ModuleNotFoundError, ImportError) as exc:
        raise ConfigError(
            "policy.toml requires Python 3.11+ (stdlib tomllib)"
        ) from exc
    return tomllib


def load_policy(root: Path) -> PolicyConfig:
    """Load ``<root>/.meru/policy.toml`` or return an empty no-op policy."""
    policy_path = Path(root) / ".meru" / "policy.toml"
    try:
        exists = policy_path.is_file()
    except OSError as exc:
        raise ConfigError(f"Cannot read {policy_path}: {exc}") from exc
    if not exists:
        return PolicyConfig()
    tomllib = _import_tomllib()
    try:
        text = policy_path.read_text(encoding="utf-8-sig")
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        raise ConfigError(f"Cannot read {policy_path}: {exc}") from exc
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"Invalid policy.toml at {policy_path}: {exc}") from exc
    return parse_policy(data)


# ---------------------------------------------------------------------------
# Evaluation
# ---------------------------------------------------------------------------


def _norm_rel(path: str) -> str:
    text = str(path).replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    return text.strip("/")


def _matches_prefix(path: str, prefix: str) -> bool:
    if not prefix:
        return False
    if any(char in prefix for char in "*?["):
        return fnmatch.fnmatchcase(path, prefix) or fnmatch.fnmatchcase(
            path, prefix + "/*"
        )
    return path == prefix or path.startswith(prefix + "/")


def _module_matches(module: str, forbidden: str) -> bool:
    module = module.strip()
    forbidden = forbidden.strip().strip(".")
    if not module or not forbidden:
        return False
    return module == forbidden or module.startswith(forbidden + ".")


def _has_unsafe_path(raw: Any) -> bool:
    """Reject absolute paths, Windows drives, and ``..`` traversal components."""
    if not isinstance(raw, str):
        return True
    text = raw.strip()
    if not text:
        return True
    if text.startswith(("/", "\\")):
        return True
    try:
        if Path(text).is_absolute():
            return True
    except (OSError, ValueError):
        return True
    try:
        if PureWindowsPath(text).drive:
            return True
    except (OSError, ValueError):
        return True
    parts = text.replace("\\", "/").split("/")
    if any(part == ".." for part in parts):
        return True
    return False


def _safe_python_target(root: Path, rel_path: str) -> Optional[Path]:
    """Return a contained non-symlink target path, or None if unsafe."""
    if _has_unsafe_path(rel_path):
        return None
    try:
        root_resolved = root.resolve()
    except (OSError, ValueError):
        return None
    parts = [
        part
        for part in rel_path.replace("\\", "/").split("/")
        if part and part != "."
    ]
    if not parts:
        return None
    cursor = root_resolved
    for part in parts:
        cursor = cursor / part
        try:
            if cursor.is_symlink():
                return None
        except OSError:
            return None
    try:
        resolved = cursor.resolve()
        resolved.relative_to(root_resolved)
    except (OSError, ValueError):
        return None
    return resolved


def _package_parts(rel_path: str) -> list[str]:
    normalised = str(rel_path or "").replace("\\", "/")
    while normalised.startswith("./"):
        normalised = normalised[2:]
    parts = [part for part in normalised.split("/") if part and part != "."]
    if not parts:
        return []
    return parts[:-1]


def _relative_candidates(
    module: str, names: list[str], package: list[str], level: int
) -> list[str]:
    module_parts = [part for part in module.split(".") if part]

    def build(base_parts: list[str]) -> list[str]:
        combined = base_parts + module_parts
        base_module = ".".join(combined)
        if names:
            return [
                f"{base_module}.{name}" if base_module else name
                for name in names
            ]
        return [base_module] if base_module else []

    drop = max(0, level - 1)
    if drop > len(package):
        return []
    primary_base = package[: len(package) - drop] if drop else list(package)
    results = build(primary_base)
    # A relative import several levels up may also be written from a
    # sub-package with the intent of reaching a top-level sibling package.
    # Include that shorter resolution as a candidate so cross-import rules
    # catch it too (``from ..app import x`` inside ``meru/sub/x.py``).
    if level >= 2:
        alt_drop = level
        alt_base = (
            package[: len(package) - alt_drop]
            if alt_drop <= len(package)
            else []
        )
        if alt_base != primary_base:
            for candidate in build(alt_base):
                if candidate not in results:
                    results.append(candidate)
    return results


def _collect_imports(tree: ast.AST | str, rel_path: str = "") -> list[str]:
    if isinstance(tree, str):
        tree = ast.parse(tree)
    package = _package_parts(rel_path)
    imports: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name:
                    imports.append(alias.name)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            names = [
                alias.name
                for alias in node.names
                if alias.name and alias.name != "*"
            ]
            level = int(getattr(node, "level", 0) or 0)
            if level:
                imports.extend(_relative_candidates(module, names, package, level))
            elif names:
                for name in names:
                    imports.append(f"{module}.{name}" if module else name)
            elif module:
                imports.append(module)
    return imports


def _violation(file: str, rule: str, detail: str) -> str:
    return f"{file}: [{rule}] {detail}"


def _count_diff_lines(diff_text: str) -> int:
    count = 0
    for line in (diff_text or "").splitlines():
        if line.startswith(("+++", "---")):
            continue
        if line.startswith(("+", "-")):
            count += 1
    return count


def evaluate_policy(
    root: Path,
    changed_files: list[str],
    diff_text: str,
    policy: PolicyConfig,
) -> PolicyResult:
    """Evaluate policy rules against changed files and the unified diff text."""
    result = PolicyResult()
    if policy.is_empty:
        return result

    root = Path(root)
    files: list[str] = []
    seen: set[str] = set()
    for raw in changed_files or []:
        raw_text = str(raw)
        if _has_unsafe_path(raw_text):
            continue
        normalised = _norm_rel(raw_text)
        if not normalised or normalised in seen:
            continue
        seen.add(normalised)
        files.append(normalised)

    # Rule: frozen paths -------------------------------------------------
    for path in files:
        for pattern in policy.frozen_paths:
            if _matches_prefix(path, pattern):
                result.violations.append(
                    _violation(path, "frozen_paths", f"path matches frozen pattern '{pattern}'")
                )

    # Rule: max files changed -------------------------------------------
    if policy.max_files_changed is not None and len(files) > policy.max_files_changed:
        listed = ", ".join(files[:12])
        if len(files) > 12:
            listed += ", ..."
        result.violations.append(
            _violation(
                "(changed_files)",
                "max_files_changed",
                f"{len(files)} changed files exceeds limit {policy.max_files_changed}: {listed}",
            )
        )

    # Rule: max diff lines ----------------------------------------------
    if policy.max_diff_lines is not None:
        changed_lines = _count_diff_lines(diff_text or "")
        if changed_lines > policy.max_diff_lines:
            result.violations.append(
                _violation(
                    "(diff)",
                    "max_diff_lines",
                    f"{changed_lines} changed diff lines exceeds limit {policy.max_diff_lines}",
                )
            )

    # Rule: syntax of changed Python files + AST import rules -----------
    for path in files:
        if not path.lower().endswith(".py"):
            continue
        target = _safe_python_target(root, path)
        if target is None:
            continue
        try:
            if not target.is_file():
                continue
            source = target.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError as exc:
            result.violations.append(
                _violation(
                    path,
                    "python_syntax",
                    f"cannot parse changed Python file: {exc.msg} (line {exc.lineno})",
                )
            )
            continue
        if not (policy.forbid_imports or policy.forbid_cross_imports):
            continue
        imports = _collect_imports(tree, path)
        if policy.forbid_imports and imports:
            for module in imports:
                for forbidden in policy.forbid_imports:
                    if _module_matches(module, forbidden):
                        result.violations.append(
                            _violation(
                                path,
                                "forbid_imports",
                                f"forbidden import '{module}' (rule '{forbidden}')",
                            )
                        )
        if policy.forbid_cross_imports and imports:
            for source_prefix, forbidden in policy.forbid_cross_imports:
                if not _matches_prefix(path, source_prefix):
                    continue
                for module in imports:
                    if _module_matches(module, forbidden):
                        result.violations.append(
                            _violation(
                                path,
                                "forbid_cross_imports",
                                f"cross import '{module}' from '{source_prefix}' is forbidden (rule '{forbidden}')",
                            )
                        )

    result.passed = not result.violations
    return result
