"""`corral crew wait`: why a worker stopped (DEC-58)."""

import json
from dataclasses import fields

import pytest

from corral import cli, crew, ops
from tests.crew_helpers import hire, reports, session, sit_in
from tests.fake_herdr import fail
from tests.screens import AGY_DONE, CLAUDE_DONE, agy, claude

IDLE = "60000"
DONE = claude(CLAUDE_DONE)
QUIET = claude("⏺ I am waiting for CI.\n")


@pytest.fixture
def pane(herdr, cfg, root, boss) -> str:
    return hire(herdr, cfg, root)


@pytest.fixture
def wait(run, capsys, clock):
    """wait(pane, *argv) -> (exit code, the JSON result, the seconds it took)."""

    def _wait(pane, *argv):
        capsys.readouterr()
        start = clock.now
        code = run("crew", "wait", pane, "--idle", IDLE, *argv, "--json")
        return code, json.loads(capsys.readouterr().out), clock.now - start

    return _wait


@pytest.fixture
def later(clock, monkeypatch):
    """later(seconds, do) runs `do` once the wait has slept that long."""
    due: list[tuple] = []
    real = clock.sleep

    def sleep(s):
        real(s)
        for item in [d for d in due if d[0] <= clock.now]:
            due.remove(item)
            item[1]()

    monkeypatch.setattr(clock, "sleep", sleep)
    return lambda seconds, do: due.append((clock.now + seconds, do))


def result(action, pane, *, line="", tail="") -> dict:
    return {"action": action, "pane": pane, "line": line, "tail": tail, "error": ""}


def test_done_as_soon_as_the_turn_ends(herdr, pane, wait, later):
    herdr.turn(pane, "working")
    herdr.screens[pane] = DONE
    later(30, lambda: herdr.turn(pane, "done"))
    code, res, took = wait(pane)
    assert (code, res) == (0, result("done", pane, line="DONE: all tests pass"))
    assert took < 35


def test_blocked_is_the_agents_own_line_and_dialog_is_herdrs(herdr, pane, wait):
    herdr.turn(pane, "working", "idle")
    herdr.screens[pane] = claude("⏺ BLOCKED: which branch?\n")
    assert wait(pane)[:2] == (0, result("blocked", pane, line="BLOCKED: which branch?"))
    herdr.turn(pane, "working", "blocked")
    assert wait(pane) == (0, result("dialog", pane), 0)


def test_idle_carries_the_last_lines(herdr, pane, wait):
    herdr.turn(pane, "working", "idle")
    herdr.screens[pane] = QUIET
    code, res, took = wait(pane)
    assert (code, res["action"], res["line"]) == (0, "idle", "")
    assert "I am waiting for CI." in res["tail"]
    assert 60 <= took < 65
    assert herdr.calls.count(("agent_read", pane)) <= 3  # each scrolls its screen


def test_work_seen_meanwhile_starts_the_idle_time_again(herdr, pane, wait, later):
    herdr.turn(pane, "working", "idle")
    herdr.screens[pane] = QUIET
    later(40, lambda: herdr.turn(pane, "working", "idle"))  # over between two looks
    _, res, took = wait(pane)
    assert res["action"] == "idle"
    assert took >= 100


@pytest.mark.parametrize("what", ["pane", "agent", "another agent"])
def test_gone_with_its_pane_or_its_agent(herdr, pane, wait, later, ask_crews, what):
    def go():
        if what == "pane":
            herdr.close_pane(pane)
            ask_crews()  # as herdr's plugin does: it drops the worker from the records
        elif what == "agent":
            del herdr.agents[pane]
        else:
            herdr.agents[pane]["name"] = ""  # started by hand in the same pane

    herdr.turn(pane, "working")
    later(10, go)
    code, res, took = wait(pane)
    assert (code, res) == (0, result("gone", pane))
    assert took < 15


@pytest.fixture
def ask_crews(herdr, cfg):
    return lambda: ops.crews(herdr, cfg)


def test_gone_before_the_wait_starts(herdr, pane, wait):
    herdr.close_pane(pane)
    assert wait(pane)[:2] == (0, result("gone", pane))


