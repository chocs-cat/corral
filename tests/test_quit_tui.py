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


async def test_an_upgrade_is_never_cut_off(app, monkeypatch, held):
    """All of the confirmed upgrades run, with their screen closed too."""
    began, gate = held
    ran = []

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
        return harnesses.UpgradeResult(name, "upgraded", ["brew"], "1.0", "1.1", "1.1")

    monkeypatch.setattr(harnesses, "status_of", status_of)
    monkeypatch.setattr(harnesses, "upgrade", upgrade)
    async with app.run_test(size=SIZE, notifications=True) as pilot:
        await opens(pilot, app, "U", UpgradeScreen)
        await wait_for(pilot, lambda: app.screen.checked and app.screen.mine is not None)
        await pilot.press("a")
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


async def test_nor_is_the_install_of_a_tool(app, monkeypatch, held):
    began, gate = held
    st = tools.ToolStatus("yazi", "", "", "", None, [], ["brew", "install", "yazi"])

    def install(name, **kw):
        began.set()
        assert gate.wait(60)
        return tools.InstallResult(name, "failed", error="no")

    monkeypatch.setattr(tools, "status_of", lambda name, panes=None: st)
    monkeypatch.setattr(tools, "install", install)
    async with app.run_test(size=SIZE) as pilot:
        await opens(pilot, app, "comma", SettingsScreen)
        app.screen.query_one("#tool-yazi-install", Button).press()
        await wait_for(pilot, lambda: isinstance(app.screen, Confirm))
        await pilot.press("y")
        await wait_for(pilot, began.is_set)
        await pilot.press("ctrl+q")
        assert not app._exit
        gate.set()
        await wait_for(pilot, lambda: not app.installs)
        await settle(pilot, app)
        await pilot.press("ctrl+q")
        await quits(pilot, app)
