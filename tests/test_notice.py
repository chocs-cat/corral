"""The daily look for corral's releases, the line after a command and the
setting that turns them off (DEC-43)."""

from __future__ import annotations

import dataclasses
import json
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

import corral
from corral import __version__, cli, config, notice, selfupgrade
from tests import install_layouts as layouts
from tests.install_layouts import LIB, NEW, real_python

REAL_START = notice.start_look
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
    monkeypatch.setattr(notice.time, "time", lambda: at[0])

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
    notice.keep(uv.detect(), NEW)
    code, out, err = term()
    assert (code, out) == quiet[:2]
    assert err.count("\n") == 1
    assert all(word in err for word in (NEW, __version__, "`corral upgrade`"))
    assert term()[2] == ""
    now(DAY + 1)
    assert NEW in term()[2]


def test_the_exit_code_stays_the_commands(term, uv):
    notice.keep(uv.detect(), NEW)
    code, _, err = term("config", "init")
    assert code == cli.EXIT_FAILED
    assert NEW in err


@pytest.mark.parametrize("latest", [__version__, "0.1.0", "99.1.0rc1", "\x1b[31m99", "9" * 5000])
def test_nothing_newer_was_found(term, uv, latest):
    notice.keep(uv.detect(), latest)
    assert term()[2] == ""


@pytest.mark.parametrize("how", ["stdin", "stdout", "stderr", "--json", "off"])
def test_silence(term, uv, looks, tmp_path, how):
    notice.keep(uv.detect(), NEW)
    notice._write(uv.detect(), notice.LOOKED, "0")
    if how == "off":
        switch_off(tmp_path)
    argv = ["config", "path", "--json"] if how == "--json" else ["config", "path"]
    assert term(*argv, redirected=how)[::2] == (0, "")
    assert looks == []


def test_an_editable_install_never_looks(term, looks):
    """What the tests themselves run on."""
    assert selfupgrade.detect().via is None
    assert term()[::2] == (0, "")
    assert looks == []


@pytest.mark.parametrize("argv", [("upgrade", "--dry-run"), ("herdr", "print")])
def test_commands_that_leave_it_alone(term, uv, looks, argv):
    notice.keep(uv.detect(), NEW)
    notice._write(uv.detect(), notice.LOOKED, "0")
    assert "is out" not in term(*argv)[2]
    assert looks == []


def test_corral_upgrade_keeps_what_it_finds_even_when_off(term, uv, looks, tmp_path):
    switch_off(tmp_path)
    term("upgrade", "--dry-run")
    assert notice.news(uv.detect()) == NEW
    (tmp_path / "config.toml").write_text('root = "/tmp"\n[plugin]\ninstall = false\n')
    assert NEW in term()[2]
    assert looks == []  # it was the day's look


def test_a_failed_look_keeps_what_was_found(uv, use):
    notice.keep(uv.detect(), NEW)
    use(uv, None)
    notice.look()
    assert notice.news(uv.detect()) == NEW


def test_each_install_has_its_own(machine, uv, looks):
    notice.keep(uv.detect(), NEW)
    brewed = layouts.homebrew(machine.top).detect()
    assert notice.news(brewed) is None
    assert notice.look_if_due(brewed) is None
    assert len(looks) == 1


def test_an_upgraded_homebrew_install_is_the_same_one(machine):
    old = layouts.homebrew(machine.top)
    new = dataclasses.replace(old, prefix=machine.top / "Cellar/corral-herdr/0.18.0/libexec")
    notice.keep(old.detect(), NEW)
    assert notice.news(new.detect()) == NEW


@pytest.mark.parametrize("broken", ["damaged", "a folder", "unwritable"])
def test_files_it_cant_use(term, uv, looks, home, broken):
    install = uv.detect()
    notice.keep(install, NEW)
    files = [notice._folder(install) / n for n in ("latest", "looked", "said")]
    state = home / ".local/state"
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


# --- the process that looks ---------------------------------------------------------


def test_a_command_doesnt_wait_for_its_look(term, uv, machine, monkeypatch):
    gate = machine.top / "gate"
    os.mkfifo(gate)
    machine.script(machine.top / "python", f'read _ < "{gate}"')
    monkeypatch.setattr(sys, "executable", str(machine.top / "python"))
    started = []
    monkeypatch.setattr(notice, "start_look", lambda: started.append(REAL_START()))
    try:
        assert term()[::2] == (0, "")
        assert started[0].poll() is None
    finally:
        with gate.open("w") as f:
            f.write("go\n")
        started[0].wait(10)


def test_the_look_runs_nothing_from_the_users_folder(machine, project, monkeypatch):
    """The real process, of a corral installed with uv, started from a cloned
    project. Its state directory is relative, as a user may set it."""
    at = layouts.uv_tool(machine.top, lib=LIB)
    shutil.rmtree(at.package)
    shutil.copytree(Path(corral.__file__).parent, at.package)
    real_python(at)
    dependencies = Path(pytest.__file__).parent.parent
    (at.package.parent / "dependencies.pth").write_text(f"{dependencies}\n")
    pypi = machine.top / "pypi.json"
    pypi.write_text(json.dumps({"releases": {NEW: [{}]}}))
    code = at.package / "selfupgrade.py"
    code.write_text(
        code.read_text().replace("https://pypi.org/pypi/{PACKAGE}/json", f"file://{pypi}")
    )
    trace = machine.top / "trace"
    for planted in ("corral", "json"):
        (project / f"{planted}.py").write_text(f"open({str(trace)!r}, 'w')\n")
    monkeypatch.setenv("PYTHONPATH", ".")
    monkeypatch.setenv("XDG_STATE_HOME", "state")
    monkeypatch.setattr(sys, "executable", str(at.python))
    process = REAL_START()
    assert isinstance(process, subprocess.Popen)
    assert process.wait(30) == 0
    assert notice.news(at.detect()) == NEW
    assert (project / "state/corral/releases").is_dir()
    assert not trace.exists()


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
