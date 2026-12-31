"""What herdr's agents list shows of a crew (DEC-41), the layout, and that corral reports
nothing unless its herdr plugin is linked (DEC-42)."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import tomllib

import pytest

from corral import cli, config, crew, ops, sidebar
from corral.herdr import Herdr
from tests.crew_helpers import hire, reports, session, sit_in
from tests.fake_herdr import fail


def shown(herdr, pane) -> dict:
    """The name and values herdr has for a pane, but not corral's own notes."""
    p = herdr.panes[pane]
    values = {k.removeprefix("corral_"): v for k, v in p["tokens"].items()}
    assert values.pop("name", "") == p["name"]
    values.pop("order", None)
    return {"agent": p["name"], **values}


# --- what each agent shows ---------------------------------------------------------


@pytest.mark.usefixtures("connected")
def test_a_worker_from_opening_to_its_result(herdr, cfg, root, boss, run, sync):
    # Commands that change a crew show it themselves: no herdr event does.
    assert shown(herdr, boss) == {"agent": "💎"}
    pane = hire(herdr, cfg, root, issue=149)
    assert shown(herdr, pane) == {"agent": "└ Sonnet•med", "refs": "#149"}
    run("crew", "report", pane, "--pr", "168")
    assert shown(herdr, pane)["refs"] == "#149 · PR #168"

    herdr.turn(pane, "working", "blocked")
    sync()
    assert shown(herdr, pane)["alert"] == "BLOCKED"
    run("crew", "report", pane, "--needs-you", "Shall I push?")
    assert shown(herdr, pane)["alert"] == "NEEDS YOU: Shall I push?"
    herdr.turn(pane, "working")  # answered
    sync()
    assert "alert" not in shown(herdr, pane)

    herdr.turn(pane, "idle")
    run("crew", "report", pane, "--issue", "")
    run("crew", "finish", pane, "--keep")
    assert shown(herdr, pane) == {"agent": "└ ✓ Sonnet•med", "refs_done": "PR #168"}
    herdr.turn(pane, "working")  # given more work
    sync()
    assert shown(herdr, pane) == {"agent": "└ Sonnet•med", "refs": "PR #168"}


@pytest.mark.usefixtures("connected")
@pytest.mark.parametrize(
    ("label", "name"),
    [
        ("Opus•high", "Opus•high"),
        ("Sonnet•medium-2", "Sonnet•med-2"),
        ("Opus • xhigh", "Opus•xhigh"),
        ("💎", "💎"),
        ("1", ""),
        ("notes", ""),
    ],
)
def test_an_agent_outside_crews_takes_its_tabs_name(herdr, root, sync, label, name):
    pane = session(herdr, root)
    herdr.rename_tab(herdr.panes[pane]["tab"], label)
    assert sync() == 0
    assert shown(herdr, pane) == {"agent": name}
    herdr.rename_tab(herdr.panes[pane]["tab"], "2")
    sync()
    assert (shown(herdr, pane), herdr.panes[pane]["tokens"]) == ({"agent": ""}, {})


@pytest.mark.usefixtures("connected")
def test_an_agent_in_a_split_isnt_named_after_the_orchestrator(herdr, root, boss, sync):
    tab = herdr.panes[boss]["tab"]
    beside = herdr.split(boss, "right", str(root), focus=False)
    herdr.agent_start("mine", "claude", beside, 0, [])
    herdr.agents = dict(reversed(herdr.agents.items()))  # whichever herdr lists first
    sync()
    assert herdr.panes[beside]["tab"] == tab
    assert (shown(herdr, boss)["agent"], shown(herdr, beside)["agent"]) == ("💎", "")


