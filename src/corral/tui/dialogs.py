"""Modal dialogs shared by the main screen and the settings screen.

Textual parses a plain `str` as markup wherever it shows one, so text corral
doesn't control (names, paths, errors, anything from the config) is always
passed as `Content` or rich's `Text`, or with `markup=False` (#53). A dialog's
title and body are shown as written.

A dialog is a `.dialog` container whose keys are named in a `KeyHints` row,
docked at its foot so it stays in view when the rest is taller than the
terminal. What is above it scrolls: a list by itself, or a `DialogBody`.

A dialog that asks before something is done is a `Question`: no message covers
it."""

from __future__ import annotations

import math
import time
from typing import TYPE_CHECKING, ClassVar, cast

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.content import Content
from textual.events import Click, Key
from textual.screen import ModalScreen, ScreenResultType
from textual.style import Style
from textual.widgets import Label, Static
from textual.widgets.option_list import Option

from corral import labels, ops
from corral.config import Config, ModelSpec
from corral.projects import AgentTab
from corral.tui.mouse import Button, OptionList, SelectionList, left_only

if TYPE_CHECKING:
    from corral.tui.app import CorralApp


def as_written(text: str | Content) -> Content:
    """Text shown as it is, brackets included."""
    return Content(text) if isinstance(text, str) else text


class KeyHints(Label):
    """A dialog's keys, each hint clickable. A hint is its text and the screen
    action a left click runs, the one its key runs; a hint without an action is
    plain text. `[b]…[/b]` marks up the keys: never pass text corral doesn't
    control."""

    DEFAULT_CSS = """
    KeyHints { dock: bottom; margin-top: 1; width: 100%; }
    KeyHints.dim { text-style: dim; }
    """

    def __init__(
        self, *hints: tuple[str, str], gap: str = "  ", note: str = "", classes: str = ""
    ) -> None:
        row = self.row(hints, gap)
        super().__init__(Content("\n").join([row, Content(note)]) if note else row, classes=classes)
        self.auto_links = False  # looks like text, not like links

    @staticmethod
    def row(hints: tuple[tuple[str, str], ...], gap: str = "  ") -> Content:
        parts = [
            Content.from_markup(text).stylize(Style.from_meta({"@click": f"screen.{action}"}))
            if action
            else Content.from_markup(text)
            for text, action in hints
        ]
        return Content(gap).join(parts)

    def on_click(self, event: Click) -> None:
        # Widget's own handler runs the action, here and in each container the
        # click would bubble up to.
        left_only(event)


class DialogBody(VerticalScroll):
    """What a dialog shows above its key hints, scrolling when it's too tall."""

    DEFAULT_CSS = """
    DialogBody { height: auto; max-height: 100%; }
    """


class EditorFoot(Vertical):
    """An editor's foot, in view while its fields scroll: the error line, then
    Save and Cancel with their keys. The ids start with `prefix`."""

    DEFAULT_CSS = """
    EditorFoot { dock: bottom; height: auto; }
    EditorFoot .buttons { height: auto; margin-top: 1; }
    EditorFoot .buttons > Button { margin-right: 1; }
    EditorFoot KeyHints { dock: none; width: auto; margin: 1 0 0 1; }
    """

    def __init__(self, prefix: str) -> None:
        super().__init__()
        self.prefix = prefix

    def compose(self) -> ComposeResult:
        yield Static(id=f"{self.prefix}-error")
        with Horizontal(classes="buttons"):
            yield Button("Save", variant="primary", id=f"{self.prefix}-save")
            yield Button("Cancel", id=f"{self.prefix}-cancel")
            yield KeyHints(("ctrl+s: save", "save"), ("esc: cancel", "cancel"), classes="dim")


