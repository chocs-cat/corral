"""The settings screen, driven headlessly against the fake herdr."""

import asyncio
import shlex
import shutil
import threading
import tomllib
from dataclasses import replace
from pathlib import Path

import pytest
import tomlkit
from textual import events
from textual.widgets import (
    Button,
    DataTable,
    Input,
    OptionList,
    Select,
    Static,
    Switch,
    TabbedContent,
)

from corral import config, harnesses, ops, sidebar, tools
from corral.config import PRESETS, Utility, reshape
from corral.tui.app import AgentPicker, Confirm, CorralApp
from corral.tui.settings import (
    CommandEditor,
    FolderPicker,
    ModelEditor,
    SettingsScreen,
    command_status,
    layout_diagram,
)
from corral.tui.upgrades import UpgradeScreen
from tests.fake_herdr import fail
from tests.tui_helpers import pick_agent, settle, wait_for

B = "•"


@pytest.fixture
def cfg_path(tmp_path, root) -> Path:
    p = tmp_path / "config" / "config.toml"
    p.parent.mkdir()
    p.write_text(f'# mine\nroot = "{root}"\n\n[utility]\ntop = "true"\nbottom_right = "true"\n')
    return p


@pytest.fixture
def app(herdr, cfg_path, monkeypatch):
    monkeypatch.delenv("CORRAL_ROOT", raising=False)
    return CorralApp(config.load(cfg_path), herdr, config_path=cfg_path)


async def open_settings(pilot, app) -> SettingsScreen:
    await settle(pilot, app)
    await pilot.press("comma")
    await settle(pilot, app)
    assert isinstance(app.screen, SettingsScreen)
    return app.screen


async def show_tab(pilot, screen, tab: str) -> None:
    screen.query_one(TabbedContent).active = tab
    await wait_for(pilot, lambda: bool(screen.query_one(f"#{tab}").region.height))


async def click_again(pilot, screen, selector: str, label: str = "") -> None:
    """Click a button clicked just before, once it has `label`, if given: it
    takes no click while the press animation of the last one runs."""
    b = screen.query_one(selector, Button)
    await wait_for(
        pilot, lambda: not b.has_class("-active") and (not label or str(b.label) == label)
    )
    await pilot.click(selector)


async def model_editor(pilot, app) -> ModelEditor:
    """The model editor just opened, once its fields can be filled in."""
    await wait_for(pilot, lambda: isinstance(app.screen, ModelEditor))
    return app.screen


def saved(path: Path) -> dict:
    return tomllib.loads(path.read_text())


async def test_save_applies_root_and_utility(app, cfg_path, tmp_path):
    other = tmp_path / "Work"
    (other / "alpha" / ".git").mkdir(parents=True)
    control = '\n# every morning\n[[control_center.tabs]]\nagent = "opus/high"\n'
    cfg_path.write_text(cfg_path.read_text() + control)
    async with app.run_test(size=(160, 50)) as pilot:
        s = await open_settings(pilot, app)
        s.query_one("#root", Input).value = str(other)
        await show_tab(pilot, s, "tab-utility")
        s.query_one("#util-cmd-0", Input).value = "htop"
        await settle(pilot, app)
        assert "1 project" in str(s.query_one("#root-status").render())
        await pilot.press("ctrl+s")
        await settle(pilot, app)
        assert not isinstance(app.screen, SettingsScreen)
        assert app.cfg.root == other
        assert app.cfg.utility.panes[0].command == "htop"
        assert list(app.ptree.nodes) == ["~", "alpha"]  # re-scanned the new root
    data = saved(cfg_path)
    assert data["root"] == str(other)
    assert data["utility"]["top"] == "htop"
    assert cfg_path.read_text().startswith("# mine\n")
    assert cfg_path.read_text().endswith(control)  # unchanged there, so kept


async def test_the_orchestrator_tab_name_is_edited_and_can_be_emptied(app, cfg_path):
    async with app.run_test(size=(160, 50)) as pilot:
        for name in ("Boss", ""):
            s = await open_settings(pilot, app)
            field = s.query_one("#orchestrator-tab", Input)
            assert field.value == ("💎" if name else "Boss")
            field.value = name
            await pilot.press("ctrl+s")
            await settle(pilot, app)
            assert app.cfg.orchestrator_tab == name
            assert saved(cfg_path)["orchestrator_tab"] == name


async def test_nested_folders_switch_rescans_and_saves(app, cfg_path, tmp_path):
    other = tmp_path / "Work"
    (other / "alpha" / "notes").mkdir(parents=True)
    async with app.run_test(size=(160, 50)) as pilot:
        s = await open_settings(pilot, app)
        switch = s.query_one("#nested-folders", Switch)
        assert switch.value is False  # the file doesn't set it
        s.query_one("#root", Input).value = str(other)
        await settle(pilot, app)
        assert "1 project," in str(s.query_one("#root-status").render())
        switch.value = True
        await settle(pilot, app)
        assert "2 projects," in str(s.query_one("#root-status").render())
        await pilot.press("ctrl+s")
        await settle(pilot, app)
        assert app.cfg.nested_folders is True
        assert "alpha/notes" in app.ptree.nodes
    assert "nested_folders = true" in cfg_path.read_text()
    assert saved(cfg_path)["nested_folders"] is True


@pytest.mark.parametrize(
    ("setting", "before", "typed", "after"),
    [
        # Only extras in the field: the built-in list (node_modules) still applies.
        ("", "2 projects,", "beta", "1 project,"),
        # The file replaces the built-in list, so the field is the whole list.
        ('prune = ["beta"]\n', "2 projects,", "", "3 projects,"),
    ],
)
async def test_the_root_check_follows_the_prune_field(
    herdr, cfg_path, tmp_path, monkeypatch, setting, before, typed, after
):
    other = tmp_path / "Work"
    for name in ("alpha", "beta", "node_modules"):
        (other / name).mkdir(parents=True)
    app = settings_app(herdr, cfg_path, f'root = "{other}"\n{setting}', monkeypatch)
    async with app.run_test(size=(160, 50)) as pilot:
        s = await open_settings(pilot, app)

        def status() -> str:
            return str(s.query_one("#root-status").render())

        await wait_for(pilot, lambda: before in status())
        s.query_one("#prune", Input).value = typed
        await wait_for(pilot, lambda: after in status())
        await pilot.press("ctrl+s")
        await settle(pilot, app)
        listed = [rel for rel in app.ptree.nodes if rel != "~"]
        assert after.startswith(f"{len(listed)} project")  # the list agrees with the check


async def test_nested_folders_switch_shows_the_files_value(herdr, cfg_path, monkeypatch):
    monkeypatch.delenv("CORRAL_ROOT", raising=False)
    cfg_path.write_text(
        cfg_path.read_text().replace("\n\n[utility]", "\nnested_folders = true\n\n[utility]")
    )
    app = CorralApp(config.load(cfg_path), herdr, config_path=cfg_path)
    async with app.run_test(size=(160, 50)) as pilot:
        s = await open_settings(pilot, app)
        assert s.query_one("#nested-folders", Switch).value is True


