"""What herdr's spaces list shows of the crews (DEC-41): each orchestrator's
space with its goal and how its workers are doing, and whose a space is; and
the total over all of them, on Control Center and in the tab bar."""

import json
import os
import subprocess
import tomllib

import pytest

from corral import crew, ops, sidebar
from tests.crew_helpers import hire, reports, session, sit_in
from tests.fake_herdr import fail

pytestmark = pytest.mark.usefixtures("connected")


def shown(herdr, ws: str) -> dict:
    """The values corral reported for a workspace, but not the tab bar's."""
    tokens = herdr.ws[ws]["tokens"].items()
    return {k.removeprefix("corral_"): v for k, v in tokens if k != sidebar.TOTAL}


def total(herdr) -> str:
    """The tab bar's total, which is on one workspace at most."""
    found = [w["tokens"][sidebar.TOTAL] for w in herdr.ws.values() if sidebar.TOTAL in w["tokens"]]
    assert len(found) < 2
    return found[0] if found else ""


@pytest.fixture
def home_ws(herdr, boss) -> str:
    """The orchestrator's own space."""
    return herdr.panes[boss]["ws"]


@pytest.fixture
def head(herdr, cfg, monkeypatch):
    """Make the session in a pane head a crew, and the current one."""

    def _head(pane: str) -> str:
        sit_in(monkeypatch, herdr, pane)
        ops.name_orchestrator(herdr, cfg)
        return pane

    return _head


def test_a_run_from_its_start_to_its_end(herdr, cfg, root, boss, home_ws, run, sync):
    assert shown(herdr, home_ws) == {"lead": "💎"}
    run("crew", "goal", "Release 0.18")
    shop = hire(herdr, cfg, root)
    api = hire(herdr, cfg, root, "shop/api")
    web = hire(herdr, cfg, root, "shop/web-app")
    base = {"lead": "💎", "goal": "Release 0.18"}
    assert shown(herdr, home_ws) == {**base, "busy": "3 idle"}
    assert shown(herdr, herdr.panes[api]["ws"]) == {"for": "for 💎 courses"}

    herdr.turn(shop, "working")
    herdr.turn(api, "working", "blocked")
    sync()
    assert shown(herdr, home_ws) == {**base, "blocked": "1 blocked", "busy": "1 working · 1 idle"}
    run("crew", "report", web, "--needs-you", "Shall I push?")
    assert shown(herdr, home_ws) == {**base, "blocked": "2 blocked", "busy": "1 working"}

    herdr.turn(api, "working", "idle")
    run("crew", "report", web, "--needs-you", "")
    run("crew", "finish", web)  # closed
    run("crew", "finish", api, "--keep")
    assert web not in herdr.panes
    assert shown(herdr, home_ws) == {**base, "busy": "1 working", "done": "2 finished"}

    run("crew", "end")
    over = {"lead": "💎", "goal_done": "✓ Release 0.18"}
    assert shown(herdr, home_ws) == {**over, "busy": "1 working", "done": "1 finished"}
    run("crew", "goal", "")
    assert shown(herdr, home_ws)["goal_done"] == "✓ run over"
    herdr.close_pane(shop)
    herdr.close_pane(api)
    sync()
    assert not any(w["tokens"] for w in herdr.ws.values())


def test_an_agent_that_exited_or_says_nothing_is_idle(herdr, cfg, root, home_ws, run, sync):
    pane, other = hire(herdr, cfg, root), hire(herdr, cfg, root)
    herdr.agents[other]["status"] = "unknown"
    del herdr.agents[pane]  # it quit; its pane is at a shell
    sync()
    assert shown(herdr, home_ws)["busy"] == "2 idle"
    run("crew", "finish", pane, "--keep")
    assert (shown(herdr, home_ws)["busy"], shown(herdr, home_ws)["done"]) == (
        "1 idle",
        "1 finished",
    )


def test_two_orchestrators_in_one_space_share_it(herdr, cfg, root, boss, home_ws, head, run, sync):
    mine = hire(herdr, cfg, root)
    second = ops.tab(herdr, cfg, ["opus/high"], ws=home_ws)[0].pane  # in the first's crew
    head(second)
    herdr.turn(hire(herdr, cfg, root), "working")
    run("crew", "goal", "Second")
    # The nested orchestrator is a worker of the first's: 2 idle and its own.
    assert shown(herdr, home_ws) == {"lead": "💎", "busy": "1 working · 2 idle", "goal": "Second"}
    head(boss)
    run("crew", "goal", "First")
    assert shown(herdr, home_ws)["goal"] == "First"  # the one set last
    head(second)
    run("crew", "goal", "Second, again")
    assert shown(herdr, home_ws)["goal"] == "Second, again"
    run("crew", "goal", "")
    assert shown(herdr, home_ws)["goal"] == "First"
    herdr.close_pane(mine)
    del herdr.agents[boss]
    sync()
    assert shown(herdr, home_ws) == {"lead": "💎", "busy": "1 working"}


