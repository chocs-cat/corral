"""An orchestrator's crew: what is recorded, and how it follows herdr (DEC-40)."""

import subprocess
import sys

import pytest

from corral import crew, ops
from corral.crew import CrewError
from corral.herdr import HerdrError
from tests.crew_helpers import hire, session, sit_in


def look(herdr) -> list[crew.Crew]:
    """The crews after one more look at herdr."""
    with ops._changing_crews(herdr):
        pass
    return crew.load(herdr.socket())


# --- what is recorded ------------------------------------------------------------


def test_an_orchestrators_agents_are_recorded_in_every_project(herdr, cfg, root, boss, clock):
    up = ops.up(herdr, cfg, root / "shop", agents=["opus/high"], issue=149, pr=168)
    ws, _, _ = herdr.create_workspace(str(root / "scratch"), "scratch")  # not the crew's
    tabs = ops.tab(herdr, cfg, ["sonnet", "sol"], ws=ws, prompt="go", issue=7)
    [c] = crew.load(herdr.socket())
    assert c.head
    assert (c.head.pane, c.head.label) == (boss, "💎")
    assert [(w.pane, w.workspace_label, w.issue, w.pr) for w in c.workers] == [
        (up.tabs[-1].pane, "shop", 149, 168),
        *((t.pane, "scratch", 7, None) for t in tabs),
    ]
    assert [(s.id, s.label) for s in c.spaces] == [(up.workspace, "shop")]


def test_only_what_it_opened_is_recorded(herdr, cfg, root, boss, clock):
    first = hire(herdr, cfg, root)
    ws = herdr.panes[first]["ws"]
    assert ops.up(herdr, cfg, root / "shop").action == "focused"
    assert ops.up(herdr, cfg, root / "courses", new=True, dry_run=True).action == "planned"
    assert ops.tab(herdr, cfg, ["sonnet"], ws=ws)[0].action == "have"
    herdr.fail_start.add("codex")
    assert ops.tab(herdr, cfg, ["sol"], ws=ws)[0].action == "failed"
    herdr.status_seq["claude-opus-high"] = ["blocked"]  # at the trust prompt
    [stuck] = ops.tab(herdr, cfg, ["opus/high"], ws=ws, prompt="go")
    assert stuck.prompt_error
    [c] = crew.load(herdr.socket())
    assert [w.pane for w in c.workers] == [first, stuck.pane]
    assert len(c.spaces) == 1


def test_a_worker_is_recorded_before_it_is_prompted(herdr, cfg, root, boss, clock, monkeypatch):
    seen = []
    monkeypatch.setattr(
        herdr, "agent_prompt", lambda pane, text: seen.append((pane, workers(herdr)))
    )
    pane = hire(herdr, cfg, root, prompt="go")
    assert seen == [(pane, [pane])]


def workers(herdr) -> list[str]:
    return [w.pane for c in crew.load(herdr.socket()) for w in c.workers]


def test_another_sessions_agents_are_not_recorded(herdr, cfg, root, boss, monkeypatch):
    said = []
    sit_in(monkeypatch, herdr, session(herdr, root))
    hire(herdr, cfg, root, issue=3, report=lambda line, error=False: said.append(line))
    assert any("not recorded" in line for line in said)
    monkeypatch.delenv("HERDR_PANE_ID")
    hire(herdr, cfg, root)
    assert workers(herdr) == []
    # Nor in the crews of another herdr session, where pane ids are the same.
    herdr.socket_path = "/fake/other.sock"
    monkeypatch.setenv("HERDR_PANE_ID", boss)
    hire(herdr, cfg, root)
    assert crew.load(herdr.socket()) == []


def test_every_orchestrator_heads_a_crew_of_its_own(herdr, cfg, root, boss, monkeypatch):
    second = hire(herdr, cfg, root)
    sit_in(monkeypatch, herdr, second)
    ops.name_orchestrator(herdr, cfg)
    third = hire(herdr, cfg, root)
    ops.name_orchestrator(herdr, cfg)  # again: still the same crew
    a, b = crew.load(herdr.socket())
    assert ([w.pane for w in a.workers], b.head and b.head.pane) == ([second], second)
    assert [w.pane for w in b.workers] == [third]


