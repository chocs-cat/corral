"""`corral stop` and `corral close` with `--only-mine` (DEC-54): what the crew
records don't show this session opened is refused, and left alone."""

import json
from dataclasses import replace

import pytest

from corral import cli, crew, ops
from corral.config import ConfigError
from tests.crew_helpers import hire, session, sit_in


def stop(herdr, cfg, *panes, **kw) -> list[str]:
    res = ops.stop(herdr, cfg, list(panes), only_mine=True, **kw)
    assert all(bool(r.error) == (r.action == "refused") for r in res)
    return [r.action for r in res]


def close(herdr, ws, **kw) -> str:
    before = (dict(herdr.ws), dict(herdr.panes))
    [res] = ops.close(herdr, [ws], only_mine=True, **kw)
    if res.action != "closed":
        assert (herdr.ws, herdr.panes) == before
    assert bool(res.error) == (res.action == "refused")
    return res.action


def space_of(herdr, pane) -> str:
    return herdr.panes[pane]["ws"]


def test_it_stops_and_closes_what_the_session_opened(herdr, cfg, root, boss):
    first = hire(herdr, cfg, root)
    ws = space_of(herdr, first)
    [second] = ops.tab(herdr, cfg, ["opus/high"], ws=ws)
    assert stop(herdr, cfg, first, dry_run=True) == ["would-stop"]
    assert stop(herdr, cfg, first) == ["stopped"]
    assert first not in herdr.panes
    assert close(herdr, ws, dry_run=True) == "would-close"
    assert close(herdr, ws) == "closed"
    assert second.pane not in herdr.panes
    assert ws not in herdr.ws


@pytest.mark.parametrize("utility", [True, False])
def test_a_workspace_whose_agent_failed_to_start_is_still_its_own(herdr, cfg, root, boss, utility):
    cfg.utility = replace(cfg.utility, enabled=utility)
    herdr.fail_start.add("claude")
    res = ops.up(herdr, cfg, root / "shop", agents=["sonnet"])
    assert res.tabs[-1].action == "failed"
    assert close(herdr, res.workspace) == "closed"


def test_what_others_opened_is_refused(herdr, cfg, root, boss, monkeypatch):
    mine = hire(herdr, cfg, root)
    users = session(herdr, root)
    added = session(herdr, root)
    assert ops.crew_add(herdr, cfg, added).ok
    with monkeypatch.context() as m:
        sit_in(m, herdr, users)
        ops.name_orchestrator(herdr, cfg)
        others = hire(herdr, cfg, root)  # another crew's
        assert stop(herdr, cfg, mine) == ["refused"]
        assert close(herdr, space_of(herdr, mine)) == "refused"
    # One target's refusal doesn't stop the rest.
    assert stop(herdr, cfg, users, others, added, boss, mine) == ["refused"] * 4 + ["stopped"]
    assert {users, others, added, boss} <= set(herdr.agents)
    for pane in (users, others, added):
        assert close(herdr, space_of(herdr, pane)) == "refused"
    assert close(herdr, space_of(herdr, boss), include_self=True) == "refused"


def test_all_stops_only_its_own(herdr, cfg, root, boss, monkeypatch):
    mine = hire(herdr, cfg, root)
    ws = space_of(herdr, mine)
    with monkeypatch.context() as m:
        m.delenv("HERDR_PANE_ID")
        [users] = ops.tab(herdr, cfg, ["opus/high"], ws=ws)
    assert sorted(stop(herdr, cfg, ws=ws, all_=True)) == ["refused", "stopped"]
    assert mine not in herdr.agents
    assert users.pane in herdr.agents


@pytest.mark.parametrize("what", ["tab", "split", "agent", "moved in"])
def test_a_workspace_someone_else_uses_too_is_refused(herdr, cfg, root, boss, what):
    mine = hire(herdr, cfg, root)
    ws = space_of(herdr, mine)
    if what == "tab":
        herdr.create_tab(ws, str(root), "notes")
    elif what == "split":
        herdr.split(mine, "right", str(root), focus=False)
    elif what == "agent":  # in the utility tab's own shell
        shell = next(p for p, v in herdr.panes.items() if v["ws"] == ws and p != mine)
        herdr.agent_start("theirs", "claude", shell, 0, [])
    else:
        herdr.move_pane(session(herdr, root), ws)
    assert close(herdr, ws) == "refused"
    assert stop(herdr, cfg, mine) == ["stopped"]  # its own agent, still