CUSTOM_PANES = """\
[utility]
# two side by side
[[utility.panes]]
name = "[files]"
command = "yazi"
focus = false
git_only = false

[[utility.panes]]
name = "git"
command = "printf '[/x]'"
split = "[files]"
direction = "right"
percent = 40
focus = true
git_only = false
"""


def settings_app(herdr, path: Path, text: str, monkeypatch) -> CorralApp:
    monkeypatch.delenv("CORRAL_ROOT", raising=False)
    path.write_text(text)
    return CorralApp(config.load(path), herdr, config_path=path)


def rows(s: SettingsScreen) -> list[tuple[str, str, bool, str | None]]:
    """Each pane row: (name, command, git only, size)."""
    out = []
    names = [str(w.render()) for w in s.query("#util-panes Label.field") if str(w.render())]
    for i, name in enumerate(names):
        pct = s.query(f"#util-pct-{i}")
        out.append(
            (
                name,
                s.query_one(f"#util-cmd-{i}", Input).value,
                s.query_one(f"#util-git-{i}", Switch).value,
                pct.first(Input).value if pct else None,
            )
        )
    return out


async def pick(pilot, s: SettingsScreen, key: str) -> None:
    """Choose a shape and wait for shape_changed to finish (#75): it sets the
    shape, remounts the rows, updates the note, then redraws the diagram. The
    old state already agrees with itself, so the shape is checked too, and the
    note can be unchanged (preset to preset), so the diagram is the last word."""
    s.query_one("#util-shape", Select).value = key

    def rebuilt() -> bool:
        drawn = layout_diagram(s.util_layout)
        return (
            s.shape == key
            and [r[0] for r in rows(s)] == [p.name for p in s.util_layout]
            and str(s.query_one("#util-note").render()) == s.util_note()
            and (
                not drawn
                or not s.query_one("#util-enabled", Switch).value
                or str(s.query_one("#util-diagram").render()) == drawn
            )
        )

    await wait_for(pilot, rebuilt)


async def test_a_custom_layout_keeps_its_shape_and_edits_its_commands(herdr, cfg_path, monkeypatch):
    head = cfg_path.read_text().split("\n\n[utility]")[0]
    app = settings_app(herdr, cfg_path, f"{head}\n\n{CUSTOM_PANES}", monkeypatch)
    async with app.run_test(size=(160, 50)) as pilot:
        s = await open_settings(pilot, app)
        await show_tab(pilot, s, "tab-utility")
        assert s.query_one("#util-shape", Select).value == "custom"
        assert rows(s) == [("[files]", "yazi", False, None), ("git", "printf '[/x]'", False, "40")]
        assert "change its shape there" in str(s.query_one("#util-note").render())
        unit = [str(w.render()) for w in s.query("#util-panes Label.unit")]
        assert "% of [files]'s width" in unit
        assert not s.query_one("#util-cmd-1", Input).disabled
        s.query_one("#util-cmd-1", Input).value = "tig"
        await pilot.press("ctrl+s")
        await settle(pilot, app)
        assert not isinstance(app.screen, SettingsScreen)
    text = cfg_path.read_text()
    assert text.endswith(CUSTOM_PANES.replace("printf '[/x]'", "tig"))


async def test_custom_again_restores_the_files_shape(herdr, cfg_path, monkeypatch):
    head = cfg_path.read_text().split("\n\n[utility]")[0]
    app = settings_app(herdr, cfg_path, f"{head}\n\n{CUSTOM_PANES}", monkeypatch)
    async with app.run_test(size=(160, 50)) as pilot:
        s = await open_settings(pilot, app)
        await show_tab(pilot, s, "tab-utility")
        await pick(pilot, s, "stacked")
        assert "Pick a layout" in str(s.query_one("#util-note").render())
        s.query_one("#util-cmd-1", Input).value = "tig"
        s.query_one("#util-pct-1", Input).value = "30"
        await wait_for(pilot, lambda: [r[0] for r in rows(s)] == ["top", "bottom"])
        await pick(pilot, s, "custom")
        assert rows(s) == [("[files]", "yazi", False, None), ("git", "tig", False, "30")]
        assert s.collect().utility.panes == (
            config.Pane("[files]", "yazi"),
            config.Pane("git", "tig", "[files]", "right", 30, focus=True),
        )


SHORTHAND_DEFAULT = '[utility]\ntop = "yazi"\n'


async def test_the_default_layout_opens_on_its_preset_and_saves_unchanged(
    herdr, cfg_path, root, monkeypatch
):
    text = f'root = "{root}"\n\n{SHORTHAND_DEFAULT}'
    app = settings_app(herdr, cfg_path, text, monkeypatch)
    async with app.run_test(size=(160, 50)) as pilot:
        s = await open_settings(pilot, app)
        await show_tab(pilot, s, "tab-utility")
        shape = s.query_one("#util-shape", Select)
        assert shape.value == "top_two"
        assert [v for _, v in s.shape_options()] == [p.key for p in PRESETS]  # no Custom
        assert rows(s) == [
            ("top", "yazi", False, None),
            ("bottom_left", "", False, "50"),
            ("bottom_right", "lazygit", True, "65"),
        ]
        await pick(pilot, s, "top_two")  # the current shape: nothing changes
        assert not s.dirty()
        await pilot.press("ctrl+s")
        await settle(pilot, app)
        assert not isinstance(app.screen, SettingsScreen)
    assert cfg_path.read_text() == text


@pytest.mark.parametrize("preset", PRESETS, ids=lambda p: p.key)
async def test_picking_a_preset_saves_its_shape(herdr, cfg_path, root, monkeypatch, preset):
    app = settings_app(herdr, cfg_path, f'root = "{root}"\n', monkeypatch)
    async with app.run_test(size=(160, 50)) as pilot:
        s = await open_settings(pilot, app)
        await show_tab(pilot, s, "tab-utility")
        await pick(pilot, s, preset.key)
        assert [r[0] for r in rows(s)] == [p.name for p in preset.panes]
        await pilot.press("ctrl+s")
        await settle(pilot, app)
        assert not isinstance(app.screen, SettingsScreen)
    assert config.load_file(cfg_path).utility.panes == reshape(Utility().panes, preset.panes)


