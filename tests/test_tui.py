"""Drive the TUI headlessly against the fake herdr."""

import asyncio
import json
import math
import os
import shutil
import threading
from dataclasses import replace
from itertools import pairwise

import pytest
from catkit_py.tui import STYLES, FixedHeader, KeysBar, KeysPanel
from textual.binding import Binding
from textual.events import Key, MouseScrollDown
from textual.widgets import DataTable, Input, OptionList, RichLog, Static
from textual.widgets._footer import FooterKey
from textual.widgets._header import HeaderTitle

from corral import cli, config, ops
from corral.tui import dialogs
from corral.tui.app import (
    AgentPicker,
    CommandPicker,
    Confirm,
    CorralApp,
    Details,
    Log,
    ProjectTable,
)
from corral.tui.dialogs import ConfirmAgain
from corral.tui.keys import GROUPS
from corral.tui.mouse import Footer
from corral.tui.upgrades import UpgradeScreen
from tests.fake_herdr import FakeHerdr, fail
from tests.tui_helpers import LIMIT_S, open_filter, pick_agent, settle, wait_for

B = "•"


def rows(app):
    return [str(k.value) for k in app.query_one("#projects").rows]


async def test_tree_folds_and_open_builds_nested_workspace(herdr, cfg):
    app = CorralApp(cfg, herdr)
    async with app.run_test(size=(150, 40)) as pilot:
        await settle(pilot, app)
        assert rows(app) == ["~", "Archive", "courses", "cSolveWordle", "MCPs", "scratch", "shop"]
        app.move_to("shop")
        await pilot.press("right")
        assert "shop/api" in rows(app)
        await pilot.press("right")  # step into the first child
        assert app.current_rel() == "shop/api"
        await pilot.press("enter")
        await settle(pilot, app)
        assert [w["label"] for w in herdr.ws.values()] == ["shop/api"]
        assert app.st("shop/api").ws is not None
        await pilot.press("left")  # to the parent
        await pilot.press("left")  # fold it
        assert "shop/api" not in rows(app)
        await pilot.press("space")  # space toggles the fold
        assert "shop/api" in rows(app)


@pytest.mark.parametrize("key", ["enter", "u"])
async def test_only_o_leaves_corral(herdr, cfg, monkeypatch, key):
    app = CorralApp(cfg, herdr)
    notes = []
    monkeypatch.setattr(app, "notify", lambda message, **kw: notes.append(message))
    async with app.run_test(size=(150, 40)) as pilot:
        await settle(pilot, app)
        app.move_to("courses")
        await pilot.press("o")  # nothing to switch to
        await settle(pilot, app)
        assert "press enter" in notes[-1]
        assert not herdr.ws
        await pilot.press(key)
        await settle(pilot, app)
        (ws,) = herdr.ws
        before = dict(herdr.tabs)
        await pilot.press(key)
        await settle(pilot, app)
        assert "press o" in notes[-1]
        assert herdr.focused == []
        assert herdr.tabs == before
        await pilot.press("o")
        await settle(pilot, app)
        assert herdr.focused == [ws]


async def test_a_workspace_opened_since_the_last_refresh_is_not_switched_to(
    herdr, cfg, monkeypatch
):
    app = CorralApp(cfg, herdr)
    notes = []
    monkeypatch.setattr(app, "notify", lambda message, **kw: notes.append(message))
    async with app.run_test(size=(150, 40)) as pilot:
        await settle(pilot, app)
        app.move_to("courses")
        monkeypatch.setattr(app, "action_refresh", lambda: None)
        ops.up(herdr, cfg, cfg.root / "courses", focus=False)
        await pilot.press("enter")
        await settle(pilot, app)
    assert "press o" in notes[-1]
    assert herdr.focused == []
    assert len(herdr.ws) == 1


async def test_plain_nested_folder_shows_and_opens(herdr, cfg, root):
    (root / "scratch" / "drafts").mkdir()
    cfg.nested_folders = True  # DEC-24
    app = CorralApp(cfg, herdr)
    async with app.run_test(size=(150, 40)) as pilot:
        await settle(pilot, app)
        table = app.query_one("#projects", DataTable)
        assert table.get_cell("scratch", "project").plain.endswith("scratch/ · 1 folder")
        assert table.get_cell("shop", "project").plain.endswith("shop · 2 repos")
        app.move_to("scratch")
        await pilot.press("right")
        await pilot.press("right")  # step into the first child
        assert app.current_rel() == "scratch/drafts"
        await pilot.press("enter")
        await settle(pilot, app)
        assert [w["label"] for w in herdr.ws.values()] == ["scratch/drafts"]
        want = str((root / "scratch" / "drafts").resolve())
        assert all(p["cwd"] == want for p in herdr.panes.values())


async def test_header_stays_one_line_and_uses_bullet(herdr, cfg):
    app = CorralApp(cfg, herdr)
    async with app.run_test(size=(150, 40)) as pilot:
        await settle(pilot, app)
        assert app.format_title(app.title, app.sub_title).plain.endswith(f" {B} {app.sub_title}")
        await pilot.click(HeaderTitle)
        await pilot.pause()
        assert app.query_one(FixedHeader).outer_size.height == 1


async def test_home_stays_first_and_opens_as_tilde(herdr, cfg, root, home):
    ops.up(herdr, cfg, root / "scratch")  # an open workspace sorts to the top...
    app = CorralApp(cfg, herdr)
    async with app.run_test(size=(150, 40)) as pilot:
        await settle(pilot, app)
        assert rows(app)[:2] == ["~", "scratch"]  # ...but below ~
        app.move_to("~")
        await pilot.press("enter")
        await settle(pilot, app)
        ws = next(k for k, w in herdr.ws.items() if w["label"] == "~")
        assert {p["cwd"] for p in herdr.panes.values() if p["ws"] == ws} == {str(home.resolve())}
        assert app.st("~").ws is not None


async def test_add_agent_twice_suffixes(herdr, cfg):
    ws = ops.up(herdr, cfg, cfg.root / "courses").workspace
    app = CorralApp(cfg, herdr)
    async with app.run_test(size=(150, 40)) as pilot:
        await settle(pilot, app)
        app.move_to("courses")
        for _ in range(2):
            await pilot.press("a")
            await pick_agent(pilot, app)  # sonnet (default) -> medium
            await wait_for(pilot, lambda: isinstance(app.screen, CommandPicker))
            await pilot.press("enter")  # "No command" is preselected
            await settle(pilot, app)
        tabs = [t["label"] for t in herdr.tabs.values() if t["ws"] == ws]
        assert tabs[-2:] == [f"Sonnet{B}medium-2", f"Sonnet{B}medium-3"]
        assert herdr.prompts == []


