"""Tests for scripts/deploy_site.py. No real npm, terraform or aws: a fake runner records calls."""

import importlib.util
import json
import subprocess
import sys
from fnmatch import fnmatchcase
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "deploy_site.py"

_spec = importlib.util.spec_from_file_location("deploy_site", SCRIPT)
deploy = importlib.util.module_from_spec(_spec)
sys.modules["deploy_site"] = deploy
_spec.loader.exec_module(deploy)

BUCKET = "travel-guide-site-20260101000000000000000001"
DISTRIBUTION = "E1ABCDEF234567"
URL = "https://travel.example.com"
FAKE_ACCOUNT = "1" * 12  # built, so the secret scan doesn't see a literal account id
ENV = {"AWS_PROFILE": "test-profile"}
BUILT_FILES = ("index.html", "main-AB12.js", "chunk-CD34.js", "styles-EF56.css", "favicon.svg")


def outputs_json(**overrides) -> str:
    values = {"site_bucket": BUCKET, "distribution_id": DISTRIBUTION, "site_url": URL}
    values.update(overrides)
    return json.dumps({name: {"value": value} for name, value in values.items()})


def done(argv, returncode=0, stdout="", stderr=""):
    return subprocess.CompletedProcess(argv, returncode, stdout, stderr)


class FakeRunner:
    """Answers like the real tools; `fail` picks a call to fail with `error` as its stderr."""

    def __init__(self, *, fail=None, error="boom", branch="main", changes="", terraform=None):
        self.calls: list[list[str]] = []
        self.fail, self.error = fail, error
        self.branch, self.changes = branch, changes
        self.terraform = outputs_json() if terraform is None else terraform

    def __call__(self, argv, capture=True):
        self.calls.append(list(argv))
        if self.fail and self.fail(argv):
            return done(argv, 1, stderr=self.error)
        if argv[:2] == ["git", "rev-parse"]:
            return done(argv, stdout=f"{self.branch}\n")
        if argv[:2] == ["git", "status"]:
            return done(argv, stdout=self.changes)
        if argv[0] == "terraform":
            return done(argv, stdout=self.terraform)
        if argv[:2] == ["aws", "cloudfront"]:
            return done(argv, stdout="I2ABCDEF\tInProgress\n")
        return done(argv)

    def aws(self):
        return [call for call in self.calls if call[0] == "aws"]


def make_build(root: Path, files=BUILT_FILES) -> Path:
    build = root / deploy.BUILD
    build.mkdir(parents=True)
    for name in files:
        (build / name).parent.mkdir(parents=True, exist_ok=True)
        (build / name).write_text("x", encoding="utf-8")
    (root / deploy.LICENCES).write_text("licences", encoding="utf-8")
    return build


def run_main(tmp_path, runner, args=(), env=ENV, which=lambda name, path=None: f"/usr/bin/{name}"):
    return deploy.main(list(args), env=env, root=tmp_path, run=runner, which=which)


@pytest.fixture
def root(tmp_path):
    make_build(tmp_path)
    return tmp_path


def option(call, name):
    return call[call.index(name) + 1]


def test_steps_run_in_order_with_index_last_then_invalidation(root, capsys):
    runner = FakeRunner()

    assert run_main(root, runner) == 0

    kinds = [" ".join(call[:2]) if call[0] != sys.executable else "csp" for call in runner.calls]
    assert kinds == [
        "git rev-parse",
        "git status",
        "terraform -chdir=infra",
        "npm --prefix",
        "npm --prefix",
        "csp",
        "aws s3",
        "aws s3",
        "aws s3",
        "aws s3",
        "aws s3",
        "aws cloudfront",
    ]
    aws = runner.aws()
    assert [option(call, "--include") for call in aws[:3]] == ["*.js", "*.css", "*.svg"]
    assert aws[3][3:5] == [deploy.LICENCES, f"s3://{BUCKET}/3rdpartylicenses.txt"]
    assert aws[4][3:5] == [f"{deploy.BUILD}/index.html", f"s3://{BUCKET}/index.html"]
    assert option(aws[5], "--distribution-id") == DISTRIBUTION
    assert option(aws[5], "--paths") == "/*"
    out = capsys.readouterr().out
    assert "Uploaded 2 .js, 1 .css, 1 .svg, 3rdpartylicenses.txt and index.html" in out
    assert f"Site: {URL}" in out
    assert "I2ABCDEF\tInProgress" in out