@pytest.mark.usefixtures("connected")
def test_others_names_and_values_are_left_alone(herdr, root, sync):
    pane = session(herdr, root)
    herdr.report_pane(pane, "theirs", "Ada", {"load": "90"})
    sync()
    assert (herdr.panes[pane]["name"], herdr.panes[pane]["tokens"]) == ("Ada", {"load": "90"})
    herdr.rename_tab(herdr.panes[pane]["tab"], "Opus•high")
    sync()
    herdr.panes[pane]["name"] = "Ada"  # reported again, after corral's
    herdr.calls.clear()
    sync()
    assert not reports(herdr)


@pytest.mark.usefixtures("connected")
def test_a_crew_left_by_its_orchestrator_says_so_once(herdr, cfg, root, boss, sync):
    first, second = hire(herdr, cfg, root), hire(herdr, cfg, root, "shop/api")
    herdr.close_pane(boss)
    sync()
    assert shown(herdr, first)["orphan"] == "no orchestrator"
    assert "orphan" not in shown(herdr, second)
    herdr.close_pane(first)
    sync()
    assert shown(herdr, second)["orphan"] == "no orchestrator"


@pytest.mark.usefixtures("connected")
def test_after_the_run_its_workers_stay_and_then_it_is_forgotten(herdr, cfg, root, boss, run, sync):
    pane = hire(herdr, cfg, root)
    run("crew", "end")
    assert shown(herdr, pane)["agent"] == "└ Sonnet•med"
    ws = herdr.panes[pane]["ws"]
    herdr.close_pane(pane)
    again = herdr.create_tab(ws, str(root), "Sonnet•medium")[1]
    herdr.agent_start("mine", "claude", again, 0, [])
    sync()
    assert (shown(herdr, again)["agent"], shown(herdr, boss)["agent"]) == ("Sonnet•med", "💎")


@pytest.mark.usefixtures("connected")
def test_it_follows_a_moved_pane_and_a_restart(herdr, cfg, root, boss, sync):
    pane = hire(herdr, cfg, root, issue=149)
    want = shown(herdr, pane)
    moved = herdr.move_pane(pane, herdr.panes[boss]["ws"])
    herdr.panes[moved].update(name="", tokens={})
    sync()
    assert shown(herdr, moved) == want
    herdr.restart()
    assert shown(herdr, moved) == {"agent": ""}
    sync()
    assert (shown(herdr, moved), shown(herdr, boss)) == (want, {"agent": "💎"})


# --- the list's order ------------------------------------------------------------


@pytest.fixture
def two_crews(herdr, cfg, root, boss, monkeypatch):
    """Two orchestrators, the first with one of its own among its workers, and
    two agents in no crew. Returns the panes by name; the first orchestrator's
    session is the current one."""
    p = {"boss": boss, "lone": session(herdr, root)}
    p["lead"] = hire(herdr, cfg, root)
    sit_in(monkeypatch, herdr, p["lead"])
    ops.name_orchestrator(herdr, cfg)
    p["deep"] = hire(herdr, cfg, root, "shop/api")
    p["boss2"] = session(herdr, root)
    sit_in(monkeypatch, herdr, p["boss2"])
    ops.name_orchestrator(herdr, cfg)
    p["b"] = hire(herdr, cfg, root)
    sit_in(monkeypatch, herdr, boss)
    p["a"] = hire(herdr, cfg, root)  # opened last, but listed before the lead
    p["asks"] = session(herdr, root)
    herdr.turn(p["asks"], "working", "blocked")
    return p


CREWS = ["boss", "a", "lead", "deep", "boss2", "b"]


@pytest.mark.usefixtures("connected")
@pytest.mark.parametrize(
    ("sort", "others"), [("spaces", ["lone", "asks"]), ("priority", ["asks", "lone"])]
)
def test_crews_come_first_then_the_users_order(herdr, two_crews, sync, home, sort, others):
    file = home / ".config" / "herdr" / "config.toml"
    file.parent.mkdir(parents=True)
    file.write_text(f'[ui]\nagent_panel_sort = "{sort}"\n')
    sync()
    names = {pane: name for name, pane in two_crews.items()}
    assert [names[p] for p in herdr.listed()] == CREWS + others
    marks = [shown(herdr, two_crews[n])["agent"] for n in CREWS]
    assert marks == ["💎", "└ Sonnet•med", "└ 💎", "└ Sonnet•med", "💎", "└ Sonnet•med"]
    herdr.calls.clear()
    sync()
    assert not reports(herdr)


