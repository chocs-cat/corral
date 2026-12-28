"""Picking the TUI's theme in the command palette, which saves it at once
(DEC-62), and what else may be writing the config file then."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest
from textual.command import CommandList, CommandPalette
from textual.widgets import Button, Input

from corral import config, ops, plugin, releases
from corral.tui.app import Confirm, CorralApp, PluginOffer
from corral.tui.settings import SettingsScreen
from corral.tui.upgrades import Standstill, UpgradeScreen
from tests.tui_helpers import settle, wait_for

SIZE = (150, 45)


@pytest.fixture
def file(tmp_path, root) -> Path:
    p = tmp_path / "c.toml"
    p.write_text(
        f'# mine\nroot = "{root}"  # here\nscan_depth = 2\nunknown = 1\n\n'
        "[plugin]\ninstall = false  # no\n"
    )
    return p


def app_for(herdr, file: Path) -> CorralApp:
    return CorralApp(config.load(file), herdr, config_path=file)


async def search(pilot, app, text: str) -> None:
    """Choose the palette's only match for `text`."""
    await wait_for(pilot, lambda: isinstance(app.screen, CommandPalette))
    box = app.screen
    box.query_one(Input).value = text
    await wait_for(
        pilot,
        lambda: [text in str(o.prompt) for o in box.query_one(CommandList).options] == [True],
    )
    await pilot.press("down", "enter")
    await wait_for(pilot, lambda: app.screen is not box)


async def pick(pilot, app, theme: str) -> None:
    await pilot.press("ctrl+p")
    await search(pilot, app, "Theme")
    await search(pilot, app, f"corral-{theme}")
    await wait_for(pilot, lambda: app.theme == f"corral-{theme}")


@pytest.fixture
def held(monkeypatch):
    """Saving a theme waits; the two events: it has begun, and it may go on.
    Then the themes saved, in order."""
    began, gate, saved, real = threading.Event(), threading.Event(), [], ops.set_setting

    def set_setting(h, key, text, *args, **kw):
        began.set()
        gate.wait(60)
        saved.append(text)
        return real(h, key, text, *args, **kw)

    monkeypatch.setattr(ops, "set_setting", set_setting)
    yield began, gate, saved
    gate.set()


async def test_a_pick_is_saved_and_there_at_the_next_start(herdr, file):
    before = file.read_text()
    app = app_for(herdr, file)
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        assert app.theme == "corral-dark"
        await pick(pilot, app, "light")
        await settle(pilot, app)
        assert app.cfg.tui_theme == "light"
    after = file.read_text()
    assert after.startswith(before.rstrip("\n"))  # comments, unknown keys and all
    assert after[len(before.rstrip("\n")) :].split() == ["[tui]", "theme", "=", '"light"']
    again = app_for(herdr, file)
    async with again.run_test(size=SIZE):
        assert again.theme == "corral-light"
        assert file.read_text() == after  # starting saves nothing


async def test_picks_are_saved_in_order(herdr, file, held):
    began, gate, saved = held
    app = app_for(herdr, file)
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        for theme in ("light", "dark", "light"):
            await pick(pilot, app, theme)
        assert began.is_set()
        gate.set()
        await settle(pilot, app)
    assert saved == ["light", "dark", "light"]
    assert config.load_file(file).tui_theme == "light"


async def test_quitting_waits_for_every_save_asked_for(herdr, root, file, held):
    """The first is being written, the others wait behind it (#324)."""
    began, gate, saved = held
    app = app_for(herdr, file)
    async with app.run_test(size=SIZE, notifications=True) as pilot:
        await settle(pilot, app)
        await pick(pilot, app, "light")
        await wait_for(pilot, began.is_set)
        await pick(pilot, app, "dark")
        app.move_to("courses")
        await pilot.press("f", "q", "q")
        await wait_for(
            pilot, lambda: app._exit or any("saved" in n.message for n in app._notifications)
        )
        assert not app._exit
        gate.set()
        await wait_for(pilot, lambda: app._exit)
    assert saved == ["light", "dark"]
    now = config.load_file(file)
    assert (now.tui_theme, now.favorites) == ("dark", (str(root / "courses"),))


