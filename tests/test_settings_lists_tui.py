"""The settings screen's lists, switches and folder picker at 80x24, with real
clicks and keys."""

from pathlib import Path

import pytest
from textual.widget import Widget
from textual.widgets import Button, DataTable, Input, OptionList, Static, Switch, TabbedContent

from corral import config
from corral.tui.app import CorralApp
from corral.tui.settings import CommandEditor, FolderPicker, FolderTree, SettingsScreen, SwitchLabel
from tests.tui_helpers import settle, wait_for

SIZE = (80, 24)
LISTS = """
default_agents = ["opus/high", "sonnet/medium"]
favorite_commands = ["/one", "/two", "/three"]

[[models]]
key = "gem"
tool = "gemini"
display = "Gemini"
"""


def app_with(herdr, tmp_path: Path, root: Path, monkeypatch, more: str = "") -> CorralApp:
    monkeypatch.delenv("CORRAL_ROOT", raising=False)
    p = tmp_path / "config.toml"
    p.write_text(f'root = "{root}"\n{more}')
    return CorralApp(config.load(p), herdr, config_path=p)


@pytest.fixture
def make(herdr, tmp_path, root, monkeypatch):
    return lambda more="": app_with(herdr, tmp_path, root, monkeypatch, more)


async def open_tab(pilot, app, tab: str) -> SettingsScreen:
    await settle(pilot, app)
    await pilot.press("comma")
    await wait_for(pilot, lambda: isinstance(app.screen, SettingsScreen))
    await settle(pilot, app)
    s = app.screen
    s.query_one(TabbedContent).active = f"tab-{tab}"
    await wait_for(pilot, lambda: bool(s.query_one(f"#tab-{tab}").size.height))
    return s


async def click(pilot, s, target: str | Widget, **kw) -> None:
    """Scroll the widget into view, as a user would, then click it."""
    w = s.query_one(target) if isinstance(target, str) else target
    w.scroll_visible(animate=False)
    await wait_for(pilot, lambda: s.region.contains_region(w.region))
    await pilot.pause()
    assert await pilot.click(w, **kw)
    await pilot.pause()


def enabled(s, prefix: str) -> set[str]:
    names = ("add", "edit", "remove", "delete", "up", "down")
    found = {n: s.query(f"#{prefix}-{n}") for n in names}
    return {n for n, q in found.items() if q and not q.first(Button).disabled}


async def test_lists_start_on_their_first_entry_with_only_useful_buttons(make):
    app = make(LISTS)
    async with app.run_test(size=SIZE) as pilot:
        s = await open_tab(pilot, app, "agents")
        assert s.query_one("#default-agents", OptionList).highlighted == 0
        assert s.query_one("#favorite-commands", OptionList).highlighted == 0
        assert enabled(s, "agent") == {"add", "remove", "down"}
        assert enabled(s, "command") == {"add", "edit", "remove", "down"}
        assert enabled(s, "model") == {"add", "edit", "delete"}  # one entry: no way to move

        s.query_one("#favorite-commands", OptionList).focus()
        await pilot.press("down")
        assert enabled(s, "command") == {"add", "edit", "remove", "up", "down"}
        await click(pilot, s, "#command-down")
        assert s.commands == ["/one", "/three", "/two"]
        assert enabled(s, "command") == {"add", "edit", "remove", "up"}
        # The button pressed has nothing left to do: the list has the focus.
        assert app.focused is s.query_one("#favorite-commands")

        await click(pilot, s, "#agent-remove")  # the first, at once
        assert s.default_agents == ["sonnet/medium"]
        await click(pilot, s, "#agent-remove")
        assert s.default_agents == []
        assert enabled(s, "agent") == {"add"}


async def test_empty_lists_offer_only_add(make):
    app = make("default_agents = []\nfavorite_commands = []\n")
    async with app.run_test(size=SIZE) as pilot:
        s = await open_tab(pilot, app, "agents")
        for prefix in ("agent", "command", "model", "control"):
            assert enabled(s, prefix) == {"add"}


async def test_a_click_selects_a_favorite_command_and_a_double_click_edits_it(make):
    app = make(LISTS)
    async with app.run_test(size=SIZE) as pilot:
        s = await open_tab(pilot, app, "agents")
        box = s.query_one("#favorite-commands", OptionList)
        x, first = 5, box.gutter.top
        await click(pilot, s, "#favorite-commands", offset=(x, first + 1))
        assert (app.screen, box.highlighted) == (s, 1)
        await click(pilot, s, "#favorite-commands", offset=(x, first + 2))
        assert (app.screen, box.highlighted) == (s, 2)

        await click(pilot, s, "#favorite-commands", offset=(x, first + 1), times=2)
        await wait_for(pilot, lambda: isinstance(app.screen, CommandEditor))
        assert app.screen.query_one(Input).value == "/two"
        await pilot.press("escape")
        await wait_for(pilot, lambda: app.screen is s)
        await pilot.press("enter")
        await wait_for(pilot, lambda: isinstance(app.screen, CommandEditor))


async def test_the_folder_picker_opens_and_closes_folders_with_the_arrows(make, root):
    app = make()
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        app.push_screen(FolderPicker(root))
        await wait_for(pilot, lambda: bool(app.screen.query(FolderTree)))
        tree = app.screen.query_one(FolderTree)
        await wait_for(pilot, lambda: len(tree.root.children) > 0)
        shop = next(n for n in tree.root.children if n.data and n.data.path.name == "shop")
        tree.move_cursor(shop)
        await pilot.press("right")
        await wait_for(pilot, lambda: shop.is_expanded and len(shop.children) == 3)
        await pilot.press("right")  # open already: into it
        assert tree.cursor_node is shop.children[0]
        await pilot.press("left")
        assert tree.cursor_node is shop
        await pilot.press("left")
        await wait_for(pilot, lambda: shop.is_collapsed)
        await pilot.press("left")
        assert tree.cursor_node is tree.root


@pytest.mark.parametrize(
    ("tab", "switch"),
    [
        ("general", "nested-folders"),
        ("utility", "util-enabled"),
        ("utility", "util-git-0"),
        ("harnesses", "plugin-install"),
    ],
)
async def test_clicking_a_switchs_label_flips_it_once_per_click(make, tab, switch):
    app = make()
    async with app.run_test(size=SIZE) as pilot:
        s = await open_tab(pilot, app, tab)
        sw = s.query_one(f"#{switch}", Switch)
        label = next(w for w in s.query(SwitchLabel) if w.parent is sw.parent)
        before = sw.value
        await click(pilot, s, label)
        assert sw.value is not before
        await click(pilot, s, label)
        assert sw.value is before
        sw.disabled = True
        await click(pilot, s, label)
        assert sw.value is before


async def test_a_control_center_problem_is_readable_in_full(make):
    program = "a-program-with-quite-a-long-name-that-is-missing"
    app = make(f"""
[[control_center.tabs]]
name = "Logs"
command = "env --with --many --arguments --that --fill --the --column"

[[control_center.tabs]]
name = "Broken"
command = "{program} --x"
""")
    async with app.run_test(size=SIZE) as pilot:
        s = await open_tab(pilot, app, "control")
        table = s.query_one("#control-table", DataTable)
        assert all(str(c.label) for c in table.columns.values())
        line = s.query_one("#control-problem", Static)
        assert str(line.render()) == ""
        table.focus()
        await pilot.press("down", "down")
        await wait_for(pilot, lambda: program in str(line.render()))
        shown = "\n".join(strip.text for strip in s._compositor.render_strips(s.size))
        assert f"✗ {program} is not installed" in shown