def test_an_agent_the_user_starts_in_a_workers_pane_is_not_its_own(herdr, cfg, root, boss):
    pane = hire(herdr, cfg, root)
    ws = space_of(herdr, pane)
    del herdr.agents[pane]  # it exited; its pane is at a shell
    assert close(herdr, ws, dry_run=True) == "would-close"
    herdr.agent_start("theirs", "claude", pane, 0, [])
    herdr.agents[pane]["name"] = ""  # typed at the shell, so herdr has no name for it
    assert stop(herdr, cfg, pane) == ["refused"]
    assert close(herdr, ws) == "refused"


@pytest.mark.parametrize("integrated", [True, False], ids=["sessions known", "unknown"])
@pytest.mark.parametrize("reopened", [True, False])
def test_after_a_restart_it_refuses(herdr, cfg, root, boss, monkeypatch, integrated, reopened):
    herdr.integrated = integrated
    if not integrated:
        herdr.panes[boss]["session"] = ""
    pane = hire(herdr, cfg, root)
    ws = space_of(herdr, pane)
    if reopened:  # the user's project gets the ids and names of the one that closed
        herdr.close_workspace(ws)
    herdr.restart()
    if reopened:
        with monkeypatch.context() as m:
            m.delenv("HERDR_PANE_ID")
            assert hire(herdr, cfg, root) == pane
    assert stop(herdr, cfg, pane) == ["refused"]
    assert close(herdr, ws) == "refused"
    assert pane in herdr.agents
    # What it opens from then on is its own again, if the orchestrator is known to be the same.
    new = hire(herdr, cfg, root)
    assert close(herdr, space_of(herdr, new)) == ("closed" if integrated else "refused")


def test_records_from_an_older_corral_dont_tell(herdr, cfg, root, boss):
    pane = hire(herdr, cfg, root)
    path = crew.records_file(herdr.socket())
    data = json.loads(path.read_text())
    for c in data["crews"]:
        del c["opened"]
    path.write_text(json.dumps(data))
    assert close(herdr, space_of(herdr, pane)) == "refused"
    assert stop(herdr, cfg, pane) == ["stopped"]


def test_the_check_changes_no_record(herdr, cfg, root, boss):
    pane = hire(herdr, cfg, root)
    ws = space_of(herdr, pane)
    herdr.restart()
    before = crew.records_file(herdr.socket()).read_text()
    stop(herdr, cfg, pane)
    close(herdr, ws)
    assert crew.records_file(herdr.socket()).read_text() == before


def test_without_a_crew_or_readable_records_it_refuses(herdr, cfg, root, boss, monkeypatch):
    pane = hire(herdr, cfg, root)
    ws = space_of(herdr, pane)
    with monkeypatch.context() as m:
        sit_in(m, herdr, session(herdr, root))
        assert stop(herdr, cfg, pane) == ["refused"]
        m.delenv("HERDR_PANE_ID")
        with pytest.raises(ConfigError):
            ops.stop(herdr, cfg, [pane], only_mine=True)
    crew.records_file(herdr.socket()).write_text("{")
    [res] = ops.close(herdr, [ws], only_mine=True)
    assert (res.action, "crew records" in res.error) == ("refused", True)
    assert stop(herdr, cfg, pane) == ["refused"]


