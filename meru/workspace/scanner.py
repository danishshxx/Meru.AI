"""Read-only repository scanner and REPO_MAP.md generator."""

from __future__ import annotations

import fnmatch
import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Iterable, Optional

from meru.config import MeruConfig
from meru.core.models import RepoFile, ScanResult
from meru.workspace.git_utils import git_snapshot, is_git_repo, list_git_files
from meru.workspace.protection import (
    excluded_dir_names,
    is_secret_file,
    looks_binary,
    should_exclude_dir,
)

_LANGUAGES = {
    ".py": "Python",
    ".pyi": "Python",
    ".js": "JavaScript",
    ".jsx": "JavaScript",
    ".mjs": "JavaScript",
    ".cjs": "JavaScript",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".java": "Java",
    ".kt": "Kotlin",
    ".kts": "Kotlin",
    ".go": "Go",
    ".rs": "Rust",
    ".rb": "Ruby",
    ".php": "PHP",
    ".cs": "C#",
    ".cpp": "C++",
    ".cc": "C++",
    ".c": "C",
    ".h": "C/C++ header",
    ".hpp": "C++",
    ".swift": "Swift",
    ".scala": "Scala",
    ".sh": "Shell",
    ".ps1": "PowerShell",
    ".sql": "SQL",
    ".html": "HTML",
    ".css": "CSS",
    ".scss": "SCSS",
    ".vue": "Vue",
    ".svelte": "Svelte",
    ".dart": "Dart",
    ".ex": "Elixir",
    ".exs": "Elixir",
    ".lua": "Lua",
    ".r": "R",
    ".jl": "Julia",
}

_MANIFEST_NAMES = {
    "requirements.txt",
    "requirements-dev.txt",
    "pyproject.toml",
    "setup.py",
    "setup.cfg",
    "pipfile",
    "poetry.lock",
    "package.json",
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "go.mod",
    "go.sum",
    "cargo.toml",
    "cargo.lock",
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "settings.gradle",
    "gemfile",
    "gemfile.lock",
    "composer.json",
    "composer.lock",
    "makefile",
    "dockerfile",
    "docker-compose.yml",
    "docker-compose.yaml",
    "tsconfig.json",
    "vite.config.js",
    "vite.config.ts",
    "next.config.js",
    "next.config.ts",
    "nuxt.config.ts",
    "tox.ini",
    "pytest.ini",
}

_DOC_SUFFIXES = {".md", ".rst", ".adoc"}
_CONFIG_SUFFIXES = {".yml", ".yaml", ".toml", ".ini", ".cfg", ".conf", ".json", ".xml", ".env.example"}
_MAX_CANDIDATE_SIZE = 5_000_000


@dataclass(frozen=True)
class _IgnorePattern:
    base: str
    pattern: str
    negated: bool
    dir_only: bool
    anchored: bool


