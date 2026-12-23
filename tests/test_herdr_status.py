"""Bare `corral herdr` (DEC-42): what is connected, read with the real wrapper
from a stub `herdr`, and from herdr's config."""

import json
import os
import tomllib
from pathlib import Path

import pytest

from corral import cli, sidebar

MINE = {"plugin_id": sidebar.PLUGIN_ID, "enabled": True}
PRINTED = "\n".join(p.toml for p in sidebar.layout())
ENTRY = PRINTED.split("tab_bar_right = [\n")[1].split("\n]")[0]


@pytest.fixture
def stub(tmp_path, monkeypatch):
    """stub(version, plugins) puts a herdr on PATH that answers only `--version`
    and `plugin list`; with None for plugins, that fails."""
    folder = tmp_path / "bin"
    folder.mkdir()
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}/usr/bin:/bin")

    def _stub(version: str = "0.9.5", plugins: list | None = None) -> None:
        listed = json.dumps({"result": {"plugins": plugins}})
        answer = "exit 1" if plugins is None else f"echo '{listed}'"
        exe = folder / "herdr"
        exe.write_text(
            "#!/bin/sh\n"
            f'case "$*" in\n--version) echo "herdr {version}" ;;\n'
            f"'plugin list --json') {answer} ;;\n"
            f'*) echo "$*" >> "{tmp_path}/other"; exit 1 ;;\nesac\n'
        )
        exe.chmod(0o755)

    yield _stub
    assert not (tmp_path / "other").exists()  # it asked for nothing else


@pytest.fixture
def config_file(home) -> Path:
    f = home / ".config" / "herdr" / "config.toml"
    f.parent.mkdir(parents=True)
    return f


@pytest.fixture
def status(capsys):
    def _status() -> dict:
        capsys.readouterr()
        assert cli.main(["herdr", "--json"]) == 0
        return json.loads(capsys.readouterr().out)

    return _status


def states(out: dict) -> list[str]:
    assert [p["name"] for p in out["parts"]] == ["agents", "spaces", "tab_bar"]
    return [p["state"] for p in out["parts"]]


@pytest.mark.parametrize(
    ("plugins", "state"),
    [
        ([MINE], "linked"),
        ([{**MINE, "enabled": False}], "disabled"),
        ([{**MINE, "plugin_id": "other"}], "missing"),
        (None, "unknown"),
    ],
)
def test_the_plugins_state(stub, status, config_file, capsys, plugins, state):
    stub(plugins=plugins)
    config_file.write_text(PRINTED)
    out = status()
    assert (out["plugin"], out["connected"]) == (state, state == "linked")
    assert (out["herdr"], out["supported"], out["config"]) == ("0.9.5", True, str(config_file))
    assert states(out) == ["current"] * 3
    assert bool(out["error"]) is (state == "unknown")
    assert cli.main(["herdr"]) == 0
    text = capsys.readouterr().out
    assert state in text
    assert ("Not connected" in text) is (state != "linked")


@pytest.mark.parametrize(
    ("version", "ok"),
    [("0.9.4", False), ("0.10.0", True), ("1.0.0-preview.2", True), ("what?", False)],
)
def test_whether_herdr_is_recent_enough(stub, status, version, ok):
    stub(version, [])
    out = status()
    assert (out["herdr"], out["supported"]) == (None if version == "what?" else version, ok)


def test_without_herdr(monkeypatch, tmp_path, status, config_file):
    monkeypatch.setenv("PATH", str(tmp_path))
    config_file.write_text(PRINTED)
    out = status()
    assert (out["herdr"], out["supported"], out["plugin"]) == (None, False, "unknown")
    assert out["connected"] is False
    assert "not on PATH" in out["error"]
    assert states(out) == ["current"] * 3


REFORMATTED = "# mine\n" + PRINTED.replace("row_gap = 1", "row_gap=1  # a gap").replace("  ", " ")
OTHERS_TOO = f'[ui]\ntab_bar_right = [\n{{ type = "zoom" }},\n{ENTRY}\n]\n'


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("", ["missing"] * 3),
        ("[ui]\ntab_bar_right = []\n[ui.sidebar.agents]\n", ["missing"] * 3),
        (REFORMATTED, ["current"] * 3),
        (OTHERS_TOO, ["missing", "missing", "current"]),
        ('ui.tab_bar_right = [{ type = "zoom" }]', ["missing", "missing", "customized"]),
        ("ui.sidebar.agents.row_gap = 1", ["customized", "missing", "missing"]),
        (
            PRINTED.replace('["$corral_busy"],', '["$corral_busy", "$mine"],'),
            ["current", "customized", "current"],
        ),
        ("ui = 1", ["customized"] * 3),
        ("[ui", ["unknown"] * 3),
    ],
    ids=["empty", "blank", "reformatted", "others", "zoom", "gap", "edited", "odd", "broken"],
)
def test_each_parts_state(stub, status, config_file, text, want):
    stub(plugins=[MINE])
    config_file.write_text(text)
    out = status()
    assert states(out) == want
    assert bool(out["error"]) is ("unknown" in want)
    assert config_file.read_text() == text


def test_the_config_is_found_as_herdr_finds_it(stub, status, home, tmp_path, monkeypatch):
    stub(plugins=[])
    out = status()  # no file: herdr's defaults
    assert (states(out), out["error"]) == (["missing"] * 3, "")
    assert not (home / ".config").exists()

    real = tmp_path / "dotfiles.toml"
    real.write_text(PRINTED)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    link = tmp_path / "xdg" / "herdr" / "config.toml"
    link.parent.mkdir(parents=True)
    link.symlink_to(real)
    out = status()
    assert (states(out), out["config"]) == (["current"] * 3, str(link))

    monkeypatch.setenv("HERDR_CONFIG_PATH", str(tmp_path))  # a folder: can't be read
    out = status()
    assert (states(out), out["config"]) == (["unknown"] * 3, str(tmp_path))
    assert str(tmp_path) in out["error"]
    monkeypatch.setenv("HERDR_CONFIG_PATH", "~nosuchuser-zz/herdr.toml")
    out = status()
    assert (states(out), out["config"]) == (["unknown"] * 3, "")
    assert "unknown user" in out["error"]


def test_the_parts_are_what_is_printed():
    assert set(tomllib.loads(PRINTED)["ui"]) == {"sidebar", "tab_bar_right"}