async def test_add_agent_skips_the_command_step_without_commands(herdr, cfg):
    cfg.favorite_commands = ()
    app = CorralApp(cfg, herdr)
    notes = []
    app.notify = lambda message, **kw: notes.append(message)
    async with app.run_test(size=(80, 24)) as pilot:
        await settle(pilot, app)
        app.move_to("courses")
        await wait_for(pilot, lambda: footer(app) == FIXED - {"Command"})
        await pilot.press("c")  # nothing to send: says so
        assert any("No favorite commands" in n for n in notes)
        assert len(app.screen_stack) == 1
        await pilot.press("a")
        await pick_agent(pilot, app)
        await wait_for(pilot, lambda: bool(herdr.agents))
        assert len(app.screen_stack) == 1
        await settle(pilot, app)


@pytest.mark.parametrize("key", ["a", "c"])
async def test_both_routes_send_the_command_to_a_new_agent(herdr, cfg, clock, key):
    """`a` picks it last, `c` first; with a workspace or without (`scratch`)."""
    cfg.favorite_commands = ("/corral:orchestrator", "/review [b]")
    old = ops.up(herdr, cfg, cfg.root / "courses").workspace
    app = CorralApp(cfg, herdr)
    async with app.run_test(size=(80, 24)) as pilot:
        await settle(pilot, app)
        for n, rel in enumerate(("courses", "scratch"), 1):
            app.move_to(rel)
            await pilot.press(key)
            if key == "a":
                await pick_agent(pilot, app)
                await wait_for(pilot, lambda: isinstance(app.screen, CommandPicker))
                await pilot.press("down", "down", "enter")  # past "No command"
            else:
                await wait_for(pilot, lambda: isinstance(app.screen, CommandPicker))
                await pilot.press("down", "enter")
                await pick_agent(pilot, app)
            await wait_for(pilot, lambda n=n: len(herdr.prompts) == n)
            await settle(pilot, app)
    assert [text for _, text in herdr.prompts] == ["/review [b]"] * 2
    first, second = (herdr.panes[pane] for pane, _ in herdr.prompts)
    assert (first["ws"], herdr.tabs[first["tab"]]["label"]) == (old, f"Sonnet{B}medium-2")
    assert herdr.ws[second["ws"]]["label"] == "scratch"
    assert len(herdr.agents) == 3  # the one there before, and one for each command


@pytest.mark.parametrize("key", ["a", "c"])
async def test_escape_goes_back_a_step_and_cancels_on_the_first(herdr, cfg, key):
    cfg.favorite_commands = ("/a", "/b")
    app = CorralApp(cfg, herdr)
    async with app.run_test(size=(80, 24)) as pilot:
        await settle(pilot, app)
        app.move_to("courses")

        def at(dialog, box: str, chosen: str = "") -> bool:
            """Whether that list has the keys, on that choice."""
            shown = app.focused
            if not (isinstance(app.screen, dialog) and isinstance(shown, OptionList)):
                return False
            option = shown.highlighted_option if shown.id == box else None
            return option is not None and chosen in (option.id or str(option.prompt))

        await pilot.press(key)
        if key == "a":
            await pick_agent(pilot, app, effort=("down",))  # medium -> high
            await wait_for(pilot, lambda: at(CommandPicker, "commands", "No command"))
            await pilot.press("escape")
            await wait_for(pilot, lambda: at(AgentPicker, "efforts", "high"))
            await pilot.press("escape")
            await wait_for(pilot, lambda: at(AgentPicker, "models", "sonnet"))
        else:
            await wait_for(pilot, lambda: at(CommandPicker, "commands", "/a"))
            await pilot.press("down", "enter")
            await wait_for(pilot, lambda: at(AgentPicker, "models"))
            await pilot.press("enter")
            await wait_for(pilot, lambda: at(AgentPicker, "efforts"))
            await pilot.press("escape")
            await wait_for(pilot, lambda: at(AgentPicker, "models"))
            await pilot.press("escape")
            await wait_for(pilot, lambda: at(CommandPicker, "commands", "/b"))
        assert len(app.screen_stack) == 2
        await pilot.press("escape")
        await wait_for(pilot, lambda: len(app.screen_stack) == 1)
        await settle(pilot, app)
        assert herdr.ws == {}


async def test_the_details_scroll_and_the_log_shrinks_on_a_short_terminal(herdr, cfg):
    cfg.default_agents = ("opus/high", "opus/low", "sonnet/high", "sonnet/low", "haiku/low")
    ops.up(herdr, cfg, cfg.root / "courses")
    app = CorralApp(cfg, herdr)
    async with app.run_test(size=(80, 24)) as pilot:
        await settle(pilot, app)
        app.move_to("courses")
        pane, log = app.query_one(Details), app.query_one(Log)
        await wait_for(pilot, lambda: pane.max_scroll_y > 0 and "Scroll" in footer(app))
        assert log.outer_size.height == 5
        await pilot.press("ctrl+d", "ctrl+d", "ctrl+d")
        await wait_for(pilot, lambda: pane.scroll_y == pane.max_scroll_y)
        assert app.focused is app.query_one(ProjectTable)
        app.action_refresh()
        await settle(pilot, app)
        assert pane.scroll_y == pane.max_scroll_y  # a refresh keeps the place
        await pilot.press("ctrl+u")
        await wait_for(pilot, lambda: pane.scroll_y < pane.max_scroll_y)
        assert await pilot._post_mouse_events([MouseScrollDown], Details)
        await wait_for(pilot, lambda: pane.scroll_y > 0)
        app.move_to("scratch")  # another project starts at the top
        await wait_for(pilot, lambda: pane.scroll_y == 0 and "Scroll" not in footer(app))
        await pilot.resize_terminal(80, 40)
        await wait_for(pilot, lambda: log.outer_size.height == 10)