def test_timeout(herdr, pane, wait):
    herdr.turn(pane, "working")
    code, res, took = wait(pane)
    assert (code, res, took) == (0, result("timeout", pane), 600)
    assert wait(pane, "--timeout", "90000")[2] == 90


def test_a_closing_line_is_reported_once(herdr, pane, wait):
    herdr.turn(pane, "working", "done")
    herdr.screens[pane] = DONE
    assert wait(pane)[1]["action"] == "done"
    code, res, took = wait(pane)  # the same turn, as just after a follow-up prompt
    assert (code, res["action"]) == (0, "idle")
    assert "DONE: all tests pass" in res["tail"]
    assert took >= 60
    herdr.turn(pane, "working", "done")
    assert wait(pane)[1]["action"] == "done"


def test_an_old_line_is_not_the_follow_ups(herdr, pane, wait, later):
    herdr.turn(pane, "working", "done")
    herdr.screens[pane] = DONE
    assert wait(pane)[1]["action"] == "done"
    later(5, lambda: herdr.turn(pane, "working"))

    def answer():
        herdr.turn(pane, "done")
        herdr.screens[pane] = claude(CLAUDE_DONE.replace("all tests pass", "pushed"))

    later(20, answer)
    assert wait(pane)[1]["line"] == "DONE: pushed"


def test_without_a_turn_number_a_line_is_not_trusted(herdr, pane, wait):
    herdr.turn(pane, "working", "done")
    herdr.restart()
    herdr.screens[pane] = DONE
    code, res, _ = wait(pane)
    assert (code, res["action"], res["line"]) == (0, "idle", "")
    assert "DONE: all tests pass" in res["tail"]


def test_a_pane_that_moves_is_followed(herdr, pane, wait, later, root):
    ws, _, _ = herdr.create_workspace(str(root), "elsewhere")
    herdr.turn(pane, "working")
    new = []

    def move():
        new.append(herdr.move_pane(pane, ws))
        herdr.screens[new[0]] = DONE

    later(10, move)
    later(20, lambda: herdr.turn(new[0], "done"))
    assert wait(pane)[1] == result("done", new[0], line="DONE: all tests pass")
    assert wait(pane)[1]["action"] == "idle"  # by its old id, and still reported


def test_an_agent_that_starts_again_while_its_screen_is_read(herdr, pane, wait, monkeypatch):
    herdr.turn(pane, "working", "done")
    herdr.screens[pane] = DONE
    real = herdr.agent_read

    def read(target, lines=200):
        text = real(target, lines)
        monkeypatch.setattr(herdr, "agent_read", real)
        herdr.turn(pane, "working")
        return text

    monkeypatch.setattr(herdr, "agent_read", read)
    assert wait(pane)[1]["action"] == "timeout"

    def busy(target, lines=200):
        monkeypatch.setattr(herdr, "agent_read", real)
        raise fail("agent_not_idle", "cannot read 200 lines")

    herdr.turn(pane, "done")
    monkeypatch.setattr(herdr, "agent_read", busy)
    assert wait(pane)[1]["action"] == "done"


def test_waiting_changes_only_the_reported_turn(herdr, pane, wait, run, connected):
    herdr.turn(pane, "working", "done")
    herdr.screens[pane] = DONE
    run("crew", "report", pane, "--needs-you", "Push?")
    herdr.turn(pane, "working", "done")  # any other command would now drop the question
    before, told = crew.load(herdr.socket()), reports(herdr)
    assert wait(pane)[1]["action"] == "done"
    [after] = crew.load(herdr.socket())
    assert after.reported == {herdr.panes[pane]["terminal"]: herdr.agents[pane]["seq"]}
    after.reported = {}
    assert [after] == before
    assert reports(herdr) == told


def test_other_commands_run_during_a_wait(herdr, cfg, pane, wait, later):
    herdr.turn(pane, "working")
    done = []
    later(10, lambda: done.append(ops.crew_goal(herdr, cfg, "while waiting").action))
    assert wait(pane)[1]["action"] == "timeout"
    assert done == ["set"]
    assert crew.load(herdr.socket())[0].goal == "while waiting"