@pytest.mark.usefixtures("connected")
def test_a_crew_without_an_orchestrator_keeps_together(herdr, two_crews, sync):
    herdr.close_pane(two_crews["boss"])
    sync()
    names = {pane: name for name, pane in two_crews.items()}
    assert [names[p] for p in herdr.listed()][:3] == ["a", "lead", "deep"]
    orphans = [n for n in CREWS[1:] if "orphan" in shown(herdr, two_crews[n])]
    assert orphans == ["a"]  # the first as listed, not as opened


def grouped_under(herdr, panes: dict[str, str]) -> dict[str, str]:
    """Whose each crew member reads as in herdr's list: the nearest 💎 or
    "no orchestrator" above it."""
    names = {pane: name for name, pane in panes.items()}
    under, out = "", {}
    for pane in herdr.listed():
        has = shown(herdr, pane)
        under = has.get("orphan") or under
        if has["agent"].startswith("└"):
            out[names[pane]] = under
        if has["agent"].endswith("💎"):
            under = names[pane]
    return out


@pytest.mark.usefixtures("connected")
def test_an_orchestrator_that_exited_counts_as_gone_until_it_is_back(herdr, two_crews, sync):
    """herdr lists only agents, so without its 💎 its workers would read as
    those of the orchestrator above."""
    before = {n: shown(herdr, two_crews[n]) for n in CREWS}
    whose = {"a": "boss", "lead": "boss", "deep": "lead", "b": "boss2"}
    assert grouped_under(herdr, two_crews) == whose
    del herdr.agents[two_crews["boss2"]]  # it quit; its pane is at a shell
    sync()
    assert grouped_under(herdr, two_crews) == {**whose, "b": "no orchestrator"}
    assert shown(herdr, two_crews["boss2"]) == {"agent": ""}
    herdr.agent_start("again", "claude", two_crews["boss2"], 0, [])
    sync()
    assert {n: shown(herdr, two_crews[n]) for n in CREWS} == before
    assert grouped_under(herdr, two_crews) == whose


@pytest.mark.usefixtures("connected")
def test_a_nested_orchestrator_that_exited_leaves_its_openers_crew_whole(
    herdr, cfg, root, two_crews, sync, monkeypatch
):
    p = two_crews
    p["lead2"] = hire(herdr, cfg, root)
    sit_in(monkeypatch, herdr, p["lead2"])
    ops.name_orchestrator(herdr, cfg)
    p["deep2"] = hire(herdr, cfg, root)
    del herdr.agents[p["lead"]]  # it quit; its pane is at a shell
    sync()
    whose = {"a": "boss", "lead2": "boss", "deep2": "lead2", "b": "boss2"}
    assert grouped_under(herdr, p) == {**whose, "deep": "no orchestrator"}


@pytest.mark.usefixtures("connected")
def test_a_nested_orchestrator_whose_run_is_over_still_comes_last(
    herdr, cfg, root, two_crews, run, sync, monkeypatch
):
    p = two_crews
    p["late"] = hire(herdr, cfg, root)
    sit_in(monkeypatch, herdr, p["lead"])
    run("crew", "end")
    herdr.close_pane(p.pop("deep"))
    sync()
    assert shown(herdr, p["lead"])["agent"] == "└ 💎"
    assert grouped_under(herdr, p) == {"a": "boss", "late": "boss", "lead": "boss", "b": "boss2"}


