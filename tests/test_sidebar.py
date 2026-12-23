"""What herdr's agents list shows of a crew (DEC-41), and that corral reports
nothing unless its herdr plugin is linked (DEC-42)."""

import json
import subprocess
import sys
import threading
import time
import tomllib

import pytest

from corral import cli, config, crew, ops, sidebar
from corral.herdr import Herdr
from tests.crew_helpers import hire, session, sit_in
from tests.fake_herdr import fail


@pytest.fixture
def connected(herdr):
    herdr.linked[sidebar.PLUGIN_ID] = True


@pytest.fixture
def sync(run):
    """Sync as the plugin does; returns the exit code."""
    return lambda: run("herdr", "sync")


def shown(herdr, pane) -> dict:
    """The name and values herdr has for a pane, corral's own note aside."""
    p = herdr.panes[pane]
    values = {k.removeprefix("corral_"): v for k, v in p["tokens"].items()}
    assert values.pop("name", "") == p["name"]
    return {"agent": p["name"], **values}


def reports(herdr) -> list[str]:
    return [c[1] for c in herdr.calls if c[0] == "report_pane"]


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


# --- sync ------------------------------------------------------------------------


@pytest.mark.usefixtures("connected")
def test_a_second_sync_reports_nothing(herdr, cfg, root, boss, run, sync, capsys):
    pane = hire(herdr, cfg, root, issue=149)
    run("crew", "report", pane, "--needs-you", "é💎 " * 60)  # longer than herdr keeps
    herdr.calls.clear()
    capsys.readouterr()
    assert run("herdr", "sync", "--json") == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {"action": "synced", "changed": [], "error": ""}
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
        threading.Thread(target=lambda: done.append(ops.herdr_sync(herdr, cfg).action))
        for _ in range(2)
    ]
    syncs[0].start()
    assert reporting.wait(10)
    with crew.changing(herdr.socket()) as crews:
        crews[0].workers[0].issue = 149
    assert not queued.is_set()
    syncs[1].start()
    assert queued.wait(10)
    assert ops.herdr_sync(herdr, cfg).action == "waiting"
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
    file = tmp_path / "c.toml"
    file.write_text('orchestrator_tab = "boss"\n[crew]\nfinished = "keep"\n')
    cfg = config.load_sidebar(file)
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