class AgentPicker(ModalScreen[str | None]):
    """Pick a model, then an effort. Returns a "key/effort" spec.

    Escape goes back a step (DEC-53): from the efforts to the models, and from
    the models out, with None. `after` says that another step came before this
    dialog, which the caller goes back to; `at`, a spec, opens the dialog on
    that spec's effort, for a caller coming back to it."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(
        self,
        cfg: Config,
        project: str = "",
        title: str | Content = "",
        *,
        after: bool = False,
        at: str = "",
    ) -> None:
        super().__init__()
        self.cfg = cfg
        self.after = after
        self.at = ops.parse_spec(at) if at else ("", "")
        self.title_text = (
            as_written(title)
            if title
            else Content.assemble("New agent tab for ", (project, "bold"))
        )
        self.model: ModelSpec | None = None

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label(self.title_text, classes="title")
            with Horizontal(id="picker"):
                yield OptionList(
                    *[
                        Option(Content.assemble(m.display, (f"  {m.tool}", "dim")), id=m.key)
                        for m in self.cfg.models
                    ],
                    id="models",
                )
                yield OptionList(id="efforts")
            yield KeyHints(*self.hints(), classes="dim")

    def hints(self) -> tuple[tuple[str, str], ...]:
        back = self.after or self.on_efforts()
        return (
            ("enter: choose", "choose"),
            ("←/→: switch list", "switch_list"),
            ("esc: back" if back else "esc: cancel", "cancel"),
        )

    def on_efforts(self) -> bool:
        return self.focused is not None and self.focused.id == "efforts"

    def on_descendant_focus(self) -> None:
        self.query_one(KeyHints).update(KeyHints.row(self.hints()))

    def on_mount(self) -> None:
        models = self.query_one("#models", OptionList)
        keys = [m.key for m in self.cfg.models]
        first = self.at[0]
        if not first and self.cfg.default_agents:
            first = ops.parse_spec(self.cfg.default_agents[0])[0]
        models.highlighted = keys.index(first) if first in keys else 0
        self.query_one("#efforts" if self.at[0] else "#models", OptionList).focus()

    @on(OptionList.OptionHighlighted, "#models")
    def model_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        if event.option.id is None:
            return
        self.model = self.cfg.model(event.option.id)
        efforts = self.query_one("#efforts", OptionList)
        levels = self.cfg.efforts_of(self.model)
        efforts.clear_options()
        efforts.add_options(
            [Option(Content(labels.tab_label(self.model.display, e)), id=e) for e in levels]
        )
        effort = self.at[1] if self.model.key == self.at[0] else "medium"
        efforts.highlighted = levels.index(effort) if effort in levels else 0

    @on(OptionList.OptionSelected, "#models")
    def model_selected(self) -> None:
        self.query_one("#efforts", OptionList).focus()

    @on(OptionList.OptionSelected, "#efforts")
    def effort_selected(self, event: OptionList.OptionSelected) -> None:
        if self.model:
            self.dismiss(f"{self.model.key}/{event.option.id}")

    def action_choose(self) -> None:
        """What enter does in the list that has the focus."""
        if isinstance(self.focused, OptionList):
            self.focused.action_select()

    def action_switch_list(self) -> None:
        on_models = self.focused is self.query_one("#models")
        self.query_one("#efforts" if on_models else "#models", OptionList).focus()

    def key_right(self) -> None:
        self.query_one("#efforts", OptionList).focus()

    def key_left(self) -> None:
        self.query_one("#models", OptionList).focus()

    def action_cancel(self) -> None:
        if self.on_efforts():
            self.query_one("#models", OptionList).focus()
        else:
            self.dismiss(None)


class CommandPicker(ModalScreen[str | None]):
    """Pick a favorite command for a new agent (DEC-37). Returns it as
    written, or None on escape. `optional` is for the last step of Add agent:
    it offers no command first, returned as "", and escape goes back (DEC-53).
    `at` is the command to start on."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(
        self, title: Content, commands: tuple[str, ...], optional: bool, at: str = ""
    ) -> None:
        super().__init__()
        self.title_text = title
        self.optional = optional
        self.at = at
        self.choices = (("",) if optional else ()) + commands

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label(self.title_text, classes="title")
            yield OptionList(*[Content(c or "No command") for c in self.choices], id="commands")
            leave = "esc: back" if self.optional else "esc: cancel"
            yield KeyHints(("enter: choose", "choose"), (leave, "cancel"), classes="dim")

    def on_mount(self) -> None:
        commands = self.query_one("#commands", OptionList)
        commands.highlighted = self.choices.index(self.at) if self.at in self.choices else 0
        commands.focus()

    @on(OptionList.OptionSelected, "#commands")
    def chosen(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(self.choices[event.option_index])

    def action_choose(self) -> None:
        self.query_one("#commands", OptionList).action_select()

    def action_cancel(self) -> None:
        self.dismiss(None)


class StopPicker(ModalScreen[list[str] | None]):
    """Choose running agents to stop. Returns pane ids."""

    BINDINGS = [
        Binding("escape", "cancel", "Cancel"),
        Binding("s", "stop", "Stop selected"),
        Binding("a", "select_all", "Select all"),
    ]

    def __init__(self, title: str | Content, agents: list[AgentTab]) -> None:
        super().__init__()
        self.title_text = as_written(title)
        self.agents = agents

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label(self.title_text, classes="title")
            yield SelectionList[str](
                *[
                    (
                        Content.assemble(a.label, (f"  {a.status} · {a.name or a.pane_id}", "dim")),
                        a.pane_id,
                    )
                    for a in self.agents
                ],
                id="agents",
            )
            yield KeyHints(
                ("space: toggle", "toggle_agent"),
                ("a: all", "select_all"),
                ("s: stop selected", "stop"),
                ("esc: cancel", "cancel"),
                note="Stopping closes the agent's pane.",
                classes="dim",
            )

    def action_toggle_agent(self) -> None:
        self.query_one(SelectionList).action_select()

    def action_select_all(self) -> None:
        self.query_one(SelectionList).select_all()

    def action_stop(self) -> None:
        """Stop the ticked agents, and only those: with none ticked, say so
        rather than guess at the highlighted one."""
        if chosen := list(self.query_one(SelectionList).selected):
            self.dismiss(chosen)
        else:
            self.notify("Tick an agent first (space)", severity="warning")

    def action_cancel(self) -> None:
        self.dismiss(None)


class Question(ModalScreen[ScreenResultType]):
    """A dialog asking whether to go ahead. The app holds its messages back
    while one is open, so nothing covers what it asks."""

    @property
    def corral(self) -> CorralApp:
        return cast("CorralApp", self.app)

    def on_mount(self) -> None:
        self.corral.hold_messages()

    def on_unmount(self) -> None:
        self.corral.release_messages()


class Confirm(Question[bool]):
    BINDINGS = [
        Binding("y", "answer(True)", "Yes"),
        Binding("n,escape", "answer(False)", "No"),
    ]

    def __init__(self, title: str | Content, body: str, *, wide: bool = False) -> None:
        super().__init__()
        self.wide = wide
        self.title_text = as_written(title)
        self.body = body

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog wide" if self.wide else "dialog"):
            with DialogBody():
                yield Label(self.title_text, classes="title")
                yield Static(Content(self.body))
            yield KeyHints(
                ("[b]y[/b] proceed", "answer(True)"),
                ("[b]n[/b] cancel", "answer(False)"),
                gap="   ",
            )

    def action_answer(self, yes: bool) -> None:
        self.dismiss(yes)


OFFER_PAUSE = 1.0  # seconds without a key before a key can say yes to an unasked question


class Unasked(Question[ScreenResultType]):
    """A question that opens by itself, maybe just as someone is typing: a key
    that changes something (`GUARDED`) answers it only after a pause in the
    typing. Goes by when a key was typed, as a busy app handles it later. A
    click answers at once."""

    GUARDED: ClassVar[tuple[str, ...]] = ()

    quiet_since = math.inf  # the last key, or when the question was first shown

    def on_mount(self) -> None:
        self.call_after_refresh(self.now_shown)

    def now_shown(self) -> None:
        self.quiet_since = time.monotonic()

    def on_key(self, event: Key) -> None:
        early = event.time - self.quiet_since < OFFER_PAUSE
        self.quiet_since = max(self.quiet_since, event.time)
        if early and event.key in self.GUARDED:
            event.stop()  # before it reaches the bindings
            self.query_one(
                ".dialog"
            ).border_subtitle = f"{event.key} didn't count: wait a second, then press it again"


class ConfirmAgain(Unasked[bool], Confirm):
    """A Confirm that follows from the answer to another one: a `y` pressed
    twice, or held down, mustn't answer both."""

    GUARDED = ("y",)


class Offer(Unasked[str]):
    """A question corral asks unprompted, about something it could set up."""

    GUARDED = ("i", "y", "d")
    BINDINGS = [
        Binding("i,y", "answer('install')", "Install"),
        Binding("n,escape", "answer('later')", "Not now"),
        Binding("d", "answer('never')", "Don't ask again"),
    ]

    def action_answer(self, answer: str) -> None:
        self.dismiss(answer)


class PluginOffer(Offer):
    """DEC-33's question: install corral's plugin into the harnesses that
    lack it? Returns "install", "later" (asked again at the next start) or
    "never" (saves installing as off)."""

    def __init__(self, titles: list[str], version: str) -> None:
        super().__init__()
        self.titles = titles
        self.version = version

    def compose(self) -> ComposeResult:
        names = " and ".join(self.titles)
        with Vertical(classes="dialog"):
            with DialogBody():
                yield Label(Content(f"Install corral's plugin in {names}?"), classes="title")
                yield Static(
                    Content(
                        "The plugin's skills teach agents corral's CLI, and let a session "
                        f"orchestrate others (/corral:orchestrator). It ships with corral "
                        f"{self.version}, and is updated when corral is upgraded. Turn this "
                        "off in Settings (Harnesses); `corral plugin install` works either way."
                    )
                )
            yield KeyHints(
                ("[b]i[/b] install", "answer('install')"),
                ("[b]n[/b] not now", "answer('later')"),
                ("[b]d[/b] don't ask again", "answer('never')"),
                gap="   ",
            )


HERDR_OFFER = (
    "Show crews in herdr's sidebar?",
    "corral can show each orchestrator's agents under it in herdr's sidebar, with what "
    "they work on, and a total in the tab bar. herdr checks the new config before it is "
    "used, and the old file is kept beside it. `corral herdr remove`, or Settings (Agents), "
    "takes it out again. corral would do this:",
)
HERDR_UPDATE = (
    "Update corral's layout in herdr's config?",
    "This corral shows crews in herdr's sidebar and tab bar with a new layout. It would "
    "replace only what an earlier corral added, and keep the old file beside it:",
)


class HerdrOffer(Offer):
    """DEC-42's question: make this change to connect herdr, or, for an
    `update`, to the layout there? Returns "install", "later" (asked again at
    the next start) or "never" (saves the offer as off)."""

    def __init__(self, change: list[str], update: bool) -> None:
        super().__init__()
        self.change = change
        self.update_only = update

    def compose(self) -> ComposeResult:
        title, body = HERDR_UPDATE if self.update_only else HERDR_OFFER
        with Vertical(classes="dialog wide"):
            with DialogBody():
                yield Label(title, classes="title")
                yield Static(Content(f"{body}\n"))
                yield Static(Content("\n".join(self.change)))
            yield KeyHints(
                (f"[b]i[/b] {'update' if self.update_only else 'install'}", "answer('install')"),
                ("[b]n[/b] not now", "answer('later')"),
                ("[b]d[/b] don't ask again", "answer('never')"),
                ("↑↓ scroll", ""),
                gap="   ",
            )
