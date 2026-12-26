"""The daily look for corral's releases, the line after a command and the
setting that turns them off (DEC-43)."""

from __future__ import annotations

import dataclasses
import json
import os
import shutil
import subprocess
import sys
import time
import tomllib
from pathlib import Path

import pytest
from catkit_py import notice

from corral import __version__, cli, config, releases
from tests.install_layouts import NEW

DAY = 24 * 3600


@pytest.fixture
def term(capfd, monkeypatch, tmp_path):
    """Runs a command as on a terminal, but for the streams named; returns its
    exit code and what it said on stderr."""
    monkeypatch.setenv("CORRAL_CONFIG", str(tmp_path / "config.toml"))
    (tmp_path / "config.toml").write_text(
        'root = "/tmp"\n[plugin]\ninstall = false\n[herdr]\noffer = false\n'
    )

    def _term(*argv: str, redirected: str = "") -> tuple[int, str, str]:
        monkeypatch.setattr(
            cli, "_is_terminal", lambda s: s is not getattr(sys, redirected or "none", 0)
        )
        code = cli.main(list(argv or ["config", "path"]))
        return code, *capfd.readouterr()

    return _term


@pytest.fixture
def now(monkeypatch):
    """Sets the clock."""
    at = [1_000_000.0]
    monkeypatch.setattr(time, "time", lambda: at[0])

    def later(seconds: float) -> None:
        at[0] += seconds

    return later


def switch_off(tmp_path: Path) -> None:
    with (tmp_path / "config.toml").open("a") as f:
        f.write("[upgrade]\ncheck = false\n")


# --- the command line -------------------------------------------------------------


def test_a_command_starts_one_look_a_day_and_says_nothing(term, uv, looks, now):
    assert term()[::2] == (0, "")
    assert term()[::2] == (0, "")
    assert len(looks) == 1
    now(DAY + 1)
    term()
    assert len(looks) == 2


def test_the_line_comes_once_a_day(term, uv, now):
    quiet = term()
    releases.notices().keep(uv.detect(), NEW)
    code, out, err = term()
    assert (code, out) == quiet[:2]
    assert err.count("\n") == 1
    assert all(word in err for word in (NEW, __version__, "`corral upgrade`"))
    assert term()[2] == ""
    now(DAY + 1)
    assert NEW in term()[2]


def test_the_exit_code_stays_the_commands(term, uv):
    releases.notices().keep(uv.detect(), NEW)
    code, _, err = term("config", "init")
    assert code == cli.EXIT_FAILED
    assert NEW in err


@pytest.mark.parametrize("latest", [__version__, "0.1.0", "99.1.0rc1", "\x1b[31m99", "9" * 5000])
def test_nothing_newer_was_found(term, uv, latest):
    releases.notices().keep(uv.detect(), latest)
    assert term()[2] == ""


@pytest.mark.parametrize("how", ["stdin", "stdout", "stderr", "--json", "off"])
def test_silence(term, uv, looks, now, tmp_path, how):
    releases.notices().keep(uv.detect(), NEW)
    now(DAY + 1)
    if how == "off":
        switch_off(tmp_path)
    argv = ["config", "path", "--json"] if how == "--json" else ["config", "path"]
    assert term(*argv, redirected=how)[::2] == (0, "")
    assert looks == []


def test_an_editable_install_never_looks(term, looks):
    """What the tests themselves run on."""
    assert releases.detect().via is None
    assert term()[::2] == (0, "")
    assert looks == []


@pytest.mark.parametrize("argv", [("upgrade", "--dry-run"), ("herdr", "print")])
def test_commands_that_leave_it_alone(term, uv, looks, now, argv):
    releases.notices().keep(uv.detect(), NEW)
    now(DAY + 1)
    assert "is out" not in term(*argv)[2]
    assert looks == []


def test_corral_upgrade_keeps_what_it_finds_even_when_off(term, uv, looks, tmp_path):
    switch_off(tmp_path)
    term("upgrade", "--dry-run")
    assert releases.notices().news(uv.detect()) == NEW
    (tmp_path / "config.toml").write_text('root = "/tmp"\n[plugin]\ninstall = false\n')
    assert NEW in term()[2]
    assert looks == []  # it was the day's look


