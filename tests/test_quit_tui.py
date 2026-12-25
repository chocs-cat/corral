"""Quitting the TUI (DEC-46): ctrl+q from any screen, never losing edited
settings without a question, nor cutting off an upgrade."""

import threading

import pytest
from textual.widgets import Button, Input

from corral import config, harnesses, tools
from corral.tui.app import AgentPicker, CorralApp
from corral.tui.settings import CommandEditor, QuitQuestion, SettingsScreen
from corral.tui.upgrades import Confirm, UpgradeScreen
from tests.tui_helpers import settle, wait_for

SIZE = (160, 60)


@pytest.fixture
def app(herdr, tmp_path, root) -> CorralApp:
    p = tmp_path / "c.toml"
    p.write_text(f'root = "{root}"\n')
    return CorralApp(config.load(p), herdr, config_path=p, look=False)


async def opens(pilot, app, key: str, screen: type) -> None:
    await settle(pilot, app)
    await pilot.press(key)
    await wait_for(pilot, lambda: isinstance(app.screen, screen))


async def quits(pilot, app) -> None:
    await wait_for(pilot, lambda: app._exit)


@pytest.mark.parametrize(
    ("key", "screen"), [("a", AgentPicker), ("comma", SettingsScreen), ("U", UpgradeScreen)]
)
async def test_ctrl_q_quits_from_any_screen(app, key, screen):
    async with app.run_test(size=SIZE, notifications=True) as pilot:
        await opens(pilot, app, key, screen)
        await pilot.press("ctrl+c")
        await wait_for(pilot, lambda: any("ctrl+q" in n.message for n in app._notifications))
        assert not app._exit
        await pilot.press("ctrl+q")
        await quits(pilot, app)


@pytest.mark.parametrize("key", ["q", "ctrl+q"])
async def test_both_keys_quit_from_the_project_list(app, key):
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        await pilot.press(key)
        await quits(pilot, app)


@pytest.mark.parametrize("over", [False, True])
async def test_unsaved_settings_are_asked_about(app, over):
    """Whether edited in the screen itself, or in an editor open over it."""
    async with app.run_test(size=SIZE) as pilot:
        await opens(pilot, app, "comma", SettingsScreen)
        before = app.config_path.read_text()
        if over:
            app.push_screen(CommandEditor())
            await wait_for(pilot, lambda: isinstance(app.screen, CommandEditor))
        else:
            app.screen.query_one("#scan-depth", Input).value = "7"
        below = app.screen
        await pilot.press("ctrl+q", "ctrl+q")
        await wait_for(pilot, lambda: isinstance(app.screen, QuitQuestion))
        await pilot.press("n")
        await wait_for(pilot, lambda: app.screen is below)
        assert not app._exit
        await pilot.press("ctrl+q")
        await wait_for(pilot, lambda: isinstance(app.screen, QuitQuestion))
        await pilot.press("y")
        await quits(pilot, app)
    assert app.config_path.read_text() == before


@pytest.fixture
def held():
    """An installer that waits: it has begun, and it may go on."""
    began, gate = threading.Event(), threading.Event()
    yield began, gate
    gate.set()


@pytest.fixture
def ran(monkeypatch, held) -> list[str]:
    """Claude Code and Codex are out of date, and their upgrades wait; those that
    ran. Codex's fails."""
    began, gate = held
    ran: list[str] = []

    def status_of(name, settings=None, *, check_latest=False):
        return harnesses.HarnessStatus(
            name, name.title(), "", f"/x/{name}", "1.0", "1.1", "brew", ["brew"], ["brew"], False
        )

    def upgrade(name, settings=None, *, dry_run=False, **kw):
        if dry_run:
            return harnesses.UpgradeResult(name, "planned", ["brew"], "1.0", None, "1.1")
        began.set()
        assert gate.wait(60)
        ran.append(name)
        if name == "codex":
            return harnesses.UpgradeResult(name, "failed", ["brew"], "1.0", error="disk full")
        return harnesses.UpgradeResult(name, "upgraded", ["brew"], "1.0", "1.1", "1.1")

    monkeypatch.setattr(harnesses, "status_of", status_of)
    monkeypatch.setattr(harnesses, "upgrade", upgrade)
    return ran


def says(app, text: str) -> bool:
    return any(text in n.message for n in app._notifications)


async def upgrade_all(pilot, app) -> None:
    """Press Upgrade all once the screen has checked the versions."""
    await opens(pilot, app, "U", UpgradeScreen)
    await wait_for(pilot, lambda: app.screen.checked and app.screen.mine is not None)
    await pilot.press("a")