async def test_a_command_not_delivered_is_reported_and_the_tab_stays(
    herdr, cfg, clock, monkeypatch
):
    herdr.status_seq["claude-orch-sonnet-medium"] = ["blocked"]
    app = CorralApp(cfg, herdr)
    notes = []
    monkeypatch.setattr(app, "notify", lambda message, **kw: notes.append((message, kw)))
    async with app.run_test(size=(80, 24)) as pilot:
        await settle(pilot, app)
        app.move_to("courses")
        await pilot.press("c")
        await wait_for(pilot, lambda: isinstance(app.screen, CommandPicker))
        await pilot.press("enter")
        await pick_agent(pilot, app)
        await wait_for(pilot, lambda: "Command not sent" in [kw.get("title") for _, kw in notes])
        await settle(pilot, app)
    assert "courses, 💎: " in notes[-1][0]
    assert "trust" in notes[-1][0]
    assert herdr.prompts == []
    assert "💎" in [t["label"] for t in herdr.tabs.values()]


@pytest.mark.parametrize("fails", [False, True])
@pytest.mark.parametrize("op", ["up", "utility", "add", "stop", "close"])
async def test_the_log_ends_in_failed_when_part_of_an_operation_failed(
    herdr, cfg, monkeypatch, op, fails
):
    ws = ""
    if op in ("stop", "close"):
        ws = ops.up(herdr, cfg, cfg.root / "courses", agents=["sonnet", "opus/high"]).workspace
    if fails and op == "up":
        herdr.fail_start.add("claude")
    elif fails and op in ("utility", "add"):
        herdr.fail_run.add("true")  # what the utility tab's panes run
    elif fails:
        name = {"stop": "close_pane", "close": "close_workspace"}[op]
        real, stuck = getattr(herdr, name), []

        def close(target):
            if not stuck:  # only the first one won't go
                stuck.append(target)
                raise fail("internal", "won't close")
            real(target)

        monkeypatch.setattr(herdr, name, close)
    app = CorralApp(cfg, herdr)
    async with app.run_test(size=(150, 40)) as pilot:
        await settle(pilot, app)
        app.move_to("courses")
        if op == "up":
            await pilot.press("enter")
        elif op == "utility":
            await pilot.press("u")
        elif op == "add":  # builds the workspace, utility tab included
            app.start_agent(app.node("courses"), "sonnet/medium")
        elif op == "stop":
            app.run_op("courses", "stop", ops.stop, cfg, list(herdr.agents), ws=ws)
        else:
            await pilot.press("x")
            await wait_for(pilot, lambda: isinstance(app.screen, Confirm))
            await pilot.press("y")
        await settle(pilot, app)
        last = app.query_one("#log", RichLog).lines[-1].text.strip()
    assert last == ("✗ failed" if fails else "✓ done")
    if op == "stop":
        assert len(herdr.agents) == (1 if fails else 0)  # the other one still went


async def test_close_asks_first(herdr, cfg):
    ws = ops.up(herdr, cfg, cfg.root / "courses").workspace
    app = CorralApp(cfg, herdr)
    async with app.run_test(size=(150, 40)) as pilot:
        await settle(pilot, app)
        app.move_to("courses")
        await pilot.press("x")
        await wait_for(pilot, lambda: isinstance(app.screen, Confirm))
        assert isinstance(app.screen, Confirm)
        assert "would close" in app.screen.body
        await pilot.press("n")
        await settle(pilot, app)
        assert ws in herdr.ws
        await pilot.press("x")
        await wait_for(pilot, lambda: isinstance(app.screen, Confirm))
        await pilot.press("y")
        await settle(pilot, app)
        assert ws not in herdr.ws


async def test_filter_keeps_ancestors(herdr, cfg):
    app = CorralApp(cfg, herdr)
    async with app.run_test(size=(150, 40)) as pilot:
        await settle(pilot, app)
        await open_filter(pilot, app, "game")
        await pilot.press("enter")
        found = ["Archive", "Archive/2024", "Archive/2024/game-jam"]
        await wait_for(pilot, lambda: rows(app) == found)
        await pilot.press("escape")
        await wait_for(pilot, lambda: "courses" in rows(app))


async def click_key(pilot, app, description, until):
    """Click the key in the bar until `until()` holds. A redraw of the bar can
    replace the key while the click is on its way: the click then lands on the
    new one, or on nothing (#207)."""

    def shown():
        return [k for k in app.screen.query(FooterKey) if k.description == description and k.region]

    async with asyncio.timeout(LIMIT_S):
        while not until():
            if keys := shown():
                await pilot.click(keys[0])
            await settle(pilot, app)


async def test_the_filter_shows_its_own_keys_and_leads_to_the_list(herdr, cfg):
    app = CorralApp(cfg, herdr)
    async with app.run_test(size=(80, 24)) as pilot:
        await settle(pilot, app)
        table, box = app.query_one(ProjectTable), app.query_one("#filter", Input)
        typing = {"List", "Clear filter"}
        await open_filter(pilot, app, "game")
        await wait_for(pilot, lambda: footer(app) == typing)
        await pilot.press("down")
        await wait_for(pilot, lambda: footer(app) >= {"Open", "Quit", "Clear filter"})
        assert app.focused is table
        assert rows(app) == ["Archive", "Archive/2024", "Archive/2024/game-jam"]

        await open_filter(pilot, app)  # both keys answer the mouse too
        await wait_for(pilot, lambda: footer(app) == typing)
        await click_key(pilot, app, "List", until=lambda: app.focused is table)
        assert app.filter_text == "game"
        await open_filter(pilot, app)
        await wait_for(pilot, lambda: footer(app) == typing)
        await click_key(pilot, app, "Clear filter", until=lambda: app.focused is table)
        assert not box.display
        assert "courses" in rows(app)


async def test_enter_closes_an_empty_filter(herdr, cfg):
    app = CorralApp(cfg, herdr)
    async with app.run_test(size=(80, 24)) as pilot:
        await settle(pilot, app)
        box = app.query_one("#filter", Input)
        await open_filter(pilot, app)
        assert box.display
        await pilot.press("enter")
        await wait_for(pilot, lambda: app.focused is app.query_one(ProjectTable))
        assert not box.display


async def test_workers_outliving_the_widgets_do_not_crash(herdr, cfg):
    """A refresh or details worker that runs while the app tears down its
    widgets (quit mid-refresh) must return quietly, not raise NoMatches."""
    app = CorralApp(cfg, herdr)
    async with app.run_test(size=(150, 40)) as pilot:
        await settle(pilot, app)
        await app.query_one("#main").remove()
        app.update_details()
        app.action_refresh()
        await settle(pilot, app)