@pytest.mark.parametrize("broken", ["damaged", "a folder", "unwritable"])
def test_files_it_cant_use(term, uv, looks, home, broken):
    install = uv.detect()
    releases.notices().keep(install, NEW)
    state = home / ".local/state"
    [kept] = (state / "corral/releases").iterdir()
    files = [kept / n for n in ("latest", "looked", "said")]
    if broken == "unwritable":
        shutil.rmtree(state)
        state.write_text("")
    for f in files:
        if broken == "damaged":
            f.write_bytes(b"\xff\x00nan")
        elif broken == "a folder":
            f.unlink(missing_ok=True)
            f.mkdir()
    for _ in range(2):
        assert term()[::2] == (0, "")
    # What it can't note, it doesn't do: it would come back at every command.
    assert len(looks) == (1 if broken == "damaged" else 0)


def test_a_relative_state_folder_is_in_the_users(term, uv, looks, project, monkeypatch):
    """The process that looks runs elsewhere, so it is told the whole path."""
    monkeypatch.setenv("XDG_STATE_HOME", "state")
    assert term()[::2] == (0, "")
    assert len(looks) == 1
    assert str(project.resolve() / "state/corral") in looks[0][-1]
    releases.notices().keep(uv.detect(), NEW)
    assert NEW in term()[2]
    assert (project / "state/corral/releases").is_dir()


def test_without_a_state_folder_there_is_no_news(term, uv, looks, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", "~no-such-user/state")
    releases.notices().keep(uv.detect(), NEW)
    assert term()[::2] == (0, "")
    assert looks == []
    assert cli.main(["upgrade", "--dry-run"]) == cli.EXIT_OK


# --- the process that looks ---------------------------------------------------------


def test_a_command_doesnt_wait_for_its_look(term, uv, machine, monkeypatch):
    gate = machine.top / "gate"
    os.mkfifo(gate)
    machine.script(machine.top / "python", f'read _ < "{gate}"')
    monkeypatch.setattr(sys, "executable", str(machine.top / "python"))
    started = []

    def popen(*args, **kw):
        started.append(subprocess.Popen(*args, **kw))
        return started[0]

    monkeypatch.setattr(notice.subprocess, "Popen", popen)
    try:
        assert term()[::2] == (0, "")
        assert started[0].poll() is None
    finally:
        with gate.open("w") as f:
            f.write("go\n")
        started[0].wait(10)


# --- the setting ------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        None,
        '# mine\nroot = "/tmp"\n\n[utility]\nenabled = true\n',
        '# mine\nroot = "/tmp"\nupgrade = { check = true } # kept\n\n[utility]\nenabled = true\n',
        '# mine\nroot = "/tmp"\nupgrade.check = true # kept\nscan_depth = 2\n',
    ],
    ids=["new", "absent", "inline", "dotted"],
)
def test_the_setting_saves_and_reloads_keeping_comments(tmp_path, text):
    p = tmp_path / "c.toml"
    if text:
        p.write_text(text)
    cfg = config.load_file(p) if text else config.Config()
    assert cfg.upgrade_check is True
    for on in (False, True):
        config.save(dataclasses.replace(cfg, upgrade_check=on), p)
        cfg = config.load_file(p)
        assert cfg.upgrade_check is on
        assert p.read_text().startswith("# mine\n" if text else "# corral configuration")
        assert ("# kept" in p.read_text()) == ("kept" in (text or ""))


@pytest.mark.parametrize("text", ["upgrade = 1", "upgrade = { check = 1 }", "upgrade.chek = true"])
def test_a_bad_setting_is_a_config_error(tmp_path, text):
    p = tmp_path / "c.toml"
    p.write_text(text)
    with pytest.raises(config.ConfigError, match="upgrade"):
        config.load_file(p)


def test_config_show_and_the_default_file_have_it(term, tmp_path, capfd):
    switch_off(tmp_path)
    assert json.loads(term("config", "show")[1])["upgrade"] == {"check": False}
    assert "# [upgrade]\n# check = false\n" in config.DEFAULT_TOML
    assert "upgrade" not in tomllib.loads(config.DEFAULT_TOML)
