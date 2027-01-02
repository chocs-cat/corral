"""`corral upgrade` with stub installers on PATH, which change what the
installed corral says its version is (DEC-43)."""

from __future__ import annotations

import dataclasses
import json
import os
import shutil
import subprocess
import sys
import termios
import time
from pathlib import Path

import pytest
from catkit_py import selfupgrade

import corral
from corral import __version__, cli, releases
from corral.harnesses import _fetch_json
from tests import install_layouts as layouts
from tests.install_layouts import LIB, NEW, ROUTES, real_python


def upgrade_json(capfd, *flags: str) -> tuple[int, dict, str]:
    code = cli.main(["upgrade", "--json", *flags])
    out = capfd.readouterr()
    return code, json.loads(out.out), out.err


def test_uv(machine, uv, capfd):
    code, result, err = upgrade_json(capfd)
    assert code == cli.EXIT_OK
    assert result == {
        "action": "upgraded",
        "commands": [["uv", "tool", "upgrade", "corral-herdr"]],
        "before": __version__,
        "after": NEW,
        "latest": NEW,
        "via": "uv",
        "error": "",
    }
    assert "installer output" in err  # stdout is only the result's
    assert machine.runs == ["uv tool upgrade corral-herdr"]


def test_for_people(machine, uv, capfd):
    assert cli.main(["upgrade"]) == cli.EXIT_OK
    out = capfd.readouterr().out
    assert "installer output" in out
    assert f"{__version__} → {NEW}" in out


def test_the_installer_gets_the_terminals_stdin(machine, uv, capfd):
    """So it can ask for a password or a yes."""
    machine.installer(machine.bin / "uv", f'read typed; echo "$typed" > "{machine.top}/version"')
    (machine.top / "typed").write_text(NEW + "\n")
    saved = os.dup(0)
    try:
        with (machine.top / "typed").open() as f:
            os.dup2(f.fileno(), 0)
        code, result, _ = upgrade_json(capfd)
    finally:
        os.dup2(saved, 0)
        os.close(saved)
    assert (code, result["after"]) == (cli.EXIT_OK, NEW)


FISH = shutil.which("fish")
UPDATE, UPGRADE = "brew update", "brew upgrade chocs-cat/tap/corral-herdr"


def test_homebrew_refreshes_the_tap_first(machine, brewed, capfd):
    code, result, _ = upgrade_json(capfd)
    assert (code, result["action"], result["via"]) == (cli.EXIT_OK, "upgraded", "homebrew")
    assert result["commands"] == [UPDATE.split(), UPGRADE.split()]
    assert machine.runs == [UPDATE, UPGRADE]


def test_homebrew_doesnt_upgrade_when_the_refresh_fails(machine, brewed, capfd):
    machine.installer(machine.bin / "brew", machine.sets_new, code=1)
    machine.says(__version__)
    code, result, _ = upgrade_json(capfd)
    assert (code, result["action"]) == (cli.EXIT_FAILED, "failed")
    assert f"{UPDATE} exited with status 1" in result["error"]
    assert machine.runs == [UPDATE]


def test_pipx(machine, pipx, capfd):
    code, result, _ = upgrade_json(capfd)
    assert (code, result["action"], result["via"]) == (cli.EXIT_OK, "upgraded", "pipx")
    assert machine.runs == ["pipx upgrade corral-herdr"]


def test_pip(machine, pip, capfd):
    code, result, _ = upgrade_json(capfd)
    assert (code, result["action"], result["via"]) == (cli.EXIT_OK, "upgraded", "pip")
    assert result["commands"] == [
        [str(pip.python), "-P", "-m", "pip", "install", "--upgrade", "--no-user", "corral-herdr"]
    ]