async def test_letters_typed_right_after_the_slash_all_go_to_the_filter(herdr, cfg):
    app = CorralApp(cfg, herdr)
    async with app.run_test(size=(150, 40)) as pilot:
        await settle(pilot, app)
        # At once, as from a fast typist: `pilot.press` waits between keys.
        for key, char in [("slash", "/"), *((c, c) for c in "shop"), ("slash", "/"), ("a", "a")]:
            app.post_message(Key(key, char))
        await wait_for(pilot, lambda: app.filter_text == "shop/a")
        await settle(pilot, app)
        assert len(app.screen_stack) == 1
        assert app.favs == []
        assert herdr.ws == {}


async def test_main_screen_keys_do_nothing_behind_a_dialog(herdr, cfg):
    """App bindings apply on every screen: x/s/q in the agent picker must not
    act on the project list (or quit)."""
    ws = ops.up(herdr, cfg, cfg.root / "courses").workspace
    app = CorralApp(cfg, herdr)
    async with app.run_test(size=(150, 40)) as pilot:
        await settle(pilot, app)
        app.move_to("courses")
        await pilot.press("a")
        await wait_for(pilot, lambda: isinstance(app.screen, AgentPicker))
        await pilot.press("x", "s", "f", "K", "q")
        await settle(pilot, app)
        assert isinstance(app.screen, AgentPicker)
        assert app.is_running
        assert ws in herdr.ws
        assert app.favs == []


async def test_reveal_opens_the_folder_on_every_kind_of_row(mac, herdr, cfg, root, home, opener):
    ops.up(herdr, cfg, root / "courses")
    app = CorralApp(cfg, herdr)
    async with app.run_test(size=(150, 40)) as pilot:
        await settle(pilot, app)
        for rel, path in [
            ("courses", root / "courses"),  # open
            ("scratch", root / "scratch"),  # closed
            ("~", home),
            ("Archive", root / "Archive"),  # a plain folder
        ]:
            app.move_to(rel)
            await pilot.press("r")
            await settle(pilot, app)
            assert opener.calls[-1] == ["open", str(path.resolve())]
        assert len(opener.calls) == 4


async def test_reveal_works_without_herdr(mac, herdr, cfg, root, opener):
    herdr.unavailable = True
    app = CorralApp(cfg, herdr)
    async with app.run_test(size=(150, 40)) as pilot:
        await settle(pilot, app)
        app.move_to("scratch")
        await pilot.press("r")
        await settle(pilot, app)
        assert opener.calls == [["open", str((root / "scratch").resolve())]]


async def test_reveal_failure_notifies(mac, herdr, cfg, root, opener, monkeypatch):
    opener.result = "boom"
    app = CorralApp(cfg, herdr)
    notes = []
    monkeypatch.setattr(app, "notify", lambda message, **kw: notes.append((message, kw)))
    async with app.run_test(size=(150, 40)) as pilot:
        await settle(pilot, app)
        app.move_to("scratch")
        await pilot.press("r")
        await settle(pilot, app)
        assert ("boom", "Couldn't reveal scratch") in [(m, kw.get("title")) for m, kw in notes]
        # The log wraps the long line, so compare without whitespace.
        log = "".join("".join(line.text.split()) for line in app.query_one("#log", RichLog).lines)
        path = (root / "scratch").resolve()
        assert log.endswith("".join(f"$ reveal scratch FAILED '{path}' — boom ✗ failed".split()))


async def test_reveal_does_nothing_behind_another_screen(mac, herdr, cfg, opener):
    ops.up(herdr, cfg, cfg.root / "courses")
    app = CorralApp(cfg, herdr)
    async with app.run_test(size=(150, 40)) as pilot:
        await settle(pilot, app)
        app.move_to("courses")
        await pilot.press("a")
        await wait_for(pilot, lambda: isinstance(app.screen, AgentPicker))
        await pilot.press("r")
        await settle(pilot, app)
        assert opener.calls == []
        await pilot.press("escape")
        await wait_for(pilot, lambda: len(app.screen_stack) == 1)
        await pilot.press("comma")
        await wait_for(pilot, lambda: len(app.screen_stack) > 1)
        assert not app.check_action("reveal", ())


async def test_favorites_have_a_section_and_each_project_shows_once(herdr, cfg, root):
    # a nested, a top-level, a parent holding a favorite, and ~ (DEC-32)
    cfg.favorites = (str(root / "shop" / "api"), str(root / "courses"), str(root / "shop"), "~")
    app = CorralApp(cfg, herdr)
    async with app.run_test(size=(150, 40)) as pilot:
        await settle(pilot, app)
        favs = ["shop/api", "courses", "shop", "~"]
        assert rows(app) == [*favs, "Archive", "cSolveWordle", "MCPs", "scratch"]
        table = app.query_one("#projects", DataTable)
        assert table.get_cell("shop/api", "project").plain == "★   shop/api"
        assert table.get_cell("cSolveWordle", "project").plain == "    cSolveWordle"
        assert table.get_cell("shop", "project").plain.endswith("shop · 1 repo")
        app.move_to("shop")
        await pilot.press("right")  # unfolds without the favorite inside
        assert rows(app)[:5] == [*favs[:3], "shop/web-app", "~"]
        await pilot.press("left")
        assert rows(app)[:4] == favs
        app.query_one("#filter", Input).value = "o"  # matches in both sections
        await pilot.pause()
        assert rows(app) == [*favs[:3], "shop/web-app", "cSolveWordle"]
        app.action_clear_filter()
        app.move_to("shop/api")
        await pilot.press("enter")  # actions work on a favorite row
        await settle(pilot, app)
        assert [w["label"] for w in herdr.ws.values()] == ["shop/api"]
        app.move_to("scratch")
        await pilot.press("enter")
        await settle(pilot, app)
        # open workspaces don't move favorites; scratch sorts first below them
        assert rows(app) == [*favs, "scratch", "Archive", "cSolveWordle", "MCPs"]