@pytest.mark.parametrize("name", ["", "💎"], ids=["naming off", "rename fails"])
def test_it_heads_a_crew_whether_or_not_its_tab_is_renamed(herdr, cfg, root, monkeypatch, name):
    pane = session(herdr, root)
    sit_in(monkeypatch, herdr, pane)
    cfg.orchestrator_tab = name

    def rename(tab, label):
        raise HerdrError("internal", "no")

    monkeypatch.setattr(herdr, "rename_tab", rename)
    assert ops.name_orchestrator(herdr, cfg).action == ("failed" if name else "off")
    [c] = crew.load(herdr.socket())
    assert c.head
    assert c.head.pane == pane


# --- following herdr -------------------------------------------------------------


def test_a_restart_keeps_the_crew(herdr, cfg, root, boss):
    pane = hire(herdr, cfg, root)
    herdr.restart()
    [c] = look(herdr)
    assert (c.head and c.head.pane, [w.pane for w in c.workers]) == (boss, [pane])
    more = hire(herdr, cfg, root)
    assert workers(herdr) == [pane, more]


def reopen(herdr, monkeypatch, cfg, root, project="shop") -> str:
    """The user, from no crew's pane, opens a project with a worker's model."""
    with monkeypatch.context() as m:
        m.delenv("HERDR_PANE_ID")
        return hire(herdr, cfg, root, project)


@pytest.mark.parametrize("integrated", [True, False], ids=["sessions known", "unknown"])
def test_a_project_reopened_after_a_restart_is_not_closed(
    herdr, cfg, root, boss, monkeypatch, integrated
):
    """herdr gives the closed worker's ids out again, and corral its names."""
    herdr.integrated = integrated
    pane = hire(herdr, cfg, root, issue=149)
    herdr.close_workspace(herdr.panes[pane]["ws"])
    herdr.restart()
    assert reopen(herdr, monkeypatch, cfg, root) == pane
    res = ops.crew_finish(herdr, cfg, pane, close=True)
    assert (res.action, res.closed) == ("refused" if integrated else "finished", False)
    assert integrated or "can't tell" in res.note
    assert pane in herdr.agents
    assert [w.pane for w in look(herdr)[0].workers] == ([] if integrated else [pane])


def test_a_worker_is_known_by_its_session_after_a_restart(herdr, cfg, root, boss):
    pane = hire(herdr, cfg, root)
    herdr.rename_tab(herdr.panes[pane]["tab"], "mine")
    herdr.restart()
    agent = herdr.agents.pop(pane)  # its pane is back before it is
    assert [w.pane for w in look(herdr)[0].workers] == [pane]
    herdr.agents[pane] = agent
    assert ops.crew_finish(herdr, cfg, pane).closed
    assert pane not in herdr.panes


def test_a_session_seen_later_settles_whose_pane_it_is(herdr, cfg, root, boss):
    kept, other = hire(herdr, cfg, root), hire(herdr, cfg, root)
    herdr.restart()
    real = herdr.panes[kept]["session"]
    herdr.panes[kept]["session"] = herdr.panes[other]["session"] = ""
    assert [w.unproven for w in look(herdr)[0].workers] == [True, True]
    assert not ops.crew_finish(herdr, cfg, kept).closed
    herdr.panes[kept]["session"], herdr.panes[other]["session"] = real, "claude:another"
    assert [(w.pane, w.unproven) for w in look(herdr)[0].workers] == [(kept, False)]


def test_a_new_session_in_the_orchestrators_old_pane_heads_no_crew(herdr, cfg, root, boss):
    pane = hire(herdr, cfg, root)
    herdr.close_workspace(herdr.panes[boss]["ws"])
    herdr.restart()
    assert session(herdr, root) == boss
    herdr.rename_tab(herdr.panes[boss]["tab"], "💎")
    assert ops.crew_goal(herdr, cfg, "x").action == "refused"
    [c] = look(herdr)
    assert (c.head, [w.pane for w in c.workers]) == (None, [pane])


def test_an_agent_opened_under_a_reused_id_is_a_new_worker(herdr, cfg, root, boss):
    herdr.integrated = False
    pane = hire(herdr, cfg, root, issue=149)
    herdr.close_workspace(herdr.panes[pane]["ws"])
    herdr.restart()
    assert hire(herdr, cfg, root, issue=150) == pane
    [c] = look(herdr)
    assert [(w.pane, w.issue, w.unproven) for w in c.workers] == [(pane, 150, False)]
    assert len(c.spaces) == 1


