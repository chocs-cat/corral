"""scripts/already_passed.py, which decides whether CI skips its checks on master."""

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
_spec = importlib.util.spec_from_file_location(
    "already_passed", ROOT / "scripts" / "already_passed.py"
)
assert _spec is not None
assert _spec.loader is not None
script = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(script)

PUSHED, MERGE = "a" * 40, "b" * 40
LOG = f"git fetch --depth=1 origin +{MERGE}:refs/remotes/pull/7/merge\n"


class GitHub:
    """The API's answers for one pull request run that passed on PUSHED's files."""

    def __init__(self) -> None:
        self.trees = {PUSHED: "same", MERGE: "same"}
        self.log = LOG
        self.jobs = {script.OK: "success", script.CHECKED: "success", "test": "success"}
        self.run = {
            "id": 1,
            "event": "pull_request",
            "conclusion": "success",
            "repository": {"id": 5},
            "head_repository": {"id": 5},
            "head_commit": {"tree_id": "same"},
        }

    def __call__(self, path: str) -> str:
        if path.startswith("git/commits/"):
            return json.dumps({"tree": {"sha": self.trees[path.rsplit("/", 1)[1]]}})
        if path.startswith("actions/workflows/ci.yml/runs?"):
            return json.dumps({"workflow_runs": [self.run]})
        if path.startswith("actions/runs/1/jobs"):
            jobs = [
                {"id": i, "name": n, "conclusion": c} for i, (n, c) in enumerate(self.jobs.items())
            ]
            return json.dumps({"total_count": len(jobs), "jobs": jobs})
        assert path == "actions/jobs/1/logs"
        return self.log


@pytest.fixture
def decide(tmp_path, monkeypatch):
    out = tmp_path / "output"
    out.touch()
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))

    def run(github) -> str:
        assert script.main(["o/r", PUSHED], github) == 0
        return out.read_text()

    return run


def test_identical_files_that_passed_skip_the_checks(decide):
    assert decide(GitHub()) == "code=false\n"


@pytest.mark.parametrize(
    "change",
    [
        lambda g: g.trees.update({PUSHED: "moved"}),  # no run on these files
        lambda g: g.trees.update({MERGE: "other"}),  # same branch, tested on another master
        lambda g: g.trees.pop(MERGE),  # a lookup that fails
        lambda g: g.run.update(head_repository={"id": 6}),
        lambda g: g.run.update(head_repository=None),  # a deleted fork
        lambda g: g.run.update(conclusion="failure"),
        lambda g: g.run.update(event="push"),
        lambda g: g.jobs.update({script.CHECKED: "skipped", "test": "skipped"}),  # docs only
        lambda g: g.jobs.update({"test": "skipped"}),
        lambda g: g.jobs.pop(script.OK),
        lambda g: setattr(g, "log", "nothing about a merge"),
    ],
)
def test_any_doubt_runs_them(decide, change):
    github = GitHub()
    change(github)
    assert decide(github) == ""


def test_the_job_names_are_the_workflows():
    """Renamed there only, the script would never find a run again."""
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
    assert f"name: {script.OK}\n" in workflow
    assert f"name: {script.CHECKED}\n" in workflow
