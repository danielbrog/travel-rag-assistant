"""Tests for scripts/deploy_backend.py and scripts/deploy_common.py's runner. No real git,
docker, terraform or aws: a fake runner records calls."""

import importlib.util
import io
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "deploy_backend.py"

_spec = importlib.util.spec_from_file_location("deploy_backend", SCRIPT)
deploy = importlib.util.module_from_spec(_spec)
sys.modules["deploy_backend"] = deploy
_spec.loader.exec_module(deploy)
common = sys.modules["deploy_common"]

FAKE_ACCOUNT = "1" * 12  # built, so the secret scan doesn't see a literal account id
REGION = "us-east-2"
REGISTRY = f"{FAKE_ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com"
REPO_URL = f"{REGISTRY}/travel-guide-backend"
COMMIT = "abcdef012345" + "6" * 28
TAG = COMMIT[:12]
OLD_TAG = "0123456789ab"
TOKEN = "ecr-login-token-value"
FUNCTION = "travel-guide-backend"
ENV = {"AWS_PROFILE": "test-profile"}


def outputs_json(**values) -> str:
    values = {"ecr_repository_url": REPO_URL, **values}
    return json.dumps({name: {"value": value, "sensitive": True} for name, value in values.items()})


def done(argv, returncode=0, stdout="", stderr=""):
    return subprocess.CompletedProcess(argv, returncode, stdout, stderr)


class FakeRunner:
    """Answers like the real tools; `fail` picks a call to fail with `error` as its stderr."""

    def __init__(
        self,
        *,
        fail=None,
        error="boom",
        commit=COMMIT,
        status="",
        ignored="",
        terraform=None,
        exists=False,
        branch="main",
    ):
        self.calls: list[list[str]] = []
        self.inputs: list[tuple[list[str], str | None]] = []
        self.streamed: list[list[str]] = []
        self.envs: list[tuple[list[str], dict | None]] = []
        self.settings_at_login = None
        self.fail, self.error = fail, error
        self.commit, self.status, self.ignored, self.branch = commit, status, ignored, branch
        self.terraform = outputs_json() if terraform is None else terraform
        self.exists = exists

    def __call__(self, argv, capture=True, input=None, stream=False, extra_env=None):
        self.calls.append(list(argv))
        self.inputs.append((list(argv), input))
        self.envs.append((list(argv), extra_env))
        if argv[:2] == ["docker", "login"] and extra_env:
            config = Path(extra_env["DOCKER_CONFIG"], "config.json")
            self.settings_at_login = json.loads(config.read_text(encoding="utf-8"))
        if stream:
            self.streamed.append(list(argv))
        if self.fail and self.fail(argv):
            return done(argv, 1, stderr=self.error)
        if argv[:3] == ["git", "rev-parse", "HEAD"]:
            return done(argv, stdout=f"{self.commit}\n")
        if argv[:2] == ["git", "rev-parse"]:
            return done(argv, stdout=f"{self.branch}\n")
        if argv[:2] == ["git", "status"]:
            return done(argv, stdout=self.status if "backend" in argv else "")
        if argv[:2] == ["git", "ls-files"]:
            return done(argv, stdout=self.ignored)
        if argv[0] == "terraform":
            return done(argv, stdout=self.terraform)
        if argv[:3] == ["aws", "ecr", "describe-images"]:
            if self.exists:
                return done(argv, stdout=f"{TAG}\n")
            return done(argv, 254, stderr="An error occurred (ImageNotFoundException) ...")
        if argv[:3] == ["aws", "ecr", "get-login-password"]:
            return done(argv, stdout=f"{TOKEN}\n")
        if argv[:3] == ["aws", "lambda", "update-function-code"]:
            return done(argv, stdout="InProgress\n")
        return done(argv)

    def kinds(self):
        return [
            " ".join(call[:3]) if call[0] == "aws" else " ".join(call[:2]) for call in self.calls
        ]

    def find(self, *prefix):
        return [call for call in self.calls if call[: len(prefix)] == list(prefix)]

    def env_of(self, *prefix):
        return [env for call, env in self.envs if call[: len(prefix)] == list(prefix)]

    def settings_folder(self):
        return Path(self.env_of("docker", "login")[0]["DOCKER_CONFIG"])


