"""corral in the upgrades screen, and the TUI's restart after its own upgrade
(DEC-43), with the stub installers of tests/conftest.py. The restart is in two
parts: the app exits with the install to start, and the CLI becomes it."""

from __future__ import annotations

import contextlib
import os
import shutil
import signal
import subprocess
import threading
from pathlib import Path

import pytest
from catkit_py import selfupgrade
from textual.widgets import Button

import corral
from corral import __version__, cli, config, harnesses, ops, plugin, releases, sidebar
from corral.tui import app as tui_app
from corral.tui.app import Confirm, CorralApp
from corral.tui.upgrades import Standstill, UpgradeScreen
from tests import install_layouts as layouts
from tests.install_layouts import LIB, NEW, ROUTES, real_python
from tests.tui_helpers import settle, wait_for


@pytest.fixture
def make_app(herdr, tmp_path, root):
    def _make(extra: str = "[plugin]\ninstall = false\n", **kw) -> CorralApp:
        p = tmp_path / "c.toml"
        p.write_text(f'root = "{root}"\n{extra}')
        return CorralApp(config.load(p), herdr, config_path=p, **kw)

    return _make


@pytest.fixture
def codex(monkeypatch, machine):
    """Codex is installed and out of date; returns what its upgrade gives. It
    notes that it ran where the installers do."""
    result = harnesses.UpgradeResult("codex", "upgraded", ["brew"], "1.0", "1.1", "1.1")

    def status_of(name, settings=None, *, check_latest=False):
        path = "/x/codex" if name == "codex" else None
        return harnesses.HarnessStatus(
            name, name.title(), "", path, "1.0", "1.1", "brew", ["brew"], ["brew"], False
        )

    def upgrade(name, settings=None, *, dry_run=False, **kw):
        if dry_run:
            return harnesses.UpgradeResult(name, "planned", ["brew"], "1.0", None, "1.1")
        with (machine.top / "log").open("a") as log:
            log.write(f"{name}\n")
        return result

    monkeypatch.setattr(harnesses, "status_of", status_of)
    monkeypatch.setattr(harnesses, "upgrade", upgrade)
    return result


async def listed(pilot, app) -> None:
    """The project list has its rows: `scanned` holds before herdr has answered,
    and until then no project is highlighted (#263)."""
    await wait_for(pilot, lambda: app.current_rel() is not None)


async def upgrades(pilot, app) -> UpgradeScreen:
    await wait_for(pilot, lambda: app.scanned)
    await pilot.press("U")
    await wait_for(pilot, lambda: isinstance(app.screen, UpgradeScreen) and app.screen.mine)
    await wait_for(pilot, lambda: app.screen.checked)
    return app.screen


async def confirm(pilot, app, how: str = "corral") -> None:
    if how == "all":
        await pilot.press("a")
    else:
        app.screen.query_one("#u-corral-upgrade", Button).press()
    await wait_for(pilot, lambda: isinstance(app.screen, Confirm))
    await pilot.press("y")


async def exited(pilot, app) -> None:
    await wait_for(pilot, lambda: app._exit)


# --- the screen -------------------------------------------------------------------


async def test_corral_comes_first(make_app, uv, machine):
    app = make_app()
    async with app.run_test(size=(160, 60)) as pilot:
        s = await upgrades(pilot, app)
        assert f"{__version__} → {NEW} available" in str(s.query_one("#u-corral-status").render())
        assert "uv tool upgrade corral-herdr)" in str(s.query_one("#u-corral-command").render())
        button = s.query(Button).first()
        assert (button.id, button.has_class("hidden")) == ("u-corral-upgrade", False)
        assert releases.notices().news(uv.detect()) == NEW
        assert app.release == NEW  # the mark follows what the screen finds
    assert app.return_value is None
    assert machine.runs == []


async def test_an_install_it_cant_upgrade_says_why(make_app):
    app = make_app()
    async with app.run_test(size=(160, 60)) as pilot:
        s = await upgrades(pilot, app)
        assert "editable" in str(s.query_one("#u-corral-status").render())
        assert s.query_one("#u-corral-upgrade").has_class("hidden")


