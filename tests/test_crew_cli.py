"""`corral crew`: who may change what, and its output (DEC-40)."""

import json

import pytest

from corral import cli, crew
from tests.crew_helpers import hire, session, sit_in


@pytest.fixture
def ask(run, capsys):
    """ask(*argv) -> (exit code, the JSON result)."""

    def _ask(*argv):
        capsys.readouterr()
        code = run(*argv, "--json")
        return code, json.loads(capsys.readouterr().out)

    return _ask


@pytest.fixture
def show(ask):
    """show() -> the one crew `corral crew --json` lists."""

    def _show():
        code, out = ask("crew")
        assert (code, out["error"], len(out["crews"])) == (0, "", 1)
        return out["crews"][0]

    return _show


def test_the_crew_from_the_orchestrator_and_from_anywhere(
    herdr, cfg, root, boss, ask, show, monkeypatch
):
    pane = hire(herdr, cfg, root, "shop/api", issue=149)
    herdr.turn(pane, "working")
    code, res = ask("crew", "goal", "Release 0.18\nand triage bugs")
    assert (code, res["action"], res["error"]) == (0, "set", "")
    c = show()
    ws = herdr.panes[pane]["ws"]
    assert c == {
        "id": c["id"],
        "mine": True,
        "goal": "Release 0.18 and triage bugs",
        "ended": False,
        "orchestrator": {
            "pane": boss,
            "agent": c["orchestrator"]["agent"],
            "label": "💎",
            "workspace": herdr.panes[boss]["ws"],
            "workspace_label": "courses",
            "project": "courses",
            "status": "idle",
        },
        "workspaces": [{"id": ws, "label": "shop/api"}],
        "workers": [
            {
                "pane": pane,
                "agent": "claude-sonnet-medium",
                "label": "Sonnet•medium",
                "workspace": ws,
                "workspace_label": "shop/api",
                "project": "shop/api",
                "status": "working",
                "issue": 149,
                "pr": None,
                "question": "",
                "finished": False,
                "open": True,
                "added": False,
                "heads": "",
            }
        ],
    }
    monkeypatch.delenv("HERDR_PANE_ID")
    assert show() == {**c, "mine": False}
    del herdr.agents[pane]  # the agent quit; its pane is at a shell
    herdr.close_pane(boss)
    c = show()
    assert (c["orchestrator"], c["workers"][0]["status"]) == (None, "exited")


def test_no_crews(run, herdr, ask, capsys):
    assert ask("crew") == (0, {"crews": [], "error": ""})
    assert not crew.records_file(herdr.socket()).parent.exists()
    assert run("crew") == 0
    assert "no crews" in capsys.readouterr().out
    herdr.unavailable = True
    assert run("crew") == cli.EXIT_HERDR


def test_the_text_says_what_a_worker_is_on_and_needs(herdr, cfg, root, boss, run, capsys):
    pane = hire(herdr, cfg, root, issue=149, pr=168)
    run("crew", "report", pane, "--needs-you", "Shall I push?")
    capsys.readouterr()
    assert run("crew") == 0
    out = capsys.readouterr().out
    for text in ("💎", "Sonnet•medium", "#149", "PR #168", "Shall I push?"):
        assert text in out


def test_unreadable_records_fail_the_command(herdr, boss, ask):
    crew.records_file(herdr.socket()).write_text("{")
    code, out = ask("crew")
    assert (code, out["crews"]) == (cli.EXIT_FAILED, [])
    assert "crew records" in out["error"]
    code, out = ask("crew", "goal", "x")
    assert (code, out["action"]) == (cli.EXIT_FAILED, "failed")


@pytest.mark.parametrize(
    "argv",
    [("goal", "x"), ("add", "w1:p1"), ("report", "--issue", "1"), ("end",)],
    ids=lambda a: a[0],
)
def test_only_a_crews_own_sessions_change_it(herdr, cfg, root, boss, ask, run, monkeypatch, argv):
    pane = hire(herdr, cfg, root)
    before = crew.load(herdr.socket())
    outsider = session(herdr, root)
    sit_in(monkeypatch, herdr, outsider)
    code, res = ask("crew", *argv)
    assert (code, res["action"]) == (cli.EXIT_FAILED, "refused")
    assert res["error"]
    assert ask("crew", "report", pane, "--issue", "1")[0] == cli.EXIT_FAILED
    monkeypatch.delenv("HERDR_PANE_ID")
    herdr.unavailable = True  # a usage error whatever herdr's state
    assert run("crew", *argv) == cli.EXIT_USAGE
    assert crew.load(herdr.socket()) == before


# --- add -------------------------------------------------------------------------


def test_add_takes_a_live_agent_in_no_crew(herdr, cfg, root, boss, ask, show, monkeypatch):
    early = session(herdr, root)
    assert ask("crew", "add", early)[1]["action"] == "added"
    [w] = show()["workers"]
    assert (w["pane"], w["added"]) == (early, True)

    _, _, shell = herdr.create_workspace(str(root), "shell")
    other = session(herdr, root)
    sit_in(monkeypatch, herdr, other)
    assert ask("name-orchestrator")[0] == 0
    theirs = hire(herdr, cfg, root)
    sit_in(monkeypatch, herdr, boss)
    before = crew.load(herdr.socket())
    # In the crew already, itself, a shell, nothing, another head, another's worker.
    for pane in (early, boss, shell, "w99:p1", other, theirs):
        assert ask("crew", "add", pane)[0] == cli.EXIT_FAILED, pane
    assert crew.load(herdr.socket()) == before