def run_main(runner, args=(), env=ENV, which=lambda name, path=None: f"/usr/bin/{name}"):
    return deploy.main(list(args), env=env, root=REPO_ROOT, run=runner, which=which)


def option(call, name):
    return call[call.index(name) + 1]


PREFLIGHT = ["docker info", "git rev-parse", "git status", "git ls-files"]
PREFLIGHT += ["git rev-parse", "git status", "terraform -chdir=infra"]


def test_push_only_prints_the_tag_and_skips_the_lambda(capsys):
    runner = FakeRunner()

    assert run_main(runner) == 0

    assert runner.kinds()[: len(PREFLIGHT)] == PREFLIGHT
    out = capsys.readouterr().out
    assert f"Image tag: {TAG} (pushed)" in out
    assert "No Lambda yet (slice 12d): pushed only." in out


def test_push_only_order_builds_before_logging_in():
    runner = FakeRunner()

    run_main(runner)

    assert runner.kinds()[len(PREFLIGHT) :] == [
        "aws ecr describe-images",
        "docker build",
        "aws ecr get-login-password",
        "docker login",
        "docker tag",
        "docker push",
    ]


def test_with_a_function_it_updates_the_lambda_and_waits(capsys):
    runner = FakeRunner(terraform=outputs_json(lambda_function_name=FUNCTION))

    assert run_main(runner) == 0

    assert runner.kinds()[-3:] == [
        "docker push",
        "aws lambda update-function-code",
        "aws lambda wait",
    ]
    update = runner.find("aws", "lambda", "update-function-code")[0]
    assert option(update, "--image-uri") == f"{REPO_URL}:{TAG}"
    assert option(update, "--query") == "LastUpdateStatus"
    assert option(update, "--function-name") == FUNCTION
    assert f"Done: the Lambda runs {TAG}." in capsys.readouterr().out


def test_every_aws_call_names_the_region():
    runner = FakeRunner(terraform=outputs_json(lambda_function_name=FUNCTION))

    run_main(runner)

    aws = [call for call in runner.calls if call[0] == "aws"]
    assert len(aws) == 4
    assert all(option(call, "--region") == REGION for call in aws)


def test_build_matches_ci_and_tags_with_the_commit():
    runner = FakeRunner()

    run_main(runner)

    build = runner.find("docker", "build")[0]
    assert build[2:6] == ["--pull", "--platform", "linux/amd64", "--provenance=false"]
    assert build[-3:] == ["-t", f"travel-guide-backend:{TAG}", "backend"]
    assert "--build-context" not in build
    assert runner.find("docker", "push")[0] == ["docker", "push", f"{REPO_URL}:{TAG}"]
    assert build in runner.streamed and runner.find("docker", "push")[0] in runner.streamed


def test_a_longer_commit_is_cut_to_12_characters():
    runner = FakeRunner(commit="fedcba987654" + "3" * 52)

    run_main(runner)

    assert runner.find("docker", "push")[0][-1].endswith(":fedcba987654")


def test_an_existing_tag_skips_build_and_push(capsys):
    runner = FakeRunner(exists=True, terraform=outputs_json(lambda_function_name=FUNCTION))

    assert run_main(runner) == 0

    assert not runner.find("docker", "build") and not runner.find("docker", "login")
    assert runner.find("aws", "lambda", "update-function-code")
    assert f"Image tag: {TAG} (already in ECR)" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("error", "message"),
    [
        ("An error occurred (RepositoryNotFoundException)", "apply infra/ first"),
        ("An error occurred (AccessDeniedException)", "couldn't check ECR"),
    ],
)
def test_other_describe_images_errors_stop(capsys, error, message):
    runner = FakeRunner(
        fail=lambda argv: argv[:3] == ["aws", "ecr", "describe-images"], error=error
    )

    assert run_main(runner) == 1

    assert message in capsys.readouterr().err
    assert not runner.find("docker", "build")


