"""The scripts that guard commits, branches and releases."""

import importlib.util
import subprocess
from pathlib import Path
from types import ModuleType

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def git(*args: str) -> None:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    hooks = ["-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false"]
    command = ["git", *identity, *hooks, *args]
    subprocess.run(command, check=True, capture_output=True)  # noqa: S603


def commit(path: str, text: str, message: str) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(text)
    git("add", path)
    git("commit", "-m", message)


@pytest.fixture
def repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    git("init", "-b", "dev")
    commit("src/a.py", "1", "feat: a")
    return tmp_path


@pytest.mark.parametrize(
    ("base", "head", "same", "allowed"),
    [
        ("dev", "fix/a", True, True),
        ("dev", "fix/a", False, True),
        ("beta", "dev", True, True),
        ("main", "beta", True, True),
        ("beta", "dev", False, False),
        ("main", "dev", True, False),
        ("beta", "fix/a", True, False),
        # Stacked pull requests, only between work branches of this repository.
        ("fix/other", "fix/a", True, True),
        ("feat/b", "chore/a", True, True),
        ("fix/other", "fix/a", False, False),
        ("fix/other", "beta", True, False),
        ("other", "fix/a", True, False),
    ],
)
def test_pr_branches(base: str, head: str, same: bool, allowed: bool) -> None:
    script = load("check_pr_branches")
    assert script.is_allowed(base, head, same_repository=same) is allowed


@pytest.mark.parametrize(
    ("message", "valid"),
    [
        ("chore(release): béta (#2)", True),
        # Promotions must be merged under a Conventional Commits title.
        ("Merge pull request #2 from x/dev", False),
    ],
)
def test_merge_commits_are_checked_on_the_branches(
    repository: Path, message: str, valid: bool
) -> None:
    script = load("check_commit_message")
    git("checkout", "-b", "beta")
    git("checkout", "dev")
    commit("src/b.py", "1", "fix: b")
    git("checkout", "beta")
    git("merge", "--no-ff", "dev", "-m", message)
    subjects = script.commit_subjects("HEAD~1..HEAD", first_parent=True)
    assert subjects == [message]
    assert script.is_conventional(subjects[0]) is valid
