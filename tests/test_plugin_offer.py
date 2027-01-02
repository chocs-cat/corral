"""The automatic plugin path (DEC-33): the off switch in the config, what
corral does with each harness, and how often the CLI looks. Harnesses are
the stubs of tests/harness_stub.py, never the real ones."""

import json
import shutil
import sys
import tomllib
from dataclasses import replace
from pathlib import Path

import pytest

from corral import __version__, cli, config, plugin, sidebar
from tests.harness_stub import checkout, make, own_files, run_as, text

REPO = "chocs-cat/corral"
SKILL = "skills/corral/SKILL.md"


@pytest.fixture
def stubs(tmp_path, monkeypatch):
    return make(tmp_path, monkeypatch)


# --- the setting ---------------------------------------------------------------


def test_installing_is_on_by_default_and_when_absent(tmp_path):
    assert config.Config().plugin_install is True
    p = tmp_path / "c.toml"
    p.write_text('root = "/tmp"\n')
    assert config.load_file(p).plugin_install is True


@pytest.mark.parametrize(
    "text",
    [
        None,  # a new file, from DEFAULT_TOML
        '# mine\nroot = "/tmp"\n\n[utility]\nenabled = true\n',
        '# mine\nroot = "/tmp"\nplugin = { install = true } # kept\n\n[utility]\nenabled = true\n',
        '# mine\nroot = "/tmp"\nplugin.install = true # kept\nscan_depth = 2\n\n'
        "[utility]\nenabled = true\n",
        '# mine\nroot = "/tmp"\n\n[[control_center.tabs]]\nname = "Top"\ncommand = "top"\n',
    ],
    ids=["new", "absent", "inline", "dotted", "after-tabs"],
)
def test_the_setting_saves_and_reloads_keeping_comments(tmp_path, text):
    p = tmp_path / "c.toml"
    if text is not None:
        p.write_text(text)
    cfg = config.load_file(p) if text else config.Config()
    config.save(replace(cfg, plugin_install=False), p)
    off = p.read_text()
    assert config.load_file(p).plugin_install is False
    assert off.startswith("# mine\n" if text else "# corral configuration")
    if text and "kept" in text:
        assert "# kept" in off
    config.save(replace(config.load_file(p), plugin_install=True), p)
    assert config.load_file(p).plugin_install is True
    assert "kept" not in (text or "") or "# kept" in p.read_text()