async def test_switching_shape_keeps_values_by_position(herdr, cfg_path, root, monkeypatch):
    app = settings_app(herdr, cfg_path, f'root = "{root}"\n', monkeypatch)
    async with app.run_test(size=(160, 50)) as pilot:
        s = await open_settings(pilot, app)
        await show_tab(pilot, s, "tab-utility")
        await pick(pilot, s, "grid")
        assert rows(s) == [
            ("top_left", "yazi", False, None),
            ("bottom_left", "", False, "50"),
            ("top_right", "lazygit", True, "65"),
            ("bottom_right", "", False, "50"),
        ]
        units = [str(w.render()) for w in s.query("#util-panes Label.unit")]
        assert "% of top_left's height" in units
        assert "% of bottom_left's width" in units


async def test_going_back_to_the_files_preset_restores_it(herdr, cfg_path, root, monkeypatch):
    panes = tuple(replace(p, focus=p.name == "top") for p in Utility().panes)
    cfg = replace(config.load(cfg_path), utility=Utility(True, panes))
    config.save(cfg, cfg_path)
    app = settings_app(herdr, cfg_path, cfg_path.read_text(), monkeypatch)
    async with app.run_test(size=(160, 50)) as pilot:
        s = await open_settings(pilot, app)
        await show_tab(pilot, s, "tab-utility")
        for other in ("one", "grid"):
            await pick(pilot, s, other)
            assert s.dirty()
            await pick(pilot, s, "top_two")
            assert s.collect().utility.panes == panes
            assert not s.dirty()


async def test_the_shorthand_is_kept_while_it_fits(app, herdr, cfg_path):
    async with app.run_test(size=(160, 50)) as pilot:
        s = await open_settings(pilot, app)
        await show_tab(pilot, s, "tab-utility")
        s.query_one("#util-pct-1", Input).value = "60"
        await pilot.press("ctrl+s")
        await settle(pilot, app)
        assert not isinstance(app.screen, SettingsScreen)
    u = saved(cfg_path)["utility"]
    assert u["top_percent"] == 40
    assert "panes" not in u

    app = CorralApp(config.load(cfg_path), herdr, config_path=cfg_path)
    async with app.run_test(size=(160, 50)) as pilot:
        s = await open_settings(pilot, app)
        await show_tab(pilot, s, "tab-utility")
        await pick(pilot, s, "grid")
        await pilot.press("ctrl+s")
        await settle(pilot, app)
        assert not isinstance(app.screen, SettingsScreen)
    assert "[[utility.panes]]" in cfg_path.read_text()
    u = saved(cfg_path)["utility"]
    assert not set(config.SHORTHAND_KEYS) & set(u)
    assert [p["name"] for p in u["panes"]] == [p.name for p in PRESETS[-1].panes]


async def test_a_bad_size_names_its_pane(app, cfg_path, monkeypatch):
    before = cfg_path.read_text()
    async with app.run_test(size=(160, 50)) as pilot:
        s = await open_settings(pilot, app)
        await show_tab(pilot, s, "tab-utility")
        notes = []
        monkeypatch.setattr(s, "notify", lambda message, **kw: notes.append(message))
        s.query_one("#util-pct-2", Input).value = "abc"
        await pilot.press("ctrl+s")
        await settle(pilot, app)
        assert app.screen is s
        assert notes == ["bottom_right size: use 10 to 90%"]
    assert cfg_path.read_text() == before


async def test_the_enabled_switch_disables_the_picker_and_rows(app):
    async with app.run_test(size=(160, 50)) as pilot:
        s = await open_settings(pilot, app)
        await show_tab(pilot, s, "tab-utility")
        widgets = [s.query_one("#util-shape"), *s.query("#util-panes Input, #util-panes Switch")]
        assert len(widgets) == 1 + 3 + 3 + 2
        s.query_one("#util-enabled", Switch).value = False
        await wait_for(pilot, lambda: all(w.disabled for w in widgets))
        assert "no utility tab" in str(s.query_one("#util-diagram").render())
        s.query_one("#util-enabled", Switch).value = True
        await wait_for(pilot, lambda: not any(w.disabled for w in widgets))


async def test_add_remove_and_reorder_default_agents(app, cfg_path):
    async with app.run_test(size=(160, 50)) as pilot:
        s = await open_settings(pilot, app)
        await show_tab(pilot, s, "tab-agents")
        await pilot.click("#agent-add")
        # sonnet is highlighted: opus -> high
        await pick_agent(pilot, app, model=("up",), effort=("down",))
        await wait_for(pilot, lambda: app.screen is s)
        assert s.default_agents == ["sonnet/medium", "opus/high"]
        await pilot.click("#agent-up")  # the new one is highlighted
        assert s.default_agents == ["opus/high", "sonnet/medium"]
        s.query_one("#default-agents", OptionList).highlighted = 1
        await pilot.click("#agent-remove")
        await pilot.press("ctrl+s")
        await settle(pilot, app)
    assert saved(cfg_path)["default_agents"] == ["opus/high"]
    assert app.cfg.default_agents == ("opus/high",)


async def test_favorite_commands_are_added_edited_reordered_and_removed(app, cfg_path):
    async with app.run_test(size=(80, 70)) as pilot:
        s = await open_settings(pilot, app)
        await show_tab(pilot, s, "tab-agents")
        await pilot.click("#command-add")
        await wait_for(pilot, lambda: isinstance(app.screen, CommandEditor))
        await pilot.press("enter")  # empty: refused
        assert isinstance(app.screen, CommandEditor)
        await pilot.press(*"/review", "enter")
        await wait_for(pilot, lambda: app.screen is s)
        assert s.commands == ["/corral:orchestrator", "/review"]
        await pilot.click("#command-up")  # the new one is highlighted
        assert s.commands == ["/review", "/corral:orchestrator"]
        await pilot.click("#command-edit")
        await wait_for(pilot, lambda: isinstance(app.screen, CommandEditor))
        await pilot.press("end", *" it", "ctrl+s")
        await wait_for(pilot, lambda: app.screen is s)
        s.query_one("#favorite-commands", OptionList).highlighted = 1
        await pilot.click("#command-remove")
        await pilot.press("ctrl+s")
        await settle(pilot, app)
        assert app.cfg.favorite_commands == ("/review it",)
        assert saved(cfg_path)["favorite_commands"] == ["/review it"]
        s = await open_settings(pilot, app)
        await show_tab(pilot, s, "tab-agents")
        await pilot.click("#command-remove")
        await pilot.press("ctrl+s")
        await settle(pilot, app)
    assert saved(cfg_path)["favorite_commands"] == []  # none, not the default


@pytest.mark.parametrize(
    ("tab", "button"),
    [("agents", "command-down"), ("control", "control-down"), ("models", "model-down")],
)
async def test_every_list_button_is_reachable_at_80_columns(app, tab, button):
    async with app.run_test(size=(80, 24)) as pilot:
        s = await open_settings(pilot, app)
        await show_tab(pilot, s, f"tab-{tab}")
        target, pane = s.query_one(f"#{button}"), s.query_one(f"#tab-{tab}")
        target.scroll_visible(animate=False)
        await wait_for(pilot, lambda: pane.region.contains_region(target.region))


