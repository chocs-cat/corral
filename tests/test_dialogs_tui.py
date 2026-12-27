"""The dialogs on an 80x24 terminal: their key hints answer the mouse, and
what a dialog needs to be answered stays in view."""

import threading

import pytest
from catkit_py.tui import KeysPanel
from textual.content import Content
from textual.widgets import Input, OptionList, RichLog, SelectionList, Static
from textual.widgets._toast import Toast

from corral import config, ops
from corral.tui.app import AgentPicker, CommandPicker, Confirm, CorralApp, PluginOffer, StopPicker
from corral.tui.dialogs import DialogBody, KeyHints
from corral.tui.keys import GROUPS
from corral.tui.settings import (
    CommandEditor,
    ControlTabEditor,
    FolderPicker,
    ModelEditor,
    SettingsScreen,
)
from tests.tui_helpers import settle, wait_for

SIZE = (80, 24)


@pytest.fixture
def app(herdr, root, tmp_path, monkeypatch) -> CorralApp:
    monkeypatch.delenv("CORRAL_ROOT", raising=False)
    path = tmp_path / "config.toml"
    path.write_text(f'root = "{root}"\n\n[utility]\ntop = "true"\nbottom_right = "true"\n')
    return CorralApp(config.load(path), herdr, config_path=path)