INSTALLED = "99.0.5"  # by something else, while the TUI was open


async def test_an_older_copy_says_so(make_app, uv, use, machine):
    machine.says(INSTALLED)
    use(uv, INSTALLED)
    app = make_app()
    async with app.run_test(size=(160, 60), notifications=True) as pilot:
        s = await upgrades(pilot, app)
        shown = str(s.query_one("#u-corral-status").render())
        assert f"{__version__} running, {INSTALLED} installed" in shown
        assert "older copy" in shown
        assert "the latest" not in shown
        assert s.query_one("#u-corral-upgrade").has_class("hidden")
        await pilot.press("a")
        await wait_for(
            pilot,
            lambda: any(
                "older copy" in n.message and INSTALLED in n.message for n in app._notifications
            ),
        )
    assert machine.runs == []
    assert app.return_value is None


async def test_an_older_copy_upgrades_to_something_newer_still(make_app, uv, machine):
    machine.says(INSTALLED)
    app = make_app()
    async with app.run_test(size=(160, 60)) as pilot:
        s = await upgrades(pilot, app)
        shown = str(s.query_one("#u-corral-status").render())
        assert f"{__version__} running, {INSTALLED} installed" in shown
        assert f"{NEW} available" in shown
        await confirm(pilot, app)
        await exited(pilot, app)
    assert app.return_value == releases.Upgraded(uv.detect(), NEW)
    assert machine.runs == ["uv tool upgrade corral-herdr"]


@pytest.mark.parametrize("suspends", [True, False])
async def test_it_exits_to_restart(make_app, uv, machine, monkeypatch, suspends):
    app = make_app()
    if suspends:
        monkeypatch.setattr(app, "suspend", contextlib.nullcontext)
    async with app.run_test(size=(160, 60)) as pilot:
        await upgrades(pilot, app)
        await confirm(pilot, app)
        await exited(pilot, app)
    assert app.return_value == releases.Upgraded(uv.detect(), NEW)
    assert machine.runs == ["uv tool upgrade corral-herdr"]
    assert machine.folders == ["/"]


async def test_a_failed_upgrade_stays_and_works_on(make_app, uv, machine):
    """With no terminal to hand over, the error has the installer's last lines."""
    machine.installer(machine.bin / "uv", 'echo "no space left" >&2', code=3)
    app = make_app()
    async with app.run_test(size=(160, 60), notifications=True) as pilot:
        await upgrades(pilot, app)
        await confirm(pilot, app)
        await wait_for(pilot, lambda: bool(machine.runs) and not app.standstill)
        await settle(pilot, app)
        assert isinstance(app.screen, UpgradeScreen)
        (said,) = [n.message for n in app._notifications if "exited with status 3" in n.message]
        assert "no space left" in said
        await pilot.press("escape")
        await pilot.press("enter")
        await wait_for(pilot, lambda: bool(app.herdr.ws))
        await settle(pilot, app)
    assert app.return_value is None


async def test_upgrade_all_does_corral_last_and_shows_what_failed(make_app, uv, machine, codex):
    codex.action, codex.error = "failed", "no space left"
    app = make_app()
    async with app.run_test(size=(160, 60)) as pilot:
        await upgrades(pilot, app)
        await confirm(pilot, app, "all")
        await wait_for(
            pilot,
            lambda: (
                isinstance(app.screen, Standstill)
                and "no space left" in str(app.screen.query_one("#standstill-text").render())
            ),
        )
        assert machine.runs == ["codex", "uv tool upgrade corral-herdr"]
        assert not app._exit
        await pilot.press("enter")
        await exited(pilot, app)
    assert app.return_value == releases.Upgraded(uv.detect(), NEW)


async def test_a_failure_is_shown_in_the_terminal_too(make_app, uv, codex, monkeypatch, capsys):
    codex.action, codex.error = "failed", "no space left"
    asked = []
    monkeypatch.setattr("builtins.input", asked.append)
    app = make_app()
    monkeypatch.setattr(app, "suspend", contextlib.nullcontext)
    async with app.run_test(size=(160, 60)) as pilot:
        await upgrades(pilot, app)
        await confirm(pilot, app, "all")
        await exited(pilot, app)
    assert len(asked) == 1
    assert "no space left" in asked[0]
    assert "restart" in asked[0]


