"""Scans a branch's changes for secrets and account-specific values, without ever printing them.

Usage, from the project root:

    python -I scripts/scan_secrets.py [base]

Looks at every line added since `base` (default `main`, or everything if `main` doesn't exist
yet): committed, uncommitted and untracked files alike. Reports each match as `file:line  kind`.
The matched text is never shown, so the output is safe to paste anywhere. Exits 1 if anything
matched, else 0.

Besides fixed patterns (API keys, emails, database URLs, AWS ids), it searches for the secret
values in the git-ignored `.env`, `infra/*.tfvars` and `infra/*.tfbackend` files. This script
reads them so no person or agent has to open them.
"""

import re
import subprocess
import sys
from pathlib import Path

PATTERNS = {
    "Anthropic API key": re.compile(r"sk-ant-[A-Za-z0-9_-]{20,}"),
    "AWS access key": re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b"),
    "private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "email address": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    "database URL with password": re.compile(r"postgres(?:ql)?(?:\+\w+)?://[^:\s/@]+:[^@\s]+@"),
    "Neon host": re.compile(r"\bep-[a-z0-9-]+\.[a-z0-9.-]*neon\.tech\b"),
    "API Gateway URL": re.compile(r"[a-z0-9]+\.execute-api\.[a-z0-9-]+\.amazonaws\.com"),
    "12-digit number (AWS account id?)": re.compile(r"(?<!\d)\d{12}(?!\d)"),
}

# Addresses that are fine to commit: examples, and git's own attribution lines.
ALLOWED_EMAILS = {"noreply@anthropic.com"}
ALLOWED_EMAIL_DOMAINS = ("example.com", "example.org", "example.test")

# Files whose long numbers are hashes, not account ids.
NUMBER_OK_FILES = re.compile(r"(^|/)(uv\.lock|package-lock\.json|\.terraform\.lock\.hcl)$")

# Only variables whose names look secret are searched for, so model names, regions and the
# public access code don't trip the scan.
SECRET_NAME = re.compile(r"KEY|SECRET|TOKEN|PASSWORD|PASSWD|URL|DSN|ACCOUNT", re.IGNORECASE)
# The Terraform state bucket's name is personal too; its region is already public.
BACKEND_SECRET_KEYS = {"bucket"}
TRAILING_COMMENT = re.compile(r"\s+#.*$")
ASSIGNMENT = re.compile(r"""^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*["']?(.*?)["']?\s*$""")


def git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], capture_output=True, text=True, encoding="utf-8", check=True
    ).stdout


def local_values() -> dict[str, str]:
    """Secret values from the git-ignored files, by name. Never printed."""
    values: dict[str, str] = {}
    infra = Path("infra")
    files = [
        Path(".env"),
        Path("backend/.env"),
        *sorted(infra.glob("*.tfvars")),
        *sorted(infra.glob("*.tfbackend")),
    ]
    for path in files:
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.lstrip().startswith("#"):
                continue
            match = ASSIGNMENT.match(TRAILING_COMMENT.sub("", line))
            if not match:
                continue
            key, value = match.groups()
            backend_secret = path.suffix == ".tfbackend" and key in BACKEND_SECRET_KEYS
            if (SECRET_NAME.search(key) or backend_secret) and len(value) >= 8:
                values[f"{path.as_posix()} {key}"] = value
    return values


def resolve_base(base: str) -> str:
    """The base to diff against; git's empty tree when it doesn't exist yet (no commits)."""
    # ^{commit} makes git check the commit exists; a well-formed id alone (such as the
    # all-zero "before" id GitHub sends on a branch's first push) would otherwise pass.
    check = subprocess.run(
        ["git", "rev-parse", "--verify", "-q", f"{base}^{{commit}}"], capture_output=True
    )
    if check.returncode == 0:
        return base
    return git("hash-object", "-t", "tree", "/dev/null").strip()


def added_lines(base: str):
    """(file, line number, text) for every line added since base, including uncommitted work."""
    diff = git("diff", "--unified=0", "--no-color", base)
    path, number = None, 0
    for line in diff.splitlines():
        if line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else None
        elif line.startswith("@@"):
            number = int(re.search(r"\+(\d+)", line).group(1))
        elif line.startswith("+") and path:
            yield path, number, line[1:]
            number += 1
    for path in git("ls-files", "--others", "--exclude-standard").splitlines():
        try:
            text = Path(path).read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue  # binary or unreadable: nothing to scan as text
        for number, line in enumerate(text.splitlines(), start=1):
            yield path, number, line


def is_allowed(kind: str, match: str, path: str) -> bool:
    if kind == "email address":
        lowered = match.lower()
        return lowered in ALLOWED_EMAILS or lowered.endswith(ALLOWED_EMAIL_DOMAINS)
    if kind.startswith("12-digit"):
        return bool(NUMBER_OK_FILES.search(path))
    return False


def main() -> int:
    requested = sys.argv[1] if len(sys.argv) > 1 else "main"
    base = resolve_base(requested)
    secrets = local_values()
    findings = set()
    scanned = 0
    for path, number, text in added_lines(base):
        scanned += 1
        for kind, pattern in PATTERNS.items():
            for match in (m.group(0) for m in pattern.finditer(text)):
                if not is_allowed(kind, match, path):
                    findings.add((path, number, kind))
        for name, value in secrets.items():
            if value in text:
                findings.add((path, number, f"value of {name}"))

    label = requested if base == requested else f"{requested} (not found: scanned everything)"
    print(
        f"Scanned {scanned} added lines since {label}, checking {len(PATTERNS)} patterns "
        f"and {len(secrets)} local values."
    )
    for path, number, kind in sorted(findings):
        print(f"  {path}:{number}  {kind}")
    print("CLEAN" if not findings else f"{len(findings)} finding(s); values not shown.")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
