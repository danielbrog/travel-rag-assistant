"""Tests for scripts/ruff_format_hook.py: the cases where the hook must do nothing."""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
HOOK = REPO_ROOT / "scripts" / "ruff_format_hook.py"


def run_hook(stdin_text: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", str(HOOK)],
        input=stdin_text,
        capture_output=True,
        text=True,
        timeout=60,
    )


def payload(file_path: str) -> str:
    return json.dumps({"tool_name": "Edit", "tool_input": {"file_path": file_path}})


def test_ignores_non_python_file():
    result = run_hook(payload(str(REPO_ROOT / "backend" / "README.md")))
    assert (result.returncode, result.stderr) == (0, "")


def test_ignores_python_file_outside_backend():
    result = run_hook(payload(str(REPO_ROOT / "scripts" / "scan_secrets.py")))
    assert (result.returncode, result.stderr) == (0, "")


def test_ignores_path_that_escapes_backend():
    escaped = REPO_ROOT / "backend" / ".." / "scripts" / "scan_secrets.py"
    result = run_hook(payload(str(escaped)))
    assert (result.returncode, result.stderr) == (0, "")


def test_ignores_invalid_json():
    result = run_hook("not json")
    assert (result.returncode, result.stderr) == (0, "")


def test_ignores_missing_file_path():
    result = run_hook(json.dumps({"tool_input": {}}))
    assert (result.returncode, result.stderr) == (0, "")


@pytest.fixture
def backend_tmp_dir():
    """A throwaway folder inside backend/, since the hook only acts on files under backend/."""
    with tempfile.TemporaryDirectory(dir=REPO_ROOT / "backend", prefix="hook-test-") as path:
        yield Path(path)


def test_formats_backend_python_file(backend_tmp_dir):
    target = backend_tmp_dir / "messy.py"
    target.write_text("x  =  [ 1,2 ]\n", encoding="utf-8")
    result = run_hook(payload(str(target)))
    assert result.returncode == 0, result.stderr
    assert target.read_text(encoding="utf-8") == "x = [1, 2]\n"


def test_reports_syntax_error(backend_tmp_dir):
    target = backend_tmp_dir / "broken.py"
    target.write_text("def (:\n", encoding="utf-8")
    result = run_hook(payload(str(target)))
    assert result.returncode == 2
    assert "broken.py" in result.stderr
