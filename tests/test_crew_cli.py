"""`corral crew`: who may change what, and its output (DEC-40)."""

import json

import pytest

from corral import cli, crew
from tests.crew_helpers import hire, session, sit_in
from tests.fake_herdr import fail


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
    [("goal", "x"), ("add", "w1:p1"), ("report", "--issue", "1"), ("finish", "w1:p1"), ("end",)],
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


# --- finish ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("setting", "flag", "closes"),
    [
        ("close", (), True),
        ("close", ("--keep",), False),
        ("keep", (), False),
        ("keep", ("--close",), True),
    ],
)
def test_finishing_closes_the_workers_own_pane_unless_kept(
    herdr, cfg, root, boss, ask, show, tmp_path, setting, flag, closes
):
    conf = tmp_path / "crew.toml"
    conf.write_text(f'[crew]\nfinished = "{setting}"\n')
    pane = hire(herdr, cfg, root)
    beside = herdr.split(pane, "right", str(root), focus=False)  # the user's
    herdr.turn(pane, "working", "done")
    code, res = ask("crew", "finish", pane, *flag, "--config", str(conf))
    assert (code, res["action"], res["closed"]) == (0, "finished", closes)
    assert (pane in herdr.panes) is not closes
    assert beside in herdr.panes
    [w] = show()["workers"]  # counted either way, until the run ends
    assert (w["finished"], w["open"], w["status"]) == (
        True,
        not closes,
        "closed" if closes else "done",
    )
    ask("crew", "end")
    assert len(ask("crew")[1]["crews"]) == (0 if closes else 1)


@pytest.mark.parametrize("flag", [(), ("--keep",), ("--close",)])
@pytest.mark.parametrize("why", ["working", "blocked", "question", "own question", "own crew"])
def test_a_busy_worker_is_not_finished(herdr, cfg, root, boss, ask, monkeypatch, why, flag):
    pane = hire(herdr, cfg, root)
    if why in ("working", "blocked"):
        herdr.turn(pane, why)
    elif why == "question":
        ask("crew", "report", pane, "--needs-you", "Push?")
    else:
        sit_in(monkeypatch, herdr, pane)
        if why == "own crew":  # idle while it waits for its own worker
            ask("name-orchestrator")
            hire(herdr, cfg, root)
        else:
            herdr.turn(pane, "working")
            ask("crew", "report", "--needs-you", "Push?")
            herdr.turn(pane, "done")
        sit_in(monkeypatch, herdr, boss)
    ask("crew")
    before, panes = crew.load(herdr.socket()), set(herdr.panes)
    code, res = ask("crew", "finish", pane, *flag)
    assert (code, res["action"], res["closed"]) == (cli.EXIT_FAILED, "refused", False)
    assert res["error"]
    assert crew.load(herdr.socket()) == before
    assert set(herdr.panes) == panes


def test_finish_takes_only_the_callers_workers(herdr, cfg, root, boss, ask, monkeypatch):
    mine = hire(herdr, cfg, root)
    other = session(herdr, root)
    sit_in(monkeypatch, herdr, other)
    ask("name-orchestrator")
    panes = set(herdr.panes)
    for pane in (mine, boss, other):  # another crew's, its head, itself
        assert ask("crew", "finish", pane, "--close")[0] == cli.EXIT_FAILED
    sit_in(monkeypatch, herdr, mine)
    assert ask("crew", "finish", mine)[0] == cli.EXIT_FAILED  # nor a worker itself
    assert set(herdr.panes) == panes


def test_an_added_worker_is_never_closed(herdr, root, boss, ask, show):
    pane = session(herdr, root)
    ask("crew", "add", pane)
    code, res = ask("crew", "finish", pane, "--close")
    assert (code, res["action"], res["closed"]) == (0, "finished", False)
    assert "didn't open it" in res["note"]
    assert pane in herdr.agents
    assert show()["workers"][0]["finished"]


def test_a_failed_close_still_records_the_result(herdr, cfg, root, boss, ask, show, monkeypatch):
    pane = hire(herdr, cfg, root)
    real = herdr.close_pane

    def close_pane(pane):
        raise fail("internal", "can't close it")

    monkeypatch.setattr(herdr, "close_pane", close_pane)
    code, res = ask("crew", "finish", pane)
    assert (code, res["action"], res["closed"]) == (cli.EXIT_FAILED, "finished", False)
    assert "can't close it" in res["error"]
    assert show()["workers"][0]["finished"]
    monkeypatch.setattr(herdr, "close_pane", real)
    assert ask("crew", "finish", pane)[1]["closed"]  # again closes it


def test_nothing_closes_when_the_result_cannot_be_saved(herdr, cfg, root, boss, ask, monkeypatch):
    pane = hire(herdr, cfg, root)

    def save(*args):
        raise crew.CrewError("disk full")

    monkeypatch.setattr(crew, "save", save)
    code, res = ask("crew", "finish", pane)
    assert (code, res["action"], res["closed"]) == (cli.EXIT_FAILED, "failed", False)
    assert pane in herdr.agents


def test_a_close_is_reported_even_if_the_records_cannot_be_saved_after_it(
    herdr, cfg, root, boss, ask, show, monkeypatch
):
    pane = hire(herdr, cfg, root)
    real = crew.save

    def save(*args):
        if pane not in herdr.panes:
            raise crew.CrewError("disk full")
        real(*args)

    monkeypatch.setattr(crew, "save", save)
    code, res = ask("crew", "finish", pane)
    assert (code, res["action"], res["pane"], res["closed"]) == (
        cli.EXIT_FAILED,
        "finished",
        pane,
        True,
    )
    assert "disk full" in res["error"]
    monkeypatch.setattr(crew, "save", real)
    [w] = show()["workers"]
    assert (w["finished"], w["open"]) == (True, False)


@pytest.mark.parametrize("work", [("working",), ("working", "done"), ("working", "blocked")])
def test_more_work_unfinishes_a_kept_worker(herdr, cfg, root, boss, ask, show, work):
    pane = hire(herdr, cfg, root)
    herdr.turn(pane, "working", "done")
    ask("crew", "finish", pane, "--keep")
    herdr.restart()  # is not work
    assert show()["workers"][0]["finished"]
    herdr.turn(pane, *work)
    assert not show()["workers"][0]["finished"]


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