async def test_ctrl_c_at_a_harness_keeps_corrals_from_starting(
    make_app, uv, machine, codex, monkeypatch
):
    asked = []
    monkeypatch.setattr("builtins.input", asked.append)
    upgrade = harnesses.upgrade

    def interrupted(name, settings=None, *, dry_run=False, **kw):
        if not dry_run:
            signal.raise_signal(signal.SIGINT)
        return upgrade(name, settings, dry_run=dry_run, **kw)

    monkeypatch.setattr(harnesses, "upgrade", interrupted)
    app = make_app()
    monkeypatch.setattr(app, "suspend", contextlib.nullcontext)
    async with app.run_test(size=(160, 60)) as pilot:
        await upgrades(pilot, app)
        await confirm(pilot, app, "all")
        await wait_for(pilot, lambda: bool(asked) and not app.standstill)
        await settle(pilot, app)
    assert machine.runs == ["codex"]
    assert "interrupted before uv tool upgrade" in asked[0]
    assert app.return_value is None


# --- the wait ---------------------------------------------------------------------


@pytest.fixture
def held(monkeypatch):
    """`ops.up` waits; the two events: it has begun, and it may go on."""
    gate, began, real = threading.Event(), threading.Event(), ops.up

    def up(*args, **kw):
        began.set()
        gate.wait(60)
        return real(*args, **kw)

    monkeypatch.setattr(ops, "up", up)
    yield began, gate
    gate.set()


def waits_for(app, what: str) -> bool:
    return isinstance(app.screen, Standstill) and what in str(
        app.screen.query_one("#standstill-text").render()
    )


async def test_it_waits_for_work_and_starts_none(make_app, uv, machine, held, herdr, monkeypatch):
    app = make_app()
    async with app.run_test(size=(160, 60)) as pilot:
        await listed(pilot, app)
        rel = app.current_rel()
        await pilot.press("enter")
        await wait_for(pilot, held[0].is_set)
        await upgrades(pilot, app)
        await confirm(pilot, app)
        await wait_for(pilot, lambda: waits_for(app, f"working on {rel}"))
        assert machine.runs == []
        for key in ("ctrl+q", "ctrl+p", "q", "o", "enter"):
            await pilot.press(key)
        assert isinstance(app.screen, Standstill)
        looked = []
        real, snapshot = selfupgrade.run, herdr.snapshot

        async def as_the_timers_do() -> None:
            for worker in (app.action_refresh(), app.action_rescan()):
                await worker.wait()

        def run(*args, **kw):
            monkeypatch.setattr(herdr, "snapshot", lambda: looked.append(True) or snapshot())
            app.call_from_thread(as_the_timers_do)
            return real(*args, **kw)

        monkeypatch.setattr(selfupgrade, "run", run)
        held[1].set()
        await exited(pilot, app)
    assert len(herdr.ws) == 1  # it was finished
    assert looked == []
    assert app.return_value is not None


async def test_the_wait_can_be_cancelled(make_app, uv, machine, held):
    """With esc, as ctrl+q says instead of quitting (DEC-46)."""
    app = make_app()
    async with app.run_test(size=(160, 60), notifications=True) as pilot:
        await listed(pilot, app)
        await pilot.press("enter")
        await wait_for(pilot, held[0].is_set)
        await upgrades(pilot, app)
        await confirm(pilot, app)
        await wait_for(pilot, lambda: isinstance(app.screen, Standstill))
        await pilot.press("ctrl+q")
        await wait_for(pilot, lambda: any("press esc" in n.message for n in app._notifications))
        assert not app._exit
        await pilot.press("escape")
        await wait_for(pilot, lambda: isinstance(app.screen, UpgradeScreen))
        assert not app.standstill
        held[1].set()
        await settle(pilot, app)
    assert machine.runs == []
    assert app.return_value is None