@pytest.mark.parametrize("favorite", [False, True])
async def test_project_names_use_the_normal_text_colour(herdr, cfg, root, favorite):
    ops.up(herdr, cfg, root / "shop" / "api")  # an open, nested project
    if favorite:
        cfg.favorites = (str(root / "courses"), str(root / "MCPs"))
    app = CorralApp(cfg, herdr)
    async with app.run_test(size=(150, 40)) as pilot:
        await settle(pilot, app)
        table = app.query_one("#projects", DataTable)

        def colours(rel: str, text: str) -> set[str | None]:
            """The colours `text` is drawn in, on the project's row."""
            line = table.render_line(table.get_row_index(rel) + table.header_height)
            segments = [s for s in line if text in s.text]
            assert segments, f"{text!r} isn't on the row of {rel}"
            return {s.style.color.name if s.style and s.style.color else None for s in segments}

        normal = app.theme_variables["foreground"].lower()
        app.move_to("~")
        await pilot.pause()
        for rel in ("courses", "MCPs", "cSolveWordle", "Archive", "shop", "shop/api"):
            assert colours(rel, rel.rpartition("/")[2]) == {normal}, rel
        assert colours("shop/api", "●") == {"bright_black"}
        if favorite:
            assert colours("MCPs", "★") == {"yellow"}
        app.move_to("courses")  # under the cursor: like the rest of the row
        await pilot.pause()
        assert colours("courses", "courses") == colours("courses", "main") != {"yellow"}


async def test_each_agent_state_has_its_glyph_and_colour(herdr, cfg, root):
    """An idle agent is grey, and green is for one that is done (DEC-62)."""
    ops.up(herdr, cfg, root / "courses")
    [agent] = herdr.agents.values()
    app = CorralApp(cfg, herdr)
    async with app.run_test(size=(150, 40)) as pilot:
        await settle(pilot, app)
        for state, glyph, word in (
            ("working", "◐", "busy"),
            ("idle", "●", "muted"),
            ("done", "✓", "ok"),
            ("blocked", "!", "error"),
            ("unknown", "?", "muted"),
            ("not one corral knows", "?", "muted"),
        ):
            agent["status"] = state
            await app.action_refresh().wait()
            node = app.state["courses"]
            assert node.ws
            node.ws = replace(node.ws, agent_status=state)  # the fake's never changes
            app.render_table()
            table = app.query_one("#projects", DataTable)
            for column in ("dot", "agents"):
                cell = table.get_cell("courses", column)
                assert cell.plain.split()[0] == glyph, state
                styles = [cell.style, *(s.style for s in cell.spans)]
                assert STYLES[word] in styles, state
        app.busy.add("courses")
        app.render_table()
        dot = app.query_one("#projects", DataTable).get_cell("courses", "dot")
        assert (dot.plain, dot.style) == ("◐", STYLES["busy"])


async def test_an_exited_agent_leaves_the_agents_column_but_not_the_details(herdr, cfg):
    ws = ops.up(herdr, cfg, cfg.root / "courses", agents=["sonnet", "opus/high"]).workspace
    gone = next(p for p, a in herdr.agents.items() if "opus" in a["name"])
    del herdr.agents[gone]  # its TUI was quit; the tab stays open
    app = CorralApp(cfg, herdr)
    async with app.run_test(size=(150, 40)) as pilot:
        await settle(pilot, app)
        app.move_to("courses")
        await settle(pilot, app)
        assert [a.status for a in app.st("courses").agents].count("exited") == 1
        cell = str(app.query_one("#projects", DataTable).get_cell("courses", "agents"))
        assert "Sonnet" in cell
        assert "Opus" not in cell
        details = app.query_one("#details-text", Static)
        await wait_for(pilot, lambda: f"○ Opus{B}high  exited" in str(details.render()))
        assert ws in herdr.ws


async def test_the_keys_have_room_around_them_where_the_terminal_does(herdr, cfg):
    app = CorralApp(cfg, herdr)
    async with app.run_test(size=(150, 40)) as pilot:
        await settle(pilot, app)
        bar = app.query_one(KeysBar)

        def spacing() -> tuple[int, int, int]:
            """The bar's height, and the columns beside and between its keys."""
            first, second = list(bar.query(FooterKey))[:2]
            return (
                bar.outer_size.height,
                first.region.x - bar.region.x,
                second.region.x - first.region.right,
            )

        for size, want in {
            (120, 40): (3, 3, 3),
            (100, 40): (3, 2, 1),
            (80, 40): (3, 0, 1),
            (80, 24): (1, 0, 1),
            (150, 24): (1, 3, 3),
        }.items():
            await pilot.resize_terminal(*size)
            await wait_for(pilot, lambda want=want: bar_fits(app) and spacing() == want)
        await pilot.resize_terminal(150, 40)
        await pilot.press("U")  # another screen's keys
        await wait_for(pilot, lambda: isinstance(app.screen, UpgradeScreen))
        await wait_for(pilot, lambda: app.screen.query_one(Footer).outer_size.height == 3)
        await settle(pilot, app)


@pytest.fixture
def fav_file(tmp_path, root, monkeypatch):
    """A config file the TUI's favorites keys save to, which `corral`
    (cli.main) reads too."""
    f = tmp_path / "config.toml"
    # utility commands that certainly exist: no "isn't installed" notice
    f.write_text(f'root = "{root}"\n\n[utility]\ntop = "true"\nbottom_right = "true"\n')
    monkeypatch.delenv("CORRAL_ROOT", raising=False)
    monkeypatch.setenv("CORRAL_CONFIG", str(f))
    monkeypatch.setattr(cli, "Herdr", lambda: FakeHerdr())
    return f


def fav_app(herdr, f):
    return CorralApp(config.load(f), herdr, config_path=f)


async def press_on(pilot, app, rel, *keys, until):
    app.move_to(rel)
    await pilot.press(*keys)
    await wait_for(pilot, until)


async def test_favorite_keys_toggle_and_move_and_save(herdr, root, fav_file, capsys):
    app = fav_app(herdr, fav_file)
    async with app.run_test(size=(150, 40)) as pilot:
        await settle(pilot, app)
        app.expanded.add("shop")
        app.render_table()
        # a top-level, a nested and a parent folder holding it
        await press_on(pilot, app, "courses", "f", until=lambda: app.favs == ["courses"])
        await press_on(pilot, app, "shop/api", "f", until=lambda: len(app.favs) == 2)
        await press_on(pilot, app, "shop", "f", until=lambda: len(app.favs) == 3)
        assert app.favs == ["courses", "shop/api", "shop"]
        assert rows(app)[:4] == ["courses", "shop/api", "shop", "shop/web-app"]
        await press_on(pilot, app, "shop", "K", until=lambda: app.favs[1] == "shop")
        assert app.current_rel() == "shop"  # the cursor follows the row
        await press_on(pilot, app, "courses", "J", until=lambda: app.favs[0] == "shop")
        assert app.current_rel() == "courses"
        await press_on(pilot, app, "shop/api", "f", until=lambda: len(app.favs) == 2)
        assert rows(app)[:4] == ["shop", "shop/api", "shop/web-app", "courses"]  # back in shop
        # `corral favorite` from another shell shows after a rescan
        assert cli.main(["favorite", "MCPs"]) == 0
        await press_on(pilot, app, "courses", "g", until=lambda: "MCPs" in app.favs)
    want = (str(root / "shop"), str(root / "courses"), str(root / "MCPs"))
    assert config.load_file(fav_file).favorites == want
    capsys.readouterr()
    assert cli.main(["ls", "--favorites", "--json"]) == 0
    listed = json.loads(capsys.readouterr().out)["projects"]
    assert [p["project"] for p in listed] == ["courses", "MCPs", "shop"]  # ls keeps its order
    app = fav_app(herdr, fav_file)  # the next session shows the saved order
    async with app.run_test(size=(150, 40)) as pilot:
        await settle(pilot, app)
        assert rows(app)[:3] == ["shop", "courses", "MCPs"]