def test_the_login_token_goes_through_stdin_only(capsys):
    runner = FakeRunner()

    run_main(runner)

    login = [(argv, given) for argv, given in runner.inputs if argv[:2] == ["docker", "login"]]
    assert login == [
        (["docker", "login", "--username", "AWS", "--password-stdin", REGISTRY], TOKEN)
    ]
    assert all(TOKEN not in " ".join(call) for call in runner.calls)
    captured = capsys.readouterr()
    assert TOKEN not in captured.out + captured.err


def test_docker_logs_in_with_a_throwaway_settings_folder_that_is_deleted_after():
    runner = FakeRunner()

    assert run_main(runner) == 0

    folder = runner.settings_folder()
    assert folder.name.startswith("deploy-backend-docker-") and not folder.exists()
    # The registry entry stops Docker falling back to Windows Credential Manager.
    assert runner.settings_at_login == {"auths": {REGISTRY: {}}}
    for kind in (("docker", "login"), ("docker", "tag"), ("docker", "push")):
        assert runner.env_of(*kind) == [{"DOCKER_CONFIG": str(folder)}]
    assert runner.env_of("docker", "build") == [None]
    assert all(env is None for call, env in runner.envs if call[0] != "docker")


def test_a_failed_login_still_deletes_the_settings_folder(capsys):
    runner = FakeRunner(fail=lambda argv: argv[:2] == ["docker", "login"], error="no")

    assert run_main(runner) == 1

    assert not runner.settings_folder().exists()
    assert not runner.find("docker", "push")
    assert "docker login failed" in capsys.readouterr().err


def test_a_failed_build_with_model_from_deletes_the_login(capsys):
    runner = FakeRunner(fail=lambda argv: argv[:2] == ["docker", "build"])

    assert run_main(runner, ["--model-from", OLD_TAG]) == 1

    assert not runner.settings_folder().exists()
    assert not runner.find("docker", "push")
    assert "nothing pushed" in capsys.readouterr().err


def test_a_folder_that_cannot_be_deleted_warns(capsys, monkeypatch):
    rmtree = shutil.rmtree

    def refuse(path):
        raise PermissionError(path)

    monkeypatch.setattr(deploy.shutil, "rmtree", refuse)
    runner = FakeRunner()

    assert run_main(runner) == 0

    out = capsys.readouterr().out
    assert f"Warning: couldn't delete {runner.settings_folder()}" in out
    assert "delete it by hand" in out
    rmtree(runner.settings_folder())


def test_a_failed_push_deletes_the_login_and_leaves_the_lambda_alone(capsys):
    runner = FakeRunner(
        fail=lambda argv: argv[:2] == ["docker", "push"],
        terraform=outputs_json(lambda_function_name=FUNCTION),
    )

    assert run_main(runner) == 1

    assert runner.kinds()[-1] == "docker push"
    assert not runner.settings_folder().exists()
    assert not runner.find("aws", "lambda")
    assert "the Lambda wasn't updated" in capsys.readouterr().err


def test_a_failed_build_pushes_nothing_and_never_logs_in(capsys):
    runner = FakeRunner(fail=lambda argv: argv[:2] == ["docker", "build"])

    assert run_main(runner) == 1

    assert not runner.find("docker", "login")
    assert "nothing pushed" in capsys.readouterr().err


def test_a_failed_lambda_wait_says_how_to_see_why(capsys):
    runner = FakeRunner(
        fail=lambda argv: argv[:3] == ["aws", "lambda", "wait"],
        terraform=outputs_json(lambda_function_name=FUNCTION),
    )

    assert run_main(runner) == 1

    err = capsys.readouterr().err
    assert "get-function-configuration" in err and f"--region {REGION}" in err
    assert "LastUpdateStatusReason" in err


@pytest.mark.parametrize(
    "files",
    [
        {"status": " M backend/src/travel_guide/answer.py\n"},
        {"status": "?? backend/src/travel_guide/new.py\n"},
        {"ignored": "backend/src/travel_guide/local_settings.py\0"},
        {"ignored": "backend/src/travel_guide/café.sql\0"},
    ],
    ids=["modified", "untracked", "ignored", "ignored-non-ascii"],
)
def test_files_outside_the_commit_refuse_a_real_run(capsys, files):
    runner = FakeRunner(**files)

    assert run_main(runner) == 1

    assert "Commit or remove them first" in capsys.readouterr().err
    assert not runner.find("terraform") and not runner.find("docker", "build")


