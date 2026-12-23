"""Build the backend image, push it to ECR and point the Lambda at it (docs/deployment.md
section 9).

Usage, from the repository root, signed in to AWS (AWS_PROFILE set, `aws sso login` done) and
with Docker Desktop running:
    py -3 -I scripts/deploy_backend.py --dry-run   # build and check, print the push commands
    py -3 -I scripts/deploy_backend.py             # build, push, update the Lambda
    py -3 -I scripts/deploy_backend.py --model-from <tag>   # reuse that image's model files

Steps: check the tools, Docker and the sign-in; refuse when backend/ has uncommitted, untracked
or git-ignored source files (the image is tagged with the commit, and tags can't be reused);
read the repository, the Lambda and the API address from Terraform; skip the build when ECR
already has this commit; build (the Dockerfile checks the model files); log in and push, with
the login kept in a throwaway Docker settings folder that is deleted after; note the tag the
Lambda runs now (for the rollback hint), update the Lambda and wait for it; then check
GET /api/health and warm the new copy with POST /api/warm. The tag is printed unmasked; the API
address never is (it is a sensitive output).
Output is printed with ARNs, email addresses and account ids masked.

Exit codes: 0 done (also when /api/warm got no app reply in time: a warning, as the first load
may be slow), 1 a step or check failed, 2 bad arguments.
"""

import argparse
import contextlib
import http.client
import json
import os
import re
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import NamedTuple

sys.path.append(str(Path(__file__).resolve().parent))  # `py -I` leaves the script's folder out

import deploy_common
from deploy_common import (
    DeployError,
    Runner,
    check_credentials,
    make_runner,
    output_of,
    output_value,
    printable,
    redact,
    terraform_outputs,
    warn_about_git_state,
)

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ("git", "terraform", "docker", "aws")
LOCAL_IMAGE = "travel-guide-backend"
# The file types backend/.dockerignore lets into the image from src/ (a test keeps them equal).
SOURCE_TYPES = (".py", ".sql", ".toml")

TAG = re.compile(r"[0-9a-f]{12}")
COMMIT = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")  # SHA-1, or SHA-256 repositories
REPOSITORY_URL = re.compile(
    r"(?P<registry>\d{12}\.dkr\.ecr\.(?P<region>[a-z]{2}(?:-[a-z]+)+-\d)\.amazonaws\.com)"
    r"/(?P<name>[a-z0-9][a-z0-9._/-]*)"
)
FUNCTION_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")
API_URL = re.compile(r"https://[a-z0-9]{10}\.execute-api\.[a-z]{2}(?:-[a-z]+)+-\d\.amazonaws\.com")

# The checks after the update. 35 s covers the gateway's 30 s; tries are spaced so a slow first
# copy can finish starting. Codes from the app are shown only if they look like ours.
CHECK_TIMEOUT_S = 35
HEALTH_TRIES, HEALTH_GAP_S = 3, 5
WARM_TRIES, WARM_GAP_S = 3, 10
OK = {"status": "ok"}
APP_CODE = re.compile(r"[a-z_]{1,40}")
WARM_CURL = (
    'curl.exe -i --max-time 40 -X POST -H "content-length: 0" '
    '"$(terraform -chdir=infra output -raw api_url)/api/warm"'
)

Urlopen = Callable[..., object]


class Target(NamedTuple):
    repository_url: str
    registry: str
    region: str
    name: str
    function: str | None
    api_url: str | None = None


class Reply(NamedTuple):
    """One check's outcome: status None means no HTTP reply (error: the cause's class name)."""

    status: int | None
    body: object = None  # the parsed JSON, or None
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.status == 200 and self.body == OK

    @property
    def app_code(self) -> str | None:
        """The app's error code ({code, message}); the gateway's own errors carry none."""
        code = self.body.get("code") if isinstance(self.body, dict) else None
        return code if isinstance(code, str) and APP_CODE.fullmatch(code) else None

    def describe(self) -> str:
        if self.status is None:
            return f"no reply ({self.error})"
        if self.status == 200 and not self.ok:
            return "HTTP 200, not the expected reply"
        return f"HTTP {self.status}" + (f" {self.app_code}" if self.app_code else "")


def find_tools(env: Mapping[str, str], which: Callable[..., str | None]) -> dict[str, str]:
    return deploy_common.find_tools(TOOLS, env, which)