async def test_a_save_that_fails_while_quitting_is_said_in_the_terminal(herdr, file, held):
    began, gate, _ = held
    app = app_for(herdr, file)
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        await pick(pilot, app, "light")
        await wait_for(pilot, began.is_set)
        file.write_text("[nope\n")
        await pilot.press("q")
        gate.set()
        await wait_for(pilot, lambda: app._exit)
        assert "Theme not saved" in " ".join(str(r) for r in app._exit_renderables)


async def test_a_pick_that_cant_be_saved_stays_on_and_says_so(herdr, file):
    app = app_for(herdr, file)
    async with app.run_test(size=SIZE, notifications=True) as pilot:
        await settle(pilot, app)
        broken = "[nope\n"
        file.write_text(broken)
        await pick(pilot, app, "light")
        await settle(pilot, app)
        assert "Theme not saved" in [n.title for n in app._notifications]
        assert app.theme == "corral-light"
        assert app.cfg.tui_theme == "dark"
    assert file.read_text() == broken


async def test_a_pick_over_open_settings_outlives_their_save(herdr, file):
    app = app_for(herdr, file)
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        await pilot.press("comma")
        await wait_for(pilot, lambda: isinstance(app.screen, SettingsScreen))
        await settle(pilot, app)
        app.screen.query_one("#scan-depth", Input).value = "4"
        await pick(pilot, app, "light")
        await settle(pilot, app)
        await pilot.press("ctrl+s")
        await wait_for(pilot, lambda: not isinstance(app.screen, SettingsScreen))
        await settle(pilot, app)
        assert (app.theme, app.cfg.tui_theme) == ("corral-light", "light")
    saved = config.load_file(file)
    assert (saved.tui_theme, saved.scan_depth) == ("light", 4)


async def test_a_pick_while_dont_ask_again_is_saved(herdr, file, monkeypatch):
    """The answer has read the file when the theme is picked: both are kept."""
    file.write_text(file.read_text().replace("install = false", "install = true"))
    offer = plugin.Decision(plugin.PluginStatus("codex", "Codex", True), plugin.OFFER)
    monkeypatch.setattr(plugin, "decide", lambda: [offer])
    read, gate, real = threading.Event(), threading.Event(), config.save

    def save(*args, **kw):
        if not read.is_set():
            read.set()
            gate.wait(60)
        return real(*args, **kw)

    monkeypatch.setattr(config, "save", save)
    app = app_for(herdr, file)
    async with app.run_test(size=SIZE) as pilot:
        try:
            await wait_for(pilot, lambda: isinstance(app.screen, PluginOffer))
            await wait_for(pilot, lambda: app.plugin_look_state == "asking")
            app.screen.dismiss("never")
            await wait_for(pilot, read.is_set)
            await pick(pilot, app, "light")
        finally:
            gate.set()
        await settle(pilot, app)
    saved = config.load_file(file)
    assert (saved.plugin_install, saved.tui_theme) == (False, "light")


async def start_upgrade(pilot, app) -> None:
    await wait_for(pilot, lambda: app.scanned)
    await pilot.press("U")
    await wait_for(pilot, lambda: isinstance(app.screen, UpgradeScreen) and app.screen.mine)
    await wait_for(pilot, lambda: app.screen.checked)
    app.screen.query_one("#u-corral-upgrade", Button).press()
    await wait_for(pilot, lambda: isinstance(app.screen, Confirm))
    await pilot.press("y")
    await wait_for(pilot, lambda: isinstance(app.screen, Standstill))


@pytest.mark.parametrize("late", [False, True])
async def test_corrals_upgrade_waits_for_the_save(herdr, file, held, uv, machine, late):
    """Late: chosen in the palette, but not run yet, when the upgrade begins."""
    began, gate, _ = held
    app = app_for(herdr, file)
    async with app.run_test(size=SIZE) as pilot:
        if late:
            stand_still = app.stand_still

            def and_a_pick() -> None:
                stand_still()
                app.call_later(app.action_toggle_dark)

            app.stand_still = and_a_pick
        else:
            await pick(pilot, app, "light")
        await start_upgrade(pilot, app)
        await wait_for(
            pilot,
            lambda: "saving the theme" in str(app.screen.query_one("#standstill-text").render()),
        )
        assert began.is_set()
        assert machine.runs == []
        app.search_themes()  # as a *Theme* chosen just before would
        await pilot.pause()
        assert isinstance(app.screen, Standstill)
        gate.set()
        await wait_for(pilot, lambda: app._exit)
    assert isinstance(app.return_value, releases.Upgraded)
    assert config.load_file(file).tui_theme == "light"
