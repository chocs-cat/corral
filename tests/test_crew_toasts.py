"""The toasts herdr shows of a crew (DEC-41): once each, from the command that
makes the change, and only when corral is connected (DEC-42)."""

import json

import pytest

from corral import ops
from tests.crew_helpers import hire, sit_in


@pytest.fixture
def toasts(herdr, connected):
    """toasts() returns the toasts since the last look."""

    def _toasts() -> list[tuple[str, str]]:
        shown, herdr.toasts = herdr.toasts, []
        return shown

    return _toasts


@pytest.fixture
def pr_toasts(tmp_path, monkeypatch):
    file = tmp_path / "c.toml"
    file.write_text("[crew]\npr_toasts = true\n")
    monkeypatch.setenv("CORRAL_CONFIG", str(file))


def test_the_end_of_a_run(herdr, cfg, root, boss, run, sync, toasts):
    pane = hire(herdr, cfg, root)
    run("crew", "goal", "Release 0.18")
    assert toasts() == []
    assert run("crew", "end") == 0
    assert toasts() == [("Crew finished: courses", "Release 0.18")]
    run("crew", "end")  # over already
    run("crew", "finish", pane)
    sync()
    assert toasts() == []


def test_a_question_asked_in_text(herdr, cfg, root, boss, run, sync, toasts, monkeypatch):
    pane = hire(herdr, cfg, root)
    ask = ("crew", "report", pane, "--needs-you")
    run(*ask, "Shall I\npush?")
    assert toasts() == [("Needs you: Sonnet•medium · shop", "Shall I push?")]
    run(*ask, "Shall I push?")
    sync()
    run(*ask, "")
    assert toasts() == []
    run(*ask, "Shall I push?")  # asked again, after an answer
    run(*ask, "And tag it?")
    assert [body for _, body in toasts()] == ["Shall I push?", "And tag it?"]
    run(*ask, "")
    sit_in(monkeypatch, herdr, pane)  # a worker, on itself
    herdr.turn(pane, "working")
    run("crew", "report", "--needs-you", "Which one?")
    assert [body for _, body in toasts()] == ["Which one?"]


def test_none_for_a_dialog_which_herdr_announces(herdr, cfg, root, boss, run, toasts):
    pane = hire(herdr, cfg, root)
    herdr.turn(pane, "working", "blocked")
    assert run("crew", "report", pane, "--needs-you", "Allow it?") == 0
    assert toasts() == []


def test_a_new_pull_request_only_when_asked_for(herdr, cfg, root, boss, run, toasts, request):
    pane = hire(herdr, cfg, root, pr=1)
    run("crew", "report", pane, "--pr", "2")
    assert toasts() == []
    request.getfixturevalue("pr_toasts")
    run("crew", "report", pane, "--pr", "2")  # not new
    run("crew", "report", pane, "--issue", "9")
    assert toasts() == []
    run("crew", "report", pane, "--pr", "#168")
    run("crew", "report", pane, "--pr", "168")
    run("crew", "report", pane, "--pr", "")
    assert toasts() == [("PR #168", "Sonnet•medium · shop")]


def test_none_for_the_number_an_agent_is_opened_with(
    herdr, root, boss, run, toasts, pr_toasts, clock
):
    run("up", str(root / "shop"), "--agent", "sonnet", "--pr", "7")
    run("tab", "opus/high", "-w", herdr.panes[boss]["ws"], "--pr", "8")
    assert len(ops.crew.load(herdr.socket())[0].workers) == 2
    assert toasts() == []


def test_none_for_a_change_that_isnt_made(herdr, cfg, root, boss, run, toasts, monkeypatch):
    pane = hire(herdr, cfg, root)

    def save(*a):
        raise ops.CrewError("disk full")

    monkeypatch.setattr(ops.crew, "save", save)
    assert run("crew", "report", pane, "--needs-you", "?") == 1
    assert run("crew", "report", "w99:p1", "--needs-you", "?") == 1
    assert run("crew", "end") == 1
    assert toasts() == []


def test_one_that_fails_changes_nothing_else(herdr, cfg, root, boss, run, connected, capsys):
    pane = hire(herdr, cfg, root)
    herdr.toasts_fail = True
    capsys.readouterr()
    assert run("crew", "report", pane, "--needs-you", "?", "--json") == 0
    out = capsys.readouterr()
    assert (json.loads(out.out)["action"], "no toasts today" in out.err) == ("reported", True)
    assert run("crew", "end", "--json") == 0


@pytest.mark.usefixtures("pr_toasts")
@pytest.mark.parametrize("linked", [{}, {"chocs-cat.corral": False}], ids=["missing", "disabled"])
def test_none_unless_connected(herdr, cfg, root, boss, run, linked):
    herdr.linked = linked
    pane = hire(herdr, cfg, root)
    run("crew", "report", pane, "--pr", "2", "--needs-you", "?")
    run("crew", "end")
    assert not [c for c in herdr.calls if c[0] == "notify"]