@pytest.mark.usefixtures("connected")
def test_an_agent_beside_an_orchestrator_that_exited_doesnt_take_its_name(
    herdr, cfg, root, boss, run, sync
):
    beside = herdr.split(boss, "right", str(root), focus=False)
    herdr.agent_start("mine", "claude", beside, 0, [])
    run("crew", "add", beside)
    pane = hire(herdr, cfg, root)
    del herdr.agents[boss]  # it quit; its pane is at a shell
    sync()
    assert shown(herdr, beside) == {"agent": "└ claude", "orphan": "no orchestrator"}
    assert shown(herdr, pane) == {"agent": "└ Sonnet•med"}


@pytest.mark.usefixtures("connected")
def test_grouping_off_and_on_again(herdr, two_crews, sync, tmp_path, monkeypatch):
    file = tmp_path / "c.toml"
    monkeypatch.setenv("CORRAL_CONFIG", str(file))
    grouped = {n: shown(herdr, p) for n, p in two_crews.items() if n != "asks"}
    file.write_text("[crew]\ngroup = false\n")
    sync()
    assert herdr.view == {}
    assert not any("corral_order" in p["tokens"] for p in herdr.panes.values())
    assert shown(herdr, two_crews["a"]) == {"agent": "Sonnet•med", "for": "for 💎 courses"}
    assert shown(herdr, two_crews["lead"]) == {"agent": "💎", "for": "for 💎 courses"}
    assert shown(herdr, two_crews["deep"]) == {"agent": "Sonnet•med", "for": "for 💎 shop"}
    del herdr.agents[two_crews["boss2"]]  # it quit; its pane is at a shell
    sync()
    assert shown(herdr, two_crews["b"])["for"] == "no orchestrator"
    herdr.close_pane(two_crews["boss2"])
    sync()
    assert shown(herdr, two_crews["b"])["for"] == "no orchestrator"
    file.write_text("")
    sync()
    del grouped["boss2"]
    grouped["b"]["orphan"] = "no orchestrator"
    assert {n: shown(herdr, two_crews[n]) for n in grouped} == grouped
    assert herdr.view["source"] == f"plugin:{sidebar.PLUGIN_ID}"


@pytest.mark.usefixtures("connected")
def test_another_plugins_view_is_replaced_only_by_a_crew(herdr, cfg, root, run, sync, monkeypatch):
    theirs = {"source": "plugin:theirs", "label": "x", "sort": []}
    herdr.view = theirs
    pane = session(herdr, root)
    sync()
    assert herdr.view == theirs
    sit_in(monkeypatch, herdr, pane)
    run("name-orchestrator")
    assert herdr.view["source"] == f"plugin:{sidebar.PLUGIN_ID}"
    run("crew", "end")
    assert herdr.view == {}


def test_herdrs_sort_is_read_from_its_own_config(home, monkeypatch, tmp_path):
    assert sidebar.user_sort() == "spaces"  # no file
    mine = tmp_path / "mine.toml"
    monkeypatch.setenv("HERDR_CONFIG_PATH", str(mine))
    for text, sort in [
        ('ui.agent_panel_sort = "priority"', "priority"),
        ('[ui]\nagent_panel_sort = "workspaces"', "spaces"),
        ("ui = 1", "spaces"),
        ("[ui", "spaces"),
    ]:
        mine.write_text(text)
        assert sidebar.user_sort() == sort


# --- sync ------------------------------------------------------------------------


@pytest.mark.usefixtures("connected")
def test_a_second_sync_reports_nothing(herdr, cfg, root, boss, run, sync, capsys):
    pane = hire(herdr, cfg, root, issue=149)
    run("crew", "report", pane, "--needs-you", "é💎 " * 60)  # longer than herdr keeps
    herdr.calls.clear()
    capsys.readouterr()
    assert run("herdr", "sync", "--json") == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {"action": "synced", "changed": [], "workspaces": [], "view": "", "error": ""}
    assert not reports(herdr)


