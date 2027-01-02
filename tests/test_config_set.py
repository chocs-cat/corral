"""`corral config get` and `config set`: single settings, checked and saved as the
settings screen does (DEC-56), over a scratch config file."""

import json
from pathlib import Path

import pytest

from corral import cli, config, ops


@pytest.fixture
def conf(run, root, tmp_path, monkeypatch) -> Path:
    """The config file `run` uses, with no root override."""
    f = tmp_path / "config.toml"
    f.write_text(f'# mine\nroot = "{root}"\nscan_depth = 3  # deep enough\nunknown = 1\n')
    monkeypatch.setenv("CORRAL_CONFIG", str(f))
    monkeypatch.delenv("CORRAL_ROOT")
    return f


def test_set_changes_one_value_and_keeps_the_rest(run, conf, capsys):
    before = conf.read_text()
    assert run("config", "set", "scan_depth", "5", "--json") == 0
    assert json.loads(capsys.readouterr().out) == {
        "key": "scan_depth",
        "value": 5,
        "file": str(conf),
        "override": None,
        "before": 3,
        "action": "changed",
    }
    assert conf.read_text() == before.replace("scan_depth = 3", "scan_depth = 5")
    assert run("config", "get", "scan_depth") == 0
    assert capsys.readouterr().out == "5\n"

    after = conf.read_bytes()
    assert run("config", "set", "scan_depth", "5", "--json") == 0
    assert json.loads(capsys.readouterr().out)["action"] == "unchanged"
    assert conf.read_bytes() == after


NEW = {
    "scan_depth": ("0", 0),
    "nested_folders": ("true", True),
    "orchestrator_tab": ("", ""),
    "refresh_seconds": ("0.5", 0.5),
    "agent_timeout_ms": ("300000", 300000),
    "shell_timeout_ms": ("1000", 1000),
    "utility.enabled": ("false", False),
    "control_center.prefix": ("★", "★"),
    "control_center.name": ("", ""),
    "harnesses.claude.command": ("claude update", "claude update"),
    "harnesses.codex.command": ("codex update", "codex update"),
    "harnesses.agy.command": ("agy update", "agy update"),
    "plugin.install": ("false", False),
    "herdr.offer": ("false", False),
    "upgrade.check": ("false", False),
    "tui.theme": ("light", "light"),
    "crew.finished": ("keep", "keep"),
    "crew.group": ("false", False),
    "crew.pr_toasts": ("true", True),
}


def test_every_key_is_saved_as_its_own_setting(run, conf, root, capsys):
    for key, (text, value) in NEW.items():
        assert run("config", "set", key, text) == 0
        capsys.readouterr()
        assert run("config", "get", key, "--json") == 0
        got = json.loads(capsys.readouterr().out)
        assert (got["key"], got["value"]) == (key, value)
    assert run("config", "set", "root", str(root / "shop")) == 0
    assert set(NEW) | {"root"} == set(ops.SETTINGS)
    cfg = config.load_file(conf)
    assert cfg.root == root / "shop"
    assert {k: ops.get_setting(k, conf).value for k in NEW} == {k: v for k, (_, v) in NEW.items()}
    assert config.to_data(cfg)["favorites"] == []


@pytest.mark.parametrize(
    ("key", "value", "says"),
    [
        ("scan_depth", "11", "use 0 to 10"),
        ("scan_depth", "-1", "use 0 to 10"),
        ("scan_depth", "2.5", "whole number"),
        ("refresh_seconds", "nan", "use 0.5 to 3600"),
        ("agent_timeout_ms", "999", "use 1000 to 300000"),
        ("nested_folders", "yes", "true or false"),
        ("crew.finished", "stop", "close or keep"),
        ("tui.theme", "nord", "dark or light"),
        ("orchestrator_tab", "Opus•high", "orchestrator_tab"),
        ("orchestrator_tab", "a\nb", "one line"),
        ("harnesses.claude.command", "claude 'update", "No closing quotation"),
        ("root", "", "enter a folder"),
        ("root", "/no/such/folder", "is not a folder"),
        ("root", "~nosuchuser-zz", "no such user"),
        ("nope", "1", "unknown setting"),
        ("crew", "keep", "crew.finished"),
        ("favorites", "~/x", "corral favorite"),
        ("models", "x", "Models tab"),
        ("models[0].key", "x", "Models tab"),
        ("utility.panes", "x", "Utility tab"),
        ("utility.top", "htop", "Utility tab"),
        ("control_center.tabs", "x", "Control Center tab"),
        ("control_center", "x", "control_center.prefix"),
        ("control_center.prefix", " ", "can't be blank"),
    ],
)
def test_a_refused_change_says_why_and_writes_nothing(run, conf, capsys, key, value, says):
    before = conf.read_bytes()
    assert run("config", "set", key, value) == cli.EXIT_USAGE
    out = capsys.readouterr()
    assert says in out.err
    assert out.out == ""
    assert conf.read_bytes() == before


