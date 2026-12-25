"""The mouse in the TUI (DEC-45)."""

import pytest
from textual.events import Click, MouseScrollUp
from textual.geometry import Offset
from textual.widgets import DataTable
from textual.widgets._footer import FooterKey

from corral.tui.app import CorralApp, Log, ProjectTable
from corral.tui.mouse import Button
from corral.tui.settings import SettingsScreen
from tests.tui_helpers import focus_on, open_filter, settle, wait_for

SIZE = (150, 40)
MIDDLE, RIGHT = 2, 3


def place(app, rel: str, column: str = "project", text: str = "") -> tuple[int, int]:
    """Where a cell of the list is, or the text in it."""
    table = app.query_one(ProjectTable)
    region = table._get_cell_region(table.get_cell_coordinate(rel, column))
    into = str(table.get_cell(rel, column)).index(text) if text else 0
    return region.x + table.cell_padding + into, region.y


async def click(pilot, app, rel: str, column: str = "project", text: str = "", **kw) -> None:
    assert await pilot.click(ProjectTable, offset=place(app, rel, column, text), **kw)
    await settle(pilot, app)


def opened(herdr) -> list[str]:
    return [w["label"] for w in herdr.ws.values()]


async def test_a_click_selects_and_a_double_click_opens_whatever_the_column(herdr, cfg):
    app = CorralApp(cfg, herdr)
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        for column in ("project", "project", "ws", "branch"):
            await click(pilot, app, "courses", column)
            assert app.current_rel() == "courses"
        assert opened(herdr) == []
        await click(pilot, app, "scratch", "branch", times=2)
        assert opened(herdr) == ["scratch"]


async def test_a_double_click_opens_only_the_project_clicked_first(herdr, cfg):
    app = CorralApp(cfg, herdr)
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        await click(pilot, app, "courses")
        # as if a refresh had moved this row there
        at = app.query_one(ProjectTable).region.offset + Offset(*place(app, "scratch"))
        second = Click(None, *at, 0, 0, 1, False, False, False, *at, chain=2)
        app.screen._forward_event(second)
        await settle(pilot, app)
        assert (app.current_rel(), opened(herdr)) == ("scratch", [])
        for button in (MIDDLE, RIGHT):
            await click(pilot, app, "courses", times=2, button=button)
        assert (app.current_rel(), opened(herdr)) == ("scratch", [])


async def test_a_click_on_the_fold_marker_folds_and_never_opens(herdr, cfg):
    app = CorralApp(cfg, herdr)
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        table = app.query_one("#projects", DataTable)
        await click(pilot, app, "shop", text="▸")
        assert app.current_rel() == "shop"
        assert "shop/api" in table.rows
        await click(pilot, app, "shop", text="▾")
        assert "shop/api" not in table.rows
        await click(pilot, app, "shop", text="▸", times=2)  # there and back
        assert "shop/api" not in table.rows
        assert opened(herdr) == []


async def test_the_log_scrolls_with_the_wheel_but_never_has_the_focus(herdr, cfg):
    app = CorralApp(cfg, herdr)
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        log = app.query_one(Log)
        for i in range(50):
            app.log_line(str(i))
        await wait_for(pilot, lambda: log.max_scroll_y > 0 and log.scroll_y == log.max_scroll_y)
        assert await pilot.click(Log)
        await pilot.press("tab")
        assert app.focused is app.query_one(ProjectTable)
        assert await pilot._post_mouse_events([MouseScrollUp], Log)
        await wait_for(pilot, lambda: log.scroll_y < log.max_scroll_y)
        await open_filter(pilot, app)
        assert await pilot.click(Log)
        await focus_on(pilot, app, "filter")


@pytest.mark.parametrize("button", [MIDDLE, RIGHT])
async def test_only_the_left_button_presses_keys_and_buttons(herdr, cfg, button):
    app = CorralApp(cfg, herdr)

    def key(description: str) -> FooterKey:
        return next(k for k in app.screen.query(FooterKey) if k.description == description)

    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        assert await pilot.click(key("Settings"), button=button)
        await settle(pilot, app)
        assert len(app.screen_stack) == 1
        assert await pilot.click(key("Settings"))
        await wait_for(pilot, lambda: isinstance(app.screen, SettingsScreen))
        await wait_for(pilot, lambda: bool(app.screen.query(FooterKey)))
        await settle(pilot, app)
        settings = app.screen
        # its bar is Textual's own Footer
        for target in (key("Cancel"), settings.query_one("#cancel", Button)):
            assert await pilot.click(target, button=button)
            await settle(pilot, app)
            assert app.screen is settings
        assert await pilot.click("#cancel")
        await wait_for(pilot, lambda: len(app.screen_stack) == 1)