async def test_model_editor_adds_and_edits(app, cfg_path):
    async with app.run_test(size=(160, 50)) as pilot:
        s = await open_settings(pilot, app)
        await show_tab(pilot, s, "tab-models")
        await pilot.click("#model-add")
        ed = await model_editor(pilot, app)
        ed.query_one("#m-key", Input).value = "gem"
        ed.query_one("#m-display", Input).value = "Gemini"
        ed.query_one("#m-tool", Select).value = "gemini"
        ed.query_one("#m-args", Input).value = "--model pro --effort {effort}"
        preview = ed.query_one("#m-preview")
        await wait_for(pilot, lambda: "gemini --model pro --effort" in str(preview.render()))
        await pilot.press("ctrl+s")
        await wait_for(pilot, lambda: app.screen is s)
        assert [m.key for m in s.custom] == ["gem"]
        # a second custom model can't take the first one's key
        await click_again(pilot, s, "#model-add")
        ed = await model_editor(pilot, app)
        ed.query_one("#m-key", Input).value = "gem"
        ed.query_one("#m-display", Input).value = "Other"
        await pilot.press("ctrl+s")
        assert isinstance(app.screen, ModelEditor)  # refused
        await pilot.press("escape")
        await wait_for(pilot, lambda: app.screen is s)
        # customize a built-in: a custom model with its key replaces it
        s.query_one("#builtin-table", DataTable).move_cursor(row=1)  # sonnet
        await pilot.click("#builtin-customize")
        ed = await model_editor(pilot, app)
        assert ed.query_one("#m-key", Input).disabled
        ed.query_one("#m-display", Input).value = "Son"
        await pilot.press("ctrl+s")
        await wait_for(pilot, lambda: app.screen is s)
        assert [(m.key, m.display) for m in s.custom] == [("gem", "Gemini"), ("sonnet", "Son")]
        assert "replaced by custom" in str(
            s.query_one("#builtin-table", DataTable).get_row("sonnet")
        )
        # rename a model a default agent uses: the default follows it
        s.query_one("#custom-table", DataTable).move_cursor(row=1)
        await pilot.click("#model-edit")
        ed = await model_editor(pilot, app)
        ed.query_one("#m-key", Input).value = "son"
        await pilot.press("ctrl+s")
        await wait_for(pilot, lambda: app.screen is s)
        assert s.default_agents == ["son/medium"]
        await pilot.press("ctrl+s")
        await settle(pilot, app)
    data = saved(cfg_path)
    assert [m["key"] for m in data["models"]] == ["gem", "son"]
    assert data["models"][0]["args"] == ["--model", "pro", "--effort", "{effort}"]
    assert data["default_agents"] == ["son/medium"]
    assert "efforts" not in data["models"][0]  # filled in by the editor, so not stored
    assert data["models"][1]["efforts"] == list(config.CLAUDE_EFFORTS)  # Sonnet's
    assert "efforts" not in data
    assert "hide_models" not in data


async def test_a_model_without_efforts_saved_as_it_was_isnt_edited(app, cfg_path):
    model = '\n[[models]]\nkey = "gem"\ntool = "gemini"\ndisplay = "Gemini"\nargs = []\n'
    cfg_path.write_text(cfg_path.read_text() + model)
    async with app.run_test(size=(160, 50)) as pilot:
        s = await open_settings(pilot, app)
        await show_tab(pilot, s, "tab-models")
        await pilot.click("#model-edit")
        ed = await model_editor(pilot, app)
        assert ed.query_one("#m-efforts", Input).value == " ".join(config.FALLBACK_EFFORTS)
        await pilot.press("ctrl+s")
        await wait_for(pilot, lambda: app.screen is s)
        assert not s.dirty()
        await click_again(pilot, s, "#model-edit")
        ed = await model_editor(pilot, app)
        ed.query_one("#m-efforts", Input).value = "low high"
        await pilot.press("ctrl+s")
        await wait_for(pilot, lambda: app.screen is s)
        assert s.custom[0].efforts == ("low", "high")  # typed, so kept


async def test_hiding_a_default_agents_model_drops_it_from_defaults(app, cfg_path):
    async with app.run_test(size=(160, 50)) as pilot:
        s = await open_settings(pilot, app)
        await show_tab(pilot, s, "tab-models")
        s.query_one("#builtin-table", DataTable).move_cursor(row=1)  # sonnet
        await pilot.pause()
        await pilot.click("#builtin-hide")
        assert s.default_agents == []
        assert str(s.query_one("#builtin-hide", Button).label) == "Show"
        s.query_one("#builtin-table", DataTable).move_cursor(row=2)  # fable
        await click_again(pilot, s, "#builtin-hide", "Hide")
        await click_again(pilot, s, "#builtin-hide", "Show")  # and back
        await pilot.press("ctrl+s")
        await settle(pilot, app)
    data = saved(cfg_path)
    assert data["default_agents"] == []
    assert data["hide_models"] == ["sonnet"]
    assert "models" not in data
    assert "sonnet" not in [m.key for m in app.cfg.models]


async def test_cancel_asks_only_when_something_changed(app, cfg_path):
    before = cfg_path.read_text()
    async with app.run_test(size=(160, 50)) as pilot:
        await open_settings(pilot, app)
        await pilot.press("escape")
        await settle(pilot, app)
        assert not isinstance(app.screen, SettingsScreen)

        s = await open_settings(pilot, app)
        await show_tab(pilot, s, "tab-utility")
        await pilot.click("#util-enabled")
        assert s.query_one("#util-enabled", Switch).value is False
        assert s.query_one("#util-cmd-0", Input).disabled
        assert s.query_one("#util-shape", Select).disabled
        await pilot.press("escape")
        await wait_for(pilot, lambda: isinstance(app.screen, Confirm))
        await pilot.press("n")
        await wait_for(pilot, lambda: app.screen is s)  # still editing
        await pilot.press("escape")
        await wait_for(pilot, lambda: isinstance(app.screen, Confirm))
        await pilot.press("y")
        await settle(pilot, app)
        assert not isinstance(app.screen, SettingsScreen)
    assert cfg_path.read_text() == before


@pytest.mark.parametrize("dirty", [True, False])
async def test_escapes_that_arrive_together_act_once(app, dirty):
    async with app.run_test(size=(160, 50)) as pilot:
        main = app.screen
        s = await open_settings(pilot, app)
        if dirty:
            s.query_one("#orchestrator-tab", Input).value = "Boss"
        for _ in range(2):  # not pilot.press, which waits after each key
            app.post_message(events.Key("escape", None))
        if dirty:
            await wait_for(pilot, lambda: isinstance(app.screen, Confirm))
            await settle(pilot, app)
            assert app.screen_stack[:-1] == [main, s]  # asked once, and still asking
            await wait_for(pilot, lambda: app.screen.shown)
            await pilot.press("escape")  # pressed once it shows, it answers no
            await wait_for(pilot, lambda: app.screen is s)
            await pilot.press("escape")
            await wait_for(pilot, lambda: isinstance(app.screen, Confirm))
            await pilot.press("y")
        await wait_for(pilot, lambda: app.screen is main)
        await settle(pilot, app)