class GitIgnoreMatcher:
    """A deliberately small .gitignore matcher used when Git is unavailable."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.patterns: list[_IgnorePattern] = []

    def load_file(self, path: Path, base: str = "") -> list[_IgnorePattern]:
        if not path.is_file() or is_secret_file(path):
            return []
        loaded: list[_IgnorePattern] = []
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return []
        for raw in lines:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("\\#") or line.startswith("\\!"):
                line = line[1:]
            negated = line.startswith("!")
            if negated:
                line = line[1:]
            if not line:
                continue
            dir_only = line.endswith("/")
            if dir_only:
                line = line.rstrip("/")
            anchored = "/" in line
            if line.startswith("/"):
                line = line[1:]
                anchored = True
            loaded.append(
                _IgnorePattern(
                    base=base.strip("/"),
                    pattern=line,
                    negated=negated,
                    dir_only=dir_only,
                    anchored=anchored,
                )
            )
        self.patterns.extend(loaded)
        return loaded

    @staticmethod
    def _matches(rel_path: str, is_dir: bool, patterns: Iterable[_IgnorePattern]) -> bool:
        rel = rel_path.replace("\\", "/").strip("/")
        ignored = False
        for item in patterns:
            sub = rel
            if item.base:
                if rel == item.base:
                    sub = ""
                elif rel.startswith(item.base + "/"):
                    sub = rel[len(item.base) + 1 :]
                else:
                    continue
            if not sub:
                continue
            if item.dir_only and not is_dir:
                # A file under an ignored directory is normally pruned before
                # this point, but handle direct file matches defensively.
                pass
            pattern = item.pattern
            if item.anchored:
                matched = fnmatch.fnmatchcase(sub, pattern)
                if not matched and pattern.startswith("**/"):
                    matched = fnmatch.fnmatchcase(sub, pattern[3:])
            else:
                parts = PurePosixPath(sub).parts
                matched = any(fnmatch.fnmatchcase(part, pattern) for part in parts)
                if not matched:
                    matched = fnmatch.fnmatchcase(sub, pattern)
            if matched:
                ignored = not item.negated
        return ignored


def _classify(rel_path: str) -> tuple[str, str]:
    p = PurePosixPath(rel_path)
    name = p.name.lower()
    suffix = p.suffix.lower()
    parts = {part.lower() for part in p.parts}

    if (
        parts & {"tests", "test", "__tests__", "spec", "specs"}
        or name.startswith("test_")
        or name.endswith(("_test.py", ".test.js", ".test.ts", ".spec.js", ".spec.ts", "test.java"))
    ):
        return "test", _LANGUAGES.get(suffix, "")
    if name in _MANIFEST_NAMES or name.startswith("requirements") and name.endswith(".txt"):
        return "manifest", ""
    if name.startswith("readme") or suffix in _DOC_SUFFIXES or "docs" in parts:
        return "doc", ""
    if suffix in _CONFIG_SUFFIXES or name in {
        "dockerfile",
        "makefile",
        ".editorconfig",
        ".gitignore",
        ".gitattributes",
    }:
        return "config", ""
    if suffix in _LANGUAGES:
        return "source", _LANGUAGES[suffix]
    return "other", ""


def _iter_manual(root: Path, config: MeruConfig) -> tuple[list[str], int]:
    """Walk the repo when Git is unavailable, applying .gitignore patterns."""
    matcher = GitIgnoreMatcher(root)
    found: list[str] = []
    excluded = 0
    max_candidates = 10_000

    def walk(directory: Path, rel_base: str, patterns: list[_IgnorePattern]) -> None:
        nonlocal excluded
        if len(found) >= max_candidates:
            return
        local = list(patterns)
        gitignore = directory / ".gitignore"
        if gitignore.is_file() and not is_secret_file(gitignore):
            local.extend(matcher.load_file(gitignore, rel_base))
        try:
            entries = list(os.scandir(directory))
        except OSError:
            return
        for entry in entries:
            if len(found) >= max_candidates:
                return
            rel = f"{rel_base}/{entry.name}".strip("/")
            if entry.is_dir(follow_symlinks=False):
                if should_exclude_dir(entry.name):
                    excluded += 1
                    continue
                if GitIgnoreMatcher._matches(rel, True, local):
                    excluded += 1
                    continue
                walk(Path(entry.path), rel, local)
                continue
            if entry.is_symlink():
                excluded += 1
                continue
            if GitIgnoreMatcher._matches(rel, False, local):
                excluded += 1
                continue
            found.append(rel.replace("\\", "/"))

    walk(root, "", [])
    for extra in config.extra_exclude_patterns:
        found = [p for p in found if not fnmatch.fnmatchcase(p, extra)]
    return found, excluded


def _candidate_paths(root: Path, config: MeruConfig) -> tuple[list[str], int, str]:
    if is_git_repo(root):
        listed = list_git_files(root)
        if listed is not None:
            filtered: list[str] = []
            excluded = 0
            for rel in listed:
                posix = Path(rel).as_posix()
                parts = PurePosixPath(posix).parts
                if any(should_exclude_dir(part) for part in parts):
                    excluded += 1
                    continue
                if any(fnmatch.fnmatchcase(posix, pattern) for pattern in config.extra_exclude_patterns):
                    excluded += 1
                    continue
                filtered.append(posix)
            return filtered, excluded, "git ls-files (respects .gitignore)"
    paths, excluded = _iter_manual(root, config)
    return paths, excluded, "manual walk with .gitignore patterns (Git unavailable)"


def scan_repository(root: str | Path, config: MeruConfig | None = None) -> ScanResult:
    root_path = Path(root).expanduser().resolve()
    config = config or MeruConfig.load(root_path)
    paths, ignored_count, discovery_note = _candidate_paths(root_path, config)
    notes: list[str] = [f"File discovery: {discovery_note}."]
    excluded_count = ignored_count
    files: list[RepoFile] = []

    for rel in paths:
        abs_path = root_path / rel
        try:
            if not abs_path.is_file() or abs_path.is_symlink():
                continue
            if is_secret_file(abs_path):
                excluded_count += 1
                continue
            size = abs_path.stat().st_size
            if size > _MAX_CANDIDATE_SIZE:
                excluded_count += 1
                notes.append(f"Excluded oversized file from map: {rel}")
                continue
            kind, language = _classify(rel)
            binary = looks_binary(abs_path)
            # Keep manifest names in the map even when encoded unusually (for
            # example UTF-16 requirements files), but never send their content
            # to an agent.
            if binary and kind != "manifest":
                excluded_count += 1
                continue
        except OSError:
            excluded_count += 1
            continue
        files.append(RepoFile(path=rel, size=size, kind=kind, language=language, binary=binary))

    kind_order = {"manifest": 0, "test": 1, "source": 2, "doc": 3, "config": 4, "other": 5}
    files.sort(key=lambda item: (kind_order.get(item.kind, 9), item.path))
    truncated = len(files) > config.max_files
    if truncated:
        notes.append(
            f"Repository map truncated to {config.max_files} files (found {len(files)})."
        )
        files = files[: config.max_files]
    files.sort(key=lambda item: item.path)

    languages: dict[str, int] = {}
    for item in files:
        if item.language:
            languages[item.language] = languages.get(item.language, 0) + 1

    git = git_snapshot(root_path)
    if not git.is_repo:
        notes.append("Git unavailable: reduced change-detection and rollback protection.")
    elif git.dirty:
        notes.append("Repository has uncommitted changes.")

    return ScanResult(
        root=str(root_path),
        generated_at=datetime.now(timezone.utc).isoformat(),
        files=files,
        languages=dict(sorted(languages.items(), key=lambda kv: (-kv[1], kv[0]))),
        manifests=[f.path for f in files if f.kind == "manifest"],
        tests=[f.path for f in files if f.kind == "test"],
        docs=[f.path for f in files if f.kind == "doc"],
        source_files=[f.path for f in files if f.kind == "source"],
        git=git.to_dict(),
        notes=notes,
        excluded_count=excluded_count,
        truncated=truncated,
    )


def write_repo_map(scan: ScanResult, output_path: str | Path) -> Path:
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = [
        "# REPO_MAP.md",
        "",
        "_Generated by Meru.ai Local Orchestrator. Read-only repository map._",
        "",
        f"- **Root:** `{scan.root}`",
        f"- **Generated:** {scan.generated_at}",
        f"- **Files mapped:** {len(scan.files)}",
        f"- **Excluded (ignored/secret/binary/oversized):** {scan.excluded_count}",
        f"- **Truncated:** {'yes' if scan.truncated else 'no'}",
        "",
        "## Git",
        "",
        f"- Repository: {'yes' if scan.git.get('is_repo') else 'no'}",
        f"- Branch: `{scan.git.get('branch') or 'n/a'}`",
        f"- Commit: `{scan.git.get('commit') or 'n/a'}`",
        f"- Dirty: {'yes' if scan.git.get('dirty') else 'no'}",
        "",
        "## Languages",
        "",
    ]
    if scan.languages:
        lines.extend(f"- {name}: {count}" for name, count in scan.languages.items())
    else:
        lines.append("- No recognized source languages found.")
    lines.extend(["", "## Project manifests", ""])
    lines.extend(f"- `{path}`" for path in scan.manifests) if scan.manifests else lines.append(
        "- None detected."
    )
    lines.extend(["", "## Tests", ""])
    lines.extend(f"- `{path}`" for path in scan.tests) if scan.tests else lines.append(
        "- No test files detected."
    )
    lines.extend(["", "## Source files", ""])
    shown_sources = scan.source_files[:200]
    lines.extend(f"- `{path}`" for path in shown_sources) if shown_sources else lines.append(
        "- No source files detected."
    )
    if len(scan.source_files) > len(shown_sources):
        lines.append(f"- ... and {len(scan.source_files) - len(shown_sources)} more")
    lines.extend(["", "## Documentation", ""])
    lines.extend(f"- `{path}`" for path in scan.docs[:50]) if scan.docs else lines.append(
        "- No documentation detected."
    )
    lines.extend(["", "## Notes", ""])
    lines.extend(f"- {note}" for note in scan.notes)
    lines.append("")
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


def write_scan_metadata(scan: ScanResult, output_path: str | Path) -> Path:
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(scan.to_dict(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return out
