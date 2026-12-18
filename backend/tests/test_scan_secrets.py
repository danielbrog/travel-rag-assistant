"""Tests for scripts/scan_secrets.py: the state bucket name in infra/*.tfbackend is caught."""

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCAN = REPO_ROOT / "scripts" / "scan_secrets.py"
BUCKET = "someone-state-bucket-1234"


def make_repo(tmp_path: Path, bucket_line: str = f'bucket = "{BUCKET}"') -> Path:
    """A fresh git repo with a git-ignored backend file naming BUCKET, and no commits."""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / ".gitignore").write_text("*.tfbackend\n", encoding="utf-8")
    infra = tmp_path / "infra"
    infra.mkdir()
    (infra / "s3.tfbackend").write_text(f'{bucket_line}\nregion = "us-east-2"\n', encoding="utf-8")
    return tmp_path


def run_scan(repo: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", str(SCAN)],
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_flags_bucket_name_without_printing_it(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "notes.md").write_text(f"State lives in {BUCKET}.\n", encoding="utf-8")

    result = run_scan(repo)

    assert result.returncode == 1
    assert "notes.md:1  value of infra/s3.tfbackend bucket" in result.stdout
    assert BUCKET not in result.stdout


def test_flags_bucket_name_with_trailing_comment(tmp_path):
    repo = make_repo(tmp_path, f'bucket = "{BUCKET}"  # my state bucket')
    (repo / "notes.md").write_text(f"State lives in {BUCKET}.\n", encoding="utf-8")

    result = run_scan(repo)

    assert result.returncode == 1
    assert "value of infra/s3.tfbackend bucket" in result.stdout


def test_region_alone_is_not_flagged(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "notes.md").write_text("The app runs in us-east-2.\n", encoding="utf-8")

    result = run_scan(repo)

    assert result.returncode == 0
    assert "CLEAN" in result.stdout