@pytest.mark.parametrize(
    ("line", "field", "good", "problem"),
    [
        ("scan_depth = 11", "#scan-depth", "4", "scan depth: use 0 to 10"),
        ("agent_timeout_ms = 500", "#timeout", "30", "start timeout: use 1 to 300 seconds"),
        ("shell_timeout_ms = 0", "#shell-timeout", "120", "shell timeout: use 1 to 300 seconds"),
        ("refresh_seconds = inf", "#refresh", "5", "refresh interval: use 0.5 to 3600 seconds"),
    ],
)
async def test_a_number_out_of_range_in_the_file_is_corrected_in_the_screen(
    app, cfg_path, monkeypatch, line, field, good, problem
):
    cfg_path.write_text(f"{line}\n{cfg_path.read_text()}")
    before = cfg_path.read_text()
    async with app.run_test(size=(160, 50)) as pilot:
        s = await open_settings(pilot, app)
        assert not s.dirty()
        notes = []
        monkeypatch.setattr(s, "notify", lambda message, **kw: notes.append(message))
        await pilot.press("ctrl+s")
        assert (app.screen, notes) == (s, [problem])
        assert cfg_path.read_text() == before
        s.query_one(field, Input).value = good
        await pilot.press("ctrl+s")
        await settle(pilot, app)
        assert not isinstance(app.screen, SettingsScreen)
    key = line.split()[0]
    assert saved(cfg_path)[key] == {"#timeout": 30000, "#shell-timeout": 120000}.get(
        field, int(good)
    )


async def test_bad_values_are_not_saved(app, cfg_path, tmp_path):
    before = cfg_path.read_text()
    async with app.run_test(size=(160, 50)) as pilot:
        s = await open_settings(pilot, app)
        s.query_one("#root", Input).value = str(tmp_path / "nowhere")
        await settle(pilot, app)
        assert "no such folder" in str(s.query_one("#root-status").render())
        await pilot.press("ctrl+s")
        await settle(pilot, app)
        assert app.screen is s
        s.query_one("#root", Input).value = str(tmp_path)
        await show_tab(pilot, s, "tab-agents")
        s.query_one("#timeout", Input).value = "999"
        await pilot.press("ctrl+s")
        await settle(pilot, app)
        assert app.screen is s
    assert cfg_path.read_text() == before


async def test_missing_root_opens_settings_on_start(herdr, tmp_path, monkeypatch):
    monkeypatch.delenv("CORRAL_ROOT", raising=False)
    p = tmp_path / "c.toml"
    p.write_text(f'root = "{tmp_path / "gone"}"\n')
    app = CorralApp(config.load(p), herdr, config_path=p)
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(pilot, app)
        assert isinstance(app.screen, SettingsScreen)


async def test_browse_picks_a_folder(app, root):
    async with app.run_test(size=(160, 50)) as pilot:
        s = await open_settings(pilot, app)
        await pilot.click("#browse")
        await wait_for(pilot, lambda: isinstance(app.screen, FolderPicker))
        await pilot.press("backspace")  # up to the root's parent
        await pilot.press("c")
        await wait_for(pilot, lambda: app.screen is s)
        assert Path(s.query_one("#root", Input).value).expanduser() == root.parent


def test_command_status():
    assert "plain shell" in command_status("").plain
    assert command_status("env --x").plain.startswith("✓")
    assert "not installed" in command_status("no-such-program-zz").plain
    assert command_status("A=1 env").plain.startswith("✓")
    assert "as written" in command_status("while true; do date; done").plain
    assert "project's folder" in command_status("./dev.sh").plain
    assert "can't parse" in command_status("'open").plain


async def test_main_screen_keys_do_nothing_on_other_screens(app, herdr, root):
    """App bindings apply on every screen: o/x/q must not act on the project
    list (or quit) from Settings or a dialog."""
    ws = ops.up(herdr, app.cfg, root / "courses").workspace
    async with app.run_test(size=(160, 50)) as pilot:
        s = await open_settings(pilot, app)
        s.query_one("#browse").focus()
        await pilot.press("x", "o", "a", "q")
        await settle(pilot, app)
        assert app.screen is s
        assert app.is_running
        assert ws in herdr.ws
        assert len(herdr.ws) == 1
        await pilot.press("escape")
        await settle(pilot, app)
        app.move_to("courses")
        await pilot.press("a")
        await wait_for(pilot, lambda: isinstance(app.screen, AgentPicker))
        await pilot.press("x", "s")
        await settle(pilot, app)
        assert isinstance(app.screen, AgentPicker)


async def test_utility_sizes_are_saved_and_checked(app, cfg_path):
    async with app.run_test(size=(160, 50)) as pilot:
        s = await open_settings(pilot, app)
        await show_tab(pilot, s, "tab-utility")
        assert s.query_one("#util-pct-2", Input).value == "65"
        s.query_one("#util-pct-1", Input).value = "95"
        await pilot.press("ctrl+s")
        await settle(pilot, app)
        assert app.screen is s  # out of range: not saved
        s.query_one("#util-pct-1", Input).value = "60"
        s.query_one("#util-pct-2", Input).value = "70"
        await pilot.press("ctrl+s")
        await settle(pilot, app)
        assert not isinstance(app.screen, SettingsScreen)
    u = saved(cfg_path)["utility"]
    assert (u["top_percent"], u["bottom_left_percent"]) == (40, 30)


@pytest.fixture
def no_lazygit(monkeypatch):
    """lazygit missing, Homebrew present; tools.install "installs" it."""
    real = shutil.which
    found = {"brew": "/bin/brew"}

    def which(name, *a, **k):
        if name in ("lazygit", "brew"):
            return found.get(name)
        return real(name, *a, **k)

    def install(name, **kwargs):
        found[name] = f"/bin/{name}"
        return tools.InstallResult(name, "installed", ["brew", "install", name], f"/bin/{name}")

    monkeypatch.setattr(shutil, "which", which)
    monkeypatch.setattr(tools, "install", install)
    return found


