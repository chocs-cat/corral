"""The settings screen's Control Center tab (DEC-31)."""

from pathlib import Path

import pytest
from textual.widgets import Button, DataTable, Input, Select, Static, TabbedContent

from corral import config, ops
from corral.config import ControlTab
from corral.tui.app import AgentPicker, Confirm, CorralApp
from corral.tui.settings import ControlTabEditor, PathSuggester, SettingsScreen
from tests.tui_helpers import settle, wait_for

TABS = """
[[control_center.tabs]]
name = "Logs"  # the noisy one
command = "env"

# mornings
[[control_center.tabs]]
agent = "opus/high"
folder = "~"
"""


@pytest.fixture
def cfg_path(tmp_path, root, monkeypatch) -> Path:
    monkeypatch.delenv("CORRAL_ROOT", raising=False)
    p = tmp_path / "config.toml"
    p.write_text(f'root = "{root}"\n\n[utility]\ntop = ""\nbottom_right = ""\n')
    return p


def app_with(herdr, path: Path, more: str = "") -> CorralApp:
    path.write_text(path.read_text() + more)
    return CorralApp(config.load(path), herdr, config_path=path)


async def open_tab(pilot, app) -> SettingsScreen:
    await settle(pilot, app)
    await pilot.press("comma")
    await wait_for(pilot, lambda: isinstance(app.screen, SettingsScreen))
    await settle(pilot, app)
    s = app.screen
    s.query_one(TabbedContent).active = "tab-control"
    await wait_for(pilot, lambda: bool(s.query_one("#control-table").size.height))
    return s


async def editor(pilot, app, s: SettingsScreen, button: str) -> ControlTabEditor:
    s.query_one(f"#control-{button}", Button).press()
    await wait_for(pilot, lambda: isinstance(app.screen, ControlTabEditor))
    # Wait for the Runs select's own mount, which fills in its label: a test
    # that ends with the editor still mounting tears it down mid-mount (#108).
    await wait_for(pilot, lambda: any(w.is_mounted for w in app.screen.query("#c-runs")))
    return app.screen


async def fill(pilot, e: ControlTabEditor, runs: str = "", **fields: str) -> None:
    if runs:
        e.query_one("#c-runs", Select).value = runs
    for name, value in fields.items():
        e.query_one(f"#c-{name}", Input).value = value
    await pilot.pause()


async def accept(pilot, app, s: SettingsScreen) -> None:
    await pilot.press("ctrl+s")
    await wait_for(pilot, lambda: app.screen is s)


async def press(pilot, s: SettingsScreen, button: str) -> None:
    s.query_one(f"#control-{button}", Button).press()
    await pilot.pause()


def table(s: SettingsScreen) -> list[list[str]]:
    t = s.query_one("#control-table", DataTable)
    return [[c.plain for c in t.get_row_at(i)] for i in range(t.row_count)]


def shown(screen, selector: str) -> str:
    return str(screen.query_one(selector, Static).render())


async def save(pilot, app) -> None:
    await pilot.press("ctrl+s")
    await wait_for(pilot, lambda: not isinstance(app.screen, SettingsScreen))


async def test_the_workspaces_label_is_edited_and_needs_a_prefix(herdr, cfg_path):
    app = app_with(herdr, cfg_path, TABS)
    async with app.run_test(size=(140, 50)) as pilot:
        s = await open_tab(pilot, app)
        prefix, name = (s.query_one(f"#control-{k}", Input) for k in ("prefix", "name"))
        assert (prefix.value, name.value) == ("🟪", "Control Center")
        assert prefix.region.y < name.region.y < s.query_one("#control-table").region.y

        before = cfg_path.read_text()
        prefix.value, name.value = " ", "Base"
        await pilot.press("ctrl+s")
        await wait_for(pilot, lambda: bool(app._notifications))
        assert "can't be blank" in next(iter(app._notifications)).message
        assert app.screen is s
        assert cfg_path.read_text() == before

        prefix.value = "★"
        await save(pilot, app)
        assert app.cfg.control_center.label == "★ Base"
    saved = config.load_file(cfg_path).control_center
    assert (saved.label, len(saved.tabs)) == ("★ Base", 2)


