"""Workspace boundaries, secret-file policies and metadata snapshots."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Iterable, Iterator

from meru.core.exceptions import PathTraversalError, SecretFileError, WorkspaceError

# Secret filenames/patterns are intentionally conservative. False positives are
# preferable to sending credentials to an external agent.
_SECRET_EXACT = {
    ".env",
    ".netrc",
    ".npmrc",
    ".pypirc",
    ".git-credentials",
    ".htpasswd",
    "id_rsa",
    "id_dsa",
    "id_ecdsa",
    "id_ed25519",
    "id_rsa.pub",
    "credentials",
    "credentials.json",
    "secrets",
    "secrets.json",
    "secret.json",
}
_SECRET_SUFFIXES = {
    ".pem",
    ".key",
    ".p12",
    ".pfx",
    ".jks",
    ".keystore",
    ".kdbx",
    ".ppk",
    ".secret",
    ".secrets",
}
_SECRET_DIRS = {".ssh", ".gnupg", ".aws", ".azure", ".kube"}
_ALLOWED_ENV_SUFFIXES = {".example", ".sample", ".template", ".dist"}

_EXCLUDED_DIR_NAMES = {
    ".git",
    ".hg",
    ".svn",
    ".meru",
    ".venv",
    "venv",
    "env",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".tox",
    ".nox",
    "dist",
    "build",
    "target",
    "coverage",
    "htmlcov",
    ".next",
    ".nuxt",
    ".turbo",
    ".parcel-cache",
    ".idea",
    ".vscode",
    ".vs",
    "vendor",
    "Pods",
    ".gradle",
}

_BINARY_SUFFIXES = {
    ".db",
    ".db-shm",
    ".db-wal",
    ".sqlite",
    ".sqlite3",
    ".pyc",
    ".pyo",
    ".class",
    ".jar",
    ".war",
    ".exe",
    ".dll",
    ".so",
    ".dylib",
    ".bin",
    ".zip",
    ".tar",
    ".gz",
    ".7z",
    ".rar",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".ico",
    ".pdf",
    ".mp3",
    ".mp4",
    ".mov",
    ".woff",
    ".woff2",
    ".ttf",
    ".otf",
}


def _lower_parts(path: Path | str) -> tuple[str, ...]:
    p = Path(path)
    return tuple(part.lower() for part in p.parts)


def is_secret_file(path: Path | str) -> bool:
    """Return True when a path must never be read or sent to an agent."""
    p = Path(path)
    name = p.name.lower()
    parts = _lower_parts(p)

    if any(part in _SECRET_DIRS for part in parts):
        return True
    if name in _SECRET_EXACT:
        return True
    if name.startswith(".env"):
        # .env, .env.local, .env.production are secrets; examples are not.
        if any(name.endswith(suffix) for suffix in _ALLOWED_ENV_SUFFIXES):
            return False
        return True
    if p.suffix.lower() in _SECRET_SUFFIXES:
        return True
    if name.startswith("credentials.") or name.startswith("secrets."):
        return True
    return False


def looks_binary(path: Path | str) -> bool:
    p = Path(path)
    if p.suffix.lower() in _BINARY_SUFFIXES:
        return True
    try:
        with p.open("rb") as handle:
            chunk = handle.read(8192)
    except OSError:
        return True
    return b"\x00" in chunk


def should_exclude_dir(name: str) -> bool:
    return name.lower() in _EXCLUDED_DIR_NAMES or name.startswith(".git")


def excluded_dir_names() -> set[str]:
    return set(_EXCLUDED_DIR_NAMES)


def binary_suffixes() -> set[str]:
    return set(_BINARY_SUFFIXES)


class Workspace:
    """A resolved directory boundary. Every path operation is confined to it."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).expanduser().resolve()
        if not self.root.exists():
            raise WorkspaceError(f"Workspace does not exist: {self.root}")
        if not self.root.is_dir():
            raise WorkspaceError(f"Workspace is not a directory: {self.root}")

    def resolve(self, path: str | Path) -> Path:
        candidate = Path(path)
        if not candidate.is_absolute():
            candidate = self.root / candidate
        resolved = candidate.expanduser().resolve()
        try:
            resolved.relative_to(self.root)
        except ValueError as exc:
            raise PathTraversalError(
                f"Path escapes the approved workspace: {resolved} (root: {self.root})"
            ) from exc
        return resolved

    def relative(self, path: str | Path) -> str:
        resolved = self.resolve(path)
        return resolved.relative_to(self.root).as_posix()

    def ensure_not_secret(self, path: str | Path) -> Path:
        resolved = self.resolve(path)
        if is_secret_file(resolved):
            raise SecretFileError(f"Refusing to access protected secret file: {self.relative(resolved)}")
        return resolved

    def contains(self, path: str | Path) -> bool:
        try:
            self.resolve(path)
            return True
        except PathTraversalError:
            return False


def snapshot_metadata(
    root: str | Path,
    *,
    extra_excludes: Iterable[str] = (),
    limit: int = 5000,
) -> dict[str, tuple[int, int]]:
    """Snapshot file metadata only (size, mtime). Content is never read.

    Secret files are included as metadata so Meru can detect attempts to alter
    them, but their content is never opened.
    """
    root_path = Path(root).resolve()
    extra = {item.lower().strip("/") for item in extra_excludes if item}
    result: dict[str, tuple[int, int]] = {}

    def walk(directory: Path, rel_base: str) -> None:
        if len(result) >= limit:
            return
        try:
            entries = list(os.scandir(directory))
        except OSError:
            return
        for entry in entries:
            if len(result) >= limit:
                return
            rel = f"{rel_base}/{entry.name}".lstrip("/")
            rel_posix = Path(rel).as_posix()
            if entry.is_dir(follow_symlinks=False):
                if should_exclude_dir(entry.name):
                    continue
                if rel_posix.lower() in extra:
                    continue
                walk(Path(entry.path), rel)
                continue
            if entry.is_symlink():
                continue
            try:
                stat = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            result[rel_posix] = (int(stat.st_size), int(stat.st_mtime_ns))

    walk(root_path, "")
    return result


def diff_snapshots(
    before: dict[str, tuple[int, int]],
    after: dict[str, tuple[int, int]],
) -> tuple[list[str], list[str], list[str]]:
    """Return (added, modified, removed) relative paths."""
    added = sorted(set(after) - set(before))
    removed = sorted(set(before) - set(after))
    modified = sorted(path for path in set(before) & set(after) if before[path] != after[path])
    return added, modified, removed


def iter_workspace_files(
    root: str | Path,
    *,
    max_files: int = 5000,
) -> Iterator[Path]:
    """Bounded iterator over workspace files, excluding heavy/generated dirs."""
    root_path = Path(root).resolve()
    count = 0
    stack = [root_path]
    while stack and count < max_files:
        directory = stack.pop()
        try:
            entries = list(os.scandir(directory))
        except OSError:
            continue
        for entry in entries:
            if count >= max_files:
                return
            if entry.is_dir(follow_symlinks=False):
                if not should_exclude_dir(entry.name):
                    stack.append(Path(entry.path))
                continue
            count += 1
            yield Path(entry.path)
