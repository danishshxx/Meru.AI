from __future__ import annotations

import json
from pathlib import Path

from meru.config import MeruConfig
from meru.core.models import RunReport
from meru.core.redaction import SecretRedactor, redact_text
from meru.reporting.report_generator import ReportGenerator
from meru.workspace.context_builder import build_context
from meru.workspace.protection import Workspace
from meru.workspace.scanner import scan_repository
from meru.workspace.secret_content import scan_text

OPENAI = "sk-" + "a1B2" * 10
ANTHROPIC = "sk-ant-" + "Zx9_" * 8
GITHUB = "ghp_" + "A1b2" * 10
AWS = "AKIA" + "ABCDEFGHIJKLMNOP"
GOOGLE = "AIza" + "a" * 35
STRIPE = "sk_live_" + "a" * 24
SLACK = "xoxb-" + "1234567890"
PRIVATE_KEY = "-----BEGIN RSA PRIVATE KEY-----"


def test_high_confidence_patterns_are_detected():
    assert "openai_api_key" in scan_text(f"OPENAI_API_KEY={OPENAI}")
    assert "anthropic_api_key" in scan_text(f"ANTHROPIC_API_KEY={ANTHROPIC}")
    assert "github_token" in scan_text(GITHUB)
    assert "aws_access_key_id" in scan_text(AWS)
    assert "google_api_key" in scan_text(GOOGLE)
    assert "stripe_key" in scan_text(STRIPE)
    assert "slack_token" in scan_text(SLACK)
    assert "private_key" in scan_text(PRIVATE_KEY)
    assert "aws_secret_access_key" in scan_text(
        "aws_secret_access_key = " + "A" * 40
    )


def test_ordinary_source_code_is_not_flagged():
    samples = [
        "def add(a, b):\n    return a + b\n",
        "api_key = os.environ['API_KEY']\n",
        "password = 'short'\n",
        "risk-management and sk-learn style prose\n",
        "AKIA is just a prefix in this sentence\n",
        "token = get_token()\n",
    ]
    for sample in samples:
        assert scan_text(sample) == [], sample


def test_secret_file_is_excluded_from_context_without_leaking_value(sample_repo: Path):
    (sample_repo / "src" / "config.py").write_text(
        f"OPENAI_API_KEY = '{OPENAI}'\n", encoding="utf-8"
    )
    config = MeruConfig(max_context_chars=8000)
    scan = scan_repository(sample_repo, config)
    bundle = build_context(Workspace(sample_repo), scan, "fix src/config.py", config)
    assert "src/config.py" not in bundle.files
    assert OPENAI not in bundle.text
    notes = "\n".join(bundle.notes)
    assert "src/config.py" in notes
    assert "openai_api_key" in notes
    assert OPENAI not in notes


def test_filename_based_secret_exclusion_is_preserved(sample_repo: Path):
    (sample_repo / "src" / "notes.py").write_text("print('safe')\n", encoding="utf-8")
    (sample_repo / "src" / "server.key").write_text("placeholder\n", encoding="utf-8")
    config = MeruConfig(max_context_chars=8000)
    scan = scan_repository(sample_repo, config)
    bundle = build_context(Workspace(sample_repo), scan, "update notes", config)
    assert "src/server.key" not in bundle.files
    assert "SUPER_SECRET_VALUE" not in bundle.text


def test_redaction_covers_new_patterns():
    text = " ".join([OPENAI, ANTHROPIC, GITHUB, AWS, GOOGLE, STRIPE, SLACK, PRIVATE_KEY])
    redacted = redact_text(text, SecretRedactor())
    for value in (OPENAI, ANTHROPIC, GITHUB, AWS, GOOGLE, STRIPE, SLACK):
        assert value not in redacted


def _report_with_secret() -> RunReport:
    return RunReport(
        run_id="run-1",
        request="demo",
        status="failed",
        started_at="2026-01-01T00:00:00+00:00",
        finished_at="2026-01-01T00:00:01+00:00",
        duration_seconds=1.0,
        repo_root="/repo",
        workspace_root="/repo",
        state_dir="/repo/.meru",
        errors=[f"agent printed {OPENAI}"],
        warnings=[f"leaked {GITHUB}"],
    )


def test_report_json_does_not_contain_secret_values(tmp_path: Path):
    generator = ReportGenerator(tmp_path / ".meru")
    run_dir = generator.new_run_dir("run-1")
    generator.write(_report_with_secret(), run_dir)
    payload = (run_dir / "report.json").read_text(encoding="utf-8")
    assert OPENAI not in payload
    assert GITHUB not in payload
    parsed = json.loads(payload)
    assert "REDACTED" in json.dumps(parsed)
    assert OPENAI not in (run_dir / "report.md").read_text(encoding="utf-8")