async def click_hint(pilot, app, text: str, button: int = 1) -> None:
    """Click the middle of a hint, where it is on the screen."""
    hints = app.screen.query_one(KeyHints)
    lines = str(hints.render()).split("\n")
    y = next(i for i, line in enumerate(lines) if text in line)
    at = (lines[y].index(text) + len(text) // 2, y)
    assert await pilot.click(hints, offset=at, button=button)
    await pilot.pause()


async def show(pilot, app, screen) -> list:
    """Open a dialog; the list gets its answer."""
    answers: list = []
    app.push_screen(screen, answers.append)
    await wait_for(pilot, lambda: app.screen is screen and bool(screen.query(KeyHints)))
    await pilot.pause()
    return answers


def shown(app, selector):
    """The part of a widget that isn't scrolled away or clipped."""
    return app.screen.find_widget(app.screen.query_one(selector)).visible_region


def in_view(app, *selectors) -> None:
    """Each widget is whole, inside its dialog and on the screen."""
    dialog = app.screen.query_one(".dialog").content_region
    for selector in selectors:
        w = app.screen.query_one(selector)
        assert w.region.height, selector
        assert dialog.contains_region(w.region), selector
        assert shown(app, selector) == w.region, selector


async def with_shop(pilot, app, root) -> str:
    """The id of a workspace built for shop, with its row selected."""
    ops.up(app.herdr, app.cfg, root / "shop")
    await settle(pilot, app)
    app.action_refresh()
    await settle(pilot, app)
    app.move_to("shop")
    return next(i for i, w in app.herdr.ws.items() if w["label"] == "shop")


def screens(app, root) -> dict:
    cfg = app.cfg
    return {
        "agent": AgentPicker(cfg, "shop"),
        "command": CommandPicker(Content("First prompt"), ("/a",), True),
        "stop": StopPicker("Stop", []),
        "folder": FolderPicker(root),
        "model": ModelEditor(None, [], set(), lambda tool: ["low"]),
        "favorite": CommandEditor(),
        "control": ControlTabEditor(None, [], cfg),
        "keys": KeysPanel(app.main_keys(), GROUPS),
    }


@pytest.mark.parametrize(
    "name", ["agent", "command", "stop", "folder", "model", "favorite", "control", "keys"]
)
async def test_every_dialog_can_be_left_with_the_mouse(app, root, name):
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        answers = await show(pilot, app, screens(app, root)[name])
        await click_hint(
            pilot, app, {"keys": "esc: close", "command": "esc: back"}.get(name, "esc: cancel")
        )
        assert answers == [None]


@pytest.mark.parametrize(
    ("hint", "answer"),
    [("i install", "install"), ("n not now", "later"), ("d don't ask again", "never")],
)
async def test_the_plugin_offer_is_answered_with_the_mouse(app, hint, answer):
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        answers = await show(pilot, app, PluginOffer(["Codex"], "1.0"))
        await click_hint(pilot, app, hint)
        assert answers == [answer]


async def test_a_workspace_is_closed_or_kept_with_the_mouse(app, root):
    async with app.run_test(size=SIZE) as pilot:
        ws = await with_shop(pilot, app, root)
        await pilot.press("x")
        await wait_for(pilot, lambda: isinstance(app.screen, Confirm))
        await pilot.press("enter")  # answers nothing
        assert isinstance(app.screen, Confirm)
        await click_hint(pilot, app, "n cancel")
        assert not isinstance(app.screen, Confirm)
        await settle(pilot, app)
        assert ws in app.herdr.ws

        await pilot.press("x")
        await wait_for(pilot, lambda: isinstance(app.screen, Confirm))
        await click_hint(pilot, app, "y proceed")
        await settle(pilot, app)
        assert ws not in app.herdr.ws


@pytest.mark.parametrize("button", [2, 3])
async def test_only_the_left_button_answers(app, root, button):
    async with app.run_test(size=SIZE) as pilot:
        ws = await with_shop(pilot, app, root)
        await pilot.press("x")
        await wait_for(pilot, lambda: isinstance(app.screen, Confirm))
        await click_hint(pilot, app, "y proceed", button)
        await click_hint(pilot, app, "n cancel", button)
        assert isinstance(app.screen, Confirm)
        assert ws in app.herdr.ws
        await pilot.press("n")
        await settle(pilot, app)

        answers = await show(pilot, app, screens(app, root)["favorite"])  # an editor's foot
        await click_hint(pilot, app, "esc: cancel", button)
        assert not answers


def messages(app) -> list[str]:
    return [str(t.render()) for t in app.screen.query(Toast) if t.region.height]


@pytest.mark.parametrize("question", ["confirm", "plugin"])
async def test_messages_wait_for_a_questions_answer(app, question):
    body = "\n".join(f"  w{i} 'project {i}' {'long ' * 20}" for i in range(40))
    async with app.run_test(size=SIZE, notifications=True) as pilot:
        await settle(pilot, app)
        app.clear_notifications()  # the start-up ones
        app.notify("first " * 30, timeout=60)
        app.notify("second", timeout=60)
        await wait_for(pilot, lambda: len(messages(app)) == 2)

        screen = Confirm("Close?", body) if question == "confirm" else PluginOffer(["Codex"], "1.0")
        await show(pilot, app, screen)
        app.notify("[third]", title="While asking", severity="error", timeout=60, markup=False)
        await wait_for(pilot, lambda: len(app.held) == 3)
        await pilot.pause()
        assert not messages(app)
        dialog = screen.query_one(".dialog")
        for x, y in [(x, y) for x in range(80) for y in range(24)]:
            if dialog.region.contains(x, y):
                assert dialog in screen.get_widget_at(x, y)[0].ancestors_with_self

        await pilot.press("n")
        await wait_for(pilot, lambda: len(messages(app)) == 3)
        assert "While asking" in messages(app)[-1]
        assert "[third]" in messages(app)[-1]
        assert not app.held


async def test_the_pickers_choose_with_the_mouse(app, root):
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        answers = await show(pilot, app, AgentPicker(app.cfg, "shop"))
        await click_hint(pilot, app, "switch list")
        assert app.focused is app.screen.query_one("#efforts")
        await click_hint(pilot, app, "switch list")
        assert app.focused is app.screen.query_one("#models")
        await click_hint(pilot, app, "enter: choose")  # the model, then its effort
        assert app.focused is app.screen.query_one("#efforts")
        want = app.screen.query_one("#efforts", OptionList).highlighted_option
        await click_hint(pilot, app, "enter: choose")
        assert answers[0].endswith(f"/{want.id}")

        answers = await show(pilot, app, CommandPicker(Content("Which"), ("/a", "/b"), False))
        await click_hint(pilot, app, "enter: choose")
        assert answers == ["/a"]

        answers = await show(pilot, app, FolderPicker(root))
        await click_hint(pilot, app, "backspace: parent")
        await click_hint(pilot, app, "c: choose")
        assert answers == [root.parent]


async def test_the_stop_picker_stops_only_ticked_agents(app, root):
    async with app.run_test(size=SIZE, notifications=True) as pilot:
        await with_shop(pilot, app, root)
        before = set(app.herdr.agents)
        assert before
        await pilot.press("s")
        await wait_for(pilot, lambda: isinstance(app.screen, StopPicker))
        await pilot.press("s")  # nothing ticked, an agent highlighted
        await wait_for(pilot, lambda: bool(app.screen.query(Toast)))
        assert isinstance(app.screen, StopPicker)
        assert "Tick an agent first" in str(app.screen.query_one(Toast).render())
        assert set(app.herdr.agents) == before

        ticked = app.screen.query_one(SelectionList)
        await click_hint(pilot, app, "space: toggle")
        assert len(ticked.selected) == 1
        await click_hint(pilot, app, "space: toggle")
        assert not ticked.selected
        await click_hint(pilot, app, "a: all")
        assert set(ticked.selected) == before
        await click_hint(pilot, app, "s: stop selected")
        await settle(pilot, app)
        assert not app.herdr.agents


async def test_a_long_question_scrolls_above_its_keys(app):
    body = "\n".join(f"  w{i} 'project {i}'" for i in range(40))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        question = "Close all 40 other workspaces? " + "Every tab and pane goes. " * 4 + "Sure?"
        await show(pilot, app, Confirm(question, body))
        in_view(app, KeyHints)
        lines = [strip.text for strip in app.screen._compositor.render_strips()]
        assert any("Sure?" in line for line in lines)  # wrapped, not cut off
        scroll = app.screen.query_one(DialogBody)
        await pilot.press("end")
        await wait_for(pilot, lambda: scroll.scroll_y == scroll.max_scroll_y > 0)
        text = scroll.query(Static).last()
        assert text.region.bottom == scroll.region.bottom  # its last line shows
        in_view(app, KeyHints)


async def test_long_lists_leave_the_keys_in_view(app):
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        commands = tuple(f"/c{i}" for i in range(40))
        await show(pilot, app, CommandPicker(Content("Which\nof these"), commands, False))
        in_view(app, KeyHints, "#commands")


@pytest.mark.parametrize(("name", "prefix"), [("model", "m"), ("control", "c")])
async def test_an_editors_buttons_and_error_stay_in_view(app, root, name, prefix):
    ids = (f"#{prefix}-error", f"#{prefix}-save", f"#{prefix}-cancel")
    last = {"model": "#m-efforts", "control": "#c-folder"}[name]
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        await show(pilot, app, screens(app, root)[name])
        in_view(app, *ids)
        assert str(app.screen.query_one(ids[0], Static).render())  # an empty form's error
        app.screen.query_one(last, Input).focus()
        await wait_for(pilot, lambda: shown(app, last).height == 3)
        in_view(app, last, *ids)


async def test_enter_in_a_text_field_saves(app, root):
    async with app.run_test(size=SIZE, notifications=True) as pilot:
        await settle(pilot, app)
        answers = await show(pilot, app, screens(app, root)["model"])
        await pilot.press("enter")  # no key yet
        assert isinstance(app.screen, ModelEditor)
        assert not answers
        app.screen.query_one("#m-key", Input).value = "big"
        app.screen.query_one("#m-display", Input).value = "Big"
        await pilot.press("enter")
        await wait_for(pilot, lambda: bool(answers))
        assert answers[0].key == "big"

        answers = await show(pilot, app, screens(app, root)["control"])
        name = app.screen.query_one("#c-name", Input)
        name.value = "Logs"
        name.focus()
        await pilot.press("enter")
        await wait_for(pilot, lambda: bool(answers))
        assert answers[0].name == "Logs"


def slow_question(app, monkeypatch, key: str) -> tuple[list[str], threading.Event]:
    """Hold up what `x`, `X` or `T` asks herdr until the event is set. The list
    gets each request; `X` and `T` need corral to run inside herdr."""
    ready = threading.Event()
    asked: list[str] = []
    name = {"x": "close", "X": "plan_close_inactive", "T": "plan_teardown"}[key]
    real = getattr(ops, name)

    def slow(*args, **kwargs):
        asked.append(key)
        ready.wait(60)
        return real(*args, **kwargs)

    monkeypatch.setattr(ops, name, slow)
    if key != "x":
        monkeypatch.setenv("HERDR_WORKSPACE_ID", app.herdr.create_workspace("/", "me")[0])
        app.self_ws = ops.self_workspace()
        app.herdr.create_workspace("/", "inactive")
    return asked, ready


@pytest.mark.parametrize("key", ["x", "X", "T"])
@pytest.mark.parametrize("other", ["s", "comma"])
async def test_a_close_question_never_opens_over_another_dialog(app, root, monkeypatch, key, other):
    asked, ready = slow_question(app, monkeypatch, key)
    async with app.run_test(size=SIZE) as pilot:
        ws = await with_shop(pilot, app, root)
        before = set(app.herdr.ws)
        try:
            await pilot.press(key)
            await wait_for(pilot, lambda: bool(asked))
            await pilot.press(other)
            await wait_for(pilot, lambda: len(app.screen_stack) == 2)
        finally:
            ready.set()
        opened = app.screen
        assert isinstance(opened, StopPicker if other == "s" else SettingsScreen)
        await settle(pilot, app)  # a question would hold this up
        assert app.screen is opened
        assert set(app.herdr.ws) == before
        log = " ".join(line.text for line in app.query_one("#log", RichLog).lines)
        assert "not asked" in log
        assert {"x": ws, "X": "close inactive", "T": "teardown"}[key] in log

        await pilot.press("escape")
        await wait_for(pilot, lambda: len(app.screen_stack) == 1)
        await pilot.press(key)  # the next press asks again
        await wait_for(pilot, lambda: isinstance(app.screen, Confirm))


@pytest.mark.parametrize("key", ["x", "X", "T"])
async def test_a_repeated_close_key_asks_once(app, root, monkeypatch, key):
    asked, ready = slow_question(app, monkeypatch, key)
    async with app.run_test(size=SIZE) as pilot:
        ws = await with_shop(pilot, app, root)
        try:
            await pilot.press(key, key, key)
            await wait_for(pilot, lambda: bool(asked))
        finally:
            ready.set()
        await wait_for(pilot, lambda: isinstance(app.screen, Confirm))
        await pilot.press("n")
        await settle(pilot, app)  # a second question would hold this up
        assert len(asked) == 1
        assert not isinstance(app.screen, Confirm)
        assert ws in app.herdr.ws

        await pilot.press(key)  # the next press asks again
        await wait_for(pilot, lambda: isinstance(app.screen, Confirm))


async def test_a_message_in_settings_leaves_save_clickable(app, root):
    async with app.run_test(size=SIZE, notifications=True) as pilot:
        await settle(pilot, app)
        await pilot.press("comma")
        await settle(pilot, app)
        s = app.screen
        assert isinstance(s, SettingsScreen)
        depth = s.query_one("#scan-depth", Input)
        good, depth.value = depth.value, "99"
        await pilot.click("#save")
        await wait_for(pilot, lambda: bool(s.query(Toast)))
        await pilot.pause()
        toast = s.query_one(Toast)
        assert toast.region.height
        assert toast.region.bottom <= s.query_one("#bottom").region.y
        depth.value = good
        # A button takes no click while its press animation runs.
        await wait_for(pilot, lambda: not s.query_one("#save").has_class("-active"))
        await pilot.click("#save")
        await wait_for(pilot, lambda: app.screen is not s)