def test_saving_it_unchanged_leaves_the_file_alone(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('root = "/tmp"  # mine\n')
    config.save(config.load_file(p), p)
    assert p.read_text() == 'root = "/tmp"  # mine\n'


@pytest.mark.parametrize(
    "text", ["plugin = 1\n", "plugin = { install = 1 }\n", "plugin = { instal = false }\n"]
)
def test_a_bad_setting_is_a_config_error(tmp_path, text):
    p = tmp_path / "c.toml"
    p.write_text(text)
    with pytest.raises(config.ConfigError, match="plugin"):
        config.load_file(p)


def test_config_show_and_the_default_file_carry_it(tmp_path, capsys):
    p = tmp_path / "c.toml"
    p.write_text('root = "/tmp"\n[plugin]\ninstall = false\n')
    assert cli.main(["config", "show", "--config", str(p)]) == 0
    assert json.loads(capsys.readouterr().out)["plugin"] == {"install": False}
    assert "# [plugin]\n# install = false\n" in config.DEFAULT_TOML
    assert "plugin" not in tomllib.loads(config.DEFAULT_TOML)


def test_plugin_includes_agy_and_formats_three_harnesses_as_a_list(stubs, term, capsys):
    for name in ("claude", "codex", "agy"):
        stubs.install(name)

    assert cli.main(["plugin", "--json"]) == cli.EXIT_OK
    rows = json.loads(capsys.readouterr().out)["harnesses"]
    assert [r["name"] for r in rows] == ["claude", "codex", "agy"]
    assert [d.name for d in plugin.decide()] == ["claude", "codex", "agy"]

    code, reads, _ = term("config", "path", answer="y\n")
    assert (code, reads) == (0, 1)
    err = capsys.readouterr().err
    assert "Claude Code, Codex and Antigravity CLI" in err
    for name in ("claude", "codex", "agy"):
        assert plugin.status_of(name).current


# --- the decision ---------------------------------------------------------------


def decisions() -> dict[str, str]:
    return {d.name: d.action for d in plugin.decide()}


def test_a_missing_harness_has_nothing_to_do_and_a_missing_plugin_is_offered(stubs):
    stubs.install("codex")
    assert decisions() == {
        "claude": plugin.MISSING,
        "codex": plugin.OFFER,
        "agy": plugin.MISSING,
    }


def test_a_plugin_removed_by_hand_is_offered_again(stubs):
    installed(stubs)
    for name in ("claude", "codex"):
        stubs.set(name, plugin=None)
    assert decisions() == {
        "claude": plugin.OFFER,
        "codex": plugin.OFFER,
        "agy": plugin.MISSING,
    }
    stubs.set("codex", market=None)
    assert decisions()["codex"] == plugin.OFFER


def test_current_is_left_alone(stubs):
    installed(stubs)
    assert decisions() == {
        "claude": plugin.CURRENT,
        "codex": plugin.CURRENT,
        "agy": plugin.MISSING,
    }


@pytest.mark.parametrize("version", ["0.1.0", __version__])
def test_a_github_install_moves(stubs, version):
    from_github(stubs, plugin=version)
    assert decisions() == {
        "claude": plugin.MOVE,
        "codex": plugin.MOVE,
        "agy": plugin.MISSING,
    }


@pytest.mark.parametrize("version", [None, "0.1.0"], ids=["no-plugin", "plugin"])
def test_a_local_path_marketplace_is_left_alone(stubs, tmp_path, version):
    source = str(checkout(tmp_path))
    stubs.install("claude", source=source, plugin=version)
    stubs.install("codex", source=source, plugin=version)
    assert decisions() == {
        "claude": plugin.LOCAL,
        "codex": plugin.LOCAL,
        "agy": plugin.MISSING,
    }
    st = plugin.status_of("claude")
    assert (st.local, st.source) == (True, source)
    assert stubs.changes("claude") == stubs.changes("codex") == []


def test_unreadable_plugin_state_is_said(stubs):
    stubs.install("claude", fail=("list",))
    d = plugin.decide()[0]
    assert d.action == plugin.UNREADABLE
    assert "exited with status 1" in d.status.error


def test_a_marketplace_codex_cant_load_is_left_alone(stubs, term, capsys, tmp_path):
    gone = checkout(tmp_path)
    stubs.install("codex", source=str(gone), plugin="0.1.0")
    shutil.rmtree(gone)
    assert term("config", "path")[:2] == (0, 0)
    assert "`corral plugin install codex` replaces" in capsys.readouterr().err
    assert stubs.changes("codex") == []


# --- how often the CLI looks ------------------------------------------------------


def test_a_look_is_due_without_a_cache_and_not_again_for_24_hours(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    assert plugin.look_due(1000.0)
    plugin.record_look(1000.0)
    assert plugin.look_file() == tmp_path / "state" / "corral" / "plugin-look.json"
    assert not plugin.look_due(1000.0 + 23 * 3600)
    assert plugin.look_due(1000.0 + 24 * 3600 + 1)
    assert plugin.look_due(1000.0 - 60)  # a clock set back: look


def test_another_version_makes_a_look_due(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    plugin.look_file().parent.mkdir(parents=True)
    plugin.look_file().write_text(json.dumps({"time": 1000.0, "version": "0.0.1"}))
    assert plugin.look_due(1001.0)


@pytest.mark.parametrize("text", ["", "{", '{"time": "x"}', "[]"])
def test_an_unreadable_cache_makes_a_look_due(tmp_path, monkeypatch, text):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    plugin.look_file().parent.mkdir(parents=True)
    plugin.look_file().write_text(text)
    assert plugin.look_due(1000.0)


def test_a_state_folder_of_an_unknown_user_doesnt_stop_the_command(stubs, term, monkeypatch):
    missing_both(stubs)
    monkeypatch.setenv("XDG_STATE_HOME", "~nosuchuser-zz")
    assert plugin.look_due()
    assert term("config", "path")[0] == 0
    assert plugin.look_due()


def test_the_cache_defaults_under_the_home_state_dir(home):
    assert plugin.look_file() == home / ".local" / "state" / "corral" / "plugin-look.json"


# --- the interactive CLI ---------------------------------------------------------


class Stdin:
    """A terminal's stdin that answers `answer`, and counts reads."""

    def __init__(self, answer: str = "") -> None:
        self.answer, self.reads = answer, 0

    def readline(self) -> str:
        self.reads += 1
        return self.answer

    def isatty(self) -> bool:
        return True


@pytest.fixture
def term(monkeypatch, tmp_path):
    """A terminal on stdin, stdout and stderr, a scratch state dir and config file."""
    monkeypatch.setattr(cli, "_is_terminal", lambda stream: True)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    cfg = tmp_path / "config.toml"
    cfg.write_text('# mine\nroot = "/tmp"\n')

    def run(*args: str, answer: str = "") -> tuple[int, int, Path]:
        stdin = Stdin(answer)
        monkeypatch.setattr("sys.stdin", stdin)
        code = cli.main([*args, "--config", str(cfg)])
        return code, stdin.reads, cfg

    return run


@pytest.fixture
def look(term, capsys):
    """A command at a terminal whose look is due, which asks nothing and works
    like any other; the lines corral said on its own."""

    def _look() -> list[str]:
        plugin.look_file().unlink(missing_ok=True)
        capsys.readouterr()
        assert term("config", "path")[:2] == (0, 0)
        return [ln for ln in capsys.readouterr().err.splitlines() if ln.startswith("corral:")]

    return _look


def missing_both(stubs) -> None:
    stubs.install("claude")
    stubs.install("codex")


def installed(stubs) -> None:
    missing_both(stubs)
    assert all(r.action == "installed" for r in plugin.install_all(["claude", "codex"]))


def from_github(stubs, **state) -> None:
    for name in ("claude", "codex"):
        stubs.install(name, **{"source": REPO, "ref": "v0.1.0", "plugin": "0.1.0"} | state)


def ran(stubs) -> tuple:
    """Everything the harnesses were asked, listings included."""
    return stubs.calls("claude"), stubs.calls("codex")


def test_an_interactive_command_asks_and_yes_installs(stubs, term, capsys):
    missing_both(stubs)
    code, reads, _ = term("config", "path", answer="y\n")
    assert (code, reads) == (0, 1)
    err = capsys.readouterr().err
    assert "Claude Code and Codex" in err
    assert "installed its plugin in Codex" in err
    assert plugin.status_of("claude").current
    assert plugin.status_of("codex").current


@pytest.mark.parametrize(("early", "late", "current"), [("y", "", False), ("n", "y", True)])
def test_only_an_answer_typed_after_the_question_counts(
    stubs, term, typing, tmp_path, early, late, current
):
    missing_both(stubs)
    typing(early, "Install it?", late)
    assert cli.main(["config", "path", "--config", str(tmp_path / "config.toml")]) == 0
    assert plugin.status_of("claude").current is current
    assert plugin.status_of("codex").current is current


def test_not_now_installs_nothing_and_asks_at_the_next_look(stubs, term, capsys):
    missing_both(stubs)
    assert term("config", "path", answer="n\n")[:2] == (0, 1)
    assert stubs.changes("claude") == stubs.changes("codex") == []
    plugin.look_file().unlink()  # the next look
    assert term("config", "path", answer="n\n")[:2] == (0, 1)


def test_dont_ask_again_saves_the_setting_and_never_looks_again(stubs, term):
    missing_both(stubs)
    code, reads, cfg = term("config", "path", answer="d\n")
    assert (code, reads) == (0, 1)
    assert stubs.changes("claude") == []
    assert config.load_file(cfg).plugin_install is False
    assert cfg.read_text().startswith("# mine\n")
    plugin.look_file().unlink()
    before = len(stubs.calls("claude"))
    assert term("config", "path", answer="y\n")[:2] == (0, 0)
    assert len(stubs.calls("claude")) == before


def test_a_github_install_moves_over_with_one_line_each(stubs, look):
    from_github(stubs)
    said = look()
    assert len(said) == 2
    for name, title, line in zip(("claude", "codex"), ("Claude Code", "Codex"), said, strict=True):
        assert title in line
        assert REPO in line
        assert plugin.status_of(name).current
        assert stubs.reads(name) == text(plugin.SHIPPED)
    assert look() == []


def test_changed_files_at_the_same_version_reach_both(stubs, look, tmp_path, monkeypatch):
    mine = own_files(tmp_path, monkeypatch)
    installed(stubs)
    (mine / SKILL).write_text("new text")
    assert [("updated" in line) for line in look()] == [True, True]
    assert stubs.reads("claude")[SKILL] == stubs.reads("codex")[SKILL] == "new text"
    assert look() == []


def test_a_disabled_plugin_stays_disabled(stubs, look, tmp_path, monkeypatch):
    mine = own_files(tmp_path, monkeypatch)
    from_github(stubs, enabled=False)
    assert len(look()) == 1  # Claude Code's
    claude = plugin.status_of("claude")
    assert (claude.enabled, claude.current) == (False, True)
    (mine / SKILL).write_text("new text")
    assert len(look()) == 1
    assert plugin.status_of("claude").enabled is False
    assert stubs.reads("claude")[SKILL] == "new text"
    assert stubs.changes("codex") == []


@pytest.mark.parametrize("version", ["0.1.0", __version__], ids=["older", "same-version"])
@pytest.mark.parametrize(
    ("name", "step"),
    [
        ("claude", "add"),
        ("claude", "update"),
        ("codex", "remove"),
        ("codex", "add"),
        ("codex", "install"),
    ],
)
def test_a_failed_move_is_one_line_and_finished_at_the_next_look(stubs, look, name, step, version):
    stubs.install(name, source=REPO, plugin=version, fail=(step,))
    (line,) = look()
    assert "couldn't update its plugin" in line
    stubs.set(name, fail=[])
    look()  # and it asks nothing: the plugin was there
    assert plugin.status_of(name).current
    assert stubs.reads(name) == text(plugin.SHIPPED)
    assert look() == []


def test_a_failed_refresh_is_tried_again(stubs, look, tmp_path, monkeypatch):
    mine = own_files(tmp_path, monkeypatch)
    installed(stubs)
    (mine / SKILL).write_text("new text")
    stubs.set("codex", fail=["install"])
    assert len(look()) == 2
    stubs.set("codex", fail=[])
    (line,) = look()
    assert "updated its plugin in Codex" in line
    assert stubs.reads("codex")[SKILL] == "new text"


def test_a_missing_folder_is_back_before_codex_is_read(stubs, look):
    installed(stubs)
    shutil.rmtree(plugin.folder())
    assert look() == []
    assert plugin.status_of("codex").current
    assert stubs.reads("claude") == text(plugin.SHIPPED)


def test_no_folder_before_a_yes(stubs, term):
    missing_both(stubs)
    assert term("config", "path", answer="n\n")[1] == 1
    assert not plugin.folder().exists()


# --- two corrals ------------------------------------------------------------------


@pytest.fixture
def second(stubs, term, tmp_path, monkeypatch):
    """The plugin installed by one corral, and now another one runs, with other
    files; its result is what the first is called."""
    first = run_as(tmp_path, monkeypatch, "first")
    installed(stubs)
    mine = own_files(tmp_path, monkeypatch)
    (mine / SKILL).write_text("the second's")
    run_as(tmp_path, monkeypatch, "second")
    return first


@pytest.mark.parametrize("state", ["stale", "from-github", "missing", "no-folder"])
def test_another_corrals_plugin_is_left_alone(stubs, second, look, state):
    if state == "from-github":
        from_github(stubs)
    elif state == "missing":
        missing_both(stubs)
    elif state == "no-folder":
        shutil.rmtree(plugin.folder())
    before = ran(stubs)
    assert look() == []
    assert ran(stubs) == before  # not even read
    assert plugin.folder().exists() is (state != "no-folder")
    assert not plugin.look_file().exists()  # the first one's next look isn't put off


@pytest.mark.parametrize("state", ["stale", "no-folder"])
def test_the_next_corral_keeps_it_up_once_the_first_is_gone(stubs, second, look, state):
    second.unlink()
    if state == "no-folder":
        shutil.rmtree(plugin.folder())
    look()
    assert stubs.reads("claude")[SKILL] == stubs.reads("codex")[SKILL] == "the second's"
    second.touch()  # back, and no longer the one that keeps it
    assert look() == []


def test_a_corral_on_path_by_another_name_is_the_same_one(stubs, term, look, tmp_path, monkeypatch):
    first = run_as(tmp_path, monkeypatch, "first")
    installed(stubs)
    (own_files(tmp_path, monkeypatch) / SKILL).write_text("new text")
    link = tmp_path / "bin" / "corral"
    link.parent.mkdir()
    link.symlink_to(first)
    monkeypatch.setattr(sys, "argv", [str(link)])
    assert len(look()) == 2


@pytest.mark.parametrize("route", ["brewed", "uv", "pipx"])
@pytest.mark.parametrize("recorded", ["command", "module", "safe-module"])
def test_an_install_is_one_corral_however_it_was_started(
    machine, request, monkeypatch, tmp_path, route, recorded
):
    at = request.getfixturevalue(route)
    command = tmp_path / "on-path" / "corral"
    command.parent.mkdir()
    command.symlink_to(at.detect().ask[0])
    at.python.parent.mkdir(exist_ok=True)
    at.python.symlink_to(sys.executable)
    monkeypatch.setattr(sys, "executable", str(at.python))
    was = {
        "command": [str(command)],
        "module": [str(at.python), "-m", "corral"],
        "safe-module": [str(at.python), "-P", "-m", "corral"],
    }[recorded]
    monkeypatch.setattr(sys, "argv", ["/x/corral/__main__.py"])
    assert sidebar.own_command(sys.argv[0]) == [at.detect().ask[0]]
    assert sidebar.is_this_corral(was)
    monkeypatch.setattr(sys, "argv", [str(command)])
    assert sidebar.is_this_corral(was)


def test_an_interpreter_on_record_is_its_environments_corral(tmp_path, monkeypatch):
    """What it links to doesn't count, nor another Python in the same folder."""

    def python(folder: str, name: str = "python", to: str = sys.executable) -> str:
        path = tmp_path / folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.symlink_to(to)
        return str(path)

    def ours(recorded: str) -> bool:
        return sidebar.is_this_corral([recorded, "-m", "corral"])

    monkeypatch.setattr(sys, "argv", ["/x/corral/__main__.py"])
    monkeypatch.setattr(sys, "executable", python("env/bin"))
    assert sidebar.own_command(sys.argv[0]) == [sys.executable, "-P", "-m", "corral"]
    assert ours(python("env/bin", "python3"))
    assert not ours(python("env/bin", "python9", "/bin/sh"))
    assert not ours(python("other/bin"))
    keg = "Cellar/corral-herdr/{}/libexec/bin"
    monkeypatch.setattr(sys, "executable", python(keg.format("0.21.0")))
    assert ours(python(keg.format("0.20.0"), to="/bin/sh"))  # the one before an upgrade


def test_a_record_by_the_interpreter_still_counts(stubs, term, look, tmp_path, monkeypatch):
    """As corral up to 0.20.0 wrote it when started as `python -m corral`."""
    mine = own_files(tmp_path, monkeypatch)
    run_as(tmp_path, monkeypatch, "first")
    installed(stubs)
    record = tmp_path / "state" / "corral" / "agent-plugin.json"
    data = json.loads(record.read_text())
    record.write_text(json.dumps(data | {"keeper": [sys.executable, "-m", "corral"]}))
    (mine / SKILL).write_text("new text")
    assert len(look()) == 2
    assert json.loads(record.read_text())["keeper"] == data["keeper"]


def test_what_another_corral_did_meanwhile_isnt_done_again(stubs, term, tmp_path, monkeypatch):
    run_as(tmp_path, monkeypatch, "second")
    from_github(stubs)
    stale = [d for d in plugin.decide() if d.action == plugin.MOVE]
    second = sys.argv
    run_as(tmp_path, monkeypatch, "first")
    assert all(r.ok for r in plugin.install_all())
    before = stubs.changes("claude"), stubs.changes("codex")
    monkeypatch.setattr(sys, "argv", second)
    assert [plugin.refresh(d) for d in stale] == [None, None]
    assert (stubs.changes("claude"), stubs.changes("codex")) == before


def test_a_late_yes_doesnt_replace_what_came_meanwhile(stubs, term, tmp_path):
    missing_both(stubs)
    offered = [d for d in plugin.decide() if d.action == plugin.OFFER]
    source = str(checkout(tmp_path))
    stubs.install("claude", source=source, plugin="0.1.0")
    claude, codex = plugin.install_offered(offered)
    assert (claude.action, codex.action) == ("failed", "installed")
    assert stubs.state("claude")["market"]["source"] == source


def test_an_unreadable_harness_is_one_line_and_the_command_runs(stubs, term, capsys):
    stubs.install("claude", fail=("list",))
    assert term("config", "path")[:2] == (0, 0)
    out = capsys.readouterr()
    assert "couldn't read Claude Code's plugins" in out.err
    assert out.out.strip().endswith("config.toml")


def test_a_second_run_within_24_hours_doesnt_look(stubs, term):
    missing_both(stubs)
    term("config", "path", answer="n\n")
    before = len(stubs.calls("claude"))
    assert term("config", "path", answer="y\n")[:2] == (0, 0)
    assert len(stubs.calls("claude")) == before


# Each with the fake terminal on, so only the one condition stops the look.
@pytest.mark.parametrize(
    "args",
    [("config", "path", "--json"), ("models", "--json")],
    ids=["config-json", "models-json"],
)
def test_json_never_looks(stubs, term, args):
    missing_both(stubs)
    assert term(*args, answer="y\n")[1] == 0
    assert stubs.calls("claude") == stubs.calls("codex") == []
    assert not plugin.look_file().exists()


@pytest.mark.parametrize("name", ["stdin", "stdout", "stderr"])
def test_a_redirected_run_never_looks(stubs, term, monkeypatch, name):
    from_github(stubs)
    monkeypatch.setattr(cli, "_is_terminal", lambda stream: stream is not getattr(sys, name))
    assert term("config", "path", answer="y\n")[1] == 0
    assert ran(stubs) == ([], [])
    assert not plugin.look_file().exists()


@pytest.mark.parametrize("args", [("plugin",), ("plugin", "install", "--dry-run")])
def test_the_plugin_commands_never_look(stubs, term, args):
    missing_both(stubs)
    assert term(*args, answer="y\n")[:2] == (0, 0)
    assert stubs.changes("claude") == []  # only the command's own listing
    assert not plugin.look_file().exists()


def test_off_never_looks(stubs, term, tmp_path):
    missing_both(stubs)
    cfg = tmp_path / "config.toml"
    cfg.write_text('root = "/tmp"\n[plugin]\ninstall = false\n')
    assert term("config", "path", answer="y\n")[1] == 0
    assert stubs.calls("claude") == stubs.calls("codex") == []
    assert not plugin.look_file().exists()
    assert not plugin.folder().exists()


def test_a_bare_corral_leaves_the_look_to_the_tui(stubs, term, monkeypatch):
    missing_both(stubs)
    opened = []
    monkeypatch.setattr(cli, "cmd_tui", lambda ctx: opened.append(ctx) or 0)
    assert term(answer="y\n")[:2] == (0, 0)
    assert len(opened) == 1
    assert stubs.calls("claude") == []


# --- Antigravity CLI (agy) automatic path ----------------------------------------


@pytest.mark.parametrize("enabled", [True, False], ids=["enabled", "disabled"])
def test_agy_refresh_on_changed_files_in_automatic_path(
    stubs, look, tmp_path, monkeypatch, enabled
):
    mine = own_files(tmp_path, monkeypatch)
    stubs.install("agy")
    assert plugin.install("agy").action == "installed"
    if not enabled:
        stubs.disable("agy")
    (mine / SKILL).write_text("new text")
    (line,) = look()
    assert "updated its plugin in Antigravity CLI" in line
    assert stubs.reads("agy")[SKILL] == "new text"
    st = plugin.status_of("agy")
    assert (st.current, st.enabled) == (True, enabled)
    assert look() == []


def test_agy_failed_refresh_keeps_ownership_and_succeeds_next_look(
    stubs, look, tmp_path, monkeypatch
):
    mine = own_files(tmp_path, monkeypatch)
    stubs.install("agy")
    assert plugin.install("agy").action == "installed"
    (mine / SKILL).write_text("new text")
    stubs.set("agy", fail=["install"])
    (line,) = look()
    assert "couldn't update its plugin in Antigravity CLI" in line
    # Ownership is still known despite the failed refresh.
    st = plugin.status_of("agy")
    assert (st.ours, st.current) == (True, False)
    stubs.set("agy", fail=[])
    (line,) = look()
    assert "updated its plugin in Antigravity CLI" in line
    assert stubs.reads("agy")[SKILL] == "new text"
    assert plugin.status_of("agy").current


@pytest.mark.parametrize("mode", ["first-install", "refresh"])
@pytest.mark.parametrize("fault", ["killed-after-install", "list-fails-after-install", "partial"])
def test_agy_interrupted_or_unconfirmed_install_recovers_on_next_look(
    stubs, look, tmp_path, monkeypatch, mode, fault
):
    mine = own_files(tmp_path, monkeypatch)
    stubs.install("agy")
    if mode == "refresh":
        assert plugin.install("agy").action == "installed"
    (mine / SKILL).write_text(f"{mode}-{fault}")

    real_failure = plugin._failure
    if fault == "killed-after-install":

        def kill_after_install(argv):
            why = real_failure(argv)
            if not why and argv[:3] == ["agy", "plugin", "install"]:
                raise SystemExit(1)
            return why

        monkeypatch.setattr(plugin, "_failure", kill_after_install)
        with pytest.raises(SystemExit):
            plugin.install("agy")
        monkeypatch.setattr(plugin, "_failure", real_failure)
    elif fault == "list-fails-after-install":

        def break_list_after_install(argv):
            why = real_failure(argv)
            if not why and argv[:3] == ["agy", "plugin", "install"]:
                stubs.set("agy", fail=["list"])
            return why

        monkeypatch.setattr(plugin, "_failure", break_list_after_install)
        assert plugin.install("agy").action == "failed"
        monkeypatch.setattr(plugin, "_failure", real_failure)
        stubs.set("agy", fail=[])
    else:
        stubs.set("agy", fail=["install-partial"])
        assert plugin.install("agy").action == "failed"
        stubs.set("agy", fail=[])

    # Next look brings the copy up to date; the look after finds it current.
    (line,) = look()
    assert "Antigravity CLI" in line
    assert stubs.reads("agy") == text(mine)
    assert plugin.status_of("agy").current
    assert look() == []


def test_agy_failed_explicit_install_over_hand_copy_leaves_it_alone(stubs, look):
    stubs.install("agy", source=None, plugin=__version__)
    stubs.set("agy", fail=["install"])
    assert plugin.install("agy").action == "failed"
    stubs.set("agy", fail=[])
    assert decisions()["agy"] == plugin.LOCAL
    assert look() == []


@pytest.mark.parametrize(
    "case", ["live-symlink", "dangling-symlink", "marketplace", "checkout-copy", "hand-copy"]
)
def test_agy_left_alone_cases_in_automatic_path(stubs, term, tmp_path, case):
    stubs.install("agy")
    if case == "live-symlink":
        target = checkout(tmp_path)
        stubs.agy_dir.parent.mkdir(parents=True, exist_ok=True)
        stubs.agy_dir.symlink_to(target)
    elif case == "dangling-symlink":
        stubs.agy_dir.parent.mkdir(parents=True, exist_ok=True)
        stubs.agy_dir.symlink_to(tmp_path / "gone")
    elif case == "marketplace":
        stubs.install("agy", source="some-market", plugin="0.1.0")
    elif case == "checkout-copy":
        # Installed via corral once, then reinstalled from a checkout with different files.
        assert plugin.install("agy").action == "installed"
        (stubs.agy_dir / SKILL).write_text("from checkout")
    elif case == "hand-copy":
        stubs.install("agy", source=None, plugin=__version__)

    before = stubs.changes("agy")
    assert decisions()["agy"] == plugin.LOCAL
    code, reads, _ = term("config", "path", answer="y\n")
    assert (code, reads) == (0, 0)  # neither offered nor refreshed
    assert stubs.changes("agy") == before


def test_agy_left_alone_when_another_corral_is_keeper(stubs, look, tmp_path, monkeypatch):
    first = run_as(tmp_path, monkeypatch, "first")
    stubs.install("agy")
    assert plugin.install("agy").action == "installed"
    mine = own_files(tmp_path, monkeypatch)
    (mine / SKILL).write_text("the second's")
    run_as(tmp_path, monkeypatch, "second")

    before = stubs.calls("agy")
    assert look() == []
    assert stubs.calls("agy") == before  # not even read

    # Once the first corral is gone, the second takes over and refreshes agy.
    first.unlink()
    (line,) = look()
    assert "updated its plugin in Antigravity CLI" in line
    assert stubs.reads("agy")[SKILL] == "the second's"