@pytest.mark.parametrize("route", ROUTES)
def test_no_installer_runs_in_the_users_folder(machine, project, capfd, request, route):
    request.getfixturevalue(route)
    assert upgrade_json(capfd)[1]["action"] == "upgraded"
    assert len(machine.folders) == len(machine.runs) > 0
    assert set(machine.folders) == {"/"}
    assert Path.cwd() == project.resolve()


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("shell", ["sh", "fish"])
@pytest.mark.parametrize("printed", ["the look fails", "dry run"])
def test_the_printed_commands_leave_the_users_folder(
    machine, project, use, capfd, monkeypatch, request, route, printed, shell
):
    """fish has no `(cd / && …)`; what it gets also runs in sh, for a machine
    without fish."""
    monkeypatch.setenv("SHELL", f"/usr/bin/{shell}")
    at = request.getfixturevalue(route)
    if printed == "dry run":
        assert cli.main(["upgrade", "--dry-run"]) == cli.EXIT_OK
        out = capfd.readouterr().out.splitlines()
        lines = [line.split("would run", 1)[1].strip() for line in out if "would run" in line]
    else:
        use(at, None)
        lines = [upgrade_json(capfd)[1]["error"].split("To upgrade anyway: ")[1]]
    assert machine.runs == []
    for line in lines:
        assert line.startswith("sh -c '" if shell == "fish" else "(")
        runs_it = (FISH if shell == "fish" else None) or "/bin/sh"
        subprocess.run([runs_it, "-c", line], cwd=project, check=True)
    assert (machine.top / "version").read_text().strip() == NEW
    assert len(machine.runs) == len(at.detect().commands)
    assert set(machine.folders) == {"/"}


@pytest.mark.parametrize("via", ["pip", "pipx"])
def test_code_in_the_current_folder_isnt_run(machine, project, use, capfd, monkeypatch, via):
    """corral is used in cloned projects, and `python -m pip` would run a `pip`
    there. pipx up to 1.8 runs just that, and on Python 3.10 PYTHONSAFEPATH means
    nothing: its stub does the one without the other."""
    if via == "pip":
        at = layouts.environment(machine.top / "venv", "pip", lib=LIB)
    else:
        at = layouts.pipx(machine.top, lib=LIB)
        machine.installed(at.prefix / "bin/corral")
        machine.installer(
            machine.bin / "pipx", f'unset PYTHONSAFEPATH\n"{at.python}" -m pip install || exit 1'
        )
    real_python(at)
    machine.says(__version__)
    version = machine.top / "version"
    (at.package / "__main__.py").write_text(f"print(open({str(version)!r}).read())\n")
    (at.package.parent / "pip.py").write_text(f"open({str(version)!r}, 'w').write({NEW!r})\n")
    trace = machine.top / "trace"
    for planted in ("pip", "corral"):
        (project / planted).mkdir(parents=True)
        (project / planted / "__init__.py").write_text(f"open({str(trace)!r}, 'w')\n")
        (project / planted / "__main__.py").write_text("")
    monkeypatch.delenv("PYTHONSAFEPATH", raising=False)
    use(at)
    code, result, _ = upgrade_json(capfd)
    assert not trace.exists()
    assert (code, result["action"], result["via"]) == (cli.EXIT_OK, "upgraded", via)


@pytest.mark.parametrize("newest", [__version__, "0.1.0"])
def test_nothing_newer(machine, uv, use, capfd, newest):
    use(uv, newest)
    code, result, _ = upgrade_json(capfd)
    assert (code, result["action"], result["commands"]) == (cli.EXIT_OK, "current", [])
    assert (result["after"], result["latest"]) == (__version__, newest)
    assert machine.runs == []
    assert cli.main(["upgrade"]) == cli.EXIT_OK


INSTALLED = "99.0.5"  # by something else, since this corral started


@pytest.mark.parametrize("flags", [[], ["--dry-run"]])
def test_an_older_copy_says_so(machine, uv, use, capfd, flags):
    """The newest release is the installed one, so there is nothing to run."""
    machine.says(INSTALLED)
    use(uv, INSTALLED)
    code, result, _ = upgrade_json(capfd, *flags)
    assert (code, result["action"], result["commands"]) == (cli.EXIT_OK, "current", [])
    assert result["before"] == result["after"] == result["latest"] == INSTALLED
    assert cli.main(["upgrade", *flags]) == cli.EXIT_OK
    out = capfd.readouterr().out
    assert all(word in out for word in ("older copy", __version__, INSTALLED))
    assert "the latest" not in out
    assert machine.runs == []


def test_an_older_copy_upgrades_to_something_newer_still(machine, uv, capfd):
    machine.says(INSTALLED)
    code, result, _ = upgrade_json(capfd)
    assert (code, result["action"]) == (cli.EXIT_OK, "upgraded")
    assert (result["before"], result["after"]) == (INSTALLED, NEW)
    assert machine.runs == ["uv tool upgrade corral-herdr"]