def test_a_list_or_unknown_key_cant_be_read_either(run, conf, capsys):
    assert run("config", "get", "default_agents") == cli.EXIT_USAGE
    assert "Agents tab" in capsys.readouterr().err
    assert run("config", "get", "nope") == cli.EXIT_USAGE


def test_a_root_override_never_reaches_the_file(run, conf, root, capsys, monkeypatch):
    other = root / "shop"
    assert run("config", "set", "scan_depth", "4", "--root", str(other)) == 0
    monkeypatch.setenv("CORRAL_ROOT", str(other))
    assert run("config", "set", "nested_folders", "true") == 0
    assert config.load_file(conf).root == root
    capsys.readouterr()
    assert run("config", "get", "root", "--json") == 0
    got = json.loads(capsys.readouterr().out)
    assert (got["value"], got["override"]) == (str(root), str(other))
    assert run("config", "set", "root", str(root / "courses")) == 0
    assert str(other) in capsys.readouterr().err
    assert config.load_file(conf).root == root / "courses"


def test_a_relative_root_is_saved_whole(run, conf, root, monkeypatch):
    monkeypatch.chdir(root)
    assert run("config", "set", "root", "shop") == 0
    assert config.load_file(conf).root == root / "shop"


def test_without_a_file_get_prints_the_default_and_set_makes_one(
    run, root, tmp_path, monkeypatch, capsys
):
    f = tmp_path / "new" / "config.toml"
    monkeypatch.delenv("CORRAL_ROOT")
    assert run("config", "get", "crew.group", "--config", str(f), "--json") == 0
    got = json.loads(capsys.readouterr().out)
    assert (got["value"], got["file"]) == (True, None)
    assert not f.exists()
    assert run("config", "set", "root", str(root), "--config", str(f)) == 0
    assert "# corral configuration" in f.read_text()
    assert config.load_file(f).root == root


def test_a_file_that_doesnt_load_is_left_alone(run, conf, capsys):
    conf.write_text("scan_depth = [\n")
    assert run("config", "set", "scan_depth", "4") == cli.EXIT_USAGE
    assert conf.read_text() == "scan_depth = [\n"


def test_herdrs_sidebar_follows_a_setting_it_shows(run, conf, monkeypatch):
    synced = []
    monkeypatch.setattr(ops, "herdr_sync", lambda h, path: synced.append(path))
    assert run("config", "set", "scan_depth", "4") == 0
    assert synced == []
    assert run("config", "set", "crew.group", "false") == 0
    assert run("config", "set", "crew.group", "false") == 0  # unchanged
    assert synced == [conf]


@pytest.mark.parametrize("argv", [("--force", "init"), ("init", "--force")])
def test_init_overwrites_with_force_on_either_side(run, conf, argv):
    before = conf.read_text()
    assert run("config", "init") == cli.EXIT_FAILED
    assert conf.read_text() == before
    assert run("config", *argv) == 0
    assert "# corral configuration" in conf.read_text()


@pytest.mark.parametrize(
    ("key", "value", "looks"),
    [
        ("plugin.install", "false", ["herdr", "release"]),
        ("herdr.offer", "false", ["plugin", "release"]),
        ("upgrade.check", "false", ["plugin", "herdr"]),
        ("scan_depth", "4", ["plugin", "herdr", "release"]),
    ],
)
def test_turning_an_offer_off_skips_it_in_that_run(run, conf, monkeypatch, key, value, looks):
    ran = []
    monkeypatch.setattr(cli, "_may_offer", lambda ctx: True)
    monkeypatch.setattr(cli.plugin, "look_due", lambda what="plugin": True)
    monkeypatch.setattr(cli, "_plugin_look", lambda ctx: ran.append("plugin"))
    monkeypatch.setattr(cli, "_herdr_look", lambda ctx: ran.append("herdr"))
    monkeypatch.setattr(cli, "_release_note", lambda ctx: ran.append("release"))
    assert run("config", "set", key, value) == 0
    assert ran == looks