async def test_a_list_made_in_the_screen_is_what_fresh_builds(herdr, cfg_path, root, home):
    app = app_with(herdr, cfg_path)
    async with app.run_test(size=(140, 50)) as pilot:
        s = await open_tab(pilot, app)
        assert [r[0] for r in table(s)] == ["Corral"]
        assert s.query_one("#control-edit", Button).disabled  # Corral is fixed

        e = await editor(pilot, app, s, "add")
        await fill(pilot, e, command="env --x", name="Monitor", folder=str(root / "courses"))
        assert shown(e, "#c-command-status").startswith("✓")
        await accept(pilot, app, s)

        e = await editor(pilot, app, s, "add")
        await fill(pilot, e, runs="agent")
        assert e.query_one("#c-name", Input).placeholder == "Sonnet•medium"
        e.query_one("#c-agent-pick", Button).press()
        await wait_for(pilot, lambda: isinstance(app.screen, AgentPicker))
        app.screen.dismiss("opus/high")
        await wait_for(pilot, lambda: shown(e, "#c-agent") == "Opus•high")
        await accept(pilot, app, s)

        e = await editor(pilot, app, s, "add")
        await fill(pilot, e, runs="shell", name="Notes")
        await accept(pilot, app, s)
        await press(pilot, s, "up")
        await press(pilot, s, "up")
        assert [[r[0], r[2]] for r in table(s)[1:]] == [
            ["Notes", "plain shell"],
            ["Monitor", "env --x"],
            ["Opus•high", "opus/high"],
        ]
        assert "control_center" not in cfg_path.read_text()  # nothing written until Save
        await save(pilot, app)

    cfg = config.load_file(cfg_path)
    courses = str(root / "courses")
    assert cfg.control_center.tabs == (
        ControlTab("Notes"),
        ControlTab("Monitor", "env --x", folder=courses),
        ControlTab(agent="opus/high"),
    )
    res = ops.fresh(herdr, cfg, confirm=lambda names: True, tui_command="corral")
    assert [t["label"] for t in herdr.tabs.values()] == ["Corral", "Notes", "Monitor", "Opus•high"]
    assert [herdr.panes[t.pane]["cwd"] for t in res.tabs] == [str(home), courses, str(home)]
    assert [herdr.panes[t.pane]["ran"] for t in res.tabs] == [[], ["env --x"], []]
    assert herdr.agents[res.tabs[2].pane]["kind"] == "claude"


async def test_edit_move_and_remove_keep_the_files_comments(herdr, cfg_path):
    app = app_with(herdr, cfg_path, TABS)
    async with app.run_test(size=(140, 50)) as pilot:
        s = await open_tab(pilot, app)
        e = await editor(pilot, app, s, "edit")
        await fill(pilot, e, command="env -i", name="Noise")
        await accept(pilot, app, s)
        await press(pilot, s, "down")
        assert [r[0] for r in table(s)] == ["Corral", "Opus•high", "Noise"]
        await save(pilot, app)
        text = cfg_path.read_text()
        assert 'name = "Noise"  # the noisy one\ncommand = "env -i"' in text
        assert text.index("# mornings\n[[control_center.tabs]]\nagent") < text.index("Noise")

        s = await open_tab(pilot, app)
        await press(pilot, s, "remove")
        await press(pilot, s, "remove")
        assert [r[0] for r in table(s)] == ["Corral"]
        assert s.query_one("#control-remove", Button).disabled
        await save(pilot, app)
    assert config.load_file(cfg_path).control_center.tabs == ()


async def test_an_entry_that_breaks_a_rule_is_refused_with_its_reason(herdr, cfg_path):
    app = app_with(herdr, cfg_path, TABS)
    async with app.run_test(size=(140, 50), notifications=True) as pilot:
        s = await open_tab(pilot, app)
        e = await editor(pilot, app, s, "add")
        for fields, reason in (
            ({"command": "env"}, "name is required unless the tab runs an agent"),
            ({"name": "Corral"}, "name: 'Corral' is taken by corral's own tab"),
            ({"name": "Logs"}, "name: another tab has it; expected a unique name"),
            ({"name": "X", "folder": "notes"}, "folder: expected an absolute or ~ path"),
        ):
            await fill(pilot, e, **fields)
            await wait_for(pilot, lambda r=reason: shown(e, "#c-error") == r)
            await pilot.press("ctrl+s")
            await pilot.pause()
            assert app.screen is e
        await pilot.press("escape")
        await wait_for(pilot, lambda: app.screen is s)
        assert len(table(s)) == 3
        e = await editor(pilot, app, s, "edit")  # its own name isn't taken
        assert shown(e, "#c-error") == ""


