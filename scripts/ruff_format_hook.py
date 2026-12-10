"""Claude Code PostToolUse hook: run `ruff format` on a backend Python file after Edit or Write.

Claude Code sends the tool call as JSON on stdin. Only .py files under backend/ are formatted;
anything else is ignored. Format only, no `ruff check --fix`: an autofix after each edit would
delete an import added in one edit before the next edit uses it. Lint runs in CI.

Exit codes: 0 = done or nothing to do; 2 = ruff failed (stderr is shown to Claude).
"""

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND = REPO_ROOT / "backend"


def main(stdin_text: str) -> int:
    try:
        file_path = json.loads(stdin_text)["tool_input"]["file_path"]
    except (ValueError, KeyError, TypeError):
        return 0
    if not isinstance(file_path, str):
        return 0

    path = Path(file_path).resolve()
    if path.suffix != ".py" or not path.is_relative_to(BACKEND):
        return 0

    result = subprocess.run(
        ["uv", "run", "--directory", str(BACKEND), "ruff", "format", str(path)],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        print(result.stderr or result.stdout, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.stdin.read()))