@pytest.mark.parametrize("ended_last", [True, False])
def test_a_run_that_is_over_doesnt_hide_one_still_going(
    herdr, cfg, root, boss, home_ws, head, run, ended_last
):
    """Two orchestrators in one space; `ended_last`: the goal set last is the
    ended run's."""

    def goal() -> dict:
        return {k: v for k, v in shown(herdr, home_ws).items() if k.startswith("goal")}

    hire(herdr, cfg, root)
    second = ops.tab(herdr, cfg, ["opus/high"], ws=home_ws)[0].pane
    head(second)
    hire(herdr, cfg, root)
    for pane, text in [(boss, "Going"), (second, "Over")][:: 1 if ended_last else -1]:
        head(pane)
        run("crew", "goal", text)
    head(second)
    assert goal() == {"goal": "Over" if ended_last else "Going"}
    run("crew", "end")
    assert goal() == {"goal": "Going"}
    head(boss)
    run("crew", "goal", "")
    assert goal() == {}
    run("crew", "end")
    assert goal() == {"goal_done": "✓ Over"}


def test_a_closed_worker_counts_beside_the_one_with_its_id(herdr, cfg, root, home_ws, head, run):
    """A restarted herdr gives a closed pane's id out again."""
    done = hire(herdr, cfg, root)
    run("crew", "finish", done)
    herdr.close_workspace(done.split(":")[0])
    herdr.restart()
    head(next(iter(herdr.agents)))
    with crew.changing(herdr.socket()) as crews:
        crews[0].workers[0].pane = "w9:p9"
        crews[0].workers.append(crew.Worker("w9:p9", finished=True, open=False))
    hire(herdr, cfg, root)
    assert shown(herdr, home_ws)["done"] == "2 finished"
    assert shown(herdr, home_ws)["busy"] == "1 idle"


def test_an_orchestrator_that_exited_marks_no_space(herdr, cfg, root, boss, home_ws, sync):
    theirs = herdr.panes[hire(herdr, cfg, root)]["ws"]
    before = [shown(herdr, home_ws), shown(herdr, theirs)]
    assert all(before)
    del herdr.agents[boss]  # it quit; its pane is at a shell
    sync()
    assert [shown(herdr, home_ws), shown(herdr, theirs)] == [{}, {}]
    herdr.agent_start("again", "claude", boss, 0, [])
    sync()
    assert [shown(herdr, home_ws), shown(herdr, theirs)] == before
    herdr.close_pane(boss)
    sync()
    assert [shown(herdr, home_ws), shown(herdr, theirs)] == [{}, {}]


def test_a_nested_orchestrators_space_is_led_and_for_its_opener(
    herdr, cfg, root, boss, home_ws, head, sync
):
    lead = head(hire(herdr, cfg, root))
    deep = hire(herdr, cfg, root, "shop/api")
    assert shown(herdr, herdr.panes[lead]["ws"]) == {
        "lead": "💎",
        "for": "for 💎 courses",
        "busy": "1 idle",
    }
    assert shown(herdr, herdr.panes[deep]["ws"]) == {"for": "for 💎 shop"}
    assert shown(herdr, home_ws) == {"lead": "💎", "busy": "1 idle"}


def test_it_follows_a_moved_orchestrator_and_a_restart(herdr, cfg, root, boss, home_ws, run, sync):
    theirs = herdr.panes[hire(herdr, cfg, root)]["ws"]
    run("crew", "goal", "Release")
    want = shown(herdr, home_ws)
    herdr.move_pane(boss, theirs)  # into a space it opened
    sync()
    assert (shown(herdr, home_ws), shown(herdr, theirs)) == ({}, want)
    herdr.restart()
    assert not shown(herdr, theirs)
    sync()
    assert shown(herdr, theirs) == want
    herdr.calls.clear()
    sync()
    assert not reports(herdr)


def test_the_mark_is_the_orchestrators_tab_name(herdr, home_ws, sync, tmp_path, monkeypatch):
    file = tmp_path / "c.toml"
    monkeypatch.setenv("CORRAL_CONFIG", str(file))
    for name, mark in [("boss", "boss"), ("", "💎")]:
        file.write_text(f'orchestrator_tab = "{name}"\n')
        sync()
        assert shown(herdr, home_ws) == {"lead": mark}