@pytest.mark.parametrize("folder", ["/gone/for good", "~nosuchuser"])
async def test_a_missing_folder_or_program_is_pointed_out_not_refused(herdr, cfg_path, folder):
    app = app_with(herdr, cfg_path)
    async with app.run_test(size=(140, 50)) as pilot:
        s = await open_tab(pilot, app)
        e = await editor(pilot, app, s, "add")
        await fill(pilot, e, name="A", command="'no-such-zz[/x]'")
        assert "no-such-zz[/x] is not installed" in shown(e, "#c-command-status")
        await accept(pilot, app, s)
        e = await editor(pilot, app, s, "add")
        await fill(pilot, e, name="B", command="env", folder=folder)
        assert "no such folder" in shown(e, "#c-folder-status")
        assert await PathSuggester().get_suggestion(f"{folder}/x") is None
        e.query_one("#c-browse", Button).press()  # starts at home instead
        await wait_for(pilot, lambda: bool(app.screen.query("#folder-chosen")))
        await pilot.press("escape")
        await wait_for(pilot, lambda: app.screen is e)
        await accept(pilot, app, s)
        assert [r[1] for r in table(s)[1:]] == [
            "✗ no-such-zz[/x] is not installed",
            "✗ no such folder",
        ]
        await save(pilot, app)
    assert [t.name for t in config.load_file(cfg_path).control_center.tabs] == ["A", "B"]


async def test_what_the_shell_knows_and_what_it_cant_parse(herdr, cfg_path, home, monkeypatch):
    monkeypatch.setenv("SHELL", "/bin/bash")
    (home / ".bashrc").write_text("alias ll='ls -l'\nalias gs='git status'\n")
    tabs = """
[[control_center.tabs]]
name = "List"
command = "ll"

[[control_center.tabs]]
name = "Open"
command = "echo 'open"
"""
    app = app_with(herdr, cfg_path, tabs)
    async with app.run_test(size=(140, 50)) as pilot:
        s = await open_tab(pilot, app)
        await wait_for(pilot, lambda: table(s)[1][1] == "")
        assert table(s)[2][1] == "✗ can't parse this command"
        e = await editor(pilot, app, s, "add")
        await fill(pilot, e, name="Git", command="gs")
        await wait_for(pilot, lambda: "your shell knows gs" in shown(e, "#c-command-status"))
        await accept(pilot, app, s)
        s.query_one("#util-cmd-0", Input).value = "ll -a"
        await wait_for(pilot, lambda: "your shell knows ll" in shown(s, "#util-status-0"))


async def test_saving_without_a_change_and_cancelling_with_one(herdr, cfg_path):
    app = app_with(herdr, cfg_path, TABS)
    before = cfg_path.read_bytes()
    async with app.run_test(size=(140, 50)) as pilot:
        s = await open_tab(pilot, app)
        await editor(pilot, app, s, "edit")
        await accept(pilot, app, s)
        await save(pilot, app)
        assert cfg_path.read_bytes() == before

        s = await open_tab(pilot, app)
        await press(pilot, s, "down")
        await pilot.press("escape")
        await wait_for(pilot, lambda: isinstance(app.screen, Confirm))
        await pilot.press("y")
        await wait_for(pilot, lambda: len(app.screen_stack) == 1)
    assert cfg_path.read_bytes() == before


MODELS = """
[[models]]
key = "gem"
tool = "gemini"
display = "Gemini"
args = ["--effort", "{effort}"]
efforts = ["low", "medium"]

[[models]]
key = "opus"  # replaces the built-in
tool = "claude"
display = "Mine"
args = ["--effort", "{effort}"]
efforts = ["high"]

[[control_center.tabs]]
agent = "gem"

[[control_center.tabs]]
name = "Review"
agent = "gem/low"

[[control_center.tabs]]
agent = "opus/high"

[[control_center.tabs]]
agent = "haiku/low"

[[control_center.tabs]]
name = "Shell"
"""


def use_model(s: SettingsScreen, table: str, key: str) -> None:
    t = s.query_one(f"#{table}-table", DataTable)
    t.move_cursor(row=t.get_row_index(key))


async def press_model(pilot, s: SettingsScreen, button: str) -> None:
    s.query_one(f"#{button}", Button).press()
    await pilot.pause()