def model_tag(value: str) -> str:
    if not TAG.fullmatch(value):
        raise argparse.ArgumentTypeError("expected an image tag: 12 lowercase hex characters")
    return value


def check_docker(run: Runner) -> None:
    if run(["docker", "info", "--format", "{{.ServerVersion}}"]).returncode != 0:
        raise DeployError("Docker isn't running: start Docker Desktop and try again")


def commit_tag(run: Runner) -> str:
    """The first 12 characters of HEAD (`--short=12` can return more when 12 is ambiguous)."""
    result = run(["git", "rev-parse", "HEAD"])
    commit = result.stdout.strip()
    if result.returncode != 0 or not COMMIT.fullmatch(commit):
        raise DeployError(f"couldn't read the git commit:\n{output_of(result)}")
    return commit[:12]


def check_sources(run: Runner, dry_run: bool) -> None:
    """Refuse (dry run: warn) when the build would hold files that aren't in the commit."""
    status = run(["git", "status", "--porcelain", "--untracked-files=all", "--", "backend"])
    ignored = run(
        [
            "git",
            "ls-files",
            "-z",
            "--others",
            "--ignored",
            "--exclude-standard",
            "--",
            "backend/src",
        ]
    )
    for result in (status, ignored):
        if result.returncode != 0:
            raise DeployError(f"git failed:\n{output_of(result)}")
    problems = []
    changed = [line for line in status.stdout.splitlines() if line.strip()]
    if changed:
        problems.append("uncommitted or untracked files in backend/:\n  " + "\n  ".join(changed))
    # -z: names unquoted and NUL-separated, so a non-ASCII name still ends in its suffix.
    hidden = [path for path in ignored.stdout.split("\0") if path.endswith(SOURCE_TYPES)]
    if hidden:
        problems.append(
            "git-ignored source files that would go into the image:\n  " + "\n  ".join(hidden)
        )
    if not problems:
        return
    message = "\n".join(problems)
    if dry_run:
        print(f"Warning: {message}\nA real run refuses until they are committed or removed.")
        return
    raise DeployError(
        f"{message}\nCommit or remove them first: the image is tagged with the commit, so it "
        "must hold exactly what the commit holds"
    )


def read_target(run: Runner) -> Target:
    data = terraform_outputs(run)
    url = output_value(data, "ecr_repository_url", REPOSITORY_URL)
    parts = REPOSITORY_URL.fullmatch(url)
    function = api_url = None
    if "lambda_function_name" in data:
        function = output_value(data, "lambda_function_name", FUNCTION_NAME)
    if "api_url" in data:  # sensitive: checked, never printed
        api_url = output_value(data, "api_url", API_URL)
    return Target(url, parts["registry"], parts["region"], parts["name"], function, api_url)


def image_exists(run: Runner, target: Target, tag: str) -> bool:
    result = run(
        ["aws", "ecr", "describe-images", "--repository-name", target.name]
        + ["--image-ids", f"imageTag={tag}", "--region", target.region]
        + ["--query", "imageDetails[0].imageTags", "--output", "text"]
    )
    if result.returncode == 0:
        return True
    if "ImageNotFoundException" in (result.stderr or ""):
        return False
    if "RepositoryNotFoundException" in (result.stderr or ""):
        raise DeployError("the ECR repository doesn't exist yet: apply infra/ first")
    raise DeployError(f"couldn't check ECR for {tag}:\n{output_of(result)}")


def login_commands(target: Target) -> tuple[list[str], list[str]]:
    return (
        ["aws", "ecr", "get-login-password", "--region", target.region],
        ["docker", "login", "--username", "AWS", "--password-stdin", target.registry],
    )


def log_in(run: Runner, docker: Runner, target: Target) -> None:
    """The password goes from aws to docker through stdin; it is never printed."""
    get_password, docker_login = login_commands(target)
    password = run(get_password)
    if password.returncode != 0:
        raise DeployError(f"aws ecr get-login-password failed:\n{redact(password.stderr or '')}")
    result = docker(docker_login, input=password.stdout.strip())
    if result.returncode != 0:
        raise DeployError(f"docker login failed:\n{redact((result.stderr or '').strip())}")