async def test_install_a_missing_tool_from_settings(app, no_lazygit):
    async with app.run_test(size=(160, 60)) as pilot:
        s = await open_settings(pilot, app)
        await show_tab(pilot, s, "tab-utility")
        s.query_one("#util-cmd-2", Input).value = "lazygit"
        status = s.query_one("#util-status-2")
        await wait_for(pilot, lambda: "install it below" in str(status.render()))
        assert s.query_one("#tool-lazygit-install").has_class("hidden") is False
        assert "brew install lazygit" in str(s.query_one("#tool-lazygit-status").render())
        s.query_one("#tool-lazygit-install", Button).press()
        await wait_for(pilot, lambda: isinstance(app.screen, Confirm))
        await pilot.press("y")
        await settle(pilot, app)
        assert app.screen is s
        assert "lazygit" in no_lazygit
        assert "✓" in str(s.query_one("#util-status-2").render())
        assert s.query_one("#tool-lazygit-install").has_class("hidden")


async def test_start_notes_missing_utility_tools(herdr, tmp_path, root, monkeypatch, no_lazygit):
    monkeypatch.delenv("CORRAL_ROOT", raising=False)
    p = tmp_path / "c.toml"
    p.write_text(f'root = "{root}"\n[utility]\ntop = ""\n')
    notes = []
    monkeypatch.setattr(CorralApp, "notify", lambda self, msg, **kw: notes.append(msg))
    app = CorralApp(config.load(p), herdr, config_path=p)
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(pilot, app)
    assert any("lazygit (a terminal UI for git) isn't installed" in n for n in notes)


@pytest.fixture
def harness_calls(monkeypatch):
    """Codex 1.0 installed with Homebrew and 1.1 out, Claude Code missing;
    upgrades are recorded."""
    calls = []

    def status_of(name, settings=None, *, check_latest=False, **kw):
        if name != "codex":
            h = harnesses.known(name)
            return harnesses.HarnessStatus(
                name, h.title if h else name, "https://x", None, None, None, "", None, None, False
            )
        argv = ["brew", "upgrade", "--cask", "codex"]
        return harnesses.HarnessStatus(
            "codex", "Codex", "https://x", "/bin/codex", "1.0", "1.1" if check_latest else None,
            "Homebrew cask codex", argv, argv, False,
        )  # fmt: skip

    def upgrade(name, settings=None, *, dry_run=False, **kw):
        argv = shlex.split(settings.command) if settings and settings.command else ["brew"]
        if not dry_run:
            calls.append((name, argv))
        action = "planned" if dry_run else "upgraded"
        return harnesses.UpgradeResult(
            name, action, argv, "1.0", None if dry_run else "1.1", latest="1.1"
        )

    monkeypatch.setattr(harnesses, "status_of", status_of)
    monkeypatch.setattr(harnesses, "upgrade", upgrade)
    return calls


async def test_closing_the_screen_while_harnesses_are_checked(app, monkeypatch):
    """A check that comes back after the screen's widgets are gone, but before
    the screen has cancelled its workers, just stops."""
    started, release, returned = threading.Event(), threading.Event(), threading.Event()

    def status_of(name, settings=None, *, check_latest=False, **kw):
        started.set()
        release.wait(60)
        returned.set()
        return harnesses.HarnessStatus(
            name, name, "https://x", None, None, None, "", None, None, False
        )

    async def on_unmount(self) -> None:
        # Hold the screen's teardown, its widgets half gone, until the
        # pending check has come back.
        if self.id == "h-codex-status":
            release.set()
            await asyncio.to_thread(returned.wait, 60)

    monkeypatch.setattr(harnesses, "status_of", status_of)
    monkeypatch.setattr(Static, "on_unmount", on_unmount, raising=False)
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(pilot, app)
        await pilot.press("comma")
        await wait_for(pilot, lambda: isinstance(app.screen, SettingsScreen) and started.is_set())
        s = app.screen
        await pilot.press("escape")
        await wait_for(pilot, lambda: app.screen is not s and returned.is_set())
        await settle(pilot, app)
        assert not isinstance(app.screen, SettingsScreen)


async def test_upgrade_all_waits_for_the_first_check(app, monkeypatch, harness_calls):
    """Claude Code is known to be missing, Codex not looked at yet."""
    release, on_codex = threading.Event(), threading.Event()
    real = harnesses.status_of

    def status_of(name, *args, **kw):
        if name == "codex":
            on_codex.set()
            release.wait(60)
        return real(name, *args, **kw)

    monkeypatch.setattr(harnesses, "status_of", status_of)
    notes = []
    async with app.run_test(size=(80, 24)) as pilot:
        await settle(pilot, app)
        monkeypatch.setattr(app, "notify", lambda message, **kw: notes.append(message))
        try:
            await pilot.press("U")
            await wait_for(pilot, on_codex.is_set)
            await pilot.press("a")
            await wait_for(pilot, lambda: bool(notes))
        finally:
            release.set()
        assert "still checking" in notes[0]
        await settle(pilot, app)
        await pilot.press("a")
        await wait_for(pilot, lambda: isinstance(app.screen, Confirm))
    assert harness_calls == []


async def test_harnesses_tab_shows_versions_and_saves_the_command(app, cfg_path, harness_calls):
    async with app.run_test(size=(160, 60)) as pilot:
        s = await open_settings(pilot, app)
        await show_tab(pilot, s, "tab-harnesses")
        await settle(pilot, app)
        assert "1.0 → 1.1 available" in str(s.query_one("#h-codex-status").render())
        assert "not installed" in str(s.query_one("#h-claude-status").render())
        assert s.query_one("#h-codex-command", Input).placeholder == "brew upgrade --cask codex"
        assert not s.query(".harness-upgrade")  # upgrading is the upgrades screen's job

        s.query_one("#h-codex-command", Input).value = "brew upgrade --greedy codex"
        hint = s.query_one("#h-codex-hint")
        await wait_for(pilot, lambda: "yours, instead of" in str(hint.render()))
        await pilot.press("ctrl+s")
        await settle(pilot, app)
        assert not isinstance(app.screen, SettingsScreen)
    assert harness_calls == []
    assert saved(cfg_path)["harnesses"] == {"codex": {"command": "brew upgrade --greedy codex"}}
    assert app.cfg.harnesses["codex"].command == "brew upgrade --greedy codex"


async def test_upgrades_screen(app, harness_calls):
    async with app.run_test(size=(160, 60)) as pilot:
        await settle(pilot, app)
        await pilot.press("U")
        await settle(pilot, app)
        u = app.screen
        assert isinstance(u, UpgradeScreen)
        assert "1.0 → 1.1 available" in str(u.query_one("#u-codex-status").render())
        assert "Homebrew cask codex" in str(u.query_one("#u-codex-from").render())
        assert "brew upgrade --cask codex" in str(u.query_one("#u-codex-command").render())
        assert str(u.query_one("#u-codex-upgrade", Button).label) == "Upgrade Codex to 1.1"
        assert u.query_one("#u-claude-upgrade").has_class("hidden")  # not installed

        await pilot.press("x")  # main-screen keys do nothing here
        assert app.screen is u
        await pilot.press("a")  # upgrade all: only codex is installed
        await wait_for(pilot, lambda: isinstance(app.screen, Confirm))
        assert "Codex 1.0 → 1.1" in app.screen.body
        await pilot.press("y")
        await settle(pilot, app)
        assert app.screen is u
        assert harness_calls == [("codex", ["brew"])]

        await pilot.press("escape")
        await wait_for(pilot, lambda: not isinstance(app.screen, UpgradeScreen))