async def test_an_upgrade_is_never_cut_off(app, held, ran):
    """All of the confirmed upgrades run, with their screen closed too."""
    began, gate = held
    async with app.run_test(size=SIZE, notifications=True) as pilot:
        await upgrade_all(pilot, app)
        await wait_for(pilot, lambda: isinstance(app.screen, Confirm))
        await pilot.press("y")
        await wait_for(pilot, began.is_set)
        await pilot.press("ctrl+q")
        await wait_for(pilot, lambda: any("upgrading" in n.message for n in app._notifications))
        await pilot.press("escape")
        await wait_for(pilot, lambda: len(app.screen_stack) == 1)
        for key in ("q", "ctrl+q"):
            await pilot.press(key)
        assert not app._exit
        gate.set()
        await wait_for(pilot, lambda: not app.installs)
        assert ran == [h.name for h in harnesses.HARNESSES]
        await pilot.press("ctrl+q")
        await quits(pilot, app)


async def test_only_one_installer_runs_at_a_time(app, held, ran, monkeypatch):
    """Upgrade all goes on when its screen closes: it can't be started again
    meanwhile, and its outcome is said wherever the user is by then."""
    began, gate = held
    models = (config.ModelSpec("claude", "new", "New", ()),)
    async with app.run_test(size=SIZE, notifications=True) as pilot:
        await upgrade_all(pilot, app)
        await wait_for(pilot, lambda: isinstance(app.screen, Confirm))
        await pilot.press("y")
        await wait_for(pilot, began.is_set)
        await pilot.press("escape")
        await wait_for(pilot, lambda: len(app.screen_stack) == 1)
        await pilot.press("U")
        await wait_for(pilot, lambda: isinstance(app.screen, UpgradeScreen))
        await wait_for(pilot, lambda: app.screen.checked and app.screen.mine is not None)
        await pilot.press("a")
        await wait_for(pilot, lambda: says(app, "try again when it is done"))
        assert isinstance(app.screen, UpgradeScreen)
        await pilot.press("escape")
        await wait_for(pilot, lambda: len(app.screen_stack) == 1)
        monkeypatch.setattr(config, "builtin_models", lambda: models)
        gate.set()
        await wait_for(pilot, lambda: says(app, "disk full"))
        await settle(pilot, app)
        assert ran == [h.name for h in harnesses.HARNESSES]
        assert app.cfg.builtin_models == models


@pytest.fixture
def yazi(monkeypatch, held) -> list[str]:
    """yazi is missing, and its install waits, then fails; the installs begun."""
    began, gate = held
    begun: list[str] = []
    st = tools.ToolStatus("yazi", "", "", "", None, [], ["brew", "install", "yazi"])

    def install(name, **kw):
        begun.append(name)
        began.set()
        assert gate.wait(60)
        return tools.InstallResult(name, "failed", error="no bottle")

    monkeypatch.setattr(tools, "status_of", lambda name, panes=None: st)
    monkeypatch.setattr(tools, "install", install)
    return begun


async def ask_to_install(pilot, app) -> None:
    app.screen.query_one("#tool-yazi-install", Button).press()
    await wait_for(pilot, lambda: isinstance(app.screen, Confirm))


async def test_nor_is_the_install_of_a_tool(app, held, yazi):
    """Its outcome is said with the settings closed, too."""
    began, gate = held
    async with app.run_test(size=SIZE, notifications=True) as pilot:
        await opens(pilot, app, "comma", SettingsScreen)
        await ask_to_install(pilot, app)
        await pilot.press("y")
        await wait_for(pilot, began.is_set)
        app.screen.query_one("#tool-yazi-install", Button).press()
        await wait_for(pilot, lambda: says(app, "try again when it is done"))
        await pilot.press("ctrl+q", "escape")
        await wait_for(pilot, lambda: len(app.screen_stack) == 1)
        assert not app._exit
        gate.set()
        await wait_for(pilot, lambda: says(app, "no bottle"))
        assert yazi == ["yazi"]
        await pilot.press("ctrl+q")
        await quits(pilot, app)


async def test_an_install_begun_while_quitting_is_asked_about(app, held, yazi):
    """The yes to quitting without saving comes after the install began."""
    began, gate = held
    async with app.run_test(size=SIZE, notifications=True) as pilot:
        await opens(pilot, app, "comma", SettingsScreen)
        settings = app.screen
        settings.query_one("#scan-depth", Input).value = "7"
        await pilot.press("ctrl+q")
        await wait_for(pilot, lambda: isinstance(app.screen, QuitQuestion))
        settings.query_one("#tool-yazi-install", Button).press()
        await wait_for(pilot, lambda: type(app.screen) is Confirm)
        await pilot.press("y")
        await wait_for(pilot, began.is_set)
        await wait_for(pilot, lambda: isinstance(app.screen, QuitQuestion))
        await pilot.press("y")
        await wait_for(pilot, lambda: says(app, "quit when it is done"))
        assert app.screen is settings
        assert not app._exit
        gate.set()
        await wait_for(pilot, lambda: not app.installs)
        await pilot.press("ctrl+q")
        await wait_for(pilot, lambda: isinstance(app.screen, QuitQuestion))
        await pilot.press("y")
        await quits(pilot, app)