@contextlib.contextmanager
def ecr_login(run: Runner, target: Target) -> Iterator[Runner]:
    """Log docker in to ECR for the block; yields the runner the docker commands must use.

    The login is saved in a throwaway Docker settings folder (DOCKER_CONFIG), deleted after, not
    in your own: Docker Desktop saves logins in Windows Credential Manager, which refuses ECR's
    password (it holds at most 2,560 bytes). The folder is private to your account
    (administrators can still read it). These docker commands use Docker's default context,
    not one chosen with `docker context use`: on Docker Desktop both reach the same engine.
    """
    folder = tempfile.mkdtemp(prefix="deploy-backend-docker-")
    try:
        # With no auths, credsStore or credHelpers in its settings, Docker falls back to
        # Credential Manager anyway; an entry for the registry keeps the login in this file.
        settings = {"auths": {target.registry: {}}}
        Path(folder, "config.json").write_text(json.dumps(settings), encoding="utf-8")

        def docker(argv: list[str], **options):
            return run(argv, extra_env={"DOCKER_CONFIG": folder}, **options)

        log_in(run, docker, target)
        yield docker
    finally:
        try:
            shutil.rmtree(folder)
        except OSError:
            print(
                f"Warning: couldn't delete {folder}, which holds the ECR login (valid for 12 "
                "hours): delete it by hand"
            )


def build_command(target: Target, tag: str, model_from: str | None) -> list[str]:
    command = ["docker", "build", "--pull", "--platform", "linux/amd64", "--provenance=false"]
    if model_from:
        # The named context replaces the Dockerfile's `model` stage; the model check still runs.
        command += ["--build-context", f"model=docker-image://{target.repository_url}:{model_from}"]
    return command + ["-t", f"{LOCAL_IMAGE}:{tag}", "backend"]


def push_commands(target: Target, tag: str) -> list[list[str]]:
    image = f"{target.repository_url}:{tag}"
    return [["docker", "tag", f"{LOCAL_IMAGE}:{tag}", image], ["docker", "push", image]]


def lambda_commands(target: Target, tag: str) -> list[list[str]]:
    # The query keeps the reply to one word: the full reply lists the function's environment
    # variables, ACCESS_CODE among them.
    return [
        ["aws", "lambda", "update-function-code", "--function-name", target.function]
        + ["--image-uri", f"{target.repository_url}:{tag}", "--region", target.region]
        + ["--query", "LastUpdateStatus", "--output", "text"],
        ["aws", "lambda", "wait", "function-updated", "--function-name", target.function]
        + ["--region", target.region],
    ]


def update_lambda(run: Runner, target: Target, tag: str) -> None:
    hint = printable(
        ["aws", "lambda", "get-function-configuration", "--function-name", target.function]
        + ["--region", target.region, "--query", "[LastUpdateStatus,LastUpdateStatusReason]"]
    )
    for command in lambda_commands(target, tag):
        print("Updating the Lambda..." if "update-function-code" in command else "Waiting...")
        result = run(command)
        if result.returncode != 0:
            raise DeployError(
                f"{command[2]} failed:\n{output_of(result)}\nThe image is pushed. See why with "
                f"{hint}, then run the script again"
            )


def running_tag_command(target: Target) -> list[str]:
    # The query keeps the reply to the image address: the full reply holds ACCESS_CODE.
    return ["aws", "lambda", "get-function", "--function-name", target.function] + [
        "--region",
        target.region,
        "--query",
        "Code.ImageUri",
        "--output",
        "text",
    ]


def running_tag(run: Runner, target: Target) -> str | None:
    """The tag the Lambda runs before the update, for the rollback hint; None if unknown."""
    result = run(running_tag_command(target))
    uri = result.stdout.strip() if result.returncode == 0 else ""
    prefix = f"{target.repository_url}:"
    tag = uri.removeprefix(prefix) if uri.startswith(prefix) else ""
    return tag if TAG.fullmatch(tag) else None


def request(url: str, urlopen: Urlopen, data: bytes | None = None) -> Reply:
    """GET (or POST with data) once. Never keeps an error's text: it can name the host."""
    req = urllib.request.Request(url, data=data, method="GET" if data is None else "POST")
    try:
        with urlopen(req, timeout=CHECK_TIMEOUT_S) as response:
            status, raw = response.status, response.read(1024)
    except urllib.error.HTTPError as error:  # an HTTP reply all the same
        status = error.code
        try:
            raw = error.read(1024)
        except (OSError, http.client.HTTPException):
            raw = b""
    except urllib.error.URLError as error:
        cause = error.reason if isinstance(error.reason, BaseException) else error
        return Reply(None, error=type(cause).__name__)
    except (OSError, http.client.HTTPException) as error:
        return Reply(None, error=type(error).__name__)
    try:
        body = json.loads(raw)
    except ValueError:
        body = None
    return Reply(status, body)