def test_the_command_line(herdr, cfg, root, boss, run, capsys):
    mine, users = hire(herdr, cfg, root), session(herdr, root)
    capsys.readouterr()
    assert run("stop", users, "--only-mine", "--json") == cli.EXIT_FAILED
    [res] = json.loads(capsys.readouterr().out)
    assert (res["action"], res["pane"], bool(res["error"])) == ("refused", users, True)
    assert run("close", space_of(herdr, users), "--only-mine", "--json") == cli.EXIT_FAILED
    [res] = json.loads(capsys.readouterr().out)
    assert (res["action"], bool(res["error"])) == ("refused", True)
    assert run("close", space_of(herdr, mine), "--only-mine") == cli.EXIT_OK
    # Without the flag, whatever is named goes, as before.
    assert run("stop", users) == cli.EXIT_OK
    assert users not in herdr.agents


# --- after the run (DEC-40) --------------------------------------------------------


@pytest.fixture
def over(herdr, cfg, root, boss) -> str:
    """The workspace an ended run left open, with its agent finished."""
    pane = hire(herdr, cfg, root)
    ws = space_of(herdr, pane)
    assert ops.crew_finish(herdr, cfg, pane, close=True).closed
    assert ops.crew_end(herdr, cfg).ok
    return ws


@pytest.mark.parametrize("again", [False, True], ids=["ended", "next run"])
def test_after_the_run_it_still_closes_its_workspaces(herdr, cfg, root, over, again):
    if again:
        ops.name_orchestrator(herdr, cfg)
    assert close(herdr, over, dry_run=True) == "would-close"
    assert close(herdr, over) == "closed"


def test_runs_add_up(herdr, cfg, root, boss, over):
    ops.name_orchestrator(herdr, cfg)
    second = space_of(herdr, hire(herdr, cfg, root))
    [t] = ops.tab(herdr, cfg, ["opus/high"], ws=over)  # this run's, in the first's workspace
    assert close(herdr, over, dry_run=True) == "would-close"
    ops.crew_finish(herdr, cfg, t.pane, close=True)
    for pane in [w.pane for c in ops.crews(herdr, cfg) for w in c.workers if w.open]:
        ops.crew_finish(herdr, cfg, pane, close=True)
    ops.crew_end(herdr, cfg)
    assert [close(herdr, ws) for ws in (over, second)] == ["closed", "closed"]
    with ops._changing_crews(herdr):
        pass
    assert crew.load(herdr.socket()) == []  # nothing left to keep a record of


@pytest.mark.parametrize("again", [False, True], ids=["ended", "next run"])
@pytest.mark.parametrize("what", ["tab", "agent", "another session", "unrecorded"])
def test_after_the_run_what_it_didnt_open_is_still_refused(
    herdr, cfg, root, boss, over, monkeypatch, what, again
):
    if what == "unrecorded":  # opened between two runs, so in no crew
        ops.tab(herdr, cfg, ["opus/high"], ws=over)
    if again:
        ops.name_orchestrator(herdr, cfg)
    if what == "tab":
        herdr.create_tab(over, str(root), "notes")
    elif what == "agent":
        shell = next(p for p, v in herdr.panes.items() if v["ws"] == over)
        herdr.agent_start("theirs", "claude", shell, 0, [])
    elif what == "another session":
        sit_in(monkeypatch, herdr, session(herdr, root))
        ops.name_orchestrator(herdr, cfg)
    assert close(herdr, over) == "refused"


@pytest.mark.parametrize("ended", ["before", "after"])
@pytest.mark.parametrize("integrated", [True, False], ids=["sessions known", "unknown"])
def test_a_restart_drops_an_ended_runs_workspaces(herdr, cfg, root, boss, integrated, ended):
    herdr.integrated = integrated
    if not integrated:
        herdr.panes[boss]["session"] = ""
    pane = hire(herdr, cfg, root)
    ws = space_of(herdr, pane)
    if ended == "before":
        ops.crew_finish(herdr, cfg, pane, close=True)
        ops.crew_end(herdr, cfg)
    herdr.restart()
    if ended == "after":
        ops.crew_end(herdr, cfg)
        herdr.close_pane(pane)
    assert close(herdr, ws) == "refused"
    # Not even once all it holds is the next run's: it may be the user's, reopened.
    ops.name_orchestrator(herdr, cfg)
    ops.tab(herdr, cfg, ["opus/high"], ws=ws)
    for p in [p for p, v in herdr.panes.items() if v["ws"] == ws and p not in herdr.agents]:
        herdr.close_pane(p)
    assert close(herdr, ws) == "refused"
    # What the next run opens is its own.
    assert close(herdr, space_of(herdr, hire(herdr, cfg, root))) == "closed"