async def test_a_favorite_moves_among_those_the_filter_shows(herdr, root, fav_file):
    paths = [str(root / n) for n in ("courses", "MCPs", "scratch")]
    fav_file.write_text(f"favorites = {json.dumps(paths)}\n{fav_file.read_text()}")
    app = fav_app(herdr, fav_file)
    async with app.run_test(size=(150, 40)) as pilot:
        await settle(pilot, app)
        await open_filter(pilot, app, "r")  # courses and scratch, not MCPs
        await wait_for(pilot, lambda: rows(app)[:2] == ["courses", "scratch"])
        await pilot.press("enter")
        await wait_for(pilot, lambda: app.focused is app.query_one(ProjectTable))
        await press_on(pilot, app, "scratch", "K", until=lambda: app.favs[0] == "scratch")
        await wait_for(pilot, lambda: rows(app)[:2] == ["scratch", "courses"])
        assert app.favs == ["scratch", "MCPs", "courses"]


def footer(app):
    """The keys in the bar. It is empty for a moment whenever the bar is
    redrawn, which `settle` doesn't wait for: read it in a `wait_for` (#207)."""
    return {k.description for k in app.screen.query(FooterKey)}


# always there, and Command where the others leave it room (it comes last)
FIXED = {"Open", "Add agent", "Keys", "Settings", "Quit", "Command"}


def bar_fits(app):
    bar = app.query_one(KeysBar)
    keys = list(bar.query(FooterKey))
    return (
        all(k.region and k.region.right <= bar.region.right for k in keys)
        and all(a.region.right <= b.region.x for a, b in pairwise(keys))
        and bool(keys)
    )


@pytest.mark.parametrize("width", [80, 100, 120])
async def test_the_bar_shows_what_the_row_can_use_and_fits(herdr, cfg, monkeypatch, width):
    cc, _, _ = herdr.create_workspace("/home", config.CONTROL_CENTER)
    ops.up(herdr, cfg, cfg.root / "courses")
    ops.up(herdr, cfg, cfg.root / "MCPs", no_agent=True)
    ops.up(herdr, cfg, cfg.root / "shop")
    cfg.favorites = (str(cfg.root / "shop"),)
    app = CorralApp(cfg, herdr)
    async with app.run_test(size=(width, 30)) as pilot:
        await settle(pilot, app)
        for rel, extra in {
            "scratch": set(),
            "courses": {"Go", "Stop", "Close WS"},
            "MCPs": {"Go", "Close WS", "Fold"},  # open, no agents
            "shop": {"Go", "Stop", "Close WS", "", "Move", "Fold"},  # "" is K, beside J Move
        }.items():
            app.move_to(rel)
            want = FIXED | extra
            if "Go" in extra:
                want -= {"Open"}
            if rel == "shop" and width == 80:
                want = want - {"Command"}  # it pushes no other key out
            await wait_for(pilot, lambda want=want: footer(app) == want and bar_fits(app))
        # With inactive workspaces around, the favorite has more to show than 80 columns hold.
        monkeypatch.setattr(app, "self_ws", cc)
        app.action_refresh()
        want = FIXED - {"Command", "Open"} | {"Go", "Stop", "Close WS"}
        want |= {"Close inactive" if width > 80 else "Fold"}
        await wait_for(pilot, lambda: footer(app) >= want and bar_fits(app))


async def test_the_keys_panel_lists_every_key(herdr, cfg):
    app = CorralApp(cfg, herdr)
    async with app.run_test(size=(80, 24)) as pilot:
        await settle(pilot, app)
        await pilot.press("question_mark")
        await wait_for(pilot, lambda: isinstance(app.screen, KeysPanel))
        bound = list(Binding.make_bindings([*CorralApp.BINDINGS, *ProjectTable.BINDINGS]))
        listed = [a for actions in GROUPS.values() for a in actions]
        assert sorted(listed) == sorted({b.action for b in bound} | {"command_palette"})
        assert all(b.tooltip for b in bound)
        await pilot.press("question_mark")
        await wait_for(pilot, lambda: not isinstance(app.screen, KeysPanel))


async def test_a_key_the_bar_leaves_out_still_answers(herdr, cfg, monkeypatch):
    app = CorralApp(cfg, herdr)
    notes = []
    monkeypatch.setattr(app, "notify", lambda message, **kw: notes.append(message))
    async with app.run_test(size=(80, 24)) as pilot:
        await settle(pilot, app)
        app.move_to("courses")
        await wait_for(pilot, lambda: footer(app) == FIXED)
        notes.clear()  # the start-up notice
        await pilot.press("s")
        await pilot.press("x")
        await wait_for(pilot, lambda: len(notes) == 2)
        assert all("courses has no workspace yet" in n for n in notes)


async def test_the_bar_shows_the_move_keys_only_on_a_favorite(herdr, root, fav_file):
    app = fav_app(herdr, fav_file)
    async with app.run_test(size=(150, 40)) as pilot:
        await settle(pilot, app)
        app.move_to("courses")
        await wait_for(pilot, lambda: "Open" in footer(app) and "Move" not in footer(app))
        await press_on(pilot, app, "courses", "f", until=lambda: "Move" in footer(app))
        app.move_to("MCPs")
        await wait_for(pilot, lambda: "Open" in footer(app) and "Move" not in footer(app))