@pytest.mark.parametrize("state", ["missing", "disabled", "unreadable"])
def test_without_the_plugin_nothing_is_reported(
    herdr, cfg, root, boss, run, sync, capsys, monkeypatch, state
):
    herdr.linked = {"other": True} | ({sidebar.PLUGIN_ID: False} if state == "disabled" else {})
    herdr.plugins_fail = state == "unreadable"
    early = session(herdr, root)
    run("name-orchestrator")
    run("up", str(root / "shop"), "--agent", "sonnet", "--issue", "1")
    run("tab", "opus/high", "-w", herdr.panes[boss]["ws"])
    [pane, _] = [w.pane for w in crew.load(herdr.socket())[0].workers]
    assert run("crew", "goal", "x") == run("crew", "add", early) == 0
    assert run("crew", "report", pane, "--pr", "2", "--needs-you", "?") == 0
    assert run("crew", "report", pane, "--needs-you", "") == 0
    assert run("crew", "finish", pane) == run("crew", "end") == 0
    capsys.readouterr()
    assert sync() == 0
    assert "isn't linked" in capsys.readouterr().out
    assert not reports(herdr)


@pytest.mark.usefixtures("connected")
def test_what_it_cant_read_it_doesnt_clear(herdr, cfg, root, boss, run, sync, capsys):
    pane = hire(herdr, cfg, root, issue=149)
    before = shown(herdr, pane)
    records = crew.records_file(herdr.socket())
    kept = records.read_text()
    records.write_text("{")
    herdr.calls.clear()
    assert sync() == cli.EXIT_FAILED
    records.write_text(kept)
    herdr.unavailable = True
    capsys.readouterr()
    assert run("herdr", "sync", "--json") == cli.EXIT_HERDR
    out = json.loads(capsys.readouterr().out)
    assert (out["action"], out["changed"]) == ("failed", [])
    assert (shown(herdr, pane), reports(herdr)) == (before, [])


@pytest.mark.usefixtures("connected")
def test_a_pane_that_closes_meanwhile_is_skipped(herdr, cfg, root, boss, sync, monkeypatch):
    pane = hire(herdr, cfg, root)
    herdr.restart()  # everything is to be reported again
    real = herdr.report_pane

    def report(p, *a):
        if p == boss:
            raise fail("pane_not_found", "gone")
        real(p, *a)

    monkeypatch.setattr(herdr, "report_pane", report)
    assert sync() == 0
    assert shown(herdr, pane)["agent"] == "└ Sonnet•med"


@pytest.mark.usefixtures("connected")
def test_a_failed_sync_doesnt_fail_the_command(herdr, cfg, root, boss, run, monkeypatch, capsys):
    pane = hire(herdr, cfg, root)

    def report(*a):
        raise fail("internal", "boom")

    monkeypatch.setattr(herdr, "report_pane", report)
    capsys.readouterr()
    assert run("crew", "report", pane, "--issue", "149", "--json") == 0
    out = capsys.readouterr()
    assert (json.loads(out.out)["action"], "boom" in out.err) == ("reported", True)


@pytest.mark.usefixtures("connected")
def test_syncs_at_once_end_with_the_newest_records(herdr, cfg, root, boss, monkeypatch):
    """One reports, one waits, any other has nothing to do; and the records
    aren't locked meanwhile."""
    pane = hire(herdr, cfg, root)
    herdr.restart()
    reporting, go_on, queued = threading.Event(), threading.Event(), threading.Event()
    real = herdr.report_pane

    def report(*a):
        reporting.set()
        assert go_on.wait(10)
        real(*a)

    class Clock:  # corral.crew sleeps only while it waits for a lock
        monotonic = staticmethod(time.monotonic)

        @staticmethod
        def sleep(s):
            queued.set()
            time.sleep(s)

    monkeypatch.setattr(herdr, "report_pane", report)
    monkeypatch.setattr(crew, "time", Clock)
    done: list[str] = []
    syncs = [
        threading.Thread(
            target=lambda: done.append(ops.herdr_sync(herdr, config.config_path()).action)
        )
        for _ in range(2)
    ]
    syncs[0].start()
    assert reporting.wait(10)
    with crew.changing(herdr.socket()) as crews:
        crews[0].workers[0].issue = 149
    assert not queued.is_set()
    syncs[1].start()
    assert queued.wait(10)
    assert ops.herdr_sync(herdr, config.config_path()).action == "waiting"
    go_on.set()
    for t in syncs:
        t.join(10)
    assert done == ["synced", "synced"]
    assert shown(herdr, pane)["refs"] == "#149"