# --- report ----------------------------------------------------------------------


def test_the_orchestrator_reports_on_its_workers(herdr, cfg, root, boss, ask, show):
    pane = hire(herdr, cfg, root)

    def said() -> tuple:
        [w] = show()["workers"]
        return w["issue"], w["pr"], w["question"]

    ask("crew", "report", pane, "--issue", "#149", "--needs-you", " Push\n now? ")
    assert said() == (149, None, "Push now?")
    ask("crew", "report", pane, "--pr", "168")  # leaves the rest as it is
    assert said() == (149, 168, "Push now?")
    ask("crew", "report", pane, "--issue", "", "--needs-you", "")
    assert said() == (None, 168, "")


@pytest.mark.parametrize("argv", [(), ("--issue", "abc"), ("--pr", "0"), ("--pr", "1.5")])
def test_a_bad_report_is_a_usage_error(run, boss, argv):
    assert run("crew", "report", *argv) == cli.EXIT_USAGE


def test_up_and_tab_check_the_numbers_first(run, herdr, root):
    assert run("tab", "sonnet", "-w", "w1", "--issue", "x") == cli.EXIT_USAGE
    assert run("up", str(root / "shop"), "--pr", "x") == cli.EXIT_USAGE
    assert run("up", str(root / "shop"), "--no-agent", "--pr", "1") == cli.EXIT_USAGE
    assert not herdr.ws


def test_a_worker_reports_on_itself_only(herdr, cfg, root, boss, ask, show, monkeypatch):
    one, two = hire(herdr, cfg, root), hire(herdr, cfg, root)
    sit_in(monkeypatch, herdr, one)
    assert ask("crew", "report", "--pr", "5")[1]["pane"] == one
    assert ask("crew", "report", one, "--issue", "4")[0] == 0
    assert ask("crew", "report", two, "--pr", "6")[0] == cli.EXIT_FAILED
    ask("name-orchestrator")  # heading a crew too, it still reports to its opener's
    assert ask("crew", "report", "--pr", "7")[0] == 0
    sit_in(monkeypatch, herdr, boss)
    a, b = ask("crew")[1]["crews"]
    assert [(w["issue"], w["pr"]) for w in a["workers"]] == [(4, 7), (None, None)]
    assert (a["workers"][0]["heads"], b["workers"]) == (b["id"], [])
    assert ask("crew", "report", "--pr", "1")[0] == cli.EXIT_FAILED  # it is nobody's worker


def test_a_question_clears_when_its_worker_works_again(herdr, cfg, root, boss, ask, show):
    pane = hire(herdr, cfg, root)
    herdr.turn(pane, "working", "done")
    for later in (["working"], ["done"], ["blocked"], ["idle"]):
        ask("crew", "report", pane, "--needs-you", "Push?")
        assert show()["workers"][0]["question"] == "Push?"
        if later != ["working"]:  # work that is over before anyone looks
            later = ["working", *later]
        herdr.turn(pane, *later)
        blocked = later[-1] == "blocked"  # no turn has ended, so no sign of it yet
        assert show()["workers"][0]["question"] == ("Push?" if blocked else "")
        herdr.turn(pane, "done")
        assert show()["workers"][0]["question"] == ""


def test_a_workers_own_question_outlives_the_turn_it_asked_in(
    herdr, cfg, root, boss, ask, show, monkeypatch
):
    pane = hire(herdr, cfg, root)
    herdr.turn(pane, "working")
    sit_in(monkeypatch, herdr, pane)
    ask("crew", "report", "--needs-you", "Push?")
    assert show()["workers"][0]["question"] == "Push?"
    herdr.turn(pane, "done")
    assert show()["workers"][0]["question"] == "Push?"
    herdr.restart()
    assert show()["workers"][0]["question"] == "Push?"
    herdr.turn(pane, "working", "done")  # answered; no look saw it work
    assert show()["workers"][0]["question"] == ""


# --- end -------------------------------------------------------------------------


def test_an_ended_run_is_forgotten_with_its_last_open_worker(herdr, cfg, root, boss, ask, show):
    pane = hire(herdr, cfg, root)
    ask("crew", "goal", "one")
    code, res = ask("crew", "end")
    assert (code, res["action"], res["left"]) == (0, "ended", [pane])
    assert show()["ended"]
    second = hire(herdr, cfg, root)  # resumes it
    c = show()
    assert (c["ended"], c["goal"], len(c["workers"])) == (False, "one", 2)
    ask("crew", "end")
    herdr.close_pane(pane)
    herdr.close_pane(second)
    assert ask("crew")[1]["crews"] == []
    hire(herdr, cfg, root)  # nothing to resume
    assert ask("crew")[1]["crews"] == []
    ask("name-orchestrator")
    assert show()["workers"] == []


def test_naming_the_orchestrator_again_starts_the_next_run(herdr, cfg, root, boss, ask, show):
    pane = hire(herdr, cfg, root)
    ask("crew", "goal", "one")
    ask("name-orchestrator")
    assert show()["goal"] == "one"  # still the same run
    ask("crew", "end")
    ask("name-orchestrator")
    c = show()
    assert (c["ended"], c["goal"], [w["pane"] for w in c["workers"]]) == (False, "", [pane])
