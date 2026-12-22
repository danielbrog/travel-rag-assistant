"""Helpers shared by scripts/deploy_site.py and scripts/deploy_backend.py.

Both scripts run AWS, Terraform and build tools as subprocesses (no shell), print their output
with ARNs, email addresses and account ids masked, and read Terraform's outputs. Run them with
`py -3 -I`: they add their own folder to sys.path to import this module.
"""

import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import TextIO

PLAIN_ARGUMENT = re.compile(r"[\w./:=@%+-]+")
ARN = re.compile(r"arn:aws[\w-]*:\S+")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
ACCOUNT_ID = re.compile(r"(?<!\d)\d{12}(?!\d)")

Runner = Callable[..., subprocess.CompletedProcess]


class DeployError(Exception):
    """A step failed; the message says why and what to do."""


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


def print_safely(text: str, stream: TextIO | None = None) -> None:
    """Print text, replacing characters the console can't encode (a redirected stdout on
    Windows is often cp1252, and `py -I` ignores PYTHONIOENCODING) instead of crashing."""
    stream = stream or sys.stdout
    encoding = getattr(stream, "encoding", None) or "utf-8"
    stream.write(text.encode(encoding, "replace").decode(encoding) + "\n")
    stream.flush()


def check_credentials(env: Mapping[str, str]) -> None:
    # Without one of these, aws and terraform quietly use the default profile, which may be
    # another account. AWS_ACCESS_KEY_ID is what CI's credential step sets.
    if not (env.get("AWS_PROFILE") or env.get("AWS_ACCESS_KEY_ID")):
        raise DeployError(
            "AWS_PROFILE isn't set: set it (docs/deployment.md section 3) and sign in with "
            "aws sso login"
        )


def find_tools(
    names: Sequence[str], env: Mapping[str, str], which: Callable[..., str | None]
) -> dict[str, str]:
    """Full paths of the tools, so Windows finds npm.cmd and aws.exe without a shell.
    PATH is passed explicitly: on Windows that stops which() looking in the current folder."""
    tools: dict[str, str] = {}
    missing = []
    for name in names:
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
    """run(argv) runs a tool in root. capture=False lets its output through untouched;
    stream=True prints each output line masked as it arrives (docker build and push name the
    registry, which holds the account id); input= is sent to its stdin; extra_env= adds
    environment variables for this one command."""

    def run(
        argv: list[str],
        capture: bool = True,
        input: str | None = None,
        stream: bool = False,
        extra_env: Mapping[str, str] | None = None,
    ) -> subprocess.CompletedProcess:
        command = [tools.get(argv[0], argv[0]), *argv[1:]]
        env = {**os.environ, **extra_env} if extra_env else None
        text = {"text": True, "encoding": "utf-8", "errors": "replace", "env": env}
        try:
            if not stream:
                return subprocess.run(
                    command, cwd=root, capture_output=capture, input=input, check=False, **text
                )
            with subprocess.Popen(
                command,
                cwd=root,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                **text,
            ) as process:
                for line in process.stdout:
                    print_safely(redact(line.rstrip("\n")))
            return subprocess.CompletedProcess(argv, process.returncode, "", "")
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


def terraform_outputs(run: Runner) -> dict:
    """All of Terraform's outputs (sensitive ones in plain text); this read also proves the
    sign-in works."""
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
    if not isinstance(data, dict):
        raise DeployError("terraform output didn't return JSON: run it in infra/")
    return data


def output_value(data: Mapping, name: str, pattern: re.Pattern[str]) -> str:
    """One output's value, which must match pattern in full."""
    try:
        found = data[name]["value"]
    except (KeyError, TypeError) as error:
        raise DeployError(
            f"Terraform has no output {name}: apply infra/ first (docs/deployment.md)"
        ) from error
    if not isinstance(found, str) or not pattern.fullmatch(found):
        raise DeployError(f"Terraform output {name} looks wrong: check terraform output")
    return found