def test_files_outside_the_commit_only_warn_in_a_dry_run(capsys):
    runner = FakeRunner(status="?? backend/src/travel_guide/new.py\n")

    assert run_main(runner, ["--dry-run"]) == 0

    assert "A real run refuses" in capsys.readouterr().out
    assert runner.find("docker", "build")


def test_ignored_files_that_the_image_leaves_out_are_fine():
    runner = FakeRunner(ignored="backend/src/travel_guide/__pycache__/x.cpython-312.pyc\0")

    assert run_main(runner) == 0


def test_source_types_match_the_dockerignore():
    lines = (REPO_ROOT / "backend" / ".dockerignore").read_text(encoding="utf-8").splitlines()
    allowed = {line.removeprefix("!src/**/*") for line in lines if line.startswith("!src/**/*.")}

    assert set(deploy.SOURCE_TYPES) == allowed


def test_model_from_targets_the_dockerfiles_model_stage():
    # --build-context model=... replaces the stage named `model`; a rename would silently
    # make --model-from download from Hugging Face again.
    dockerfile = (REPO_ROOT / "backend" / "Dockerfile").read_text(encoding="utf-8")

    assert " AS model\n" in dockerfile
    assert "COPY --from=model /opt/models " in dockerfile


@pytest.mark.parametrize(
    "failing",
    [["git", "rev-parse", "HEAD"], ["git", "status"], ["git", "ls-files"]],
    ids=["rev-parse", "status", "ls-files"],
)
def test_a_failed_git_call_stops_even_a_dry_run(capsys, failing):
    runner = FakeRunner(fail=lambda argv: argv[: len(failing)] == failing)

    assert run_main(runner, ["--dry-run"]) == 1

    assert not runner.find("docker", "build")


def test_a_feature_branch_warns(capsys):
    runner = FakeRunner(branch="feature/x")

    assert run_main(runner) == 0

    assert "on branch feature/x, not main" in capsys.readouterr().out


def test_docker_down_says_to_start_docker_desktop(capsys):
    runner = FakeRunner(fail=lambda argv: argv[:2] == ["docker", "info"])

    assert run_main(runner) == 1

    assert "start Docker Desktop" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("terraform", "message"),
    [
        (json.dumps({}), "no output ecr_repository_url"),
        (outputs_json(ecr_repository_url="https://example.com/x"), "looks wrong"),
        (outputs_json(lambda_function_name="bad name!"), "lambda_function_name looks wrong"),
        ("not json", "didn't return JSON"),
    ],
    ids=["missing", "bad-url", "bad-function", "not-json"],
)
def test_bad_terraform_outputs_stop_before_any_aws_call(capsys, terraform, message):
    runner = FakeRunner(terraform=terraform)

    assert run_main(runner) == 1

    assert message in capsys.readouterr().err
    assert not [call for call in runner.calls if call[0] == "aws"]


def test_the_account_id_is_masked_in_everything_printed(capsys):
    runner = FakeRunner(terraform=outputs_json(lambda_function_name=FUNCTION))

    run_main(runner, ["--dry-run"])
    run_main(runner)

    captured = capsys.readouterr()
    assert FAKE_ACCOUNT not in captured.out + captured.err
    assert "[account-id].dkr.ecr" in captured.out


def test_an_all_digit_tag_is_printed_unmasked(capsys):
    digits = "1" * 12  # the same 12-digit shape the account id masking looks for
    runner = FakeRunner(commit=digits + "2" * 28)

    run_main(runner)

    assert f"Image tag: {digits} (pushed)" in capsys.readouterr().out