async def test_it_waits_for_a_call_whose_worker_is_gone(make_app, uv, machine):
    """As when the settings screen closes while it changes herdr's config."""
    gate = threading.Event()
    app = make_app()
    async with app.run_test(size=(160, 60)) as pilot:
        await upgrades(pilot, app)
        try:
            app.threads.submit(gate.wait, 60)
            await confirm(pilot, app)
            await wait_for(pilot, lambda: waits_for(app, "started before"))
            assert machine.runs == []
        finally:
            gate.set()
        await exited(pilot, app)
    assert app.return_value is not None


@pytest.mark.parametrize("fails", [False, True])
async def test_a_pending_offer_doesnt_block_it(make_app, uv, machine, monkeypatch, fails):
    """It would wait for the main screen for ever. It comes back when the upgrade
    failed; otherwise the new corral makes it."""
    if fails:
        machine.installer(machine.bin / "uv", code=3)
    looked = []

    def decide():
        looked.append(True)
        return [plugin.Decision(plugin.PluginStatus("codex", "Codex", True), plugin.OFFER)]

    monkeypatch.setattr(plugin, "decide", decide)
    app = make_app("")
    monkeypatch.setattr(app, "typing", lambda: len(looked) == 1)  # it can't ask yet
    async with app.run_test(size=(160, 60)) as pilot:
        await wait_for(pilot, lambda: app.plugin_look_state == "waiting")
        await upgrades(pilot, app)
        await confirm(pilot, app)
        if fails:
            await wait_for(pilot, lambda: len(looked) == 2)
            await wait_for(pilot, lambda: isinstance(app.screen, UpgradeScreen))
            await pilot.press("escape")
            await wait_for(pilot, lambda: isinstance(app.screen, tui_app.PluginOffer))
        else:
            await exited(pilot, app)
            assert len(looked) == 1
    assert (app.return_value is None) == fails


# --- becoming the new corral --------------------------------------------------------


@pytest.fixture
def execs(monkeypatch) -> list[list[str]]:
    calls: list[list[str]] = []

    def execv(path, argv):
        assert path == argv[0]
        calls.append(argv)

    monkeypatch.setattr(os, "execv", execv)
    return calls


@pytest.fixture
def tui(monkeypatch, tmp_path, root):
    """Runs the CLI with a TUI that ends as told."""
    monkeypatch.setattr(cli, "_on_terminal", lambda: True)

    def _tui(result, *argv: str, argv0: str = "corral") -> int:
        run = result if callable(result) else lambda *a, **kw: result
        monkeypatch.setattr(tui_app, "run", run)
        monkeypatch.setattr("sys.argv", [argv0, *argv])
        return cli.main()

    return _tui


@pytest.mark.parametrize("route", ROUTES)
def test_each_install_starts_its_new_corral(tui, machine, execs, request, route):
    at = request.getfixturevalue(route)
    machine.says(NEW)
    tui(releases.Upgraded(at.detect(), NEW), "--root", ".", "tui")
    want = {
        "brewed": [str(at.prefix.parents[3].resolve() / "opt/corral-herdr/bin/corral")],
        "pip": [str(at.python), "-P", "-m", "corral"],
    }.get(route, [str(at.prefix / "bin/corral")])
    assert execs == [[*want, "--root", ".", "tui"]]


def test_quitting_restarts_nothing(tui, execs):
    assert tui(None) == cli.EXIT_OK
    assert execs == []


def test_a_restart_that_fails_says_how_to_start_it(tui, uv, project, monkeypatch, capsys):
    (project / "a b").mkdir()

    def execv(path, argv):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(os, "execv", execv)
    assert tui(releases.Upgraded(uv.detect(), NEW), "--root", "a b", "tui") == cli.EXIT_FAILED
    err = capsys.readouterr().err
    assert err.count("\n") == 1
    assert "corral was upgraded" in err
    assert "`corral --root 'a b' tui`" in err