def test_grouping_changes_nothing_in_the_spaces(
    herdr, cfg, root, home_ws, run, tmp_path, monkeypatch
):
    hire(herdr, cfg, root)
    before = {ws: shown(herdr, ws) for ws in herdr.ws}
    file = tmp_path / "c.toml"
    file.write_text("crew.group = false\n")
    monkeypatch.setenv("CORRAL_CONFIG", str(file))
    run("herdr", "sync")
    assert {ws: shown(herdr, ws) for ws in herdr.ws} == before


def test_sync_names_the_workspaces_apart_and_leaves_others_values(
    herdr, cfg, root, boss, home_ws, sync, run, capsys, monkeypatch
):
    herdr.report_workspace(home_ws, "theirs", {"load": "90"})
    gone = herdr.create_workspace(str(root), "gone")[0]
    for ws in (home_ws, gone):
        herdr.report_workspace(ws, "corral", {"corral_old": "from another version"})
    real = herdr.report_workspace

    def report(ws, *a):
        if ws == gone:
            raise fail("workspace_not_found", "gone")
        real(ws, *a)

    monkeypatch.setattr(herdr, "report_workspace", report)
    capsys.readouterr()
    assert run("herdr", "sync", "--json") == 0
    out = json.loads(capsys.readouterr().out)
    assert (out["changed"], out["workspaces"]) == ([], [home_ws])
    assert herdr.ws[home_ws]["tokens"] == {"load": "90", "corral_lead": "💎", "corral_total": "💎"}


def test_records_without_a_goals_order_still_load(herdr, root, boss, home_ws, head, run):
    """Crews recorded by the corral before this one are live when it takes over."""
    run("crew", "goal", "First")
    second = herdr.split(boss, "right", str(root), focus=False)
    herdr.agent_start("second", "claude", second, 0, [])
    head(second)
    file = crew.records_file(herdr.socket())
    data = json.loads(file.read_text())
    assert data["version"] == 1
    for c in data["crews"]:
        del c["goal_no"]
    file.write_text(json.dumps(data))
    assert [c.goal for c in crew.load(herdr.socket())] == ["First", ""]
    run("crew", "goal", "Second")
    assert shown(herdr, home_ws)["goal"] == "Second"


def test_a_space_outside_crews_shows_nothing(herdr, root, sync):
    session(herdr, root)
    herdr.calls.clear()
    assert sync() == 0
    assert not [c for c in herdr.calls if c[0] == "report_workspace"]


# --- Control Center ----------------------------------------------------------------


def test_control_center_counts_every_crew_and_the_questions(
    herdr, cfg, root, boss, home_ws, head, run, sync
):
    center = herdr.create_workspace(str(root), "Control Center")[0]
    sync()
    assert shown(herdr, center) == {}  # a crew, but no workers yet
    first, second = hire(herdr, cfg, root), hire(herdr, cfg, root)
    lone = head(session(herdr, root))
    herdr.turn(hire(herdr, cfg, root, "shop/api"), "working")
    run("crew", "finish", hire(herdr, cfg, root))
    counts = {"busy": "1 working · 2 idle", "done": "1 finished"}
    assert shown(herdr, center) == counts

    head(boss)
    run("crew", "report", first, "--needs-you", "Shall I push?")
    asked = {"blocked": "1 blocked", "busy": "1 working · 1 idle", "done": "1 finished"}
    assert shown(herdr, center) == {**asked, "questions": "1 question for you"}
    herdr.turn(second, "working", "blocked")  # at a dialog, which is no question
    sync()
    asked = {"blocked": "2 blocked", "busy": "1 working", "done": "1 finished"}
    assert shown(herdr, center) == {**asked, "questions": "1 question for you"}
    run("crew", "report", second, "--needs-you", "Which one?")
    assert shown(herdr, center) == {**asked, "questions": "2 questions for you"}
    others = [shown(herdr, ws) for ws in herdr.ws if ws != center]
    assert not any("questions" in values for values in others)

    del herdr.agents[lone]  # a crew without an orchestrator counts too
    sync()
    assert shown(herdr, center)["busy"] == "1 working"
    for label, is_center in {
        "🟪 Control Center": True,
        "🟪 Its name before it was changed": True,
        "🟪": True,
        "🟪x": False,
        "Something else": False,
    }.items():
        herdr.ws[center]["label"] = label
        sync()
        assert bool(shown(herdr, center)) == is_center, label


def test_an_orchestrator_in_control_center_keeps_its_mark_and_goal(
    herdr, cfg, root, boss, home_ws, head, run
):
    hire(herdr, cfg, root)
    center, _, pane = herdr.create_workspace(str(root), "Control Center")
    herdr.agent_start("center", "claude", pane, 0, [])
    head(pane)
    run("crew", "goal", "Release")
    hire(herdr, cfg, root)
    assert shown(herdr, center) == {"lead": "💎", "busy": "2 idle", "goal": "Release"}
    assert shown(herdr, home_ws) == {"lead": "💎", "busy": "1 idle"}


