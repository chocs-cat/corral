"""Whether CI already passed on a commit's exact files, in a pull request's run.

    GITHUB_TOKEN=$(gh auth token) python3 scripts/already_passed.py chocs-cat/corral SHA

CI runs this on a push to master (DEC-39). When it finds such a run it writes
`code=false` to $GITHUB_OUTPUT, which skips lint, test and package. It says no
whenever it isn't sure, and always exits 0: a no only means the checks run.

A pull request's run checks out GitHub's merge of the branch into master, not
the branch itself, and the API doesn't say which merge that was. The run's own
checkout log does, so the tree compared is the one that was tested, even when
master moved or the pull request changed its base in between.

Standard library only, so the job needs no setup.
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.request
from collections.abc import Callable
from pathlib import Path

API = "https://api.github.com"
OK = "CI passed"  # the check that judges the others, as ci.yml names it
CHECKED = "lint (ruff, ty)"  # a job that checks the code out, with a short log
RUNS = 50  # how many recent passing runs to look through
FETCHED = re.compile(r"\+([0-9a-f]{40}):refs/remotes/pull/\d+/merge\b")

Fetch = Callable[[str], str]


def fetcher(repo: str, token: str) -> Fetch:
    def fetch(path: str) -> str:
        req = urllib.request.Request(f"{API}/repos/{repo}/{path}")
        # Not sent on to the storage host a log's URL redirects to.
        req.add_unredirected_header("Authorization", f"Bearer {token}")
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.read().decode("utf-8", "replace")

    return fetch


def tree_of(fetch: Fetch, sha: str) -> str:
    return json.loads(fetch(f"git/commits/{sha}"))["tree"]["sha"]


def refusal(fetch: Fetch, run: dict, tree: str) -> str:
    """Why this run doesn't vouch for `tree`; empty when it does."""
    if run["event"] != "pull_request" or run["conclusion"] != "success":
        return "not a pull request run that passed"
    if (run["head_repository"] or {}).get("id") != run["repository"]["id"]:
        return "from a fork"
    page = json.loads(fetch(f"actions/runs/{run['id']}/jobs?per_page=100"))
    jobs = {j["name"]: j for j in page["jobs"]}
    if len(jobs) != page["total_count"] or not {OK, CHECKED} <= jobs.keys():
        return "its jobs aren't the ones expected"
    # A docs-only pull request skips the checks, so its run vouches for nothing.
    if any(j["conclusion"] != "success" for j in jobs.values()):
        return "it didn't run every job"
    tested = FETCHED.search(fetch(f"actions/jobs/{jobs[CHECKED]['id']}/logs"))
    if not tested:
        return "its log doesn't say which commit it tested"
    if tree_of(fetch, tested[1]) != tree:
        return "it tested other files"
    return ""


def passed_run(fetch: Fetch, sha: str) -> int | None:
    """The id of a pull request run that passed on the files of commit `sha`."""
    tree = tree_of(fetch, sha)
    query = f"event=pull_request&status=success&per_page={RUNS}"
    runs = json.loads(fetch(f"actions/workflows/ci.yml/runs?{query}"))["workflow_runs"]
    # Only a branch that was up to date can match, and its own tree is then the
    # merge's: no need to read every run's log.
    for run in runs:
        if run["head_commit"]["tree_id"] != tree:
            continue
        why = refusal(fetch, run, tree)
        if not why:
            return run["id"]
        print(f"run {run['id']} doesn't count: {why}")
    return None


def main(argv: list[str], fetch: Fetch | None = None) -> int:
    repo, sha = argv
    try:
        run = passed_run(fetch or fetcher(repo, os.environ["GITHUB_TOKEN"]), sha)
    except Exception as e:  # any doubt at all means running the checks
        print(f"couldn't tell ({type(e).__name__}: {e}): running every check")
        return 0
    if run is None:
        print("no pull request run passed on these files: running every check")
        return 0
    print(
        f"these files passed in https://github.com/{repo}/actions/runs/{run}: skipping the checks"
    )
    if out := os.environ.get("GITHUB_OUTPUT"):
        with Path(out).open("a") as f:
            f.write("code=false\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