@pytest.mark.parametrize("leads_to", ["the new corral", "an old one", "nothing"])
def test_it_goes_by_the_command_noted_before(
    tui, execs, machine, uv, tmp_path, monkeypatch, leads_to
):
    """The record of who keeps the plugins has that name: with another one the
    new corral would leave them to the old. What the command is goes by files,
    so it isn't asked again after the upgrade."""
    link = tmp_path / "on-path/corral"
    link.parent.mkdir()
    link.symlink_to(uv.prefix / "bin/corral")

    def upgraded(*args, **kw) -> releases.Upgraded:
        monkeypatch.setattr(sidebar, "own_command", lambda argv0: pytest.fail("asked again"))
        machine.says(NEW)
        if leads_to != "the new corral":
            link.unlink()
        if leads_to == "an old one":
            machine.script(link, f"echo corral {__version__}")
        return releases.Upgraded(uv.detect(), NEW)

    tui(upgraded, argv0=str(link))
    own = str(uv.prefix / "bin/corral")
    assert execs == [[str(link) if leads_to == "the new corral" else own]]


DRIVER = f"""
import asyncio, os, sys
from catkit_py import selfupgrade
from corral import cli
from corral.tui import app as tui
from corral.tui.upgrades import UpgradeScreen
from corral.tui.app import Confirm

late = []  # what is imported for the first time once the old files are gone


class Late:
    def find_spec(self, name, path=None, target=None):
        late.append(name)


def run(*args, _run=selfupgrade.run, **kw):
    done = _run(*args, **kw)
    sys.meta_path.insert(0, Late())
    return done


def execv(path, argv, _execv=os.execv):
    os.environ["LATE"] = " ".join(late)
    _execv(path, argv)


async def pilot(p):
    async def until(check):
        while not check():
            await p.pause(0.02)
    await until(lambda: p.app.scanned)
    await p.press("U")
    await until(lambda: isinstance(p.app.screen, UpgradeScreen) and p.app.screen.mine)
    p.app.screen.query_one("#u-corral-upgrade").press()
    await until(lambda: isinstance(p.app.screen, Confirm))
    await p.press("y")


selfupgrade.latest = lambda tool, install: "{NEW}"
selfupgrade.run, os.execv = run, execv
real = tui.CorralApp.run
tui.CorralApp.run = lambda self: real(self, headless=True, auto_pilot=pilot)
sys.argv[0] = "corral"
sys.exit(cli.main())
"""


def test_a_real_restart_after_homebrew_deleted_the_old_one(machine, project):
    """The whole way, headless: a corral in a keg upgrades itself, which deletes
    its files and its dependencies, and becomes a stub that notes how it is started."""
    at = layouts.homebrew(machine.top, LIB)
    shutil.rmtree(at.package)
    shutil.copytree(Path(corral.__file__).parent, at.package)
    real_python(at)
    dependencies = at.prefix / "dependencies"
    dependencies.symlink_to(Path(pytest.__file__).parent.parent)
    (at.package.parent / "dependencies.pth").write_text(f"{dependencies}\n")
    opt = machine.top / "opt/corral-herdr/bin/corral"
    new = machine.top / "new"
    machine.script(
        new,
        f'[ "$1" = --version ] && echo "corral {NEW}" && exit\n'
        f'exec > "{machine.top}/seen"\npwd -P; echo "$MARK"; echo "late:$LATE"\n'
        'printf "%s\\n" "$@"',
    )
    machine.installer(
        machine.bin / "brew",
        f'[ "$1" = update ] && exit\nrm -rf "{machine.top}/Cellar/corral-herdr/0.17.0"\n'
        f'mkdir -p "{opt.parent}"\ncp "{new}" "{opt}"',
    )
    (project / "code").mkdir()
    (project / "my.toml").write_text("[plugin]\ninstall = false\n[herdr]\noffer = false\n")
    options = ["--root", "code", "--config", "my.toml", "tui"]
    done = subprocess.run(
        [at.python, "-P", "-c", DRIVER, *options],
        env={"PATH": f"{machine.bin}:/usr/bin:/bin", "HOME": str(machine.top), "MARK": "a b"},
        cwd=project,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    folder, mark, late, *argv = (machine.top / "seen").read_text().splitlines()
    assert (folder, mark, argv) == (str(project.resolve()), "a b", options)
    assert late == "late:"
    assert not at.prefix.exists()