@pytest.mark.parametrize(
    ("position", "content_type", "cache_control"),
    [
        (0, "text/javascript", "public,max-age=31536000,immutable"),
        (1, "text/css", "public,max-age=31536000,immutable"),
        (2, "image/svg+xml", "no-cache"),
        (3, "text/plain; charset=utf-8", "no-cache"),
        (4, "text/html; charset=utf-8", "no-cache"),
    ],
)
def test_each_upload_has_its_type_and_cache_header(root, position, content_type, cache_control):
    runner = FakeRunner()
    run_main(root, runner)

    call = runner.aws()[position]

    assert option(call, "--content-type") == content_type
    assert option(call, "--cache-control") == cache_control
    assert "--only-show-errors" in call


def test_recursive_uploads_exclude_everything_before_including_one_type(root):
    runner = FakeRunner()
    run_main(root, runner)

    for call in runner.aws()[:3]:
        assert call[3:6] == [deploy.BUILD, f"s3://{BUCKET}", "--recursive"]
        assert call.index("--exclude") < call.index("--include")
        assert option(call, "--exclude") == "*"


def test_every_built_file_matches_exactly_one_recursive_upload(tmp_path):
    files = (*BUILT_FILES, "media/chunk-GH78.js", "media/icon.svg")
    build = make_build(tmp_path, files)
    commands = deploy.upload_commands(BUCKET, deploy.classify(build, tmp_path / deploy.LICENCES))
    patterns = [option(argv, "--include") for _, argv in commands if "--recursive" in argv]

    for path in (p for p in build.rglob("*") if p.is_file()):
        relative = path.relative_to(build).as_posix()
        matches = [pattern for pattern in patterns if fnmatchcase(relative, pattern)]
        assert len(matches) == (0 if relative == "index.html" else 1), relative


@pytest.mark.parametrize("name", ["fonts/x.woff2", "main.js.map", "other.html", "extra.JS"])
def test_a_file_without_a_rule_stops_before_any_upload(tmp_path, capsys, name):
    make_build(tmp_path, (*BUILT_FILES, name))
    runner = FakeRunner()

    assert run_main(tmp_path, runner) == 1

    assert runner.aws() == []
    assert f"no upload rule for: {name}" in capsys.readouterr().err


@pytest.mark.parametrize(
    "files",
    [
        ("main-AB12.js", "styles-EF56.css"),  # no index.html
        ("index.html", "styles-EF56.css"),  # no .js
    ],
)
def test_an_incomplete_build_stops_before_any_upload(tmp_path, files):
    make_build(tmp_path, files)
    runner = FakeRunner()

    assert run_main(tmp_path, runner) == 1
    assert runner.aws() == []


def test_missing_licence_file_stops_before_any_upload(root):
    (root / deploy.LICENCES).unlink()
    runner = FakeRunner()

    assert run_main(root, runner) == 1
    assert runner.aws() == []


def test_dry_run_builds_and_checks_but_runs_no_aws(root, capsys):
    runner = FakeRunner()

    assert run_main(root, runner, ["--dry-run"]) == 0

    assert runner.aws() == []
    assert any(call[0] == "npm" for call in runner.calls)
    assert any(call[0] == sys.executable for call in runner.calls)
    out = capsys.readouterr().out
    assert out.count("[dry-run] aws ") == 6
    assert "'text/plain; charset=utf-8'" in out
    assert "--cache-control 'public,max-age=31536000,immutable'" in out
    assert "--exclude '*' --include '*.js'" in out
    assert "--paths '/*' --query 'Invalidation.[Id,Status]'" in out
    assert "Would upload 2 .js" in out


def test_no_credentials_stops_before_running_anything(root, capsys):
    runner = FakeRunner()

    assert run_main(root, runner, env={}) == 1

    assert runner.calls == []
    assert "AWS_PROFILE" in capsys.readouterr().err


def test_access_key_counts_as_signed_in(root):
    assert run_main(root, FakeRunner(), env={"AWS_ACCESS_KEY_ID": "x"}) == 0


def test_a_missing_tool_stops_before_running_anything(root, capsys):
    runner = FakeRunner()

    def which(name, path=None):
        return None if name == "aws" else f"/usr/bin/{name}"

    assert run_main(root, runner, which=which) == 1

    assert runner.calls == []
    assert "not found: aws" in capsys.readouterr().err


def test_terraform_env_var_is_used_when_set():
    tools = deploy.find_tools({"TERRAFORM": "C:/tools/terraform.exe"}, lambda name, path: name)

    assert tools["terraform"] == "C:/tools/terraform.exe"


def test_tools_are_looked_up_on_path_only():
    seen = []

    def which(name, path):
        seen.append(path)
        return name

    deploy.find_tools({"PATH": "/only/here"}, which)

    assert seen == ["/only/here"] * len(deploy.TOOLS)


