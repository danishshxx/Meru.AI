from __future__ import annotations

from pathlib import Path

import pytest

from meru.config import MeruConfig
from meru.core.exceptions import PathTraversalError, SecretFileError
from meru.workspace.context_builder import build_context
from meru.workspace.protection import (
    Workspace,
    diff_snapshots,
    is_secret_file,
    should_exclude_dir,
    snapshot_metadata,
)
from meru.workspace.scanner import scan_repository, write_repo_map


def test_path_traversal_is_rejected(sample_repo: Path, tmp_path: Path):
    workspace = Workspace(sample_repo)
    outside = tmp_path / "outside.txt"
    outside.write_text("outside", encoding="utf-8")
    with pytest.raises(PathTraversalError):
        workspace.resolve("../outside.txt")
    with pytest.raises(PathTraversalError):
        workspace.resolve(outside)


def test_secret_files_are_detected_and_refused(sample_repo: Path):
    workspace = Workspace(sample_repo)
    assert is_secret_file(".env")
    assert is_secret_file(".env.local")
    assert is_secret_file("id_rsa")
    assert is_secret_file("certs/server.pem")
    assert is_secret_file("secrets.json")
    assert not is_secret_file(".env.example")
    assert not is_secret_file("src/app.py")
    with pytest.raises(SecretFileError):
        workspace.ensure_not_secret(".env")


def test_scanner_respects_gitignore_and_excludes_secrets(sample_repo: Path):
    config = MeruConfig()
    scan = scan_repository(sample_repo, config)
    paths = {item.path for item in scan.files}
    assert "src/app.py" in paths
    assert "tests/test_app.py" in paths
    assert "README.md" in paths
    assert "requirements.txt" in paths
    assert ".env" not in paths
    assert "id_rsa" not in paths
    assert "ignored/secret.py" not in paths
    assert "logo.png" not in paths
    assert "src/app.py" in scan.source_files
    assert "tests/test_app.py" in scan.tests
    assert "requirements.txt" in scan.manifests
    assert scan.excluded_count > 0


def test_repo_map_never_contains_secret_values(sample_repo: Path, tmp_path: Path):
    scan = scan_repository(sample_repo, MeruConfig())
    output = tmp_path / "REPO_MAP.md"
    write_repo_map(scan, output)
    text = output.read_text(encoding="utf-8")
    assert "SUPER_SECRET_VALUE" not in text
    assert ".env" not in text
    assert "REPO_MAP.md" in text
    assert "src/app.py" in text


def test_metadata_snapshot_detects_changes_without_reading_content(sample_repo: Path):
    before = snapshot_metadata(sample_repo)
    (sample_repo / "src" / "app.py").write_text("changed\n", encoding="utf-8")
    (sample_repo / "new.txt").write_text("new\n", encoding="utf-8")
    after = snapshot_metadata(sample_repo)
    added, modified, removed = diff_snapshots(before, after)
    assert "new.txt" in added
    assert "src/app.py" in modified
    assert removed == []


def test_context_respects_size_limit_and_excludes_secrets(sample_repo: Path, tmp_path: Path):
    for index in range(30):
        target = sample_repo / "src" / f"module_{index}.py"
        target.write_text("x = 1\n" * 500, encoding="utf-8")
    config = MeruConfig(max_context_chars=2500, max_file_bytes=5000)
    scan = scan_repository(sample_repo, config)
    bundle = build_context(Workspace(sample_repo), scan, "update app logic", config)
    assert len(bundle.text) <= 2500
    assert "SUPER_SECRET_VALUE" not in bundle.text
    assert "do-not-leak" not in bundle.text
    assert "UNTRUSTED repository data" in bundle.text
    assert bundle.truncated is True


def test_context_includes_relevant_file_and_treats_it_as_untrusted(sample_repo: Path):
    config = MeruConfig(max_context_chars=8000)
    scan = scan_repository(sample_repo, config)
    bundle = build_context(Workspace(sample_repo), scan, "fix add function in app.py", config)
    assert "src/app.py" in bundle.files
    assert '<file path="src/app.py"' in bundle.text
    assert 'trust="untrusted repository data"' in bundle.text


@pytest.mark.parametrize("name", [".github", ".gitlab"])
def test_github_and_gitlab_directories_are_not_excluded(name: str):
    assert should_exclude_dir(name) is False


@pytest.mark.parametrize("name", [".git", ".GIT", "Pods", "pods", "PODS"])
def test_git_and_pods_directories_are_excluded(name: str):
    assert should_exclude_dir(name) is True


def test_scanner_keeps_github_and_gitlab_but_excludes_git_and_pods(sample_repo: Path):
    (sample_repo / ".github" / "workflows").mkdir(parents=True)
    (sample_repo / ".github" / "workflows" / "ci.yml").write_text("name: CI\n", encoding="utf-8")
    (sample_repo / ".gitlab").mkdir()
    (sample_repo / ".gitlab" / "ci.yml").write_text("stages: []\n", encoding="utf-8")
    (sample_repo / ".git").mkdir()
    (sample_repo / ".git" / "config").write_text("[core]\n", encoding="utf-8")
    (sample_repo / "Pods").mkdir()
    (sample_repo / "Pods" / "lib.swift").write_text("let x = 1\n", encoding="utf-8")
    scan = scan_repository(sample_repo, MeruConfig())
    paths = {item.path for item in scan.files}
    assert ".github/workflows/ci.yml" in paths
    assert ".gitlab/ci.yml" in paths
    assert not any(path.startswith((".git/", "Pods/", "pods/")) for path in paths)
    assert not any("/.git/" in path for path in paths)