# --- the plugin --------------------------------------------------------------------


def test_the_plugin_runs_this_corral_with_its_own_places(tmp_path, monkeypatch):
    """What herdr would run, from a server that knows none of them."""
    exe = tmp_path / "bin" / "corral"
    exe.parent.mkdir()
    exe.write_text(f'#!/bin/sh\necho "$XDG_STATE_HOME" >&2\nexec {sys.executable} -m corral "$@"\n')
    exe.chmod(0o755)
    log = tmp_path / "log"
    herdr = tmp_path / "server's herdr"
    herdr.write_text(f'#!/bin/sh\necho "$*" >> "{log}"\necho \'{{"result": {{"plugins": []}}}}\'\n')
    herdr.chmod(0o755)
    monkeypatch.setattr(sys, "argv", [str(exe)])
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "my state"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    settings = tmp_path / "my corral.toml"
    settings.write_text('default_agents = ["gone/high"]\n')  # a model only the shell's PATH has

    folder = ops.write_herdr_plugin(settings)
    assert folder == tmp_path / "data" / "corral" / "herdr-plugin"
    made = tomllib.loads((folder / "herdr-plugin.toml").read_text())
    assert (made["id"], made["min_herdr_version"]) == (sidebar.PLUGIN_ID, "0.9.5")
    assert {e["on"] for e in made["events"]} >= {"pane.agent_status_changed", "tab.closed"}
    commands = [h["command"] for h in made["startup"] + made["events"]]
    assert all(c == commands[0] for c in commands)
    assert str(settings) in commands[0]
    env = {"HERDR_BIN_PATH": str(herdr), "PATH": "/usr/bin:/bin", "HOME": str(tmp_path)}
    r = subprocess.run(commands[0], env=env, cwd=folder, capture_output=True, text=True)
    assert (r.returncode, r.stderr) == (0, f"{tmp_path / 'my state'}\n")
    assert "isn't linked" in r.stdout
    assert log.read_text() == "plugin list --json\n"


def test_sync_reads_the_config_without_asking_for_models(tmp_path, monkeypatch):
    def ask():
        raise AssertionError("asked an agent CLI for its models")

    monkeypatch.setattr(config, "claude_help", ask)
    monkeypatch.setattr(config, "codex_catalog", ask)
    monkeypatch.setattr(config, "agy_catalog", ask)
    file = tmp_path / "c.toml"
    file.write_text(
        'orchestrator_tab = "boss"\n[crew]\nfinished = "keep"\n[control_center]\nprefix = "★"\n'
    )
    cfg = config.load_sidebar(file)
    assert cfg.control_center.label == "★ Control Center"
    assert (cfg.orchestrator_tab, cfg.crew_finished) == ("boss", "keep")
    file.write_text("orchestrator_tab = [")
    with pytest.raises(config.ConfigError):
        config.load_sidebar(file)