async def test_tabs_go_with_their_model(herdr, cfg_path):
    app = app_with(herdr, cfg_path, MODELS)
    notes: list[str] = []
    async with app.run_test(size=(140, 50)) as pilot:
        s = await open_tab(pilot, app)
        s.notify = lambda message, **kw: notes.append(message)
        assert [r[0] for r in table(s)[1:]] == [
            "Gemini•medium", "Review", "Mine•high", "Haiku•low", "Shell",
        ]  # fmt: skip

        use_model(s, "custom", "opus")  # the built-in it replaced comes back
        await press_model(pilot, s, "model-delete")
        assert notes == []
        use_model(s, "builtin", "haiku")
        await press_model(pilot, s, "builtin-hide")
        assert notes == ["Control Center's tabs running Haiku were also removed: haiku/low"]

        use_model(s, "custom", "gem")
        await press_model(pilot, s, "model-edit")
        await wait_for(pilot, lambda: bool(app.screen.query("#m-cancel")))
        app.screen.query_one("#m-key", Input).value = "g3"
        await accept(pilot, app, s)
        names = [r[0] for r in table(s)[1:]]
        assert names == ["Gemini•medium", "Review", "Opus•high", "Shell"]
        await save(pilot, app)
        tabs = config.load_file(cfg_path).control_center.tabs
        # A spec keeps its effort, or its absence.
        assert [t.agent for t in tabs] == ["g3", "g3/low", "opus/high", ""]

        s = await open_tab(pilot, app)
        s.notify = lambda message, **kw: notes.append(message)
        use_model(s, "custom", "g3")
        await press_model(pilot, s, "model-delete")
        assert notes[1:] == ["Control Center's tabs running Gemini were also removed: g3, Review"]
        assert len(config.load_file(cfg_path).control_center.tabs) == 4  # until Save
        await save(pilot, app)
    assert [t.agent for t in config.load_file(cfg_path).control_center.tabs] == ["opus/high", ""]


# --- the open Control Center, after a save -----------------------------------------


@pytest.fixture
def inside(herdr, monkeypatch) -> str:
    """corral runs in a workspace of its own."""
    ws, _, _ = herdr.create_workspace("/", "me")
    monkeypatch.setenv("HERDR_WORKSPACE_ID", ws)
    return ws


def open_center(herdr, tabs=("Corral", "Logs")) -> str:
    ws, tab, _ = herdr.create_workspace("/", "🟪 Control Center")
    herdr.rename_tab(tab, tabs[0])
    for label in tabs[1:]:
        herdr.create_tab(ws, "/", label)
    return ws


def tabs_of(herdr, ws: str) -> list[str]:
    return [t["label"] for t in herdr.tabs.values() if t["ws"] == ws]


async def test_saving_refreshes_the_open_control_center(herdr, cfg_path, inside):
    ws = open_center(herdr)
    app = app_with(herdr, cfg_path, TABS)
    async with app.run_test(size=(140, 50)) as pilot:
        s = await open_tab(pilot, app)
        s.query_one("#control-prefix", Input).value = "★"
        await save(pilot, app)
        # Again, maybe before the first is done: nothing is opened twice.
        s = await open_tab(pilot, app)
        s.query_one("#control-name", Input).value = "Base"
        await save(pilot, app)
        await settle(pilot, app)
        assert not app.busy
    assert herdr.ws[ws]["label"] == "★ Base"
    assert tabs_of(herdr, ws) == ["Corral", "Logs", "Opus•high"]
    assert herdr.ws[inside]["label"] == "me"


async def test_only_a_save_about_control_center_refreshes_it(herdr, cfg_path, inside):
    ws = open_center(herdr)
    app = app_with(herdr, cfg_path, TABS)
    async with app.run_test(size=(140, 50)) as pilot:
        s = await open_tab(pilot, app)
        s.query_one(TabbedContent).active = "tab-general"
        await pilot.pause()
        await save(pilot, app)
        await settle(pilot, app)
        assert tabs_of(herdr, ws) == ["Corral", "Logs"]
        # Nothing changed, but saved in its tab: what was closed comes back.
        await open_tab(pilot, app)
        await save(pilot, app)
        await settle(pilot, app)
        assert tabs_of(herdr, ws) == ["Corral", "Logs", "Opus•high"]


async def test_outside_herdr_saving_just_saves(herdr, cfg_path):
    ws = open_center(herdr)
    app = app_with(herdr, cfg_path, TABS)
    async with app.run_test(size=(140, 50)) as pilot:
        s = await open_tab(pilot, app)
        s.query_one("#control-prefix", Input).value = "★"
        await save(pilot, app)
        await settle(pilot, app)
    assert config.load_file(cfg_path).control_center.prefix == "★"
    assert herdr.ws[ws]["label"] == "🟪 Control Center"
    assert tabs_of(herdr, ws) == ["Corral", "Logs"]


async def test_a_refresh_that_fails_says_so(herdr, cfg_path, inside):
    open_center(herdr)
    app = app_with(herdr, cfg_path, '[[control_center.tabs]]\nname = "x"\nfolder = "~/gone"\n')
    async with app.run_test(size=(140, 50)) as pilot:
        await open_tab(pilot, app)
        await save(pilot, app)
        await settle(pilot, app)
        assert any("no such folder: ~/gone" in n.message for n in app._notifications)