def try_route(
    url: str,
    name: str,
    urlopen: Urlopen,
    sleep: Callable,
    tries: int,
    gap: float,
    data: bytes | None = None,
) -> list[Reply]:
    """Up to `tries` requests, `gap` s apart, until one is ok; a POST that gets 404 stops."""
    print(f"Checking {name}...")
    replies: list[Reply] = []
    for n in range(1, tries + 1):
        if n > 1:
            sleep(gap)
        reply = request(url + name, urlopen, data)
        replies.append(reply)
        if reply.ok:
            print(f"{name} is ok.")
            break
        print(f"{name}: {reply.describe()} (try {n} of {tries})")
        if data is not None and reply.status == 404:
            break
    return replies


def logs_command(target: Target) -> str:
    return f"aws logs tail /aws/lambda/{target.function} --since 10m --region {target.region}"


def rollback(tag: str, previous: str | None) -> str:
    if previous and previous != tag:
        return (
            f"If the new image is failing, roll back to {previous}:\n"
            f"  git checkout {previous}\n  py -3 -I scripts/deploy_backend.py\n  git checkout main"
        )
    return "To roll back, deploy an earlier commit as in docs/deployment.md section 9."


def health_hint(reply: Reply) -> str:
    if reply.status is None:
        return "No HTTP reply: check your connection, DNS or proxy.\n"
    if reply.status == 429:
        return "HTTP 429: the throttle, or the function is stopped (section 11, Stop it).\n"
    if reply.status >= 500:
        return "Check the function isn't stopped (docs/deployment.md section 11, Stop it).\n"
    return ""


def check_after_update(
    target: Target, tag: str, previous: str | None, urlopen: Urlopen, sleep: Callable
) -> bool:
    """GET /api/health, then POST /api/warm. False (with a warning printed) when warm got no
    app reply in time; raises DeployError when either check shows the app failing."""
    url = target.api_url
    replies = try_route(url, "/api/health", urlopen, sleep, HEALTH_TRIES, HEALTH_GAP_S)
    last = replies[-1]
    if not last.ok:
        raise DeployError(
            f"/api/health failed {len(replies)} times (last: {last.describe()}). The Lambda now "
            f"runs {tag}.\n{health_hint(last)}Read the logs first: {logs_command(target)}\n"
            + rollback(tag, previous)
        )
    replies = try_route(url, "/api/warm", urlopen, sleep, WARM_TRIES, WARM_GAP_S, data=b"")
    if replies[-1].ok:
        return True
    if replies[-1].status == 404:
        raise DeployError(
            f"/api/warm isn't there (HTTP 404): the Lambda runs {tag}. Check this commit "
            "includes POST /api/warm"
        )
    # The gateway's own errors (429, a 5xx without an app code) and no reply at all: not the
    # app's answer, so maybe only slow. Anything else came from the app.
    failed = [
        r
        for r in replies
        if r.status is not None and not (r.status == 429 or (r.status >= 500 and not r.app_code))
    ]
    if failed:
        reply = failed[-1]
        setting = (
            "not_ready can also mean a setting (the SSM parameter or the Claude ids), which a "
            "rollback doesn't fix.\n"
            if reply.app_code == "not_ready"
            else ""
        )
        raise DeployError(
            f"/api/warm failed (last app reply: {reply.describe()}). The Lambda now runs {tag}.\n"
            f"{setting}Read the logs first (look for 'warm failed at'): {logs_command(target)}\n"
            + rollback(tag, previous)
        )
    print(
        f"Warning: deployed {tag}, but /api/warm got no app reply in {len(replies)} tries "
        f"(last: {replies[-1].describe()}). The first load may be slow.\n"
        f"Check the logs: {logs_command(target)}\n"
        f"Then try it again, from the repository root, signed in:\n  {WARM_CURL}\n"
        "Signs of a real failure: 'Runtime exited' in the logs, Max Memory Used near Memory "
        "Size, or that curl still failing after a few minutes.\n" + rollback(tag, previous)
    )
    return False