async def test_a_project_gone_during_a_refresh_leaves_the_list(herdr, cfg, root, monkeypatch):
    """A rescan drops the project while the refresh waits for herdr (#238)."""
    ops.up(herdr, cfg, root / "shop" / "api")
    app = CorralApp(cfg, herdr)
    async with app.run_test(size=(150, 40)) as pilot:
        await settle(pilot, app)
        assert "shop/api" in rows(app)
        snapshot, asked, release = herdr.snapshot, threading.Event(), threading.Event()

        def slow_snapshot():
            if not asked.is_set():  # the refresh's: herdr takes its time
                asked.set()
                release.wait(60)
            return snapshot()

        monkeypatch.setattr(herdr, "snapshot", slow_snapshot)
        try:
            app.action_refresh()
            await wait_for(pilot, asked.is_set)
            shutil.rmtree(root / "shop" / "api")
            await pilot.press("g")
            await wait_for(pilot, lambda: "shop/api" not in app.ptree.nodes)
        finally:
            release.set()
        await settle(pilot, app)
        assert "shop/api" not in rows(app)
        assert "shop" in rows(app)


async def test_a_rescan_during_a_favorites_save_keeps_the_new_list(
    herdr, root, fav_file, monkeypatch
):
    """The rescan has read the old list when the key is pressed (#106)."""
    app = fav_app(herdr, fav_file)
    async with app.run_test(size=(150, 40)) as pilot:
        await settle(pilot, app)
        load, read, release = config.load_file, threading.Event(), threading.Event()

        def slow_load(path=None):
            cfg = load(path)
            if not read.is_set():  # the rescan's: hold on to what it read
                read.set()
                release.wait(60)
            return cfg

        monkeypatch.setattr(config, "load_file", slow_load)
        try:
            await pilot.press("g")
            await wait_for(pilot, read.is_set)
            save_waits = app.favorites_lock.locked()
            app.move_to("courses")
            await pilot.press("f")
            if not save_waits:  # let the save finish first, so the rescan ends last
                await wait_for(pilot, lambda: app.favs == ["courses"])
        finally:
            release.set()
        await settle(pilot, app)
        assert app.favs == ["courses"]
        assert rows(app)[0] == "courses"
    assert load(fav_file).favorites == (str(root / "courses"),)


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes anywhere")
async def test_a_favorite_that_cant_be_saved_is_reported(herdr, root, fav_file, monkeypatch):
    app = fav_app(herdr, fav_file)
    notes = []
    monkeypatch.setattr(app, "notify", lambda message, **kw: notes.append(kw.get("title")))
    async with app.run_test(size=(150, 40)) as pilot:
        await settle(pilot, app)
        fav_file.parent.chmod(0o500)
        try:
            await press_on(pilot, app, "courses", "f", until=lambda: bool(notes))
        finally:
            fav_file.parent.chmod(0o700)
        assert notes == ["Couldn't change courses"]
        assert app.favs == []
        assert "courses" not in rows(app)[:1]


# --- close the inactive ones, and teardown (DEC-35, DEC-60) -----------------------


async def test_closing_many_does_nothing_outside_herdr(herdr, cfg):
    ops.up(herdr, cfg, cfg.root / "courses", no_agent=True)
    app = CorralApp(cfg, herdr)
    async with app.run_test(size=(200, 40)) as pilot:
        await settle(pilot, app)
        await wait_for(pilot, lambda: "Quit" in footer(app))
        assert "Close inactive" not in footer(app)
        await pilot.press("X", "T")
        await settle(pilot, app)
        assert not isinstance(app.screen, Confirm)
        assert len(herdr.ws) == 1


async def test_close_says_why_a_main_workspace_cant_close_and_asks_nothing(herdr, cfg, monkeypatch):
    main = ops.up(herdr, cfg, cfg.root / "courses").workspace
    tree, _, _ = herdr.create_workspace("/", "wt1")
    herdr.group(main, tree)
    app = CorralApp(cfg, herdr)
    notes = []
    monkeypatch.setattr(app, "notify", lambda message, **kw: notes.append(message))
    async with app.run_test(size=(150, 40)) as pilot:
        await settle(pilot, app)
        app.move_to("courses")
        await pilot.press("x")
        await wait_for(pilot, lambda: any(f"{tree} 'wt1'" in n for n in notes))
        await settle(pilot, app)
        assert not isinstance(app.screen, Confirm)
    assert list(herdr.ws) == [main, tree]


@pytest.fixture
def inside(herdr, cfg, monkeypatch):
    """corral's own workspace, one with an agent, and two without."""
    me, _, _ = herdr.create_workspace("/", "me")
    monkeypatch.setenv("HERDR_WORKSPACE_ID", me)
    courses = ops.up(herdr, cfg, cfg.root / "courses", focus=False).workspace
    shop, mcps = (
        ops.up(herdr, cfg, cfg.root / n, no_agent=True, focus=False).workspace
        for n in ("shop", "MCPs")
    )
    return me, courses, shop, mcps


async def test_close_inactive_shows_what_it_keeps_then_closes(herdr, cfg, inside):
    me, courses, shop, mcps = inside
    app = CorralApp(cfg, herdr)
    async with app.run_test(size=(200, 40)) as pilot:
        await settle(pilot, app)
        app.move_to("shop")
        await wait_for(pilot, lambda: "Close inactive" in footer(app))
        for answer, left in (("n", {me, courses, shop, mcps}), ("y", {me, courses, shop})):
            await pilot.press("X")
            await wait_for(pilot, lambda: isinstance(app.screen, Confirm))
            assert isinstance(app.screen, Confirm)
            closes, keeps = app.screen.body.split("Keeps:")
            assert mcps in closes
            assert all(ws in keeps and ws not in closes for ws in (me, courses, shop))
            assert "claude-sonnet-medium (idle)" in keeps
            await pilot.press(answer)
            await settle(pilot, app)
            assert set(herdr.ws) == left


def held(monkeypatch, where, name):
    """Hold up `where.name` while the first event is clear; the second says a
    call has arrived."""
    go, reached = threading.Event(), threading.Event()
    real = getattr(where, name)

    def slow(*args, **kwargs):
        reached.set()
        assert go.wait(LIMIT_S)
        return real(*args, **kwargs)

    monkeypatch.setattr(where, name, slow)
    return go, reached


@pytest.mark.parametrize("key", ["X", "T"])
async def test_closing_many_never_runs_beside_a_build(herdr, cfg, inside, monkeypatch, key):
    app = CorralApp(cfg, herdr)
    notes = []
    monkeypatch.setattr(app, "notify", lambda message, **kw: notes.append(message))
    started, starting = held(monkeypatch, herdr, "agent_start")
    async with app.run_test(size=(200, 40)) as pilot:
        await settle(pilot, app)
        app.move_to("scratch")
        await pilot.press("enter")
        await wait_for(pilot, starting.is_set)  # its workspace is there, its agent isn't
        app.move_to("shop")
        await pilot.press(key)
        await wait_for(pilot, lambda: any(f"press {key} again" in n for n in notes))
        assert not isinstance(app.screen, Confirm)
        started.set()
        await settle(pilot, app)
        assert set(inside) < set(herdr.ws)
        assert app.st("scratch").agents