async def test_agy_in_settings_and_upgrades_screens(app, cfg_path, monkeypatch):
    calls = []

    def status_of(name, settings=None, *, check_latest=False, **kw):
        if name == "agy":
            argv = ["brew", "upgrade", "--cask", "antigravity-cli"]
            return harnesses.HarnessStatus(
                "agy",
                "Antigravity CLI",
                "https://antigravity.google",
                "/bin/agy",
                "1.6.4",
                "1.6.7" if check_latest else None,
                "Homebrew cask antigravity-cli",
                argv,
                shlex.split(settings.command) if settings and settings.command else argv,
                bool(settings and settings.command),
            )
        h = harnesses.known(name)
        return harnesses.HarnessStatus(
            name, h.title if h else name, "https://x", None, None, None, "", None, None, False
        )

    def upgrade(name, settings=None, *, dry_run=False, **kw):
        argv = (
            shlex.split(settings.command)
            if settings and settings.command
            else ["brew", "upgrade", "--cask", "antigravity-cli"]
        )
        if not dry_run:
            calls.append((name, argv))
        return harnesses.UpgradeResult(
            name,
            "planned" if dry_run else "upgraded",
            argv,
            "1.6.4",
            None if dry_run else "1.6.7",
            latest="1.6.7",
        )

    monkeypatch.setattr(harnesses, "status_of", status_of)
    monkeypatch.setattr(harnesses, "upgrade", upgrade)
    async with app.run_test(size=(160, 60)) as pilot:
        s = await open_settings(pilot, app)
        await show_tab(pilot, s, "tab-harnesses")
        await settle(pilot, app)
        assert "1.6.4 → 1.6.7 available" in str(s.query_one("#h-agy-status").render())
        assert (
            s.query_one("#h-agy-command", Input).placeholder
            == "brew upgrade --cask antigravity-cli"
        )
        s.query_one("#h-agy-command", Input).value = "agy update"
        hint = s.query_one("#h-agy-hint")
        await wait_for(pilot, lambda: "yours, instead of" in str(hint.render()))
        await pilot.press("ctrl+s")
        await settle(pilot, app)
        assert saved(cfg_path)["harnesses"] == {"agy": {"command": "agy update"}}

        await pilot.press("U")
        await settle(pilot, app)
        u = app.screen
        assert isinstance(u, UpgradeScreen)
        assert "1.6.4 → 1.6.7 available" in str(u.query_one("#u-agy-status").render())
        assert "Homebrew cask antigravity-cli" in str(u.query_one("#u-agy-from").render())
        assert "agy update" in str(u.query_one("#u-agy-command").render())
        assert str(u.query_one("#u-agy-upgrade", Button).label) == "Upgrade Antigravity CLI"
        await pilot.press("a")
        await wait_for(pilot, lambda: isinstance(app.screen, Confirm))
        assert "Antigravity CLI 1.6.4 → 1.6.7" in app.screen.body
        await pilot.press("y")
        await settle(pilot, app)
        assert calls == [("agy", ["agy", "update"])]


GRID_50 = """\
┌─────────────────────┬──────────────────────┐
│                     │                      │
│       top_left      │      top_right       │
│        shell        │        shell         │
│                     │                      │
│                     │                      │
├─────────────────────┼──────────────────────┤
│                     │                      │
│     bottom_left     │     bottom_right     │
│        shell        │        shell         │
│                     │                      │
└─────────────────────┴──────────────────────┘"""

DEFAULT_LAYOUT = """\
┌────────────────────────────────────────────┐
│                                            │
│                    top                     │
│                    yazi                    │
│                                            │
│                                            │
├───────────────┬────────────────────────────┤
│               │                            │
│  bottom_left  │        bottom_right        │
│     shell     │          lazygit           │
│               │                            │
└───────────────┴────────────────────────────┘"""


def test_layout_diagram_draws_to_scale():
    assert layout_diagram(PRESETS[-1].panes) == GRID_50
    assert layout_diagram(Utility().panes) == DEFAULT_LAYOUT


def test_layout_diagram_of_one_pane():
    drawn = (layout_diagram((config.Pane("main", "htop -d 5"),)) or "").splitlines()
    assert drawn[0] == "┌" + "─" * 44 + "┐"
    assert drawn[-1] == "└" + "─" * 44 + "┘"
    assert len(drawn) == 12
    assert all(line.startswith("│") and line.endswith("│") for line in drawn[1:-1])
    assert [line.strip("│ ") for line in drawn[1:-1] if line.strip("│ ")] == ["main", "htop"]


def test_layout_diagram_with_one_row_shows_only_the_name():
    panes = (config.Pane("a"), config.Pane("b", "htop", "a", "down", 70))
    drawn = layout_diagram(panes, w=10, h=4) or ""
    assert (
        drawn
        == "┌──────────┐\n│    a     │\n├──────────┤\n│    b     │\n│   htop   │\n└──────────┘"
    )


TOO_FINE = (
    config.Pane("p0"),
    *(config.Pane(f"p{i}", "", f"p{i - 1}", "down", 10) for i in range(1, 6)),
)


def test_a_layout_too_fine_to_draw_is_none():
    assert layout_diagram(TOO_FINE) is None


def custom_file(root, panes) -> str:
    cfg = config.Config(root=root, utility=Utility(panes=panes))
    return tomlkit.dumps({"root": str(root), "utility": config.to_data(cfg)["utility"]})


async def test_the_screen_draws_the_layout(herdr, cfg_path, root, monkeypatch):
    app = settings_app(herdr, cfg_path, f'root = "{root}"\n', monkeypatch)
    async with app.run_test(size=(160, 50)) as pilot:
        s = await open_settings(pilot, app)
        await show_tab(pilot, s, "tab-utility")
        assert str(s.query_one("#util-diagram").render()) == DEFAULT_LAYOUT
        await pick(pilot, s, "grid")
        want = layout_diagram(reshape(Utility().panes, PRESETS[-1].panes))
        assert str(s.query_one("#util-diagram").render()) == want
        s.query_one("#util-pct-1", Input).value = "30"
        assert layout_diagram(s.read_panes()) != want
        diagram = s.query_one("#util-diagram")
        await wait_for(pilot, lambda: str(diagram.render()) == layout_diagram(s.read_panes()))