def test_control_center_shows_nothing_once_the_crews_are_gone(herdr, cfg, root, boss, run, sync):
    center = herdr.create_workspace(str(root), "Control Center")[0]
    pane = hire(herdr, cfg, root)
    run("crew", "report", pane, "--needs-you", "?")
    assert shown(herdr, center)
    herdr.close_pane(pane)
    herdr.close_pane(boss)
    sync()
    assert shown(herdr, center) == {}


# --- the tab bar -----------------------------------------------------------------


def test_the_total_is_over_every_crew(herdr, cfg, root, boss, home_ws, head, run, sync):
    assert total(herdr) == "💎"  # a crew with no workers yet
    asks = hire(herdr, cfg, root)
    lead = head(hire(herdr, cfg, root))  # the first's worker, with one of its own
    herdr.turn(hire(herdr, cfg, root, "shop/api"), "working")
    lone = head(session(herdr, root))
    done = hire(herdr, cfg, root)
    run("crew", "finish", done)
    assert total(herdr) == "💎 1 working · 2 idle · 1 finished"
    head(boss)
    run("crew", "report", asks, "--needs-you", "?")
    assert total(herdr) == "💎 1 blocked · 1 working · 1 idle · 1 finished"

    del herdr.agents[lead]  # crews without an orchestrator count too
    herdr.close_pane(boss)
    sync()
    assert total(herdr) == "💎 1 blocked · 1 working · 1 idle · 1 finished"
    del herdr.agents[lone]  # its only worker is closed: nothing left to show
    sync()
    assert total(herdr) == "💎 1 blocked · 1 working · 1 idle"


def test_the_total_moves_when_its_workspace_closes_and_goes_with_the_last_crew(
    herdr, cfg, root, home_ws, run, sync
):
    pane = hire(herdr, cfg, root)
    [holder] = [i for i, w in herdr.ws.items() if sidebar.TOTAL in w["tokens"]]
    first = herdr.create_workspace(str(root), "first")[0]
    herdr.ws = {first: herdr.ws[first], **herdr.ws}  # herdr lists it first now
    herdr.calls.clear()
    sync()
    assert not reports(herdr)  # it stays where it is
    herdr.close_workspace(holder)
    sync()
    assert total(herdr) == "💎 1 idle"
    herdr.close_pane(pane)
    sync()
    assert total(herdr) == ""


@pytest.fixture
def tab_bar(run, capsys, tmp_path):
    """Run the printed tab bar entry as herdr does, against a stub herdr that
    prints `text` and exits with `code`; returns what the tab bar shows."""
    capsys.readouterr()
    run("herdr", "print")
    [entry] = tomllib.loads(capsys.readouterr().out)["ui"]["tab_bar_right"]
    assert entry["type"] == "command"
    out, stub = tmp_path / "out.json", tmp_path / "its herdr"

    def _tab_bar(text: str, code: int = 0) -> str:
        out.write_text(text, encoding="utf-8")
        stub.write_text(f'#!/bin/sh\n[ "$*" = "workspace list" ] && cat "{out}"\nexit {code}\n')
        stub.chmod(0o755)
        env = {"HERDR_BIN_PATH": str(stub), "PATH": "/usr/bin:/bin", "HOME": str(tmp_path)}
        r = subprocess.run(
            ["/bin/sh", "-c", entry["command"]], env=env, capture_output=True, cwd=os.sep
        )
        assert r.returncode == 0 or not r.stdout
        return r.stdout.decode().rstrip("\n")

    return _tab_bar


def test_the_printed_command_shows_the_total(herdr, cfg, root, boss, sync, tab_bar):
    herdr.turn(hire(herdr, cfg, root), "working")
    hire(herdr, cfg, root)
    sync()

    def listed(**dumps) -> str:
        found = [
            {"workspace_id": i, "label": w["label"], "tokens": w["tokens"], "focused": False}
            for i, w in herdr.ws.items()
        ]
        return json.dumps({"id": "x", "result": {"workspaces": found}}, ensure_ascii=False, **dumps)

    assert len(herdr.ws) > 1
    assert tab_bar(listed(separators=(",", ":")) + "\n") == "💎 1 working · 1 idle"
    assert tab_bar(listed()) == "💎 1 working · 1 idle"
    for w in herdr.ws.values():
        w["tokens"].pop(sidebar.TOTAL, None)
    assert tab_bar(listed()) == ""
    assert tab_bar("", 1) == ""


def test_the_layout_names_no_path(run, capsys, home):
    run("herdr", "print")
    printed = capsys.readouterr().out
    assert str(home) not in printed
    assert "~" not in printed