def test_a_dry_run_builds_but_calls_no_aws(capsys):
    runner = FakeRunner(terraform=outputs_json(lambda_function_name=FUNCTION))

    assert run_main(runner, ["--dry-run"]) == 0

    assert runner.find("docker", "build")
    assert not [call for call in runner.calls if call[0] == "aws"]
    assert not runner.find("docker", "login") and not runner.find("docker", "push")
    out = capsys.readouterr().out
    assert "[dry-run] aws ecr get-login-password --region us-east-2 | docker login" in out
    assert "[dry-run] aws lambda update-function-code" in out
    assert "DOCKER_CONFIG set to a throwaway folder" in out
    assert f"Image tag: {TAG} (built, not pushed)" in out


def test_model_from_adds_the_build_context_and_logs_in_first():
    runner = FakeRunner()

    assert run_main(runner, ["--model-from", OLD_TAG]) == 0

    build = runner.find("docker", "build")[0]
    assert option(build, "--build-context") == f"model=docker-image://{REPO_URL}:{OLD_TAG}"
    kinds = runner.kinds()
    assert kinds.index("docker login") < kinds.index("docker build")
    assert kinds.count("docker login") == 1 and kinds[-1] == "docker push"
    # The build reads the model image from ECR, so it needs the login's settings folder.
    assert runner.env_of("docker", "build") == runner.env_of("docker", "login")
    assert not runner.settings_folder().exists()


def test_model_from_in_a_dry_run_logs_in_and_pushes_nothing():
    runner = FakeRunner()

    assert run_main(runner, ["--dry-run", "--model-from", OLD_TAG]) == 0

    assert runner.kinds()[len(PREFLIGHT) :] == [
        "aws ecr get-login-password",
        "docker login",
        "docker build",
    ]
    assert not runner.settings_folder().exists()


def test_model_from_is_not_used_when_the_tag_is_already_pushed(capsys):
    runner = FakeRunner(exists=True)

    assert run_main(runner, ["--model-from", OLD_TAG]) == 0

    assert not runner.find("docker", "build")
    assert f"--model-from not used: {TAG} is already pushed" in capsys.readouterr().out


@pytest.mark.parametrize("tag", ["0123456789AB", "0123456789a", "latest"])
def test_model_from_rejects_anything_but_a_12_hex_tag(tag):
    with pytest.raises(SystemExit) as exit_info:
        run_main(FakeRunner(), ["--model-from", tag])

    assert exit_info.value.code == 2


def test_script_runs_isolated_with_stdlib_only():
    result = subprocess.run(
        [sys.executable, "-I", str(SCRIPT), "--help"], capture_output=True, text=True, timeout=60
    )

    assert result.returncode == 0
    assert "--model-from" in result.stdout


def test_real_runner_streams_output_masked_and_passes_input(tmp_path, capsys):
    run = common.make_runner({"py": sys.executable}, tmp_path)
    code = "import sys; print('pushing to ' + sys.argv[1]); print('err', file=sys.stderr)"

    result = run(["py", "-c", code, REGISTRY], stream=True)
    echoed = run(["py", "-c", "import sys; print(sys.stdin.read())"], input="secret-in")

    assert result.returncode == 0
    out = capsys.readouterr().out
    assert "pushing to [account-id].dkr.ecr" in out and "err" in out
    assert FAKE_ACCOUNT not in out
    assert echoed.stdout.strip() == "secret-in"
    show = "import os; print(os.environ['DOCKER_CONFIG'], 'PATH' in os.environ)"
    assert run(["py", "-c", show], extra_env={"DOCKER_CONFIG": "x"}).stdout.split() == [
        "x",
        "True",
    ]
    capsys.readouterr()
    run(["py", "-c", show], stream=True, extra_env={"DOCKER_CONFIG": "x"})
    assert "x True" in capsys.readouterr().out
    assert run(["py", "-c", "raise SystemExit(3)"], stream=True).returncode == 3


def test_print_safely_replaces_what_the_console_cannot_encode():
    raw = io.BytesIO()
    stream = io.TextIOWrapper(raw, encoding="cp1252", newline="\n")

    common.print_safely("progress █ 50% → done", stream)

    assert raw.getvalue().decode("cp1252") == "progress ? 50% ? done\n"
