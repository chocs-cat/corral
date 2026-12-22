"""Modal dialogs shared by the main screen and the settings screen.

Textual parses a plain `str` as markup wherever it shows one, so text corral
doesn't control (names, paths, errors, anything from the config) is always
passed as `Content` or rich's `Text`, or with `markup=False` (#53). A dialog's
title and body are shown as written."""

from __future__ import annotations

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.content import Content
from textual.screen import ModalScreen
from textual.widgets import Label, OptionList, SelectionList, Static
from textual.widgets.option_list import Option

from corral import labels, ops
from corral.config import Config, ModelSpec
from corral.projects import AgentTab


def as_written(text: str | Content) -> Content:
    """Text shown as it is, brackets included."""
    return Content(text) if isinstance(text, str) else text


class AgentPicker(ModalScreen[str | None]):
    """Pick a model, then an effort. Returns a "key/effort" spec."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, cfg: Config, project: str = "", title: str | Content = "") -> None:
        super().__init__()
        self.cfg = cfg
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
            yield Label("[dim]enter: choose  ←/→: switch list  esc: cancel[/dim]")

    def on_mount(self) -> None:
        models = self.query_one("#models", OptionList)
        keys = [m.key for m in self.cfg.models]
        default = ops.parse_spec(self.cfg.default_agents[0])[0] if self.cfg.default_agents else ""
        models.highlighted = keys.index(default) if default in keys else 0
        models.focus()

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
        efforts.highlighted = levels.index("medium") if "medium" in levels else 0

    @on(OptionList.OptionSelected, "#models")
    def model_selected(self) -> None:
        self.query_one("#efforts", OptionList).focus()

    @on(OptionList.OptionSelected, "#efforts")
    def effort_selected(self, event: OptionList.OptionSelected) -> None:
        if self.model:
            self.dismiss(f"{self.model.key}/{event.option.id}")

    def key_right(self) -> None:
        self.query_one("#efforts", OptionList).focus()

    def key_left(self) -> None:
        self.query_one("#models", OptionList).focus()

    def action_cancel(self) -> None:
        self.dismiss(None)


class CommandPicker(ModalScreen[str | None]):
    """Pick a favorite command for a new agent (DEC-37). Returns it as
    written, "" for no command (offered first when `optional`), or None when
    cancelled."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    DEFAULT_CSS = """
    CommandPicker #commands { height: auto; max-height: 14; margin-bottom: 1; }
    """

    def __init__(self, title: Content, commands: tuple[str, ...], optional: bool) -> None:
        super().__init__()
        self.title_text = title
        self.choices = (("",) if optional else ()) + commands

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label(self.title_text, classes="title")
            yield OptionList(*[Content(c or "No command") for c in self.choices], id="commands")
            yield Label("[dim]enter: choose  esc: cancel[/dim]")

    def on_mount(self) -> None:
        commands = self.query_one("#commands", OptionList)
        commands.highlighted = 0
        commands.focus()

    @on(OptionList.OptionSelected, "#commands")
    def chosen(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(self.choices[event.option_index])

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
            yield Label(
                "[dim]space: toggle  a: all  s: stop selected  esc: cancel\n"
                "Stopping closes the agent's pane.[/dim]"
            )

    def action_select_all(self) -> None:
        self.query_one(SelectionList).select_all()

    def action_stop(self) -> None:
        chosen = list(self.query_one(SelectionList).selected)
        self.dismiss(chosen or None)

    def action_cancel(self) -> None:
        self.dismiss(None)


class Confirm(ModalScreen[bool]):
    BINDINGS = [
        Binding("y", "answer(True)", "Yes"),
        Binding("n,escape", "answer(False)", "No"),
    ]

    def __init__(self, title: str | Content, body: str) -> None:
        super().__init__()
        self.title_text = as_written(title)
        self.body = body

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label(self.title_text, classes="title")
            with VerticalScroll(id="confirm-body"):
                yield Static(Content(self.body))
            yield Label("[b]y[/b] proceed   [b]n[/b] cancel")

    def action_answer(self, yes: bool) -> None:
        self.dismiss(yes)


class PluginOffer(ModalScreen[str]):
    """DEC-33's question: install corral's plugin into the harnesses that
    lack it? Returns "install", "later" (asked again at the next start) or
    "never" (saves installing as off)."""

    BINDINGS = [
        Binding("i", "answer('install')", "Install"),
        Binding("n,escape", "answer('later')", "Not now"),
        Binding("d", "answer('never')", "Don't ask again"),
    ]

    def __init__(self, titles: list[str], version: str) -> None:
        super().__init__()
        self.titles = titles
        self.version = version

    def compose(self) -> ComposeResult:
        names = " and ".join(self.titles)
        with Vertical(classes="dialog"):
            yield Label(Content(f"Install corral's plugin in {names}?"), classes="title")
            yield Static(
                Content(
                    "The plugin's skills teach agents corral's CLI, and let a session "
                    f"orchestrate others (/corral:orchestrator). It is pinned to corral "
                    f"{self.version}, and kept there when corral is upgraded. Turn this "
                    "off in Settings (Harnesses); `corral plugin install` works either way."
                ),
                id="confirm-body",
            )
            yield Label("[b]i[/b] install   [b]n[/b] not now   [b]d[/b] don't ask again")

    def action_answer(self, answer: str) -> None:
        self.dismiss(answer)
