"""The automatic plugin path (DEC-33): the off switch in the config, what
corral does with each harness, and how often the CLI looks. Harnesses are
the stubs of tests/harness_stub.py, never the real ones."""

import json
import tomllib
from dataclasses import replace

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
