"""The mouse in the TUI (DEC-45)."""

import asyncio

import pytest
from textual.events import Click, MouseScrollUp
from textual.geometry import Offset
from textual.widgets import DataTable, OptionList, Select, SelectionList, Switch, TabbedContent
from textual.widgets._footer import FooterKey
from textual.widgets._select import SelectOverlay
from textual.widgets._tabs import Underline

from corral import ops
from corral.tui.app import AgentPicker, CommandPicker, CorralApp, Log, ProjectTable, StopPicker
from corral.tui.mouse import Button
from corral.tui.settings import SettingsScreen, SwitchLabel
from tests.tui_helpers import LIMIT_S, focus_on, open_filter, settle, wait_for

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


async def click_key(pilot, app, description: str, button: int = 1) -> None:
    """Click a key in the screen's bar. A redraw of the bar can replace the key
    while the click is on its way (#207), so click until one lands on it."""
    screen = app.screen
    async with asyncio.timeout(LIMIT_S):
        while app.screen is screen:
            keys = [k for k in screen.query(FooterKey) if k.description == description and k.region]
            if keys and await pilot.click(keys[0], button=button):
                return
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
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        await click_key(pilot, app, "Settings", button)
        await settle(pilot, app)
        assert len(app.screen_stack) == 1
        await click_key(pilot, app, "Settings")
        await wait_for(pilot, lambda: isinstance(app.screen, SettingsScreen))
        await settle(pilot, app)
        settings = app.screen
        await click_key(pilot, app, "Cancel", button)  # its bar isn't a KeysBar
        await settle(pilot, app)
        assert app.screen is settings
        assert await pilot.click(settings.query_one("#cancel", Button), button=button)
        await settle(pilot, app)
        assert app.screen is settings
        assert await pilot.click("#cancel")
        await wait_for(pilot, lambda: len(app.screen_stack) == 1)


@pytest.mark.parametrize("button", [MIDDLE, RIGHT])
async def test_only_the_left_button_picks_in_a_dialogs_list(herdr, cfg, button):
    app = CorralApp(cfg, herdr)
    ops.up(herdr, cfg, cfg.root / "courses")
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        app.move_to("courses")
        for key, dialog, picker in (
            ("a", AgentPicker, "#efforts"),
            ("c", CommandPicker, "#commands"),
            ("s", StopPicker, "#agents"),
        ):
            await pilot.press(key)
            await wait_for(pilot, lambda dialog=dialog: isinstance(app.screen, dialog))
            await settle(pilot, app)
            screen = app.screen
            at = (3, 1)  # inside its border
            box = screen.query_one(picker, OptionList)
            await wait_for(pilot, lambda box=box: bool(box.region) and box.option_count > 0)
            assert await pilot.click(box, offset=at, button=button)
            await settle(pilot, app)
            assert app.screen is screen
            if isinstance(box, SelectionList):
                assert box.selected == []
            assert await pilot.click(box, offset=at)
            if isinstance(box, SelectionList):
                await wait_for(pilot, lambda box=box: len(box.selected) == 1)
            else:
                await wait_for(pilot, lambda screen=screen: app.screen is not screen)
            while len(app.screen_stack) > 1:
                app.screen.dismiss(None)
                await settle(pilot, app)


@pytest.mark.parametrize("button", [MIDDLE, RIGHT])
async def test_only_the_left_button_flips_a_switch(herdr, cfg, button):
    app = CorralApp(cfg, herdr)
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        await pilot.press("comma")
        await wait_for(pilot, lambda: isinstance(app.screen, SettingsScreen))
        await settle(pilot, app)
        switch = app.screen.query_one("#nested-folders", Switch)
        [label] = [w for w in app.screen.query(SwitchLabel) if w.parent is switch.parent]
        for target in (switch, label):
            before = switch.value
            assert await pilot.click(target, button=button)
            await settle(pilot, app)
            assert switch.value is before
            assert await pilot.click(target)
            await wait_for(pilot, lambda before=before: switch.value is not before)


@pytest.mark.parametrize("button", [MIDDLE, RIGHT])
async def test_only_the_left_button_acts_on_tabs_tables_and_drop_downs(herdr, cfg, button):
    app = CorralApp(cfg, herdr)
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        await pilot.press("comma")
        await wait_for(pilot, lambda: isinstance(app.screen, SettingsScreen))
        await settle(pilot, app)
        screen = app.screen
        tabs = screen.query_one("#tabs", TabbedContent)

        async def only_left(target, at, state) -> None:
            before = state()
            assert await pilot.click(target, offset=at, button=button)
            await settle(pilot, app)
            assert state() == before
            assert await pilot.click(target, offset=at)
            await wait_for(pilot, lambda: state() != before)
            await settle(pilot, app)

        table = screen.query_one("#builtin-table", DataTable)
        models = next(p.id for p in tabs.query("TabPane") if table in p.query(DataTable))
        await only_left(tabs.get_tab(models), (0, 0), lambda: tabs.active)
        await wait_for(pilot, lambda: bool(table.region) and table.row_count > 2)
        await only_left(table, (3, 3), lambda: table.cursor_row)

        line = screen.query_one(Underline)
        utility = tabs.get_tab("tab-utility")
        await only_left(line, (utility.region.x - line.region.x + 1, 0), lambda: tabs.active)
        assert tabs.active == "tab-utility"

        box = screen.query_one("#util-shape", Select)
        await wait_for(pilot, lambda: bool(box.region))
        await only_left(box.query_one("#label"), (0, 0), lambda: box.expanded)
        overlay = box.query_one(SelectOverlay)
        await wait_for(pilot, lambda: bool(overlay.region))
        other = next(i for i in range(overlay.option_count) if i != overlay.highlighted)
        await only_left(overlay, (3, 1 + other), lambda: box.value)