async def test_the_screen_shows_names_literally_and_lists_what_it_cant_draw(
    herdr, cfg_path, root, monkeypatch
):
    panes = (config.Pane("[x]", "yazi"), config.Pane("[/y]", "", "[x]", "right", 50))
    app = settings_app(herdr, cfg_path, custom_file(root, panes), monkeypatch)
    async with app.run_test(size=(160, 50)) as pilot:
        s = await open_settings(pilot, app)
        await show_tab(pilot, s, "tab-utility")
        drawn = str(s.query_one("#util-diagram").render())
        assert "[x]" in drawn
        assert "[/y]" in drawn

    app = settings_app(herdr, cfg_path, custom_file(root, TOO_FINE), monkeypatch)
    async with app.run_test(size=(160, 50)) as pilot:
        s = await open_settings(pilot, app)
        await show_tab(pilot, s, "tab-utility")
        listed = str(s.query_one("#util-diagram").render())
        assert listed == "\n".join(f"p{i}: shell" for i in range(6))


async def test_saving_keeps_changes_made_to_the_file_while_the_screen_was_open(app, cfg_path, root):
    async with app.run_test(size=(160, 50)) as pilot:
        s = await open_settings(pilot, app)
        s.query_one("#scan-depth", Input).value = "2"
        good = cfg_path.read_text()

        cfg_path.write_text(broken := good + "oops")
        await pilot.press("ctrl+s")
        await settle(pilot, app)
        assert app.screen is s  # still open, with the edit
        assert s.query_one("#scan-depth", Input).value == "2"
        assert [n.title for n in app._notifications] == ["Not saved"]
        assert cfg_path.read_text() == broken

        cfg_path.write_text('orchestrator_tab = "Boss"\nscan_depth = 6\n' + good)
        assert ops.favorite(app.cfg, ["courses"], path=cfg_path).ok  # from another shell
        await pilot.press("ctrl+s")
        await settle(pilot, app)
        assert not isinstance(app.screen, SettingsScreen)
        assert app.cfg.favorites == (str(root / "courses"),)
        assert app.favs == ["courses"]
        assert (app.cfg.orchestrator_tab, app.cfg.scan_depth) == ("Boss", 2)
    data = saved(cfg_path)
    assert data["favorites"] == [str(root / "courses")]
    assert (data["orchestrator_tab"], data["scan_depth"]) == ("Boss", 2)


async def test_the_plugin_switch_saves_and_reloads(app, cfg_path, harness_calls):
    async with app.run_test(size=(160, 60)) as pilot:
        s = await open_settings(pilot, app)
        await show_tab(pilot, s, "tab-harnesses")
        switch = s.query_one("#plugin-install", Switch)
        assert switch.value is True  # the file doesn't set it
        switch.value = False
        await pilot.press("ctrl+s")
        await settle(pilot, app)
        assert not isinstance(app.screen, SettingsScreen)
        assert app.cfg.plugin_install is False
        s = await open_settings(pilot, app)
        assert s.query_one("#plugin-install", Switch).value is False
    assert saved(cfg_path)["plugin"] == {"install": False}
    assert cfg_path.read_text().startswith("# mine\n")


async def test_the_new_releases_switch_saves_and_reloads(app, cfg_path):
    async with app.run_test(size=(160, 60)) as pilot:
        s = await open_settings(pilot, app)
        assert s.query_one("#upgrade-check", Switch).value is True
        s.query_one("#upgrade-check", Switch).value = False
        await pilot.press("ctrl+s")
        await settle(pilot, app)
        assert app.cfg.upgrade_check is False
        s = await open_settings(pilot, app)
        assert s.query_one("#upgrade-check", Switch).value is False
    assert saved(cfg_path)["upgrade"] == {"check": False}
    assert cfg_path.read_text().startswith("# mine\n")


async def test_the_crew_switches_save_and_reload(app, cfg_path):
    async with app.run_test(size=(160, 60)) as pilot:
        s = await open_settings(pilot, app)
        assert s.query_one("#crew-close", Switch).value is True
        assert s.query_one("#crew-pr-toasts", Switch).value is False
        s.query_one("#crew-close", Switch).value = False
        s.query_one("#crew-pr-toasts", Switch).value = True
        await pilot.press("ctrl+s")
        await settle(pilot, app)
        assert (app.cfg.crew_finished, app.cfg.crew_pr_toasts) == ("keep", True)
        s = await open_settings(pilot, app)
        assert s.query_one("#crew-close", Switch).value is False
        assert s.query_one("#crew-pr-toasts", Switch).value is True
    assert saved(cfg_path)["crew"] == {"finished": "keep", "pr_toasts": True}
    assert cfg_path.read_text().startswith("# mine\n")


async def test_the_group_crews_switch_applies_when_saved(app, cfg_path, herdr, boss, monkeypatch):
    herdr.linked[sidebar.PLUGIN_ID] = True
    monkeypatch.delenv("HERDR_PANE_ID")
    ops.herdr_sync(herdr, cfg_path)
    assert herdr.view
    async with app.run_test(size=(160, 60)) as pilot:
        for grouped in (False, True):
            s = await open_settings(pilot, app)
            switch = s.query_one("#crew-group", Switch)
            assert switch.value is not grouped
            switch.value = grouped
            await pilot.press("ctrl+s")
            await settle(pilot, app)
            assert app.cfg.crew_group is grouped
            assert bool(herdr.view) is grouped
            assert saved(cfg_path).get("crew", {}).get("group", True) is grouped


@pytest.mark.parametrize("running", [False, True])
async def test_saving_warns_of_the_sidebar_only_when_herdr_runs(
    app, cfg_path, herdr, boss, monkeypatch, running
):
    """`herdr plugin list` works without a server, the rest doesn't."""
    herdr.linked[sidebar.PLUGIN_ID] = True
    monkeypatch.delenv("HERDR_PANE_ID")

    def report(*a):
        raise fail("internal", "boom")

    monkeypatch.setattr(herdr, "report_pane", report)
    async with app.run_test(size=(160, 60)) as pilot:
        s = await open_settings(pilot, app)
        herdr.unavailable = not running
        s.query_one("#crew-group", Switch).value = False
        await pilot.press("ctrl+s")
        await settle(pilot, app)
        assert saved(cfg_path)["crew"]["group"] is False
        warned = [n for n in app._notifications if "sidebar" in n.title]
        assert ["boom" in n.message for n in warned] == ([True] if running else [])


async def test_an_unknown_user_in_the_root_is_refused_not_a_crash(app, cfg_path):
    """#50: the root check runs as you type, and saving checks again."""
    before = cfg_path.read_text()
    async with app.run_test(size=(80, 24)) as pilot:
        s = await open_settings(pilot, app)
        s.query_one("#root", Input).value = "~nosuchuser-zz"
        await settle(pilot, app)
        assert "no such folder" in str(s.query_one("#root-status").render())
        await pilot.press("ctrl+s")
        await settle(pilot, app)
        assert app.screen is s
        assert any("no such user" in n.message for n in app._notifications)
    assert cfg_path.read_text() == before