def test_a_reused_workspace_id_is_not_the_orchestrators(herdr, cfg, root, boss, monkeypatch):
    first = herdr.panes[hire(herdr, cfg, root)]["ws"]
    second = herdr.panes[hire(herdr, cfg, root)]["ws"]
    herdr.ws[second]["label"] = "renamed"
    assert [s.label for s in look(herdr)[0].spaces] == ["shop", "renamed"]
    herdr.close_workspace(first)
    herdr.restart()
    assert herdr.panes[reopen(herdr, monkeypatch, cfg, root, "courses")]["ws"] == first
    assert [(s.id, s.label) for s in look(herdr)[0].spaces] == [(second, "renamed")]


def test_a_moved_worker_and_orchestrator_are_followed(herdr, cfg, root, boss):
    pane = hire(herdr, cfg, root)
    ws, _, _ = herdr.create_workspace(str(root / "scratch"), "scratch")
    new_boss, new = herdr.move_pane(boss, ws), herdr.move_pane(pane, ws)
    # $HERDR_PANE_ID still holds the orchestrator's old id.
    more = hire(herdr, cfg, root)
    [c] = crew.load(herdr.socket())
    assert c.head
    assert (c.head.pane, c.head.workspace) == (new_boss, ws)
    assert [w.pane for w in c.workers] == [new, more]
    assert (c.workers[0].workspace_label, c.worker(pane)) == ("scratch", c.workers[0])


def test_a_closed_worker_drops_out(herdr, cfg, root, boss):
    gone, kept = hire(herdr, cfg, root), hire(herdr, cfg, root)
    herdr.close_workspace(herdr.panes[gone]["ws"])
    [c] = look(herdr)
    assert ([w.pane for w in c.workers], len(c.spaces)) == ([kept], 1)
    herdr.close_pane(kept)
    [c] = look(herdr)
    assert c.workers == []  # its orchestrator is there, so the crew is too


def test_workers_outlive_their_orchestrator(herdr, cfg, root, boss):
    pane = hire(herdr, cfg, root)
    herdr.close_pane(boss)
    [c] = look(herdr)
    assert (c.head, [w.pane for w in c.workers]) == (None, [pane])
    herdr.close_pane(pane)
    assert look(herdr) == []


# --- the file --------------------------------------------------------------------


def test_an_unreachable_herdr_drops_nothing(herdr, cfg, root, boss):
    pane = hire(herdr, cfg, root)
    herdr.unavailable = True
    with pytest.raises(HerdrError):
        look(herdr)
    herdr.unavailable = False
    assert workers(herdr) == [pane]


@pytest.mark.parametrize("trouble", ["no such user", "corrupt", "newer", "read-only"])
def test_an_agent_opens_whatever_happens_to_its_record(
    herdr, cfg, root, boss, monkeypatch, trouble
):
    path = crew.records_file(herdr.socket())
    if trouble == "no such user":
        monkeypatch.setenv("XDG_STATE_HOME", "~nosuchuser-zz")
    elif trouble == "corrupt":
        path.write_text('{"version": 1, "crews": [{}]}')
    elif trouble == "newer":
        path.write_text('{"version": 99}')
    else:
        monkeypatch.setattr(crew, "save", lambda *a: (_ for _ in ()).throw(CrewError("disk full")))
    before = path.read_text()
    errors = []
    res = ops.up(
        herdr,
        cfg,
        root / "shop",
        agents=["sonnet"],
        report=lambda line, error=False: errors.append(line) if error else None,
    )
    assert res.ok
    assert res.tabs[-1].pane in herdr.agents
    assert any("record" in e for e in errors)
    assert path.read_text() == before


def test_herdr_is_read_while_the_records_are_locked(herdr, cfg, boss, monkeypatch):
    """A look taken before the lock could miss, and so drop, a worker another
    corral records meanwhile."""
    monkeypatch.setattr(crew, "LOCK_WAIT_S", 0)
    real, held = herdr.snapshot, []

    def snapshot():
        with pytest.raises(CrewError, match="another corral"), crew.changing(herdr.socket()):
            pass
        held.append(True)
        return real()

    monkeypatch.setattr(herdr, "snapshot", snapshot)
    look(herdr)
    assert held


WRITER = """
import sys
from corral import crew
for n in range(20):
    with crew.changing("/fake/herdr.sock") as crews:
        crews[0].workers.append(crew.Worker(f"{sys.argv[1]}-{n}"))
"""


def test_writers_at_once_lose_nothing(herdr, boss):
    procs = [subprocess.Popen([sys.executable, "-c", WRITER, str(i)]) for i in range(3)]
    assert [p.wait(timeout=60) for p in procs] == [0, 0, 0]
    assert sorted(workers(herdr)) == sorted(f"{i}-{n}" for i in range(3) for n in range(20))