@pytest.mark.parametrize("looked", [True, False], ids=["seen", "unseen"])
@pytest.mark.parametrize("again", [False, True], ids=["ended", "next run"])
def test_another_agent_in_the_orchestrators_pane_is_refused(
    herdr, cfg, root, boss, over, again, looked
):
    herdr.panes[boss]["session"] = ""  # the first agent exits
    if looked:
        ops.crews(herdr, cfg)
    herdr.panes[boss]["session"] = "claude:another"
    if again:
        ops.name_orchestrator(herdr, cfg)
    assert close(herdr, over) == "refused"
    ops.name_orchestrator(herdr, cfg)
    assert close(herdr, over) == "refused"
    # What it opens itself is its own.
    assert close(herdr, space_of(herdr, hire(herdr, cfg, root))) == "closed"


@pytest.mark.parametrize("then", ["nothing", "next run", "finish"])
def test_another_agent_that_came_while_a_worker_was_open_is_refused(herdr, cfg, root, boss, then):
    pane = hire(herdr, cfg, root)
    ws = space_of(herdr, pane)
    ops.crew_end(herdr, cfg)
    herdr.panes[boss]["session"] = "claude:another"
    [c] = ops.crews(herdr, cfg)  # the crew keeps its orchestrator and its worker
    assert c.orchestrator
    assert (c.orchestrator.pane, [w.pane for w in c.workers]) == (boss, [pane])
    if then == "next run":  # the same crew goes on
        ops.name_orchestrator(herdr, cfg)
    elif then == "finish":
        ops.crew_finish(herdr, cfg, pane, close=True)
    assert close(herdr, ws) == "refused"


def test_a_new_conversation_during_the_run_keeps_its_workspaces(herdr, cfg, root, boss):
    ws = space_of(herdr, hire(herdr, cfg, root))
    herdr.panes[boss]["session"] = "claude:another"
    ops.crew_end(herdr, cfg)
    assert close(herdr, ws) == "closed"


@pytest.mark.parametrize("back", [True, False], ids=["resumed", "not reported"])
def test_the_same_session_keeps_the_record(herdr, cfg, root, boss, over, back):
    same = herdr.panes[boss]["session"]
    herdr.panes[boss]["session"] = ""  # it exits, or herdr reports none any more
    ops.crews(herdr, cfg)
    if back:
        herdr.panes[boss]["session"] = same
    assert close(herdr, over) == "closed"


def test_the_record_goes_with_the_orchestrators_pane(herdr, cfg, root, boss, over):
    assert crew.load(herdr.socket())
    herdr.close_pane(boss)
    with ops._changing_crews(herdr):
        pass
    assert crew.load(herdr.socket()) == []


@pytest.mark.usefixtures("connected")
def test_an_ended_crew_shows_nowhere(herdr, cfg, root, boss, over, sync, monkeypatch):
    def values() -> list[dict]:
        sync()
        return [dict(x["tokens"]) for x in (*herdr.ws.values(), *herdr.panes.values())]

    assert crew.load(herdr.socket())
    assert ops.crews(herdr, cfg) == []
    shown = values()
    # Only an agent's own name is left: no mark, count, goal, place or total.
    assert {k for v in shown for k in v} <= {"corral_name"}
    assert ops.crew_goal(herdr, cfg, "more").action == "refused"  # it heads none now
    ops.name_orchestrator(herdr, cfg)
    [c] = ops.crews(herdr, cfg)
    assert (c.ended, c.goal, c.workspaces, c.workers) == (False, "", [], [])
    ops.crew_end(herdr, cfg)
    # Its session can be another's worker again, as when no record was kept.
    other = session(herdr, root)
    sit_in(monkeypatch, herdr, other)
    ops.name_orchestrator(herdr, cfg)
    assert ops.crew_add(herdr, cfg, boss).ok
