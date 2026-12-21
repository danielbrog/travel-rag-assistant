"""Build the Angular site and upload it to S3 behind CloudFront (docs/deployment.md section 6).

Usage, from the repository root, signed in to AWS (AWS_PROFILE set, `aws sso login` done):
    py -3 -I scripts/deploy_site.py --dry-run   # build and check, print the aws commands
    py -3 -I scripts/deploy_site.py             # build, check and upload

Steps: check the tools and the sign-in, read the bucket and distribution from Terraform,
build, run the CSP check, check every built file has an upload rule (RULES), upload by type
with explicit content types and cache headers, index.html last, then invalidate CloudFront.
It stops at the first failure; running it again is safe (every file is overwritten).
AWS and Terraform output is printed with ARNs, email addresses and account ids masked.

Exit codes: 0 done, 1 a step failed, 2 bad arguments.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[1]
# Paths relative to ROOT, the working directory of every command.
BUILD = "frontend/dist/travel-guide/browser"
LICENCES = "frontend/dist/travel-guide/3rdpartylicenses.txt"

HASHED = "public,max-age=31536000,immutable"  # hashed names never change: cache for a year
NO_CACHE = "no-cache"  # always revalidate (about 1 s at CloudFront)


class Rule(NamedTuple):
    suffix: str
    content_type: str
    cache_control: str


# The one place the upload types and headers live. Types are explicit because Windows can
# guess them wrong, and with nosniff a wrongly typed script leaves a blank page. Matching is
# case-sensitive, like aws's own --include on Linux. A new file type needs a row here.
RULES = (
    Rule(".js", "text/javascript", HASHED),
    Rule(".css", "text/css", HASHED),
    Rule(".svg", "image/svg+xml", NO_CACHE),
)
LICENCE_TYPE = "text/plain; charset=utf-8"
INDEX_TYPE = "text/html; charset=utf-8"

TOOLS = ("git", "terraform", "npm", "aws")
OUTPUT_PATTERNS = {
    "site_bucket": re.compile(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]"),
    "distribution_id": re.compile(r"[A-Z0-9]+"),
    "site_url": re.compile(r"https://[a-z0-9.-]+"),
}

PLAIN_ARGUMENT = re.compile(r"[\w./:=@%+-]+")
ARN = re.compile(r"arn:aws[\w-]*:\S+")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
ACCOUNT_ID = re.compile(r"(?<!\d)\d{12}(?!\d)")

Runner = Callable[..., subprocess.CompletedProcess]


class DeployError(Exception):
    """A step failed; the message says why and what to do."""


class Outputs(NamedTuple):
    bucket: str
    distribution_id: str
    site_url: str


def redact(text: str) -> str:
    """Mask ARNs, email addresses (SSO session names) and account ids in AWS/Terraform text."""
    text = ARN.sub("[arn]", text)
    text = EMAIL.sub("[email]", text)
    return ACCOUNT_ID.sub("[account-id]", text)


def printable(command: list[str]) -> str:
    """The command as one line to paste into PowerShell (or bash): anything but plain text
    goes in single quotes, so commas, spaces and * reach aws unchanged."""
    return " ".join(
        part if PLAIN_ARGUMENT.fullmatch(part) else "'" + part.replace("'", "''") + "'"
        for part in command
    )


def output_of(result: subprocess.CompletedProcess) -> str:
    return redact(((result.stdout or "") + (result.stderr or "")).strip())


def check_credentials(env: Mapping[str, str]) -> None:
    # Without one of these, aws and terraform quietly use the default profile, which may be
    # another account. AWS_ACCESS_KEY_ID is what CI's credential step sets.
    if not (env.get("AWS_PROFILE") or env.get("AWS_ACCESS_KEY_ID")):
        raise DeployError(
            "AWS_PROFILE isn't set: set it (docs/deployment.md section 3) and sign in with "
            "aws sso login"
        )


def find_tools(env: Mapping[str, str], which: Callable[..., str | None]) -> dict[str, str]:
    """Full paths of the tools, so Windows finds npm.cmd and aws.exe without a shell.
    PATH is passed explicitly: on Windows that stops which() looking in the current folder."""
    tools: dict[str, str] = {}
    missing = []
    for name in TOOLS:
        path = (env.get("TERRAFORM") if name == "terraform" else None) or which(
            name, path=env.get("PATH", os.defpath)
        )
        if path:
            tools[name] = path
        else:
            missing.append(name)
    if missing:
        raise DeployError(
            f"not found: {', '.join(missing)}. Open a new terminal after installing "
            "(new PATH entries reach new windows only); for terraform you can also set "
            "TERRAFORM to its full path"
        )
    return tools


def make_runner(tools: Mapping[str, str], root: Path) -> Runner:
    def run(argv: list[str], capture: bool = True) -> subprocess.CompletedProcess:
        executable = tools.get(argv[0], argv[0])
        try:
            return subprocess.run(
                [executable, *argv[1:]],
                cwd=root,
                capture_output=capture,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
        except OSError as error:
            raise DeployError(f"could not run {argv[0]}: {error}") from error

    return run


def warn_about_git_state(run: Runner) -> None:
    """Warn (never stop) when the build may not be what is merged on main."""
    branch = run(["git", "rev-parse", "--abbrev-ref", "HEAD"])
    changes = run(["git", "status", "--porcelain", "--untracked-files=no"])
    if branch.returncode != 0 or changes.returncode != 0:
        print("Warning: couldn't read the git branch; deploying what is on disk.")
        return
    name = branch.stdout.strip()
    if name != "main":
        print(f"Warning: on branch {name}, not main: this deploys what isn't merged yet.")
    if changes.stdout.strip():
        print("Warning: uncommitted changes: the build may not match what is merged.")


def read_outputs(run: Runner) -> Outputs:
    """Bucket, distribution and URL from Terraform; this read also proves the sign-in works."""
    result = run(["terraform", "-chdir=infra", "output", "-json"])
    if result.returncode != 0:
        raise DeployError(
            f"terraform output failed:\n{output_of(result)}\n"
            "If this is a sign-in problem, run aws sso login and set AWS_PROFILE; otherwise "
            "run terraform init in infra/ (docs/deployment.md section 5)"
        )
    try:
        data = json.loads(result.stdout)
    except ValueError as error:
        raise DeployError("terraform output didn't return JSON: run it in infra/") from error

    def value(name: str) -> str:
        try:
            found = data[name]["value"]
        except (KeyError, TypeError) as error:
            raise DeployError(
                f"Terraform has no output {name}: apply infra/ first (docs/deployment.md)"
            ) from error
        if not isinstance(found, str) or not OUTPUT_PATTERNS[name].fullmatch(found):
            raise DeployError(f"Terraform output {name} looks wrong: check terraform output")
        return found

    return Outputs(value("site_bucket"), value("distribution_id"), value("site_url"))


def build_site(run: Runner) -> None:
    for step in (
        ["npm", "--prefix", "frontend", "ci"],
        ["npm", "--prefix", "frontend", "run", "build"],
    ):
        if run(step, capture=False).returncode != 0:
            raise DeployError(f"{' '.join(step)} failed (see above): nothing uploaded")
    csp = [sys.executable, "-I", "scripts/check_build_csp.py", f"{BUILD}/index.html"]
    if run(csp, capture=False).returncode != 0:
        raise DeployError("the CSP check failed (see above): nothing uploaded")


def classify(build: Path, licences: Path) -> dict[str, int]:
    """Count the built files per rule; stop on any file no rule covers, or a missing one."""
    if not build.is_dir():
        raise DeployError(f"no build at {BUILD}")
    counts = {rule.suffix: 0 for rule in RULES}
    unknown = []
    has_index = False
    for path in sorted(p for p in build.rglob("*") if p.is_file()):
        relative = path.relative_to(build).as_posix()
        if relative == "index.html":
            has_index = True
        elif path.suffix in counts:
            counts[path.suffix] += 1
        else:
            unknown.append(relative)
    if unknown:
        raise DeployError(
            f"no upload rule for: {', '.join(unknown)}. Add a row to RULES in "
            "scripts/deploy_site.py"
        )
    if not has_index or counts[".js"] == 0:
        raise DeployError(f"the build in {BUILD} has no index.html or no .js files")
    if not licences.is_file():
        raise DeployError(f"the build has no {LICENCES}")
    return counts


def upload_commands(bucket: str, counts: Mapping[str, int]) -> list[tuple[str, list[str]]]:
    """(label, aws argv) in upload order: by type, the licence notices, index.html last."""
    target = f"s3://{bucket}"
    commands = []
    for rule in RULES:
        if counts[rule.suffix]:
            # --exclude "*" first, then --include: only this type, in every folder.
            commands.append(
                (
                    f"{counts[rule.suffix]} {rule.suffix} file(s)",
                    ["aws", "s3", "cp", BUILD, target, "--recursive", "--exclude", "*"]
                    + ["--include", f"*{rule.suffix}", "--content-type", rule.content_type]
                    + ["--cache-control", rule.cache_control, "--only-show-errors"],
                )
            )
    for label, source, content_type in (
        ("3rdpartylicenses.txt", LICENCES, LICENCE_TYPE),
        ("index.html", f"{BUILD}/index.html", INDEX_TYPE),  # last: never points at missing files
    ):
        commands.append(
            (
                label,
                ["aws", "s3", "cp", source, f"{target}/{label}", "--content-type", content_type]
                + ["--cache-control", NO_CACHE, "--only-show-errors"],
            )
        )
    return commands


def invalidation_command(distribution_id: str) -> list[str]:
    # The query trims the reply to the invalidation's id and status.
    return [
        "aws",
        "cloudfront",
        "create-invalidation",
        "--distribution-id",
        distribution_id,
        "--paths",
        "/*",
        "--query",
        "Invalidation.[Id,Status]",
        "--output",
        "text",
    ]


def main(
    argv: list[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    root: Path = ROOT,
    run: Runner | None = None,
    which: Callable[..., str | None] = shutil.which,
) -> int:
    parser = argparse.ArgumentParser(description="Build the site and upload it to S3.")
    parser.add_argument(
        "--dry-run", action="store_true", help="build and check, print the aws commands only"
    )
    args = parser.parse_args(argv)
    env = os.environ if env is None else env
    try:
        check_credentials(env)
        tools = find_tools(env, which)
        run = run or make_runner(tools, root)
        warn_about_git_state(run)
        outputs = read_outputs(run)
        build_site(run)
        counts = classify(root / BUILD, root / LICENCES)
        steps = upload_commands(outputs.bucket, counts)
        steps.append(("CloudFront invalidation", invalidation_command(outputs.distribution_id)))
        for label, command in steps:
            if args.dry_run:
                print(redact(f"[dry-run] {printable(command)}"))
                continue
            print(f"Uploading {label}..." if command[1] == "s3" else f"Requesting {label}...")
            result = run(command)
            if result.returncode != 0:
                after = (
                    "The files are uploaded; only clearing CloudFront's cache failed. Run the "
                    "script again, or wait: index.html is only held for about a second"
                    if command[1] == "cloudfront"
                    else "Nothing after this step ran; running the script again is safe"
                )
                raise DeployError(f"{label} failed:\n{output_of(result)}\n{after}")
            if output_of(result):
                print(output_of(result))
    except DeployError as error:
        print(f"deploy_site: {error}", file=sys.stderr)
        return 1
    summary = ", ".join(f"{count} {suffix}" for suffix, count in counts.items() if count)
    verb = "Would upload" if args.dry_run else "Uploaded"
    print(f"{verb} {summary}, 3rdpartylicenses.txt and index.html. Site: {outputs.site_url}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