def test_only_the_callers_own_workers(herdr, root, pane, boss, wait, monkeypatch, run):
    outsider = session(herdr, root)
    for target in (boss, outsider, "w99:p1"):
        code, res, took = wait(target)
        assert (code, res["action"], took) == (cli.EXIT_FAILED, "refused", 0)
        assert res["error"]
    sit_in(monkeypatch, herdr, outsider)
    assert wait(pane)[1]["action"] == "refused"
    monkeypatch.delenv("HERDR_PANE_ID")
    assert run("crew", "wait", pane, "--idle", IDLE) == cli.EXIT_USAGE


def test_records_that_cannot_be_written_fail_it(herdr, pane, wait, monkeypatch):
    herdr.turn(pane, "working", "done")
    herdr.screens[pane] = DONE

    def save(*args):
        raise crew.CrewError("disk full")

    monkeypatch.setattr(crew, "save", save)
    code, res, _ = wait(pane)
    assert (code, res["action"], res["error"]) == (cli.EXIT_FAILED, "failed", "disk full")


@pytest.mark.parametrize(
    "argv", [(), ("--idle", "0"), ("--idle", "5000", "--timeout", "5000"), ("--idle", "600000")]
)
def test_the_idle_time_is_the_callers_to_give(run, pane, capsys, argv):
    assert run("crew", "wait", pane, *argv) == cli.EXIT_USAGE
    assert "--idle" in capsys.readouterr().err


def test_the_text_output(herdr, pane, run, capsys, clock):
    herdr.turn(pane, "working", "done")
    herdr.screens[pane] = DONE
    capsys.readouterr()
    assert run("crew", "wait", pane, "--idle", IDLE) == 0
    assert capsys.readouterr().out == f"{pane}: done\nDONE: all tests pass\n"


def test_records_go_both_ways_between_versions(herdr, pane, wait):
    herdr.turn(pane, "working", "done")
    herdr.screens[pane] = DONE
    wait(pane)
    file = crew.records_file(herdr.socket())
    data = json.loads(file.read_text())
    # An earlier corral reads these two strictly, and a crew's keys by name.
    seat = {
        "pane", "terminal", "tab", "label", "workspace", "workspace_label", "agent", "session",
        "unproven", "was",
    }  # fmt: skip
    worker = {"added", "issue", "pr", "question", "asking", "finished", "seq", "open"}
    assert set(data["crews"][0]["head"]) == seat
    assert set(data["crews"][0]["workers"][0]) == seat | worker
    assert {f.name for f in fields(crew.Worker)} == seat | worker
    del data["crews"][0]["reported"]  # as it wrote them
    file.write_text(json.dumps(data))
    assert wait(pane)[1]["action"] == "done"


def test_agy_worker_wait_flow(herdr, cfg, root, boss, wait, later):
    pane = ops.up(herdr, cfg, root / "shop", agents=["neon/high"], new=True).tabs[-1].pane
    herdr.turn(pane, "working")
    herdr.screens[pane] = agy(AGY_DONE)
    later(10, lambda: herdr.turn(pane, "done"))
    assert wait(pane)[:2] == (0, result("done", pane, line="DONE: all tests pass"))
    # A follow-up without a closing line ends as idle with its tail, not the old DONE:.
    herdr.turn(pane, "working", "done")
    herdr.screens[pane] = agy("  noted.\n\n")
    code, res, _ = wait(pane)
    assert (code, res["action"], res["line"]) == (0, "idle", "")
    assert "noted." in res["tail"]
    # A BLOCKED: line and a dialog both come back with their own outcome.
    herdr.turn(pane, "working", "done")
    herdr.screens[pane] = agy("  BLOCKED: waiting on review\n\n")
    assert wait(pane)[:2] == (0, result("blocked", pane, line="BLOCKED: waiting on review"))
    herdr.turn(pane, "working", "blocked")
    assert wait(pane) == (0, result("dialog", pane), 0)