def test_only_sync_uses_the_herdr_a_pane_names(run, monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(cli, "Herdr", lambda: seen.append(Herdr("not-herdr")) or seen[-1])
    monkeypatch.setenv("HERDR_BIN_PATH", str(tmp_path / "none"))
    assert run("herdr", "sync") == cli.EXIT_HERDR
    assert run("crew") == cli.EXIT_HERDR
    assert [h.binary for h in seen] == [str(tmp_path / "none"), "not-herdr"]


def test_a_workers_own_report_shows(herdr, cfg, root, boss, run, connected, monkeypatch):

    pane = hire(herdr, cfg, root)
    sit_in(monkeypatch, herdr, pane)
    assert run("crew", "report", "--pr", "7") == 0
    assert shown(herdr, pane)["refs"] == "PR #7"


# --- the layout --------------------------------------------------------------------


def layout_tokens(node) -> set[str]:
    if isinstance(node, dict):
        return layout_tokens(node.get("token", ""))
    if isinstance(node, list):
        return set().union(*map(layout_tokens, node))
    return {node.removeprefix("$")} if node.startswith("$") else set()


@pytest.mark.usefixtures("connected")
def test_the_printed_layout_shows_every_value_reported(
    herdr, two_crews, run, sync, capsys, tmp_path, monkeypatch
):
    herdr.unavailable = True
    capsys.readouterr()
    assert run("herdr", "print", "--json") == 0
    parts = json.loads(capsys.readouterr().out)["parts"]
    assert run("herdr", "print") == 0
    printed = capsys.readouterr().out
    assert [p["name"] for p in parts] == ["agents", "spaces", "tab_bar"]
    assert all(p["toml"] in printed for p in parts)
    lists = tomllib.loads(printed)["ui"]["sidebar"]

    herdr.unavailable = False
    herdr.create_workspace(str(tmp_path), "Control Center")
    reported: set[str] = set()
    on_spaces: set[str] = set()

    def look():
        sync()
        reported.update(k for p in herdr.panes.values() for k in p["tokens"])
        on_spaces.update(k for w in herdr.ws.values() for k in w["tokens"])

    run("crew", "goal", "Release")
    herdr.turn(two_crews["b"], "working")
    run("crew", "report", two_crews["a"], "--issue", "1", "--needs-you", "?")
    look()
    run("crew", "report", two_crews["a"], "--needs-you", "")
    run("crew", "finish", two_crews["a"], "--keep")
    look()
    run("crew", "end")
    look()
    herdr.close_pane(two_crews["boss"])
    look()
    settings = tmp_path / "c.toml"
    settings.write_text("crew.group = false")
    monkeypatch.setenv("CORRAL_CONFIG", str(settings))
    look()
    assert layout_tokens(lists["agents"]["rows"]) == reported - {sidebar.NAME, sidebar.ORDER}
    assert layout_tokens(lists["spaces"]["rows"]) == on_spaces - {sidebar.TOTAL}
    named = set(re.findall(r"corral_\w+", printed))
    assert named == (reported | on_spaces) - {sidebar.NAME, sidebar.ORDER}


@pytest.mark.skipif(not shutil.which("herdr"), reason="herdr isn't installed")
def test_herdr_accepts_the_printed_layout(run, capsys, tmp_path):
    """`herdr config check` reads the file named, and no server."""
    run("herdr", "print")
    copy = tmp_path / "config.toml"
    copy.write_text(capsys.readouterr().out)
    env = {**os.environ, "HERDR_CONFIG_PATH": str(copy)}
    r = subprocess.run(["herdr", "config", "check"], env=env, capture_output=True, text=True)
    assert (r.returncode, "ok" in r.stdout) == (0, True), r.stdout + r.stderr


# What each release printed, oldest first, the last being this one's. When a part
# that was released changes, add its new hash here and its old text to
# sidebar.EARLIER; only a part not released yet may have its last hash replaced.
RELEASED = {
    "agents": ["5f5351404566"],
    "spaces": ["44414a15f5c1", "c7ce871e20d4"],
    "tab_bar": ["0308542d0165"],
}


def test_a_changed_layout_keeps_what_was_printed_before():
    """Or corral takes an earlier layout, placed by hand, for the user's own."""

    def digest(text: str) -> str:
        return hashlib.sha256(text.encode()).hexdigest()[:12]

    printed = {
        p.name: [digest(t) for t in (*sidebar.EARLIER.get(p.name, ()), p.toml)]
        for p in sidebar.layout()
    }
    assert printed == RELEASED
