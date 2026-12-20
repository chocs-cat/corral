"""The automatic plugin path (DEC-33): the off switch in the config, what
corral does with each harness, and how often the CLI looks. Harnesses are
the stubs of tests/harness_stub.py, never the real ones."""

import json
import tomllib
from dataclasses import replace
from pathlib import Path

import pytest

from corral import __version__, cli, config, plugin
from tests.harness_stub import make

TAG = f"v{__version__}"
REPO = "chocs-cat/corral"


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


# --- the decision ---------------------------------------------------------------


def decisions() -> dict[str, str]:
    return {d.name: d.action for d in plugin.decide()}


def test_a_missing_harness_has_nothing_to_do_and_a_missing_plugin_is_offered(stubs):
    stubs.install("codex")
    assert decisions() == {"claude": plugin.MISSING, "codex": plugin.OFFER}


def test_a_plugin_removed_by_hand_is_offered_again(stubs):
    # The marketplace stays, pinned to the tag; the plugin is gone.
    stubs.install("claude", source=REPO, ref=TAG)
    stubs.install("codex", source=REPO, ref=TAG)
    assert decisions() == {"claude": plugin.OFFER, "codex": plugin.OFFER}


def test_current_is_left_alone(stubs):
    stubs.install("claude", source=REPO, ref=TAG, plugin=__version__)
    stubs.install("codex", source=REPO, ref=TAG, plugin=__version__)
    assert decisions() == {"claude": plugin.CURRENT, "codex": plugin.CURRENT}


def test_an_older_tag_is_re_pinned(stubs):
    stubs.install("claude", source=REPO, ref="v0.1.0", plugin="0.1.0")
    stubs.install("codex", source=REPO, ref="v0.1.0", plugin="0.1.0")
    assert decisions() == {"claude": plugin.REPIN, "codex": plugin.REPIN}


def test_an_unpinned_install_at_corrals_version_is_re_pinned_in_claude_code(stubs):
    # Codex doesn't report a ref, so its install is current by version.
    stubs.install("claude", source=REPO, plugin=__version__)
    stubs.install("codex", source=REPO, plugin=__version__)
    assert decisions() == {"claude": plugin.REPIN, "codex": plugin.CURRENT}


@pytest.mark.parametrize("installed", [None, "0.1.0"], ids=["no-plugin", "plugin"])
def test_a_local_path_marketplace_is_left_alone(stubs, tmp_path, installed):
    checkout = str(tmp_path / "corral")
    stubs.install("claude", source=checkout, plugin=installed)
    stubs.install("codex", source=checkout, plugin=installed)
    assert decisions() == {"claude": plugin.LOCAL, "codex": plugin.LOCAL}
    st = plugin.status_of("claude")
    assert (st.local, st.source) == (True, checkout)
    assert stubs.changes("claude") == stubs.changes("codex") == []


def test_unreadable_plugin_state_is_said(stubs):
    stubs.install("claude", fail=("list",))
    d = plugin.decide()[0]
    assert d.action == plugin.UNREADABLE
    assert "exited with status 1" in d.status.error


def test_re_pinning_brings_it_to_corrals_tag(stubs):
    stubs.install("claude", source=REPO, ref="v0.1.0", plugin="0.1.0")
    (d,) = [d for d in plugin.decide() if d.name == "claude"]
    res = plugin.repin(d)
    assert (res.action, res.before, res.after) == ("updated", "0.1.0", __version__)
    assert plugin.status_of("claude").current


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
    """A terminal on stdin and stdout, a scratch state dir and config file."""
    monkeypatch.setattr(cli, "_on_terminal", lambda: True)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    cfg = tmp_path / "config.toml"
    cfg.write_text('# mine\nroot = "/tmp"\n')

    def run(*args: str, answer: str = "") -> tuple[int, int, Path]:
        stdin = Stdin(answer)
        monkeypatch.setattr("sys.stdin", stdin)
        code = cli.main([*args, "--config", str(cfg)])
        return code, stdin.reads, cfg

    return run


def missing_both(stubs) -> None:
    stubs.install("claude")
    stubs.install("codex")


def test_an_interactive_command_asks_and_yes_installs(stubs, term, capsys):
    missing_both(stubs)
    code, reads, _ = term("config", "path", answer="y\n")
    assert (code, reads) == (0, 1)
    err = capsys.readouterr().err
    assert "Claude Code and Codex" in err
    assert "installed its plugin in Codex" in err
    assert plugin.status_of("claude").current
    assert plugin.status_of("codex").current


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


def test_a_version_mismatch_re_pins_without_a_question(stubs, term, capsys):
    stubs.install("claude", source=REPO, ref="v0.1.0", plugin="0.1.0")
    code, reads, _ = term("config", "path")
    assert (code, reads) == (0, 0)
    assert plugin.status_of("claude").current
    assert f"updated its plugin in Claude Code to {__version__}" in capsys.readouterr().err


def test_a_failed_re_pin_is_one_line_and_leaves_the_exit_code(stubs, term, capsys):
    stubs.install("claude", source=REPO, ref="v0.1.0", plugin="0.1.0", fail=("add",))
    assert term("config", "path")[:2] == (0, 0)
    lines = [ln for ln in capsys.readouterr().err.splitlines() if ln.startswith("corral:")]
    assert len(lines) == 1
    assert "couldn't update its plugin in Claude Code" in lines[0]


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


def test_a_piped_run_never_looks(stubs, term, monkeypatch):
    missing_both(stubs)
    monkeypatch.setattr(cli, "_on_terminal", lambda: False)
    assert term("config", "path", answer="y\n")[1] == 0
    assert stubs.calls("claude") == []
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


def test_a_bare_corral_leaves_the_look_to_the_tui(stubs, term, monkeypatch):
    missing_both(stubs)
    opened = []
    monkeypatch.setattr(cli, "cmd_tui", lambda ctx: opened.append(ctx) or 0)
    assert term(answer="y\n")[:2] == (0, 0)
    assert len(opened) == 1
    assert stubs.calls("claude") == []