@pytest.mark.parametrize(
    "fail",
    [
        lambda argv: argv[-1] == "build",
        lambda argv: argv[0] == sys.executable,
    ],
    ids=["build", "csp"],
)
def test_a_failed_build_or_csp_check_uploads_nothing(root, fail):
    runner = FakeRunner(fail=fail)

    assert run_main(root, runner) == 1
    assert runner.aws() == []


def test_terraform_failure_stops_before_the_build_with_a_sign_in_hint(root, capsys):
    runner = FakeRunner(fail=lambda argv: argv[0] == "terraform", error="token expired")

    assert run_main(root, runner) == 1

    assert not any(call[0] == "npm" for call in runner.calls)
    err = capsys.readouterr().err
    assert "token expired" in err
    assert "aws sso login" in err


@pytest.mark.parametrize(
    "terraform",
    [
        outputs_json(site_bucket="-delete-everything"),
        outputs_json(distribution_id="e1abc; rm"),
        outputs_json(site_url="http://travel.example.com"),
        json.dumps({"site_bucket": {"value": BUCKET}}),
        "not json",
    ],
    ids=["bucket", "distribution", "url", "missing", "not-json"],
)
def test_bad_terraform_outputs_stop_before_the_build(root, terraform):
    runner = FakeRunner(terraform=terraform)

    assert run_main(root, runner) == 1
    assert not any(call[0] == "npm" for call in runner.calls)


def test_a_failed_upload_stops_before_index_and_invalidation(root, capsys):
    runner = FakeRunner(fail=lambda argv: argv[:2] == ["aws", "s3"] and "*.css" in argv)

    assert run_main(root, runner) == 1

    aws = runner.aws()
    assert len(aws) == 2
    assert not any("index.html" in " ".join(call) for call in aws)
    assert "running the script again is safe" in capsys.readouterr().err


def test_aws_errors_are_printed_without_arn_email_or_account_id(root, capsys):
    error = (
        "An error occurred (AccessDenied) when calling the PutObject operation: User: "
        f"arn:aws:sts::{FAKE_ACCOUNT}:assumed-role/AWSReservedSSO_Admin_0a1b/someone@example.com "
        f"is not authorized to perform: s3:PutObject (account {FAKE_ACCOUNT}, "
        "contact someone@example.com)"
    )
    runner = FakeRunner(fail=lambda argv: argv[0] == "aws", error=error)

    assert run_main(root, runner) == 1

    err = capsys.readouterr().err
    assert FAKE_ACCOUNT not in err
    assert "someone@example.com" not in err
    assert "arn:aws" not in err
    assert "AccessDenied" in err
    assert "s3:PutObject" in err


def test_clean_main_prints_no_warning(root, capsys):
    run_main(root, FakeRunner())

    assert "Warning" not in capsys.readouterr().out


@pytest.mark.parametrize(
    ("runner", "warning"),
    [
        (FakeRunner(branch="feature/x"), "on branch feature/x, not main"),
        (FakeRunner(changes=" M frontend/src/app.ts\n"), "uncommitted changes"),
    ],
    ids=["branch", "dirty"],
)
def test_git_state_warns_but_still_deploys(root, capsys, runner, warning):
    assert run_main(root, runner) == 0

    assert warning in capsys.readouterr().out
    assert len(runner.aws()) == 6


def test_script_runs_isolated_with_stdlib_only():
    result = subprocess.run(
        [sys.executable, "-I", str(SCRIPT), "--help"],
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 0
    assert "--dry-run" in result.stdout


def test_printable_quotes_what_powershell_would_split():
    command = ["aws", "s3", "cp", "a b", "x,y", "it's", "plain-value_1.js"]

    assert deploy.printable(command) == "aws s3 cp 'a b' 'x,y' 'it''s' plain-value_1.js"


def test_a_failed_invalidation_says_the_files_are_uploaded(root, capsys):
    runner = FakeRunner(fail=lambda argv: argv[:2] == ["aws", "cloudfront"])

    assert run_main(root, runner) == 1

    assert "The files are uploaded" in capsys.readouterr().err


def test_real_runner_passes_arguments_intact_in_the_root_folder(tmp_path):
    run = deploy.make_runner({"py": sys.executable}, tmp_path)
    code = "import os, sys; print(os.getcwd()); print(sys.argv[1:])"

    result = run(["py", "-c", code, "*", "text/plain; charset=utf-8", "a,b"])

    cwd, arguments = result.stdout.splitlines()
    assert Path(cwd).resolve() == tmp_path.resolve()
    assert arguments == "['*', 'text/plain; charset=utf-8', 'a,b']"


def test_real_runner_turns_a_missing_program_into_a_deploy_error(tmp_path):
    run = deploy.make_runner({"nothing": str(tmp_path / "no-such-program")}, tmp_path)

    with pytest.raises(deploy.DeployError, match="could not run nothing"):
        run(["nothing"])