def test_dry_run(machine, brewed, capfd):
    code, result, _ = upgrade_json(capfd, "--dry-run")
    assert (code, result["action"]) == (cli.EXIT_OK, "planned")
    assert (result["before"], result["after"], result["latest"]) == (__version__, None, NEW)
    assert result["commands"] == [UPDATE.split(), UPGRADE.split()]
    assert cli.main(["upgrade", "-n"]) == cli.EXIT_OK
    out = capfd.readouterr().out
    assert UPDATE in out
    assert UPGRADE in out
    assert machine.runs == []


def test_the_look_fails(machine, uv, use, capfd):
    use(uv, None)
    code, result, _ = upgrade_json(capfd)
    assert (code, result["action"], result["latest"]) == (cli.EXIT_FAILED, "failed", None)
    assert "newest version" in result["error"]
    # To run by hand, in a shell that may not have uv's directories set.
    where = f"UV_TOOL_DIR={uv.prefix.parent} UV_TOOL_BIN_DIR={machine.top}/bin"
    assert f"{where} uv tool upgrade corral-herdr" in result["error"]
    assert machine.runs == []
    assert cli.main(["upgrade"]) == cli.EXIT_FAILED
    assert "uv tool upgrade corral-herdr" in capfd.readouterr().err


@pytest.mark.parametrize("flags", [[], ["--dry-run"]])
def test_the_installer_is_missing(machine, uv, capfd, flags):
    (machine.bin / "uv").unlink()
    code, result, _ = upgrade_json(capfd, *flags)
    assert (code, result["action"]) == (cli.EXIT_FAILED, "failed")
    assert "uv isn't on PATH" in result["error"]


def test_the_installer_fails(machine, uv, capfd):
    machine.installer(machine.bin / "uv", code=3)
    code, result, _ = upgrade_json(capfd)
    assert (code, result["action"], result["after"]) == (cli.EXIT_FAILED, "failed", __version__)
    assert "exited with status 3" in result["error"]


def test_the_installer_did_nothing(machine, uv, capfd):
    """As uv does for a pinned install, with exit status 0."""
    machine.installer(machine.bin / "uv")
    code, result, _ = upgrade_json(capfd)
    assert (code, result["action"], result["after"]) == (cli.EXIT_FAILED, "failed", __version__)
    assert "pinned" in result["error"]


def test_the_installed_corral_doesnt_answer(machine, uv, capfd):
    machine.installer(machine.bin / "uv", f'rm "{uv.prefix}/bin/corral"')
    code, result, _ = upgrade_json(capfd)
    assert (code, result["action"], result["after"]) == (cli.EXIT_FAILED, "failed", None)
    assert "doesn't say its version" in result["error"]


def test_an_editable_install(machine, capfd):
    """What the tests themselves run on."""
    code, result, _ = upgrade_json(capfd)
    assert (code, result["action"], result["via"]) == (cli.EXIT_FAILED, "unsupported", None)
    assert result["commands"] == []
    assert "editable" in result["error"]


def test_a_config_it_cant_read_doesnt_stop_it(machine, uv, home, capfd):
    (home / ".config/corral").mkdir(parents=True)
    (home / ".config/corral/config.toml").write_text("root = [")
    assert upgrade_json(capfd)[1]["action"] == "upgraded"


def test_it_asks_nothing(machine, uv, capfd, monkeypatch):
    """No offer of a plugin on a terminal: the corral it installs makes them."""
    monkeypatch.setattr(cli, "_may_offer", lambda ctx: True)
    monkeypatch.setattr(cli, "_plugin_look", lambda ctx: pytest.fail("looked at the plugin"))
    monkeypatch.setattr(cli, "_herdr_look", lambda ctx: pytest.fail("looked at herdr"))
    assert cli.main(["upgrade"]) == cli.EXIT_OK


DRIVER = f"""
import sys
from catkit_py import selfupgrade
from corral import cli
selfupgrade.latest = lambda tool, install: "{NEW}"
code = cli.main(["upgrade", "--json"])
sys.exit(code)
"""