def run_build(run: Runner, target: Target, tag: str, model_from: str | None) -> None:
    if run(build_command(target, tag, model_from), stream=True).returncode != 0:
        raise DeployError(
            "docker build failed (see above): nothing pushed, the live app is unchanged. If the "
            "model check failed, see docs/deployment.md section 9"
        )


def push(docker: Runner, target: Target, tag: str) -> None:
    for command in push_commands(target, tag):
        if docker(command, stream=True).returncode != 0:
            raise DeployError(
                f"{command[1]} failed (see above): the Lambda wasn't updated. Running the "
                "script again is safe"
            )


def deploy(
    run: Runner,
    target: Target,
    tag: str,
    model_from: str | None,
    urlopen: Urlopen = urllib.request.urlopen,
    sleep: Callable = time.sleep,
) -> None:
    exists = image_exists(run, target, tag)
    if exists:
        print(f"Image {tag} is already in ECR: nothing to build or push.")
        if model_from:
            print(f"--model-from not used: {tag} is already pushed, nothing built.")
    elif model_from:
        with ecr_login(run, target) as docker:  # the build reads the model image from ECR
            run_build(docker, target, tag, model_from)
            push(docker, target, tag)
    else:
        run_build(run, target, tag, model_from)
        with ecr_login(run, target) as docker:
            push(docker, target, tag)
    print(f"Image tag: {tag} ({'already in ECR' if exists else 'pushed'})")
    if not target.function:
        print("No Lambda yet (slice 12d): pushed only.")
        return
    previous = running_tag(run, target)
    if previous:
        print(f"The Lambda runs {previous}; updating to {tag}.")
    update_lambda(run, target, tag)
    if not target.api_url:
        print("No api_url output (docs/deployment.md section 11): health and warm checks skipped.")
    elif not check_after_update(target, tag, previous, urlopen, sleep):
        return  # the warning is the last word: no "Done"
    print(f"Done: the Lambda runs {tag}.")


def dry_run(run: Runner, target: Target, tag: str, model_from: str | None) -> None:
    if model_from:
        with ecr_login(run, target) as docker:  # to read the model image; gone after the build
            run_build(docker, target, tag, model_from)
    else:
        run_build(run, target, tag, model_from)
    get_password, docker_login = login_commands(target)
    commands = [f"{printable(get_password)} | {printable(docker_login)}"]
    commands += [printable(command) for command in push_commands(target, tag)]
    if target.function:
        commands.append(printable(running_tag_command(target)))
        commands += [printable(command) for command in lambda_commands(target, tag)]
        if target.api_url:  # the address itself is never printed
            commands += [
                'GET /api/health on the api_url output (expects 200 {"status":"ok"})',
                'POST /api/warm on the api_url output (expects 200 {"status":"ok"})',
            ]
        else:
            commands.append("# no api_url output: health and warm checks skipped")
    for command in commands:
        print(redact(f"[dry-run] {command}"))
    print(
        "[dry-run] # the script runs the docker login, tag and push with DOCKER_CONFIG set to a "
        "throwaway folder; pasted as they are, the login fails on Windows"
    )
    print(f"Image tag: {tag} (built, not pushed)")


def main(
    argv: list[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    root: Path = ROOT,
    run: Runner | None = None,
    which: Callable[..., str | None] = shutil.which,
    urlopen: Urlopen = urllib.request.urlopen,
    sleep: Callable = time.sleep,
) -> int:
    parser = argparse.ArgumentParser(description="Build the backend image and deploy it.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="build and check, print the push and Lambda commands only (with --model-from it "
        "also logs in to ECR to read that image)",
    )
    parser.add_argument(
        "--model-from",
        type=model_tag,
        metavar="TAG",
        help="take the model files from this pushed image instead of downloading them (when "
        "the build's model check fails; docs/deployment.md section 9)",
    )
    args = parser.parse_args(argv)
    env = os.environ if env is None else env
    try:
        check_credentials(env)
        tools = find_tools(env, which)
        run = run or make_runner(tools, root)
        check_docker(run)
        tag = commit_tag(run)
        check_sources(run, args.dry_run)
        warn_about_git_state(run)
        target = read_target(run)
        if args.dry_run:
            dry_run(run, target, tag, args.model_from)
        else:
            deploy(run, target, tag, args.model_from, urlopen, sleep)
    except DeployError as error:
        print(f"deploy_backend: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
