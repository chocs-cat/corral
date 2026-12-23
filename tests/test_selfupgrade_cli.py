"""`corral upgrade` with stub installers on PATH, which change what the
installed corral says its version is (DEC-43)."""

from __future__ import annotations

import dataclasses
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

import corral
from corral import __version__, cli, selfupgrade
from tests import install_layouts as layouts

NEW = "99.1.0"
LIB = f"python{sys.version_info[0]}.{sys.version_info[1]}"  # of the Python running the tests


@dataclass
class Machine:
    """A stub logs its argv and exits as told; the last command of an upgrade
    also writes the version the installed corral then says."""

    top: Path
    bin: Path

    def script(self, path: Path, body: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def installer(self, path: Path, then: str = "", code: int = 0) -> None:
        log = f'echo "$(basename "$0") $*" >> "{self.top}/log"\necho "installer output"'
        log += f'\npwd -P >> "{self.top}/folders"'
        self.script(path, f"{log}\n{then}\nexit {code}")

    def installed(self, path: Path) -> None:
        """The installed corral's command."""
        self.says(__version__)
        self.script(path, f'echo "corral $(cat "{self.top}/version")"')

    def says(self, version: str) -> None:
        (self.top / "version").write_text(version)

    @property
    def sets_new(self) -> str:
        return f'echo {NEW} > "{self.top}/version"'

    @property
    def runs(self) -> list[str]:
        log = self.top / "log"
        return log.read_text().splitlines() if log.exists() else []

    @property
    def folders(self) -> list[str]:
        """Where each of the `runs` ran."""
        return (self.top / "folders").read_text().splitlines()


@pytest.fixture
def machine(tmp_path, monkeypatch) -> Machine:
    m = Machine(tmp_path, tmp_path / "path")
    m.bin.mkdir()
    monkeypatch.setenv("PATH", f"{m.bin}:/usr/bin:/bin")
    return m


@pytest.fixture
def use(machine, monkeypatch):
    """Runs `corral upgrade` as the corral of a layout, with `newest` out."""

    def _use(at: layouts.Layout, newest: str | None = NEW) -> None:
        monkeypatch.setattr(selfupgrade, "detect", at.detect)

        def fetch(url: str) -> str:
            if newest is None:
                raise selfupgrade.LookupFailed("couldn't reach it")
            if url == selfupgrade.FORMULA_URL:
                return f'  url "https://x/corral_herdr-{newest}.tar.gz"\n'
            return json.dumps({"releases": {newest: [{"requires_python": ">=3.11"}]}})

        monkeypatch.setattr(selfupgrade, "_fetch", fetch)

    return _use


@pytest.fixture
def uv(machine, use) -> layouts.Layout:
    """A uv tool, and a uv that upgrades it."""
    at = layouts.uv_tool(machine.top)
    machine.installed(at.prefix / "bin/corral")
    machine.installer(machine.bin / "uv", machine.sets_new)
    use(at)
    return at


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


@pytest.fixture
def brewed(machine, use) -> layouts.Layout:
    at = layouts.homebrew(machine.top)
    machine.installed(machine.top.resolve() / "opt/corral-herdr/bin/corral")
    machine.installer(machine.bin / "brew", f'[ "$1" = update ] || {machine.sets_new}')
    use(at)
    return at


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


@pytest.fixture
def pipx(machine, use) -> layouts.Layout:
    at = layouts.pipx(machine.top)
    machine.installed(at.prefix / "bin/corral")
    machine.installer(machine.bin / "pipx", machine.sets_new)
    use(at)
    return at


def test_pipx(machine, pipx, capfd):
    code, result, _ = upgrade_json(capfd)
    assert (code, result["action"], result["via"]) == (cli.EXIT_OK, "upgraded", "pipx")
    assert machine.runs == ["pipx upgrade corral-herdr"]


@pytest.fixture
def pip(machine, use) -> layouts.Layout:
    """The environment's own Python does both: upgrading, and saying the version."""
    at = layouts.environment(machine.top / "venv", "pip")
    says = f'case "$*" in *--version) cat "{machine.top}/version"; exit;; esac'
    machine.says(__version__)
    machine.installer(at.python, f"{says}\n{machine.sets_new}")
    at.python.write_text(at.python.read_text().replace('echo "installer output"', "", 1))
    use(at)
    return at


def test_pip(machine, pip, capfd):
    code, result, _ = upgrade_json(capfd)
    assert (code, result["action"], result["via"]) == (cli.EXIT_OK, "upgraded", "pip")
    assert result["commands"] == [
        [str(pip.python), "-P", "-m", "pip", "install", "--upgrade", "corral-herdr"]
    ]


ROUTES = ["brewed", "uv", "pipx", "pip"]


@pytest.fixture
def project(machine, monkeypatch) -> Path:
    """The user's folder, whose files no installer may see."""
    folder = machine.top / "project"
    folder.mkdir()
    monkeypatch.chdir(folder)
    return folder


@pytest.mark.parametrize("route", ROUTES)
def test_no_installer_runs_in_the_users_folder(machine, project, capfd, request, route):
    """pip's stub also logs the question for the version."""
    request.getfixturevalue(route)
    assert upgrade_json(capfd)[1]["action"] == "upgraded"
    assert len(machine.folders) == len(machine.runs) > 0
    assert set(machine.folders) == {"/"}
    assert Path.cwd() == project.resolve()


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("printed", ["the look fails", "dry run"])
def test_the_printed_commands_leave_the_users_folder(
    machine, project, use, capfd, request, route, printed
):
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
        subprocess.run(["/bin/sh", "-c", line], cwd=project, check=True)
    assert (machine.top / "version").read_text().strip() == NEW
    assert len(machine.runs) == len(at.detect().commands)
    assert set(machine.folders) == {"/"}


def real_python(at: layouts.Layout) -> None:
    """Gives the layout's environment a Python that runs."""
    python = Path(sys.executable).resolve()
    at.python.parent.mkdir(exist_ok=True)
    at.python.symlink_to(python)
    (at.prefix / "pyvenv.cfg").write_text(f"home = {python.parent}\n")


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


def test_output_can_be_collected(machine, uv, capfd):
    machine.installer(machine.bin / "uv", 'echo "no space left" >&2', code=1)
    install = uv.detect()
    result = selfupgrade.run(install, selfupgrade.plan(install), capture=True)
    assert "no space left" in result.error
    assert capfd.readouterr() == ("", "")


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
from corral import cli, selfupgrade
selfupgrade._fetch = lambda url: '  url "https://x/corral_herdr-{NEW}.tar.gz"'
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


def test_the_skill_describes_the_json():
    skill = Path(corral.__file__).parent / "agent-plugin/skills/corral/SKILL.md"
    fields = ", ".join(f.name for f in dataclasses.fields(selfupgrade.UpgradeResult))
    assert f"`{{{fields}}}`" in skill.read_text()