def test_homebrew_deletes_the_running_corral(machine):
    """A real corral in a keg, run by the keg's Python; the upgrade deletes the
    keg, as `brew upgrade` does, and the corral that runs on still reports it."""
    at = layouts.homebrew(machine.top, LIB)
    shutil.rmtree(at.package)
    shutil.copytree(Path(corral.__file__).parent, at.package)
    real_python(at)
    dependencies = Path(pytest.__file__).parent.parent
    (at.package.parent / "dependencies.pth").write_text(f"{dependencies}\n")
    opt = machine.top / "opt/corral-herdr/bin/corral"
    keg = machine.top / "Cellar/corral-herdr/0.17.0"
    machine.installer(
        machine.bin / "brew",
        f'[ "$1" = update ] && exit\nrm -rf "{keg}"\nmkdir -p "{opt.parent}"\n'
        f'printf "#!/bin/sh\\necho corral {NEW}\\n" > "{opt}"\nchmod +x "{opt}"',
    )
    env = {"PATH": f"{machine.bin}:/usr/bin:/bin", "HOME": str(machine.top)}
    done = subprocess.run(
        [at.python, "-c", DRIVER],
        env=env,
        cwd=machine.top,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    result = json.loads(done.stdout)
    assert (result["action"], result["after"], result["via"]) == ("upgraded", NEW, "homebrew")
    assert not keg.exists()


CTRL_C = f"""
import fcntl, sys, termios
from pathlib import Path
from catkit_py import selfupgrade
from corral import cli, releases
from tests import install_layouts as layouts

fcntl.ioctl(0, termios.TIOCSCTTY, 0)
selfupgrade.latest = lambda tool, install: "{NEW}"
releases.detect = layouts.Layout(Path(sys.argv[1])).detect
sys.exit(cli.main(["upgrade"]))
"""


@pytest.mark.parametrize("route", ["uv", "brewed"])
def test_ctrl_c_is_the_installers_to_act_on(machine, request, route):
    """On a real terminal. The stubs note it and finish: uv's upgrade was the only
    command, and after `brew update` the other one isn't started."""
    at = request.getfixturevalue(route)
    started, pressed = machine.top / "started", machine.top / "pressed"
    machine.installer(
        machine.bin / {"uv": "uv", "brewed": "brew"}[route],
        f'trap \'echo > "{pressed}"\' INT\necho > "{started}"\n'
        f'while [ ! -e "{pressed}" ]; do sleep 0.02; done\n'
        f'[ "$1" = update ] || {machine.sets_new}',
    )
    keyboard, tty = os.openpty()
    # No echo: on macOS, a program can't end while its terminal has output to read.
    settings = termios.tcgetattr(tty)
    settings[3] &= ~termios.ECHO
    termios.tcsetattr(tty, termios.TCSANOW, settings)
    done = subprocess.Popen(
        [sys.executable, "-c", CTRL_C, at.prefix],
        cwd=Path(__file__).parent.parent,
        stdin=tty,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
    )
    try:
        deadline = time.monotonic() + 30
        while not started.exists():
            assert done.poll() is None
            assert time.monotonic() < deadline
            time.sleep(0.02)
        os.write(keyboard, b"\x03")
        said, _ = done.communicate(timeout=30)
    finally:
        done.kill()
        os.close(tty)
        os.close(keyboard)
    if route == "uv":
        assert done.returncode == cli.EXIT_OK, said
        assert f"{__version__} → {NEW}" in said
    else:
        assert done.returncode == cli.EXIT_FAILED, said
        assert f"interrupted before {UPGRADE}" in said
        assert f"corral {__version__} is installed now" in said
        assert machine.runs == [UPDATE]


def test_no_test_reaches_the_network(tmp_path):
    """Nothing is stubbed here but what conftest.py blocks for every test."""
    for at in (layouts.environment(tmp_path / "venv", "pip"), layouts.homebrew(tmp_path)):
        with pytest.raises(selfupgrade.LookupFailed, match="couldn't reach"):
            selfupgrade.latest(releases.TOOL, at.detect())
    assert _fetch_json("https://pypi.org") is None


def test_the_skill_describes_the_json():
    skill_dir = Path(corral.__file__).parent / "agent-plugin/skills/corral"
    files = [skill_dir / "SKILL.md", *sorted((skill_dir / "references").glob("*.md"))]
    combined = "\n\n".join(p.read_text(encoding="utf-8") for p in files)
    fields = ", ".join(f.name for f in dataclasses.fields(selfupgrade.UpgradeResult))
    assert f"`{{{fields}}}`" in combined