@pytest.mark.parametrize("key", ["X", "T"])
async def test_a_build_begun_during_the_last_look_stops_closing_many(
    herdr, cfg, inside, monkeypatch, key
):
    app = CorralApp(cfg, herdr)
    notes = []
    monkeypatch.setattr(app, "notify", lambda message, **kw: notes.append(message))
    name = {"X": "plan_close_inactive", "T": "plan_teardown"}[key]
    async with app.run_test(size=(200, 40)) as pilot:
        await settle(pilot, app)
        if key == "T":  # it looks again after the yes
            await pilot.press("T")
            await wait_for(pilot, lambda: isinstance(app.screen, Confirm))
        looked, looking = held(monkeypatch, ops, name)
        started, starting = held(monkeypatch, herdr, "agent_start")
        await pilot.press("y" if key == "T" else "X")
        await wait_for(pilot, lambda: looking.is_set() and len(app.screen_stack) == 1)
        app.move_to("scratch")
        await pilot.press("enter")
        await wait_for(pilot, starting.is_set)
        looked.set()
        await wait_for(pilot, lambda: any(f"press {key} again" in n for n in notes))
        assert not isinstance(app.screen, Confirm)
        started.set()
        await settle(pilot, app)
        assert set(inside) < set(herdr.ws)
        assert app.st("scratch").agents


async def test_an_operation_begun_by_the_yes_stops_close_inactive(herdr, cfg, inside):
    app = CorralApp(cfg, herdr)
    async with app.run_test(size=(200, 40)) as pilot:
        await settle(pilot, app)
        await pilot.press("X")
        await wait_for(pilot, lambda: isinstance(app.screen, Confirm))
        app.busy.add("scratch")
        await pilot.press("y")
        await settle(pilot, app)
        assert set(herdr.ws) == set(inside)


async def test_nothing_starts_while_the_inactive_ones_close(herdr, cfg, inside, monkeypatch):
    _, _, shop, mcps = inside
    app = CorralApp(cfg, herdr)
    notes = []
    monkeypatch.setattr(app, "notify", lambda message, **kw: notes.append(message))
    async with app.run_test(size=(200, 40)) as pilot:
        await settle(pilot, app)
        app.move_to("courses")
        await pilot.press("X")
        await wait_for(pilot, lambda: isinstance(app.screen, Confirm))
        close, closing = held(monkeypatch, ops, "_inactive")
        await pilot.press("y")
        await wait_for(pilot, lambda: closing.is_set() and len(app.screen_stack) == 1)
        app.move_to("shop")
        for key in ("a", "enter"):
            notes.clear()
            await pilot.press(key)
            await wait_for(pilot, lambda: bool(notes))
            assert "closing the inactive" in notes[-1]
            assert len(app.screen_stack) == 1
        # what a picker opened before the close would do once answered
        app.start_agent(app.ptree.nodes["shop"], "sonnet:medium")
        close.set()
        await settle(pilot, app)
        assert not {shop, mcps} & set(herdr.ws)
        assert len(herdr.agents) == 1


async def test_teardown_asks_until_a_yes_covers_everything(herdr, cfg, inside, monkeypatch):
    monkeypatch.setattr(dialogs, "OFFER_PAUSE", 0)
    app = CorralApp(cfg, herdr, tui_command="corral --root /x")
    async with app.run_test(size=(200, 40)) as pilot:
        await settle(pilot, app)
        await pilot.press("T")
        await wait_for(pilot, lambda: isinstance(app.screen, Confirm))
        assert isinstance(app.screen, Confirm)
        assert all(ws in app.screen.body for ws in inside)
        assert "claude-sonnet-medium" in app.screen.body
        await pilot.press("n")
        await settle(pilot, app)
        assert set(herdr.ws) == set(inside)

        await pilot.press("T")
        await wait_for(pilot, lambda: isinstance(app.screen, Confirm))
        late, _, _ = herdr.create_workspace("/", "late")
        await pilot.press("y")
        await wait_for(pilot, lambda: isinstance(app.screen, ConfirmAgain))
        again = app.screen
        assert isinstance(again, ConfirmAgain)
        assert late in again.body.split("Closes:")[0]
        await wait_for(pilot, lambda: again.quiet_since < math.inf)  # shown
        await pilot.press("y")
        await settle(pilot, app)
    assert [w["label"] for w in herdr.ws.values()] == [config.ControlCenter().label]
    assert ["corral --root /x"] in [p["ran"] for p in herdr.panes.values()]


async def test_teardown_waits_for_no_operation_and_says_what_failed(
    herdr, cfg, inside, monkeypatch
):
    app = CorralApp(cfg, herdr)
    notes = []
    monkeypatch.setattr(app, "notify", lambda message, **kw: notes.append((message, kw)))

    def stuck(ws):
        raise fail("busy", "won't close")

    async with app.run_test(size=(200, 40)) as pilot:
        await settle(pilot, app)
        app.busy.add("shop")
        await pilot.press("T")
        await settle(pilot, app)
        assert "still working" in notes[-1][0]
        app.busy.clear()
        monkeypatch.setattr(herdr, "close_workspace", stuck)
        await pilot.press("T")
        await wait_for(pilot, lambda: isinstance(app.screen, Confirm))
        await pilot.press("y")
        await settle(pilot, app)
        assert notes[-1][1].get("title") == "Teardown not finished"
        assert set(inside) < set(herdr.ws)


async def test_linked_worktree_is_listed_while_it_has_a_workspace(herdr, cfg, worktree):
    app = CorralApp(cfg, herdr)
    async with app.run_test(size=(150, 40)) as pilot:
        await settle(pilot, app)
        assert "courses-fix" not in rows(app)
        ws = ops.up(herdr, cfg, worktree).workspace
        app.action_refresh()  # no rescan: the refresh timer is enough
        await settle(pilot, app)
        assert "courses-fix" in rows(app)
        herdr.close_workspace(ws)
        app.action_refresh()
        await settle(pilot, app)
        assert "courses-fix" not in rows(app)
