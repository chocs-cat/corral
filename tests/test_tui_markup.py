"""Text corral doesn't control, shown as written: Textual parses a plain str
as markup, so brackets in a name vanish and ones in an error raise (#53)."""

import pytest
from textual.widgets import DataTable, Label, OptionList, SelectionList, Static
from textual.widgets._toast import Toast

from corral import config, ops
from corral.herdr import HerdrError
from corral.tui.app import AgentPicker, Confirm, CorralApp, StopPicker
from corral.tui.settings import FolderPicker, FolderTree, ModelEditor, SettingsScreen
from tests.tui_helpers import settle, wait_for

MODEL = """
[[models]]
key = "big[b]"
tool = "cl[/x]"
display = "Big[b]"
args = ["--x", "[/x]"]
efforts = ["lo[b]"]
"""


@pytest.fixture
def app(herdr, root, tmp_path, monkeypatch):
    monkeypatch.delenv("CORRAL_ROOT", raising=False)
    (root / "a[b]" / ".git").mkdir(parents=True)
    path = tmp_path / "conf[/x].toml"  # a folder "conf[", shown as a closing tag
    path.parent.mkdir()
    path.write_text(
        f'root = "{root}"\ndefault_agents = ["big[b]/lo[b]"]\n[utility]\ntop = ""\n'
        f'bottom_right = ""\n{MODEL}'
    )
    return CorralApp(config.load(path), herdr, config_path=path)


def title(app) -> str:
    return str(app.screen.query_one(".title", Label).render())


async def toast(pilot, app, text: str) -> None:
    """Wait for a notification showing exactly this text."""
    await wait_for(pilot, lambda: any(text in str(t.render()) for t in app.screen.query(Toast)))


def options(box: OptionList) -> list[str]:
    return [str(box._get_visual(o)) for o in box.options]


async def test_project_names_and_agents(app, herdr, root, mac, opener):
    ops.up(herdr, app.cfg, root / "a[b]")
    async with app.run_test(size=(160, 50), notifications=True) as pilot:
        await settle(pilot, app)
        app.move_to("a[b]")
        await pilot.press("s")
        await wait_for(pilot, lambda: isinstance(app.screen, StopPicker))
        assert title(app).startswith("Stop agents in a[b] (")
        assert options(app.screen.query_one(SelectionList))[0].startswith("Big[b]•lo[b]  idle")
        await pilot.press("escape")
        await pilot.press("x")
        await wait_for(pilot, lambda: isinstance(app.screen, Confirm))
        assert "'a[b]'? Every tab" in title(app)
        await pilot.press("escape")
        await pilot.press("a")
        await wait_for(pilot, lambda: isinstance(app.screen, AgentPicker))
        assert title(app) == "New agent tab for a[b]"
        assert options(app.screen.query_one("#models"))[-1] == "Big[b]  cl[/x]"
        await wait_for(pilot, lambda: options(app.screen.query_one("#efforts")) == ["Big[b]•lo[b]"])
        await pilot.press("escape")

        opener.result = "gio: file:///a[b]: failed [/x]"
        await pilot.press("r")
        await toast(pilot, app, "Couldn't reveal a[b]\ngio: file:///a[b]: failed [/x]")
        app.busy.add("a[b]")
        await pilot.press("o")
        await toast(pilot, app, "a[b]: an operation is still running")


async def test_errors_from_herdr_and_the_config_file(app, herdr, monkeypatch):
    async with app.run_test(size=(160, 50), notifications=True) as pilot:
        await settle(pilot, app)

        def broken():
            raise HerdrError("x", "bad [/x] reply")

        monkeypatch.setattr(herdr, "snapshot", broken)
        app.action_refresh()
        await settle(pilot, app)
        assert "(bad [/x] reply)" in str(app.query_one("#error", Static).render())

        app.config_path.write_text('[harnesses."[/x]"]')
        await pilot.press("comma")
        await toast(pilot, app, "harnesses.[/x]: corral upgrades only")


async def test_settings_screen(app, root):
    async with app.run_test(size=(160, 50), notifications=True) as pilot:
        await settle(pilot, app)
        await pilot.press("comma")
        await settle(pilot, app)
        s = app.screen
        assert isinstance(s, SettingsScreen)
        assert "conf[/x].toml" in str(s.query_one("#file", Static).render())
        assert options(s.query_one("#default-agents"))[0].startswith("Big[b]•lo[b]")
        cells = s.query_one("#custom-table", DataTable).get_row_at(0)
        assert [c.plain for c in cells] == ["big[b]", "Big[b]", "cl[/x]", "--x [/x]"]

        s.edit_custom(0)
        await wait_for(pilot, lambda: isinstance(app.screen, ModelEditor))
        await pilot.press("escape")
        app.push_screen(FolderPicker(root))
        await wait_for(pilot, lambda: bool(app.screen.query(FolderTree)))
        tree = app.screen.query_one(FolderTree)
        await wait_for(pilot, lambda: "a[b]" in [str(n.label) for n in tree.root.children])
        await pilot.press("escape")

        s.query_one("#root").value = "/no[/x]pe"
        await pilot.press("ctrl+s")
        await toast(pilot, app, "project root: /no[/x]pe is not a folder")

        s.custom.clear()  # as when the model is deleted
        s.drop_unoffered_defaults("Big[b]")
        await toast(pilot, app, "Big[b] was also removed from the default agent tabs")
