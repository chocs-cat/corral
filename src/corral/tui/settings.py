"""The settings screen: every config key, in tabs, written back to the
config file, which keeps its comments and any change made to it meanwhile
(corral.ops.save_settings)."""

from __future__ import annotations

import asyncio
import contextlib
import re
import shlex
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, cast

from rich.text import Text, TextType
from textual import on, work
from textual.app import ComposeResult, SuspendNotSupported
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.css.query import NoMatches
from textual.events import Click
from textual.screen import ModalScreen, Screen
from textual.suggester import Suggester
from textual.widgets import (
    DirectoryTree,
    Input,
    Label,
    Static,
    TabPane,
)
from textual.widgets.option_list import Option

from corral import config, harnesses, labels, ops, projects, tools
from corral.config import (
    CORRAL_TAB,
    DEFAULT_PRUNE,
    PERCENT_MAX,
    PERCENT_MIN,
    PRESETS,
    Config,
    ConfigError,
    ControlCenter,
    ControlTab,
    HarnessSettings,
    ModelSpec,
    Pane,
    Utility,
    preset_of,
    reshape,
)
from corral.herdr import AGENT_KINDS, Herdr
from corral.tui.connect import Change, change_herdr
from corral.tui.dialogs import AgentPicker, Confirm, DialogBody, EditorFoot, KeyHints
from corral.tui.mouse import (
    Button,
    DataTable,
    Footer,
    OptionList,
    Select,
    Switch,
    TabbedContent,
    left_only,
)
from corral.tui.upgrades import harness_status

if TYPE_CHECKING:
    from corral.tui.app import CorralApp

PRESET = {p.key: p for p in PRESETS}
# Seconds of no typing before the root is scanned again, or the shell asked.
SCAN_DEBOUNCE = 0.3
CUSTOM = "custom"  # the #util-shape value for a file layout that is no preset (DEC-28)
PRESET_NOTE = (
    "The first tab of every workspace. Pick a layout, then give each pane a command, or "
    "leave it empty for a plain shell. A git-only pane opens a plain shell outside a git repo."
)
CUSTOM_NOTE = (
    "This layout comes from the config file: change its shape there. Its commands, sizes "
    "and git-only switches can be edited here."
)


# What a Control Center tab can run (DEC-31), as the editor's choices.
RUNS = (("A command", "command"), ("An agent", "agent"), ("A plain shell", "shell"))


def _split_list(text: str) -> list[str]:
    """ "a, b  c" -> ["a", "b", "c"]."""
    return [w for w in text.replace(",", " ").split() if w]


def join_args(args) -> str:
    """Arguments for display and editing: quoted only where shlex.split
    needs it, so {effort} reads as {effort}, not '{effort}'."""
    return " ".join(a if a and not re.search(r"[\s'\"\\#]", a) else shlex.quote(a) for a in args)


def _move(items: list, i: int | None, step: int) -> int | None:
    """Swap items[i] with the item `step` away; returns its new index, or
    None when there is nothing to move or no room to move it."""
    if i is None or not 0 <= i + step < len(items):
        return None
    items[i], items[i + step] = items[i + step], items[i]
    return i + step


def _seconds(ms: int) -> str:
    s = ms / 1000
    return str(int(s)) if s == int(s) else str(s)


CANT_PARSE = "✗ can't parse this command"


async def ask_shell(commands: list[tuple[str, Path | None]], asked: set[str]) -> bool:
    """Once the typing stops, ask the user's shell about the commands' programs
    that aren't on PATH (DEC-49), in a thread; True when there is an answer to
    show. `asked` has the names already asked about, and gets the new ones."""
    names = set()
    for cmd, folder in commands:
        with contextlib.suppress(ValueError):
            prog = tools.first_program(cmd)
            if prog and "/" not in prog and not tools.find_program(prog, folder):
                names.add(prog)
    if not (names := names - asked):
        return False
    await asyncio.sleep(SCAN_DEBOUNCE)
    for name in sorted(names):
        await asyncio.to_thread(tools.ask_shell, name)
        asked.add(name)
    return True


def command_status(cmd: str, folder: Path | None = None, where: str = "below") -> Text:
    """How a pane's command will run: a plain shell, the program found, a
    shell because the program is missing, or as written when there's no
    telling from here. What the user's shell knows counts once `ask_shell`
    has asked it. `folder` is where the pane starts, None when that is
    each project's; `where` says where the Install buttons are."""
    if not cmd.strip():
        return Text("plain shell", style="dim")
    try:
        prog = tools.first_program(cmd)
    except ValueError:
        return Text(CANT_PARSE, style="red")
    if not prog:
        return Text("runs as written, in your shell", style="dim")
    if folder is None and tools.is_relative(prog):
        return Text(f"runs {prog} from the project's folder, if it's there", style="dim")
    tool = tools.known(prog)
    found = tools.find_program(prog, folder)
    if found:
        return Text.assemble(
            (f"✓ {config.tilde(Path(found))}", "green"),
            (f"  ({tool.summary})" if tool else "", "dim"),
        )
    if tools.shell_answer(prog):
        return Text(f"✓ your shell knows {prog}", style="green")
    return Text.assemble(
        (f"✗ {prog} is not installed -- a plain shell instead", "yellow"),
        (f" (install it {where})", "yellow") if tool else "",
    )


def command_name(cmd: str) -> str:
    """A pane's command in a few characters: its program, or the command on
    one line when it doesn't plainly start with one."""
    try:
        prog = tools.first_program(cmd)
    except ValueError:
        prog = ""
    return prog or " ".join(cmd.split()) or "shell"


# A border cell's character from the sides it joins: up, down, left, right.
BOX = {
    frozenset("lr"): "─",
    frozenset("ud"): "│",
    frozenset("dr"): "┌",
    frozenset("dl"): "┐",
    frozenset("ur"): "└",
    frozenset("ul"): "┘",
    frozenset("udr"): "├",
    frozenset("udl"): "┤",
    frozenset("dlr"): "┬",
    frozenset("ulr"): "┴",
    frozenset("udlr"): "┼",
}


def layout_diagram(panes: tuple[Pane, ...], w: int = 44, h: int = 10) -> str | None:
    """The utility tab's panes drawn to scale, each labelled with its name
    and program (DEC-28 "The diagram"); None when a pane would have no
    room inside its border at this size."""
    rects = {panes[0].name: (0, 0, w + 1, h + 1)}  # border columns and rows, inclusive
    for p in panes[1:]:
        x0, y0, x1, y1 = rects[p.split or ""]
        keep = (100 - (p.percent or 50)) / 100  # the split pane's share
        if p.direction == "right":
            c = x0 + round((x1 - x0) * keep)
            if c - x0 < 2 or x1 - c < 2:
                return None
            rects[p.split or ""], rects[p.name] = (x0, y0, c, y1), (c, y0, x1, y1)
        else:
            r = y0 + round((y1 - y0) * keep)
            if r - y0 < 2 or y1 - r < 2:
                return None
            rects[p.split or ""], rects[p.name] = (x0, y0, x1, r), (x0, r, x1, y1)
    joins = [[set() for _ in range(w + 2)] for _ in range(h + 2)]
    for x0, y0, x1, y1 in rects.values():
        for x in range(x0, x1):
            for y in (y0, y1):
                joins[y][x].add("r")
                joins[y][x + 1].add("l")
        for y in range(y0, y1):
            for x in (x0, x1):
                joins[y][x].add("d")
                joins[y + 1][x].add("u")
    grid = [[BOX.get(frozenset(j), " ") for j in row] for row in joins]
    for p in panes:
        x0, y0, x1, y1 = rects[p.name]
        width, height = x1 - x0 - 1, y1 - y0 - 1
        label = [p.name, command_name(p.command)][: 1 if height == 1 else 2]
        top = y0 + 1 + (height - len(label)) // 2
        for k, text in enumerate(label):
            grid[top + k][x0 + 1 : x1] = text[:width].center(width)
    return "\n".join("".join(row) for row in grid)


def tool_status(name: str) -> Text:
    st = tools.status_of(name)
    if st.path:
        return Text(f"✓ installed: {config.tilde(Path(st.path))}", style="green")
    if st.install:
        return Text.assemble(
            ("✗ not installed", "yellow"), (f"  Install runs: {shlex.join(st.install)}", "dim")
        )
    return Text.assemble(
        ("✗ not installed", "yellow"),
        (f"  no Homebrew here: see {st.homepage}", "dim"),
    )


class PathSuggester(Suggester):
    """Completes directory names as you type a path (accept with →)."""

    def __init__(self) -> None:
        super().__init__(use_cache=False, case_sensitive=True)

    async def get_suggestion(self, value: str) -> str | None:
        head, slash, prefix = value.rpartition("/")
        if not slash or not prefix:
            return None
        base = config.expand_user(head or "/")
        if base is None:
            return None
        try:
            names = sorted(
                p.name
                for p in base.iterdir()
                if p.is_dir()
                and p.name.startswith(prefix)
                and (prefix.startswith(".") or not p.name.startswith("."))
            )
        except OSError:
            return None
        if not names or (names[0] == prefix and len(names) == 1):
            return None
        return value + names[0][len(prefix) :]


class SwitchLabel(Label):
    """The label of the switch in its row: a click flips the switch."""

    def on_click(self, event: Click) -> None:
        if not left_only(event):
            return
        event.stop()
        switch = self.parent.query_one(Switch) if self.parent else None
        if switch and not switch.disabled:
            switch.focus()
            switch.toggle()


class CommandList(OptionList):
    """An OptionList where a click only highlights; enter or a double click
    selects."""

    def on_click(self, event: Click) -> None:
        if not left_only(event):
            return
        event.prevent_default()  # OptionList's own handler, which selects
        i = event.style.meta.get("option")
        if i is None or self.options[i].disabled:
            return
        if event.chain == 2 and i == self.highlighted:
            self.action_select()
        self.highlighted = i


class FolderTree(DirectoryTree):
    """Folders only, opened and closed with → and ← as the project list is."""

    BINDINGS = [
        Binding("right", "open_folder", "Open", show=False),
        Binding("left", "close_folder", "Close", show=False),
    ]

    def action_open_folder(self) -> None:
        """Open the folder, or go to its first one when it is open."""
        node = self.cursor_node
        if node is None or not node.allow_expand:
            return
        if not node.is_expanded:
            node.expand()
        elif node.children:
            self.move_cursor(node.children[0])

    def action_close_folder(self) -> None:
        """Close the folder, or go to its parent when it is closed."""
        node = self.cursor_node
        if node is None:
            return
        if node.is_expanded:
            node.collapse()
        elif node.parent is not None:
            self.move_cursor(node.parent)

    def on_click(self, event: Click) -> None:
        left_only(event)

    def process_label(self, label: TextType) -> Text:
        """Folder names as they are: a Tree parses a str as markup."""
        return super().process_label(Text(label) if isinstance(label, str) else label)

    def filter_paths(self, paths):
        return [p for p in paths if p.is_dir() and not p.name.startswith(".")]


class FolderPicker(ModalScreen[Path | None]):
    """Browse for a folder. Returns the chosen path. A `start` that isn't
    there starts at home."""

    DEFAULT_CSS = """
    FolderPicker #folder-dialog { height: 30; }
    FolderPicker FolderTree { height: 1fr; }
    FolderPicker #folder-chosen { margin-top: 1; }
    """

    BINDINGS = [
        Binding("escape", "cancel", "Cancel"),
        Binding("ctrl+s,c", "choose", "Choose"),
        Binding("backspace", "up", "Parent folder"),
    ]

    def __init__(
        self, start: Path, title: str = "Choose the folder that holds your projects"
    ) -> None:
        super().__init__()
        self.title_text = title
        self.start = ops.start_folder(str(start)) or Path.home()
        self.chosen = self.start

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog", id="folder-dialog"):
            yield Label(self.title_text, classes="title")
            yield FolderTree(self.start)
            yield Static(id="folder-chosen")
            yield KeyHints(
                ("→/enter open", "open"),
                ("← close", "close_folder"),
                ("backspace: parent", "up"),
                ("c: choose", "choose"),
                ("esc: cancel", "cancel"),
                classes="dim",
            )

    def on_mount(self) -> None:
        self.show(self.start)
        self.query_one(FolderTree).focus()

    def show(self, path: Path) -> None:
        self.chosen = path
        self.query_one("#folder-chosen", Static).update(
            Text.assemble("choose  ", (config.tilde(path), "bold"))
        )

    @on(DirectoryTree.NodeHighlighted)
    def highlighted(self, event: DirectoryTree.NodeHighlighted) -> None:
        if event.node.data is not None:
            self.show(Path(event.node.data.path))

    def action_open(self) -> None:
        self.query_one(FolderTree).action_select_cursor()

    def action_close_folder(self) -> None:
        self.query_one(FolderTree).action_close_folder()

    def action_up(self) -> None:
        tree = self.query_one(FolderTree)
        parent = Path(tree.path).parent
        tree.path = parent
        self.show(parent)

    def action_choose(self) -> None:
        self.dismiss(self.chosen)

    def action_cancel(self) -> None:
        self.dismiss(None)


class ModelEditor(ModalScreen[ModelSpec | None]):
    """Add or edit a custom model. With `new`, `model` is a built-in to
    start from: saving makes a custom model that replaces it."""

    DEFAULT_CSS = """
    ModelEditor .row { height: auto; }
    ModelEditor .row > Label.field { width: 12; padding-top: 1; }
    ModelEditor .row > Input, ModelEditor .row > Select { width: 1fr; }
    ModelEditor .hint { margin-left: 12; color: $text-muted; height: auto; margin-bottom: 1; }
    ModelEditor #m-preview { height: auto; }
    """

    BINDINGS = [
        Binding("escape", "cancel", "Cancel"),
        Binding("ctrl+s", "save", "Save"),
    ]

    def __init__(
        self,
        model: ModelSpec | None,
        kinds: list[str],
        taken: set[str],
        levels_for: Callable[[str], list[str]],
        new: bool = False,
    ) -> None:
        super().__init__()
        self.model = model
        self.new = new
        self.kinds = sorted(set(kinds or AGENT_KINDS) | ({model.tool} if model else set()))
        self.taken = taken
        self.levels_for = levels_for
        self.auto_levels = ""  # what the efforts field was last filled with

    def compose(self) -> ComposeResult:
        m = self.model
        with Vertical(classes="dialog"):
            with DialogBody(can_focus=False):
                if m and self.new:
                    title = f"Customize {m.display} (replaces the built-in)"
                else:
                    title = "Edit model" if m else "Add a model"
                yield Label(Text(title), classes="title")
                with Horizontal(classes="row"):
                    yield Label("Key", classes="field")
                    yield Input(m.key if m else "", placeholder="opus", id="m-key")
                yield Static("what you type: corral tab KEY/high", classes="hint")
                with Horizontal(classes="row"):
                    yield Label("Tab name", classes="field")
                    yield Input(m.display if m else "", placeholder="Opus", id="m-display")
                with Horizontal(classes="row"):
                    yield Label("Agent", classes="field")
                    yield Select(
                        [(Text(k), k) for k in self.kinds],
                        value=m.tool
                        if m
                        else ("claude" if "claude" in self.kinds else self.kinds[0]),
                        allow_blank=False,
                        id="m-tool",
                    )
                yield Static("the herdr agent kind, i.e. the program started", classes="hint")
                with Horizontal(classes="row"):
                    yield Label("Arguments", classes="field")
                    yield Input(
                        join_args(m.args) if m else "",
                        placeholder="--model opus --effort {effort}",
                        id="m-args",
                    )
                yield Static(
                    "passed to the agent; {effort} becomes the effort level", classes="hint"
                )
                with Horizontal(classes="row"):
                    yield Label("Efforts", classes="field")
                    yield Input(" ".join(m.efforts) if m else "", id="m-efforts")
                yield Static("the effort levels offered, lowest first", classes="hint")
                yield Static(id="m-preview")
            yield EditorFoot("m")

    def on_mount(self) -> None:
        self.query_one("#m-key" if not self.model else "#m-display", Input).focus()
        if self.new:  # the key is what makes it replace the built-in
            self.query_one("#m-key", Input).disabled = True
        if not self.model or not self.model.efforts:
            self.fill_levels()
        self.update_preview()

    @on(Select.Changed, "#m-tool")
    def fill_levels(self) -> None:
        """Offer the agent's usual effort levels, unless they were typed."""
        box = self.query_one("#m-efforts", Input)
        if box.value.strip() in ("", self.auto_levels):
            self.auto_levels = " ".join(
                self.levels_for(str(self.query_one("#m-tool", Select).value))
            )
            box.value = self.auto_levels

    @on(Input.Changed)
    @on(Select.Changed)
    def update_preview(self) -> None:
        spec, error = self.build()
        preview = self.query_one("#m-preview", Static)
        if spec:
            levels = list(spec.efforts) or self.levels_for(spec.tool)
            effort = "high" if "high" in levels else levels[-1]
            argv = shlex.join([spec.tool, *spec.args_for(effort)])
            preview.update(
                Text.assemble(
                    "e.g. tab ",
                    (labels.tab_label(spec.display, effort), "bold"),
                    "  runs  ",
                    (argv, "cyan"),
                )
            )
        else:
            preview.update("")
        self.query_one("#m-error", Static).update(Text(error or "", style="red"))

    def build(self) -> tuple[ModelSpec | None, str]:
        key = self.query_one("#m-key", Input).value.strip()
        display = self.query_one("#m-display", Input).value.strip()
        tool = self.query_one("#m-tool", Select).value
        if not key:
            return None, "a key is required"
        if any(c in key for c in " /•"):
            return None, "the key can't contain spaces, / or •"
        if key in self.taken:
            return None, f"another model already has the key '{key}'"
        if not display:
            return None, "a tab name is required"
        if any(c in display for c in "•/"):
            return None, "the tab name can't contain / or •"
        try:
            args = tuple(shlex.split(self.query_one("#m-args", Input).value))
        except ValueError as e:
            return None, f"arguments: {e}"
        efforts = self.query_one("#m-efforts", Input).value.strip()
        levels = tuple(_split_list(efforts))
        if not levels:
            return None, "list at least one effort level"
        if efforts == self.auto_levels:
            levels = ()  # filled in here, not chosen: the model keeps following its agent's
        return ModelSpec(key, str(tool), display, args, levels), ""

    @on(Input.Submitted)
    @on(Button.Pressed, "#m-save")
    def action_save(self) -> None:
        spec, error = self.build()
        if spec:
            self.dismiss(spec)
        else:
            self.notify(error, severity="error", markup=False)

    @on(Button.Pressed, "#m-cancel")
    def action_cancel(self) -> None:
        self.dismiss(None)


class CommandEditor(ModalScreen[str | None]):
    """Add or edit a favorite command (DEC-37). Returns its text."""

    DEFAULT_CSS = """
    CommandEditor .hint { color: $text-muted; height: auto; }
    """

    BINDINGS = [
        Binding("escape", "cancel", "Cancel"),
        Binding("ctrl+s", "save", "Save"),
    ]

    def __init__(self, command: str = "") -> None:
        super().__init__()
        self.command = command

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            with DialogBody(can_focus=False):
                yield Label(
                    "Edit favorite command" if self.command else "Add a favorite command",
                    classes="title",
                )
                yield Input(self.command, placeholder="/corral:orchestrator", id="command")
                yield Static(
                    "sent to the new agent as its first prompt; write a slash command as you "
                    "would type it",
                    classes="hint",
                )
            yield EditorFoot("command")

    def on_mount(self) -> None:
        self.query_one("#command", Input).focus()

    @on(Input.Submitted, "#command")
    @on(Button.Pressed, "#command-save")
    def action_save(self) -> None:
        command = self.query_one("#command", Input).value.strip()
        try:
            config.check_command(command)
        except ConfigError as e:
            self.notify(str(e), severity="error", markup=False)
        else:
            self.dismiss(command)

    @on(Button.Pressed, "#command-cancel")
    def action_cancel(self) -> None:
        self.dismiss(None)


def control_command_status(tab: ControlTab) -> Text:
    """`command_status` for a Control Center tab, in the folder it starts in."""
    folder = ops.start_folder(tab.folder) or Path(tab.folder)
    return command_status(tab.command, folder, "in the Utility tab")


class ControlTabEditor(ModalScreen[ControlTab | None]):
    """Add or edit one of Control Center's tabs (DEC-31). `cfg` has the models
    to offer, and `others` are the list's other tabs, whose names are taken."""

    DEFAULT_CSS = """
    ControlTabEditor .row { height: auto; }
    ControlTabEditor .row > Label.field { width: 12; padding-top: 1; }
    ControlTabEditor .row > Input, ControlTabEditor .row > Select { width: 1fr; }
    ControlTabEditor .row > Static { width: 1fr; padding-top: 1; }
    ControlTabEditor .row > Button { margin-left: 1; }
    ControlTabEditor .hint { margin-left: 12; color: $text-muted; height: auto; margin-bottom: 1; }
    ControlTabEditor .unused { display: none; }
    """

    BINDINGS = [
        Binding("escape", "cancel", "Cancel"),
        Binding("ctrl+s", "save", "Save"),
    ]

    def __init__(self, tab: ControlTab | None, others: list[ControlTab], cfg: Config) -> None:
        super().__init__()
        self.adding = tab is None
        self.edited = tab or ControlTab()
        self.others = others
        self.cfg = cfg
        self.agent = self.edited.agent or self.first_agent()
        self.asked: set[str] = set()  # the names the shell was asked about

    def first_agent(self) -> str:
        """The agent offered until one is chosen."""
        if self.cfg.default_agents:
            return self.cfg.default_agents[0]
        model = self.cfg.models[0]
        levels = self.cfg.efforts_of(model)
        return f"{model.key}/{'medium' if 'medium' in levels else levels[0]}"

    def compose(self) -> ComposeResult:
        t = self.edited
        runs = "agent" if t.agent else "command" if t.command or self.adding else "shell"
        with Vertical(classes="dialog"):
            with DialogBody(can_focus=False):
                yield Label(
                    "Add a Control Center tab" if self.adding else "Edit Control Center tab",
                    classes="title",
                )
                with Horizontal(classes="row"):
                    yield Label("Runs", classes="field")
                    yield Select(RUNS, value=runs, allow_blank=False, id="c-runs")
                with Horizontal(classes="row runs-command"):
                    yield Label("Command", classes="field")
                    yield Input(t.command, placeholder="(plain shell)", id="c-command")
                yield Static(id="c-command-status", classes="hint runs-command")
                with Horizontal(classes="row runs-agent"):
                    yield Label("Agent", classes="field")
                    yield Static(id="c-agent")
                    yield Button("Choose…", id="c-agent-pick")
                with Horizontal(classes="row"):
                    yield Label("Tab name", classes="field")
                    yield Input(t.name, id="c-name")
                with Horizontal(classes="row"):
                    yield Label("Folder", classes="field")
                    yield Input(
                        t.folder,
                        placeholder="~",
                        id="c-folder",
                        suggester=PathSuggester(),
                    )
                    yield Button("Browse…", id="c-browse")
                yield Static(id="c-folder-status", classes="hint")
            yield EditorFoot("c")

    def on_mount(self) -> None:
        self.query_one("#c-runs", Select).focus()
        self.refresh_fields()

    def build(self) -> ControlTab:
        """The tab as the fields have it, still knowing which entry of the
        file it came from."""
        runs = self.query_one("#c-runs", Select).value
        command = self.query_one("#c-command", Input).value
        return replace(
            self.edited,
            name=self.query_one("#c-name", Input).value.strip(),
            command=command if runs == "command" and command.strip() else "",
            agent=self.agent if runs == "agent" else "",
            folder=self.query_one("#c-folder", Input).value.strip(),
        )

    def error(self, tab: ControlTab) -> str:
        try:
            config.check_control_tab(tab, self.others, self.cfg)
        except ConfigError as e:
            return str(e)
        return ""

    @on(Input.Changed)
    @on(Select.Changed)
    def refresh_fields(self) -> None:
        tab = self.build()
        runs = str(self.query_one("#c-runs", Select).value)
        for kind in ("command", "agent"):
            self.query(f".runs-{kind}").set_class(kind != runs, "unused")
        self.query_one("#c-command-status", Static).update(control_command_status(tab))
        self.ask_shell(tab)
        key, effort = ops.parse_spec(self.agent)
        label = labels.tab_label(self.cfg.model(key).display, effort)
        self.query_one("#c-agent", Static).update(Text(label, style="bold"))
        self.query_one("#c-name", Input).placeholder = label if runs == "agent" else ""
        self.query_one("#c-folder-status", Static).update(self.folder_status(tab))
        self.query_one("#c-error", Static).update(Text(self.error(tab), style="red"))

    @work(exclusive=True, group="editor-shell")
    async def ask_shell(self, tab: ControlTab) -> None:
        if await ask_shell([(tab.command, ops.start_folder(tab.folder))], self.asked):
            with contextlib.suppress(NoMatches):  # the editor closed meanwhile
                status = control_command_status(self.build())
                self.query_one("#c-command-status", Static).update(status)

    def folder_status(self, tab: ControlTab) -> Text:
        if not tab.folder:
            return Text("where it starts; empty: your home directory")
        if not tab.folder.startswith(("/", "~")):
            return Text("")  # the error says it
        if ops.start_folder(tab.folder):
            return Text("✓ where it starts", style="green")
        return Text("✗ no such folder -- the tab won't open until there is", style="yellow")

    @on(Button.Pressed, "#c-agent-pick")
    def pick_agent(self) -> None:
        def picked(spec: str | None) -> None:
            if spec:
                self.agent = spec
                self.refresh_fields()

        self.app.push_screen(AgentPicker(self.cfg, title="The agent this tab runs"), picked)

    @on(Button.Pressed, "#c-browse")
    def browse(self) -> None:
        box = self.query_one("#c-folder", Input)

        def chosen(path: Path | None) -> None:
            if path:
                box.value = config.tilde(path)
                box.focus()

        start = Path(box.value.strip() or "~")
        self.app.push_screen(FolderPicker(start, "Choose where the tab starts"), chosen)

    @on(Input.Submitted)
    @on(Button.Pressed, "#c-save")
    def action_save(self) -> None:
        tab = self.build()
        if error := self.error(tab):
            self.notify(error, severity="error", markup=False)
        else:
            self.dismiss(tab)

    @on(Button.Pressed, "#c-cancel")
    def action_cancel(self) -> None:
        self.dismiss(None)


class DiscardQuestion(Confirm):
    """Whether to close the settings without saving. Escape opens it, so a
    repeat of that key, handled before the question is on screen, doesn't
    answer it."""

    BINDINGS = [Binding("escape", "escape", "No", show=False)]

    shown = False

    def __init__(self) -> None:
        super().__init__("Discard your changes?", "The settings file is left as it was.")

    def on_mount(self) -> None:
        self.call_after_refresh(self.now_shown)

    def now_shown(self) -> None:
        self.shown = True

    def action_escape(self) -> None:
        if self.shown:
            self.action_answer(False)


class QuitQuestion(Confirm):
    """Whether to quit corral without saving the settings (DEC-46)."""

    def __init__(self) -> None:
        super().__init__(
            "Quit corral without saving your changes?", "The settings file is left as it was."
        )


class SettingsScreen(Screen[Config | None]):
    """Edit the config file. Dismisses with the saved file's Config, or None
    when cancelled."""

    BINDINGS = [
        Binding("ctrl+s", "save", "Save"),
        Binding("escape", "cancel", "Cancel"),
    ]

    DEFAULT_CSS = """
    SettingsScreen { layout: vertical; }
    SettingsScreen #settings-title { padding: 0 1; background: $panel; width: 1fr; }
    SettingsScreen TabbedContent { height: 1fr; }
    SettingsScreen TabPane { padding: 1 2; }
    SettingsScreen .row { height: auto; margin-top: 1; }
    SettingsScreen .row > Label.field { width: 18; padding-top: 1; }
    SettingsScreen .row > Input { width: 1fr; }
    SettingsScreen .row > Input.short { width: 14; }
    SettingsScreen .row > Button { margin-left: 1; }
    SettingsScreen .status { margin-left: 18; height: auto; }
    SettingsScreen .hint { color: $text-muted; margin-left: 18; height: auto; }
    SettingsScreen .note { color: $text-muted; height: auto; margin-bottom: 1; }
    SettingsScreen .warning { color: $warning; height: auto; margin-top: 1; }
    SettingsScreen .section { margin-top: 1; text-style: bold; }
    SettingsScreen #default-agents { height: auto; max-height: 12; margin-top: 1; }
    SettingsScreen #favorite-commands { height: auto; max-height: 12; margin-top: 1; }
    SettingsScreen #builtin-table { height: auto; max-height: 16; margin-top: 1; }
    SettingsScreen #control-table { height: auto; max-height: 16; margin-top: 1; }
    SettingsScreen #control-problem { height: auto; min-height: 1; }
    SettingsScreen #custom-table { height: auto; max-height: 10; margin-top: 1; }
    SettingsScreen .buttons { height: auto; margin-top: 1; }
    SettingsScreen .buttons > Button { margin-right: 1; min-width: 13; }
    SettingsScreen #util-diagram { margin-left: 18; margin-top: 1; color: $text-muted; }
    SettingsScreen #util-panes { height: auto; }
    SettingsScreen #util-shape { width: 40; }
    SettingsScreen .row > Switch.git { margin-left: 1; }
    SettingsScreen ContentSwitcher { height: 1fr; }
    SettingsScreen TabPane { height: 100%; overflow-y: auto; }
    SettingsScreen .row > Input.percent { width: 8; }
    SettingsScreen .row > Label.unit { padding: 1 3 0 1; }
    SettingsScreen .tool { height: auto; margin-bottom: 1; }
    SettingsScreen .tool > Label.field { width: 18; text-style: bold; }
    SettingsScreen .tool > Vertical { height: auto; }
    SettingsScreen .tool-row { height: auto; }
    SettingsScreen .tool-row > Static { width: auto; padding-top: 1; }
    SettingsScreen .tool-row > Button { margin-left: 2; }
    SettingsScreen .tool-row > Button.hidden { display: none; }
    SettingsScreen .harness-row > Static { width: auto; padding-top: 1; }
    SettingsScreen #bottom { height: auto; padding: 0 1; border-top: solid $panel; }
    SettingsScreen #file { width: 1fr; padding-top: 1; color: $text-muted; }
    SettingsScreen #bottom Button { margin-left: 1; }
    /* Messages go below the tabs, clear of Save and Cancel. */
    SettingsScreen ToastRack { dock: top; align: right top; margin: 2 0 0 0; }
    """

    def __init__(
        self, path: Path, kinds: list[str] | None = None, root_override: str | None = None
    ) -> None:
        super().__init__()
        self.path = path
        self.kinds = kinds or []
        self.root_override = root_override
        self.orig = config.load_file(path)
        self.builtins: tuple[ModelSpec, ...] = self.orig.builtin_models
        self.custom: list[ModelSpec] = list(self.orig.custom_models)
        self.hidden: set[str] = set(self.orig.hide_models)
        self.default_agents: list[str] = list(self.orig.default_agents)
        self.commands: list[str] = list(self.orig.favorite_commands)
        self.control_tabs: list[ControlTab] = list(self.orig.control_center.tabs)
        self.control_saved = False  # a save changed Control Center, or was made in its tab
        self.asked: set[str] = set()  # the names the shell was asked about
        self.prune_extra_only = self.orig.prune >= DEFAULT_PRUNE
        # The Utility tab edits the layout by position: one row per pane of
        # self.util_layout, whose shape is a preset's or, for Custom, the file's
        # (DEC-27, DEC-28).
        self.file_panes: tuple[Pane, ...] = self.orig.utility.panes
        self.util_layout: tuple[Pane, ...] = self.file_panes
        matched = preset_of(self.file_panes)
        self.shape: str = matched.key if matched else CUSTOM
        self.harness_info: dict[str, harnesses.HarnessStatus] = {}  # check_harnesses fills it

    # layout

    def compose(self) -> ComposeResult:
        c = self.orig
        yield Static("[b]Settings[/b]", id="settings-title")
        with TabbedContent(id="tabs"):
            with TabPane("General", id="tab-general"):
                yield Static(
                    "corral shows every folder in the project root as a project, and the "
                    "git repos nested below them (or, with Nested folders on, every folder "
                    "nested below them that isn't inside a repo).",
                    classes="note",
                )
                with Horizontal(classes="row"):
                    yield Label("Project root", classes="field")
                    yield Input(config.tilde(c.root), id="root", suggester=PathSuggester())
                    yield Button("Browse…", id="browse")
                yield Static(id="root-status", classes="status")
                if self.root_override:
                    yield Static(
                        f"This session uses {self.root_override} (--root or $CORRAL_ROOT), "
                        "which overrides this setting.",
                        classes="warning",
                        markup=False,
                    )
                with Horizontal(classes="row"):
                    yield Label("Scan depth", classes="field")
                    yield Input(
                        str(int(c.scan_depth)), type="integer", id="scan-depth", classes="short"
                    )
                yield Static(
                    "how many levels below each project to look for nested git repos (and "
                    "nested folders)",
                    classes="hint",
                )
                with Horizontal(classes="row"):
                    yield SwitchLabel("Nested folders", classes="field")
                    yield Switch(c.nested_folders, id="nested-folders")
                yield Static(
                    "also list nested folders that aren't git repos, up to the scan depth; "
                    "folders inside a repo stay hidden",
                    classes="hint",
                )
            with TabPane("Agents", id="tab-agents"):
                yield Static(
                    "The agent tabs a new workspace gets, in order. (Pressing a in the "
                    "project list adds any other agent to a workspace.)",
                    classes="note",
                )
                yield OptionList(id="default-agents")
                with Horizontal(classes="buttons"):
                    yield Button("Add…", id="agent-add")
                    yield Button("Remove", id="agent-remove")
                    yield Button("Move up", id="agent-up")
                    yield Button("Move down", id="agent-down")
                with Horizontal(classes="row"):
                    yield Label("Start timeout", classes="field")
                    yield Input(
                        _seconds(c.agent_timeout_ms), type="number", id="timeout", classes="short"
                    )
                yield Static(
                    "seconds to wait for a new agent to be ready (max 300)", classes="hint"
                )
                with Horizontal(classes="row"):
                    yield Label("Shell timeout", classes="field")
                    yield Input(
                        _seconds(c.shell_timeout_ms),
                        type="number",
                        id="shell-timeout",
                        classes="short",
                    )
                yield Static(
                    "seconds a new tab's shell gets to reach its prompt before its agent "
                    "can start (max 300)",
                    classes="hint",
                )
                with Horizontal(classes="row"):
                    yield Label("Orchestrator tab", classes="field")
                    yield Input(c.orchestrator_tab, id="orchestrator-tab")
                yield Static(
                    "the name of a tab running the orchestrator skill, instead of "
                    "Model•effort; empty: those tabs keep their names",
                    classes="hint",
                )
                with Horizontal(classes="row"):
                    yield SwitchLabel("Close finished", classes="field")
                    yield Switch(c.crew_finished == "close", id="crew-close")
                yield Static(
                    "close the tab of an orchestrator's agent once its result is recorded; "
                    "off: it stays open",
                    classes="hint",
                )
                yield Static("Favorite commands", classes="section")
                yield Static(
                    "What you can send a new agent as its first prompt, in order: "
                    "the last step of a in the project list, or c to pick the "
                    "command first. Enter or a double click edits one.",
                    classes="note",
                )
                yield CommandList(id="favorite-commands")
                with Horizontal(classes="buttons"):
                    yield Button("Add…", id="command-add")
                    yield Button("Edit…", id="command-edit")
                    yield Button("Remove", id="command-remove")
                    yield Button("Move up", id="command-up")
                    yield Button("Move down", id="command-down")
                yield Static("Crews in herdr's sidebar", classes="section")
                yield Static(
                    "Each orchestrator's agents under it in herdr's agents list, their "
                    "number in its spaces list and tab bar. Install and Remove show the "
                    "change to herdr's config and ask, then make it at once.",
                    classes="note",
                )
                yield Static("checking…", id="herdr-status", markup=False)
                with Horizontal(classes="buttons"):
                    yield Button("Install…", id="herdr-install", disabled=True)
                    yield Button("Remove…", id="herdr-remove", disabled=True)
                with Horizontal(classes="row"):
                    yield SwitchLabel("Offer and update", classes="field")
                    yield Switch(c.herdr_offer, id="herdr-offer")
                yield Static(
                    "when corral starts, offer to connect herdr if it isn't, and keep a "
                    "connection up to date; Install works either way",
                    classes="hint",
                )
                with Horizontal(classes="row"):
                    yield SwitchLabel("Group crews", classes="field")
                    yield Switch(c.crew_group, id="crew-group")
                yield Static(
                    "in herdr's agents list, once corral is connected to herdr: each "
                    "orchestrator with its agents under it; off: herdr's own order",
                    classes="hint",
                )
                with Horizontal(classes="row"):
                    yield SwitchLabel("PR toasts", classes="field")
                    yield Switch(c.crew_pr_toasts, id="crew-pr-toasts")
                yield Static(
                    "once corral is connected to herdr: a notification there when an "
                    "orchestrator's agent reports a new pull request",
                    classes="hint",
                )
            with TabPane("Utility tab", id="tab-utility"):
                yield Static(self.util_note(), classes="note", id="util-note")
                with Horizontal(classes="row"):
                    yield SwitchLabel("Utility tab", classes="field")
                    yield Switch(c.utility.enabled, id="util-enabled")
                with Horizontal(classes="row"):
                    yield Label("Layout", classes="field")
                    yield Select(
                        self.shape_options(), value=self.shape, allow_blank=False, id="util-shape"
                    )
                with Vertical(id="util-panes"):
                    yield from self.pane_rows()
                yield Static(id="util-diagram")
                yield Static("Tools corral can install", classes="section")
                yield Static(
                    "The default utility tab runs these two. A pane whose program isn't "
                    "installed opens a plain shell instead.",
                    classes="note",
                )
                for tool in tools.TOOLS:
                    with Horizontal(classes="tool"):
                        yield Label(tool.name, classes="field")
                        with Vertical():
                            yield Static(f"{tool.summary}: {tool.detail}")
                            with Horizontal(classes="tool-row"):
                                yield Static(id=f"tool-{tool.name}-status")
                                yield Button(
                                    f"Install {tool.name}",
                                    id=f"tool-{tool.name}-install",
                                    name=tool.name,
                                    classes="tool-install",
                                )
            with TabPane("Control Center", id="tab-control"):
                with Horizontal(classes="row"):
                    yield Label("Prefix", classes="field")
                    yield Input(c.control_center.prefix, id="control-prefix", classes="short")
                yield Static(
                    "the character in front of the workspace's name in herdr; it can't be blank",
                    classes="hint",
                )
                with Horizontal(classes="row"):
                    yield Label("Workspace name", classes="field")
                    yield Input(c.control_center.name, id="control-name")
                yield Static("empty: the prefix alone", classes="hint")
                yield Static("Tabs", classes="section")
                yield Static("The tabs it opens, in order.", classes="note")
                yield DataTable(id="control-table", cursor_type="row", zebra_stripes=True)
                yield Static(id="control-problem")
                with Horizontal(classes="buttons"):
                    yield Button("Add…", id="control-add")
                    yield Button("Edit…", id="control-edit")
                    yield Button("Remove", id="control-remove")
                    yield Button("Move up", id="control-up")
                    yield Button("Move down", id="control-down")
            with TabPane("Models", id="tab-models"):
                yield Static(
                    "The models you can open agent tabs with. Tabs are named "
                    "<tab name>•<effort>, e.g. Opus•high.",
                    classes="note",
                )
                yield Static("Built-in", classes="section")
                yield Static(
                    "From Claude Code and Codex on this machine, so they follow those "
                    "tools' updates; corral's packaged list stands in when one can't say. "
                    "Each has its own effort levels. Hide the ones you don't use, or "
                    "customize one to change it.",
                    classes="note",
                )
                yield DataTable(id="builtin-table", cursor_type="row", zebra_stripes=True)
                with Horizontal(classes="buttons"):
                    yield Button("Hide", id="builtin-hide")
                    yield Button("Customize…", id="builtin-customize")
                yield Static("Custom", classes="section")
                yield Static(
                    "Yours, kept in the config file. One with a built-in's key replaces it.",
                    classes="note",
                )
                yield DataTable(id="custom-table", cursor_type="row", zebra_stripes=True)
                with Horizontal(classes="buttons"):
                    yield Button("Add…", id="model-add")
                    yield Button("Edit…", id="model-edit")
                    yield Button("Delete", id="model-delete")
                    yield Button("Move up", id="model-up")
                    yield Button("Move down", id="model-down")
            with TabPane("Harnesses", id="tab-harnesses"):
                yield Static(
                    "The agent CLIs corral starts in agent tabs. corral upgrades each the "
                    "way it was installed: Homebrew, npm, or its own update command. Set "
                    "another command here; press U in the project list to upgrade.",
                    classes="note",
                )
                for h in harnesses.HARNESSES:
                    hs = c.harnesses.get(h.name, HarnessSettings())
                    yield Static(h.title, classes="section")
                    with Horizontal(classes="row harness-row"):
                        yield Label("Installed", classes="field")
                        yield Static("checking…", id=f"h-{h.name}-status")
                    with Horizontal(classes="row"):
                        yield Label("Upgrade command", classes="field")
                        yield Input(hs.command, id=f"h-{h.name}-command")
                    yield Static(id=f"h-{h.name}-hint", classes="hint")
                yield Static("corral's plugin", classes="section")
                with Horizontal(classes="row"):
                    yield SwitchLabel("Offer and update", classes="field")
                    yield Switch(c.plugin_install, id="plugin-install")
                yield Static(
                    "when corral starts, offer its agent plugin to each harness that lacks "
                    "it, and keep an installed one up to date with corral; "
                    "`corral plugin install` works either way",
                    classes="hint",
                    markup=False,
                )
            with TabPane("Advanced", id="tab-advanced"):
                with Horizontal(classes="row"):
                    yield Label("Refresh every", classes="field")
                    yield Input(
                        f"{c.refresh_seconds:g}", type="number", id="refresh", classes="short"
                    )
                yield Static("seconds between the TUI's herdr status updates", classes="hint")
                with Horizontal(classes="row"):
                    if self.prune_extra_only:
                        yield Label("Also skip", classes="field")
                        yield Input(
                            " ".join(sorted(c.prune - DEFAULT_PRUNE)),
                            placeholder="e.g. third_party generated",
                            id="prune",
                        )
                    else:  # the file replaces the built-in list
                        yield Label("Skip folders", classes="field")
                        yield Input(" ".join(sorted(c.prune)), id="prune")
                yield Static(
                    "folder names never searched for projects. Always skipped: hidden "
                    + (
                        "folders, " + ", ".join(sorted(DEFAULT_PRUNE))
                        if self.prune_extra_only
                        else "folders"
                    ),
                    classes="hint",
                )
                with Horizontal(classes="row"):
                    yield SwitchLabel("New releases", classes="field")
                    yield Switch(c.upgrade_check, id="upgrade-check")
                yield Static(
                    "once a day, look for a newer corral in the background, and say so here "
                    "and after a command; off: only the upgrades screen (U) and "
                    "`corral upgrade` look",
                    classes="hint",
                    markup=False,
                )
        with Horizontal(id="bottom"):
            where = config.tilde(self.path)
            yield Static(
                f"saved to {where}" + ("" if self.orig.path else " (a new file)"),
                id="file",
                markup=False,
            )
            yield Button("Save", variant="primary", id="save")
            yield Button("Cancel", id="cancel")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#builtin-table", DataTable).add_columns(
            "Key", "Tab name", "From", "Efforts", "Status"
        )
        self.query_one("#custom-table", DataTable).add_columns(
            "Key", "Tab name", "Agent", "Arguments"
        )
        self.query_one("#control-table", DataTable).add_columns("Tab", "Problem", "Runs", "Folder")
        self.render_models()
        self.render_agents()
        self.render_commands(0)
        self.render_control(0)
        self.update_tools()
        self.check_harnesses()
        self.check_herdr()
        self.util_toggled()
        self.scan_root()
        # What the widgets say before any edit: they can word a value
        # differently from the file (a trimmed command, a rounded number).
        # The file may hold a number out of range: it is shown, to be corrected.
        self.baseline = self.collect(check_ranges=False)

    # general

    @on(Input.Changed, "#root")
    @on(Input.Changed, "#scan-depth")
    @on(Input.Changed, "#prune")
    @on(Switch.Changed, "#nested-folders")
    def root_changed(self) -> None:
        self.scan_root()

    @work(exclusive=True, group="settings-scan")
    async def scan_root(self) -> None:
        # The screen can close (saved or cancelled) while the scan waits or
        # runs; its widgets are gone then, and there is nothing to show.
        with contextlib.suppress(NoMatches):
            await self._scan_root()

    async def _scan_root(self) -> None:
        await asyncio.sleep(SCAN_DEBOUNCE)
        status = self.query_one("#root-status", Static)
        root = config.expand_user(self.query_one("#root", Input).value.strip() or "~")
        if root is None or not root.is_dir():
            status.update(Text("✗ no such folder", style="red"))
            return
        try:
            depth = int(self.query_one("#scan-depth", Input).value)
        except ValueError:
            depth = self.orig.scan_depth
        probe = Config(
            root=root,
            scan_depth=depth,
            nested_folders=self.query_one("#nested-folders", Switch).value,
            prune=self.read_prune(),
        )
        status.update(Text("scanning…", style="dim"))
        tree = projects.visible(await asyncio.to_thread(projects.scan, probe), ())
        found = [p for p in tree.nodes.values() if not p.is_home]
        n = len(found)
        repos = sum(1 for p in found if p.is_repo)
        status.update(
            Text(
                f"✓ {n} project{'s' if n != 1 else ''}, {repos} of them git repos",
                style="green" if n else "yellow",
            )
        )

    def read_prune(self) -> frozenset[str]:
        """The folder names to skip: the field's, plus the built-in list when
        the field holds only the extras."""
        names = frozenset(_split_list(self.query_one("#prune", Input).value))
        return names | DEFAULT_PRUNE if self.prune_extra_only else names

    @on(Button.Pressed, "#browse")
    def browse(self) -> None:
        current = Path(self.query_one("#root", Input).value.strip() or "~")

        def chosen(path: Path | None) -> None:
            if path:
                box = self.query_one("#root", Input)
                box.value = config.tilde(path)
                box.focus()

        self.app.push_screen(FolderPicker(current), chosen)

    # lists

    def enable_buttons(self, prefix: str, box: str, i: int | None, count: int) -> None:
        """Disable the buttons of the list `box` that have nothing to act on
        with entry i of `count` highlighted: all but Add when i is None, and
        Move up or down at that end. Focus on one of them goes to the list."""
        for name, usable in {
            "edit": i is not None,
            "remove": i is not None,
            "delete": i is not None,
            "up": i is not None and i > 0,
            "down": i is not None and i < count - 1,
        }.items():
            for button in self.query(f"#{prefix}-{name}").results(Button):
                if not usable and button.has_focus:
                    self.query_one(box).focus()
                button.disabled = not usable

    # agents

    def draft_config(self, custom: list[ModelSpec] | None = None) -> Config:
        """The model matrix being edited, for the agent picker."""
        return Config(
            builtin_models=self.builtins,
            custom_models=tuple(self.custom if custom is None else custom),
            hide_models=frozenset(self.hidden),
            default_agents=tuple(self.default_agents),
            control_center=ControlCenter(tuple(self.control_tabs)),
        )

    def spec_label(self, spec: str) -> Text:
        key, effort = ops.parse_spec(spec)
        model = next((m for m in self.draft_config().models if m.key == key), None)
        if not model:
            return Text(f"{spec}  (unknown model)", style="red")
        return Text.assemble(
            (labels.tab_label(model.display, effort), "bold"), (f"  {spec}", "dim")
        )

    def render_agents(self, highlight: int | None = None) -> None:
        """The list, with `highlight` (else the entry it was on) highlighted."""
        box = self.query_one("#default-agents", OptionList)
        if highlight is None:
            highlight = box.highlighted or 0
        box.clear_options()
        if not self.default_agents:
            box.add_option(
                Option(
                    Text("none -- new workspaces get only the utility tab", style="dim"),
                    id="none",
                    disabled=True,
                )
            )
            self.update_agent_buttons()
            return
        box.add_options(
            [Option(self.spec_label(s), id=f"a{i}") for i, s in enumerate(self.default_agents)]
        )
        box.highlighted = max(0, min(highlight, len(self.default_agents) - 1))
        self.update_agent_buttons()

    @on(OptionList.OptionHighlighted, "#default-agents")
    def update_agent_buttons(self) -> None:
        self.enable_buttons(
            "agent", "#default-agents", self.agent_index(), len(self.default_agents)
        )

    def agent_index(self) -> int | None:
        i = self.query_one("#default-agents", OptionList).highlighted
        return i if i is not None and i < len(self.default_agents) else None

    @on(Button.Pressed, "#agent-add")
    def agent_add(self) -> None:
        def picked(spec: str | None) -> None:
            if spec:
                self.default_agents.append(spec)
                self.render_agents(len(self.default_agents) - 1)

        self.app.push_screen(
            AgentPicker(self.draft_config(), title="Add a default agent tab"), picked
        )

    @on(Button.Pressed, "#agent-remove")
    def agent_remove(self) -> None:
        i = self.agent_index()
        if i is not None:
            del self.default_agents[i]
            self.render_agents(i)

    @on(Button.Pressed, "#agent-up")
    @on(Button.Pressed, "#agent-down")
    def agent_move(self, event: Button.Pressed) -> None:
        step = -1 if event.button.id == "agent-up" else 1
        j = _move(self.default_agents, self.agent_index(), step)
        if j is not None:
            self.render_agents(j)

    # favorite commands (DEC-37)

    def render_commands(self, highlight: int) -> None:
        box = self.query_one("#favorite-commands", OptionList)
        box.clear_options()
        if self.commands:
            box.add_options([Option(Text(c)) for c in self.commands])
            box.highlighted = max(0, min(highlight, len(self.commands) - 1))
        else:
            none = Text("none -- new agents start without a prompt", style="dim")
            box.add_option(Option(none, disabled=True))
        self.update_command_buttons()

    @on(OptionList.OptionHighlighted, "#favorite-commands")
    def update_command_buttons(self) -> None:
        self.enable_buttons(
            "command", "#favorite-commands", self.command_index(), len(self.commands)
        )

    def command_index(self) -> int | None:
        i = self.query_one("#favorite-commands", OptionList).highlighted
        return i if i is not None and i < len(self.commands) else None

    @on(Button.Pressed, "#command-add")
    def command_add(self) -> None:
        def done(command: str | None) -> None:
            if command:
                self.commands.append(command)
                self.render_commands(len(self.commands) - 1)

        self.app.push_screen(CommandEditor(), done)

    @on(Button.Pressed, "#command-edit")
    @on(OptionList.OptionSelected, "#favorite-commands")
    def command_edit(self) -> None:
        i = self.command_index()
        if i is None:
            return

        def done(command: str | None) -> None:
            if command:
                self.commands[i] = command
                self.render_commands(i)

        self.app.push_screen(CommandEditor(self.commands[i]), done)

    @on(Button.Pressed, "#command-remove")
    def command_remove(self) -> None:
        i = self.command_index()
        if i is not None:
            del self.commands[i]
            self.render_commands(i)

    @on(Button.Pressed, "#command-up")
    @on(Button.Pressed, "#command-down")
    def command_move(self, event: Button.Pressed) -> None:
        step = -1 if event.button.id == "command-up" else 1
        j = _move(self.commands, self.command_index(), step)
        if j is not None:
            self.render_commands(j)

    # utility

    def util_note(self) -> str:
        return CUSTOM_NOTE if self.shape == CUSTOM else PRESET_NOTE

    def shape_options(self) -> list[tuple[str, str]]:
        """The presets, and Custom when the file's layout is none of them."""
        options = [(p.title, p.key) for p in PRESETS]
        if preset_of(self.file_panes) is None:
            options.append(("Custom (from the file)", CUSTOM))
        return options

    def pane_rows(self) -> list[Horizontal | Static]:
        """One block per pane of self.util_layout, its widgets numbered by
        position. Names come from the file: Text, not markup."""
        rows: list[Horizontal | Static] = []
        for i, p in enumerate(self.util_layout):
            rows.append(
                Horizontal(
                    Label(Text(p.name), classes="field"),
                    Input(
                        p.command,
                        placeholder="(plain shell)",
                        id=f"util-cmd-{i}",
                        classes="util-cmd",
                    ),
                    Switch(p.git_only, id=f"util-git-{i}", classes="git"),
                    SwitchLabel("git only", classes="unit"),
                    classes="row",
                )
            )
            rows.append(Static(id=f"util-status-{i}", classes="status"))
            if i > 0:
                side = "width" if p.direction == "right" else "height"
                rows.append(
                    Horizontal(
                        Label("", classes="field"),
                        Input(
                            str(p.percent),
                            type="integer",
                            id=f"util-pct-{i}",
                            classes="percent util-pct",
                        ),
                        Label(Text(f"% of {p.split}'s {side}"), classes="unit"),
                        classes="row",
                    )
                )
        return rows

    def read_panes(self) -> tuple[Pane, ...]:
        """self.util_layout with the rows' commands, switches and sizes; a size
        that isn't a whole number from 10 to 90 keeps the layout's."""
        out = []
        for i, p in enumerate(self.util_layout):
            p = replace(
                p,
                command=self.query_one(f"#util-cmd-{i}", Input).value,
                git_only=self.query_one(f"#util-git-{i}", Switch).value,
            )
            if i > 0:
                p = replace(p, percent=self.util_percent(i) or p.percent)
            out.append(p)
        return tuple(out)

    @on(Select.Changed, "#util-shape")
    async def shape_changed(self, event: Select.Changed) -> None:
        """Switch shape, keeping commands, sizes and switches by position
        (DEC-28). Setting the current shape again does nothing. The file's own
        shape comes back as the file has it, its focus included."""
        key = str(event.value)
        if key == self.shape:
            return
        matched = preset_of(self.file_panes)
        file_shape = matched.key if matched else CUSTOM
        target = self.file_panes if key == file_shape else PRESET[key].panes
        self.util_layout = reshape(self.read_panes(), target)
        self.shape = key
        rows = self.query_one("#util-panes", Vertical)
        await rows.remove_children()
        await rows.mount_all(self.pane_rows())
        self.query_one("#util-note", Static).update(self.util_note())
        self.util_toggled()

    @on(Input.Changed, ".util-cmd")
    def util_changed(self, event: Input.Changed) -> None:
        self.update_util_status(int((event.input.id or "").rpartition("-")[2]))
        self.ask_shell()
        self.update_util_diagram()

    @on(Input.Changed, ".util-pct")
    @on(Switch.Changed, ".git")
    def util_size_changed(self) -> None:
        self.update_util_diagram()

    @on(Switch.Changed, "#util-enabled")
    def util_toggled(self) -> None:
        on_ = self.query_one("#util-enabled", Switch).value
        self.query_one("#util-shape", Select).disabled = not on_
        for w in self.query("#util-panes Input, #util-panes Switch"):
            w.disabled = not on_
        for i in range(len(self.util_layout)):
            self.update_util_status(i)
        self.ask_shell()
        self.update_util_diagram()

    def util_percent(self, i: int) -> int | None:
        """Pane i's size, or None if it isn't a whole number in range."""
        try:
            v = int(self.query_one(f"#util-pct-{i}", Input).value)
        except ValueError:
            return None
        return v if PERCENT_MIN <= v <= PERCENT_MAX else None

    def update_util_status(self, i: int) -> None:
        cmd = self.query_one(f"#util-cmd-{i}", Input).value
        self.query_one(f"#util-status-{i}", Static).update(command_status(cmd))

    @work(exclusive=True, group="settings-shell")
    async def ask_shell(self) -> None:
        """What the shell knows of the utility panes' and Control Center's
        commands, shown when it answers."""
        with contextlib.suppress(NoMatches):  # the screen closed meanwhile
            typed = [w.value for w in self.query(".util-cmd").results(Input)]
            commands: list[tuple[str, Path | None]] = [(c, None) for c in typed]
            commands += [(t.command, ops.start_folder(t.folder)) for t in self.control_tabs]
            if await ask_shell(commands, self.asked):
                for i in range(len(self.util_layout)):
                    self.update_util_status(i)
                self.render_control(ask=False)

    def update_util_diagram(self) -> None:
        diagram = self.query_one("#util-diagram", Static)
        if not self.query_one("#util-enabled", Switch).value:
            diagram.update("no utility tab: a workspace starts with its agent tabs")
            return
        # Names and commands come from the file: Text, not markup.
        panes = self.read_panes()
        drawn = layout_diagram(panes)
        listed = "\n".join(f"{p.name}: {p.command or 'shell'}" for p in panes)
        diagram.update(Text(drawn or listed))

    def update_tools(self) -> None:
        for tool in tools.TOOLS:
            self.query_one(f"#tool-{tool.name}-status", Static).update(tool_status(tool.name))
            st = tools.status_of(tool.name)
            button = self.query_one(f"#tool-{tool.name}-install", Button)
            button.set_class(st.installed or not st.install, "hidden")

    @on(Button.Pressed, ".tool-install")
    @work(exclusive=True, group="settings-install")
    async def install_tool(self, event: Button.Pressed) -> None:
        name = event.button.name or ""
        app = cast("CorralApp", self.app)
        if app.still_installing():
            return
        tool, st = tools.known(name), tools.status_of(name)
        if not tool or st.installed or not st.install:
            self.update_tools()
            return
        command = shlex.join(st.install)
        if not await self.app.push_screen_wait(
            Confirm(
                f"Install {name}?",
                f"{name} is {tool.summary}: {tool.detail}.\n\n"
                f"corral will run\n\n    {command}\n\n"
                "in this terminal, then come back here.",
            )
        ):
            return
        if app.still_installing():  # it began while this was asked
            return
        # The app's, as the outcome has to be said even if the screen closes.
        app.run_worker(self.carry_out_install(name), group="settings-install")

    async def carry_out_install(self, name: str) -> None:
        res = await self.run_install(name)
        if res.action == "installed":
            self.notify(f"{name} installed: {config.tilde(Path(res.path or ''))}", markup=False)
        elif res.action != "have":
            self.notify(
                res.error,
                title=f"{name} was not installed",
                severity="error",
                timeout=10,
                markup=False,
            )
        # Where the app can't suspend, the install ran in the background and
        # the screen may have closed meanwhile; then there is nothing to update.
        with contextlib.suppress(NoMatches):
            self.update_tools()
            for i in range(len(self.util_layout)):
                self.update_util_status(i)
            self.render_control()

    async def run_install(self, name: str) -> tools.InstallResult:
        """Hand the terminal to the installer (it may ask for a password or
        a confirmation); where the app can't suspend, run it in the background."""
        try:
            with self.app.suspend():
                print(f"corral: installing {name}\n", flush=True)
                res = tools.install(name)
                if res.action == "failed":
                    input(f"\n{res.error}\nPress Enter to go back to corral. ")
                return res
        except SuspendNotSupported:
            app = cast("CorralApp", self.app)
            return await app.run_installer(lambda: tools.install(name, capture=True))

    # the connection to herdr (DEC-42)

    @work(exclusive=True, group="settings-herdr")
    async def check_herdr(self) -> None:
        with contextlib.suppress(NoMatches):  # the screen closed meanwhile
            await self._check_herdr()

    async def _check_herdr(self) -> None:
        """Show what is connected, as `corral herdr` says it."""
        st = await asyncio.to_thread(ops.herdr_status, self.herdr)
        self.query_one("#herdr-status", Static).update(Text("\n".join(ops.herdr_summary(st))))
        self.query_one("#herdr-install", Button).disabled = not st.supported
        self.query_one("#herdr-remove", Button).disabled = st.herdr is None

    @property
    def herdr(self) -> Herdr:
        return cast("CorralApp", self.app).herdr

    @on(Button.Pressed, "#herdr-install")
    def herdr_install(self) -> None:
        herdr, path = self.herdr, self.path

        def install(confirm: ops.Confirm, report: ops.Report) -> ops.HerdrChange:
            return ops.herdr_install(herdr, path, confirm=confirm, report=report)

        self.start_herdr_change("Connect corral to herdr this way?", install)

    @on(Button.Pressed, "#herdr-remove")
    def herdr_remove(self) -> None:
        herdr = self.herdr

        def remove(confirm: ops.Confirm, report: ops.Report) -> ops.HerdrChange:
            return ops.herdr_remove(herdr, confirm=confirm, report=report)

        self.start_herdr_change("Disconnect corral from herdr this way?", remove)

    def start_herdr_change(self, question: str, change: Change) -> None:
        for name in ("install", "remove"):  # until the state is shown again
            self.query_one(f"#herdr-{name}", Button).disabled = True
        # The app's, as its outcome has to be said even if the screen closes.
        self.app.run_worker(self.change_herdr(question, change), group="herdr-change")

    async def change_herdr(self, question: str, change: Change) -> None:
        async def ask(lines: list[str]) -> bool:
            return bool(
                await self.app.push_screen_wait(Confirm(question, "\n".join(lines), wide=True))
            )

        res = await change_herdr(self.app, change, ask)
        if res.action == "current":
            self.app.notify("Nothing to change in herdr")
        with contextlib.suppress(NoMatches):
            await self._check_herdr()

    # control center (DEC-31)

    def render_control(self, highlight: int | None = None, ask: bool = True) -> None:
        """The Corral tab, which is fixed, then self.control_tabs; `ask` the
        shell about their commands, too."""
        table = self.query_one("#control-table", DataTable)
        row = table.cursor_row if highlight is None else highlight + 1
        table.clear()
        table.add_row(
            Text(CORRAL_TAB), Text(""), Text("corral; always the first tab", style="dim"), Text("~")
        )
        for tab, label in zip(
            self.control_tabs, ops.control_tab_labels(self.draft_config()), strict=True
        ):
            runs = Text(" ".join((tab.command or tab.agent).split()) or "plain shell")
            if not tab.command and not tab.agent:
                runs.stylize("dim")
            folder = Text(tab.folder or "~")
            problem = self.control_problem(tab)
            problem.truncate(40, overflow="ellipsis")  # in full below the table
            for cell in (runs, folder):
                cell.truncate(32, overflow="ellipsis")
            table.add_row(Text(label, style="bold"), problem, runs, folder)
        table.move_cursor(row=max(0, min(row, len(self.control_tabs))))
        self.update_control_buttons()
        if ask:
            self.ask_shell()

    def control_problem(self, tab: ControlTab, full: bool = False) -> Text:
        """What would keep the tab from running what it says; `full` names the
        folder too, which the table shows beside it."""
        folder = ops.start_folder(tab.folder)
        if folder is None:
            return Text("✗ no such folder" + f": {tab.folder}" * full, style="yellow")
        try:
            prog = tools.missing_program(tab.command, folder)
        except ValueError:
            return Text(CANT_PARSE, style="red")
        if prog:
            return Text(f"✗ {prog} is not installed", style="yellow")
        return Text("")

    def control_index(self) -> int | None:
        """The highlighted tab's place in self.control_tabs, None on Corral's."""
        table = self.query_one("#control-table", DataTable)
        i = table.cursor_row - 1
        return i if 0 <= i < len(self.control_tabs) else None

    @on(DataTable.RowHighlighted, "#control-table")
    def update_control_buttons(self) -> None:
        i = self.control_index()
        self.enable_buttons("control", "#control-table", i, len(self.control_tabs))
        problem = Text("") if i is None else self.control_problem(self.control_tabs[i], full=True)
        self.query_one("#control-problem", Static).update(problem)

    @on(Button.Pressed, "#control-add")
    def control_add(self) -> None:
        def done(tab: ControlTab | None) -> None:
            if tab:
                self.control_tabs.append(tab)
                self.render_control(len(self.control_tabs) - 1)

        self.app.push_screen(
            ControlTabEditor(None, list(self.control_tabs), self.draft_config()), done
        )

    @on(Button.Pressed, "#control-edit")
    @on(DataTable.RowSelected, "#control-table")
    def control_edit(self) -> None:
        i = self.control_index()
        if i is None:
            return

        def done(tab: ControlTab | None) -> None:
            if tab:
                self.control_tabs[i] = tab
                self.render_control(i)

        others = [t for n, t in enumerate(self.control_tabs) if n != i]
        self.app.push_screen(
            ControlTabEditor(self.control_tabs[i], others, self.draft_config()), done
        )

    @on(Button.Pressed, "#control-remove")
    def control_remove(self) -> None:
        i = self.control_index()
        if i is not None:
            del self.control_tabs[i]
            self.render_control(min(i, len(self.control_tabs) - 1))

    @on(Button.Pressed, "#control-up")
    @on(Button.Pressed, "#control-down")
    def control_move(self, event: Button.Pressed) -> None:
        step = -1 if event.button.id == "control-up" else 1
        j = _move(self.control_tabs, self.control_index(), step)
        if j is not None:
            self.render_control(j)

    # harnesses

    @work(exclusive=True, group="settings-harnesses")
    async def check_harnesses(self) -> None:
        """Show each harness's version, then the latest version out (asking
        takes a moment, so off the UI thread)."""
        # The screen can close while a check runs; its widgets are gone then,
        # and the check just stops.
        with contextlib.suppress(NoMatches):
            await self._check_harnesses()

    async def _check_harnesses(self) -> None:
        for checking in (True, False):
            for h in harnesses.HARNESSES:
                st = await asyncio.to_thread(harnesses.status_of, h.name, check_latest=not checking)
                self.harness_info[h.name] = st
                self.query_one(f"#h-{h.name}-status", Static).update(harness_status(st, checking))
                self.query_one(f"#h-{h.name}-command", Input).placeholder = (
                    shlex.join(st.detected) if st.detected else ""
                )
                self.update_harness_hint(h.name)

    @on(Input.Changed, "#h-claude-command")
    @on(Input.Changed, "#h-codex-command")
    def harness_command_changed(self, event: Input.Changed) -> None:
        self.update_harness_hint((event.input.id or "").split("-")[1])

    def update_harness_hint(self, name: str) -> None:
        st = self.harness_info.get(name)
        if not st:
            return
        hint = self.query_one(f"#h-{name}-hint", Static)
        if self.query_one(f"#h-{name}-command", Input).value.strip():
            detected = shlex.join(st.detected) if st.detected else "nothing (not installed)"
            hint.update(Text(f"yours, instead of {detected}; empty it to go back"))
        elif st.detected:
            hint.update(Text(f"empty: the way it was installed ({st.via})"))
        else:
            hint.update("empty: worked out once it's installed")

    def harness_settings(self, name: str) -> HarnessSettings:
        command = self.query_one(f"#h-{name}-command", Input).value.strip()
        try:
            shlex.split(command)
        except ValueError as e:
            raise ConfigError(f"{name} upgrade command: {e}") from None
        return HarnessSettings(command)

    # models

    def render_models(self, builtin: int | None = None, custom: int | None = None) -> None:
        draft = self.draft_config()
        table = self.query_one("#builtin-table", DataTable)
        row = table.cursor_row
        table.clear()
        for m in self.builtins:
            if draft.replaced(m):
                status = Text("replaced by custom", style="yellow")
            elif m.key in self.hidden:
                status = Text("hidden", style="dim")
            else:
                status = Text("offered", style="green")
            dim = "dim" if m.key in self.hidden or draft.replaced(m) else ""
            table.add_row(
                Text(m.key, style=dim),
                Text(m.display, style=dim),
                config.SOURCE_NAMES.get(m.source, m.source),
                Text(" ".join(draft.efforts_of(m))),
                status,
                key=m.key,
            )
        if self.builtins:
            table.move_cursor(
                row=max(0, min(row if builtin is None else builtin, len(self.builtins) - 1))
            )
        table = self.query_one("#custom-table", DataTable)
        row = table.cursor_row if custom is None else custom
        table.clear()
        for m in self.custom:
            cells = (m.key, m.display, m.tool, join_args(m.args))
            table.add_row(*(Text(c) for c in cells), key=m.key)
        if self.custom:
            table.move_cursor(row=max(0, min(row, len(self.custom) - 1)))
        self.update_hide_button()
        self.update_model_buttons()

    @on(DataTable.RowHighlighted, "#custom-table")
    def update_model_buttons(self) -> None:
        self.enable_buttons("model", "#custom-table", self.model_index(), len(self.custom))

    def update_hide_button(self) -> None:
        m = self.builtin_at()
        hide = self.query_one("#builtin-hide", Button)
        hide.label = "Show" if m and m.key in self.hidden else "Hide"
        hide.disabled = self.query_one("#builtin-customize", Button).disabled = m is None

    @on(DataTable.RowHighlighted, "#builtin-table")
    def builtin_highlighted(self) -> None:
        self.update_hide_button()

    def builtin_at(self) -> ModelSpec | None:
        table = self.query_one("#builtin-table", DataTable)
        return self.builtins[table.cursor_row] if self.builtins and table.row_count else None

    def model_index(self) -> int | None:
        table = self.query_one("#custom-table", DataTable)
        return table.cursor_row if self.custom and table.row_count else None

    def drop_unoffered(self, display: str) -> None:
        """Take out the default agent tabs and Control Center tabs whose model
        is no longer offered, saying so (DEC-31)."""
        offered = {m.key for m in self.draft_config().models}

        def stays(spec: str) -> bool:
            return not spec or ops.parse_spec(spec)[0] in offered

        before = len(self.default_agents)
        self.default_agents = [s for s in self.default_agents if stays(s)]
        if len(self.default_agents) != before:
            self.notify(f"{display} was also removed from the default agent tabs", markup=False)
        gone = [t.name or t.agent for t in self.control_tabs if not stays(t.agent)]
        self.control_tabs = [t for t in self.control_tabs if stays(t.agent)]
        if gone:
            self.notify(
                f"Control Center's tabs running {display} were also removed: {', '.join(gone)}",
                markup=False,
            )
        self.render_agents()
        self.render_control()

    def rename_model(self, old: str, new: str) -> None:
        """Keep the agent tabs of a model whose key changed pointing at it,
        each with the effort it gave, if any (DEC-31)."""

        def renamed(spec: str) -> str:
            key, slash, effort = spec.partition("/")
            return f"{new}{slash}{effort}" if key == old else spec

        self.default_agents = [renamed(s) for s in self.default_agents]
        self.control_tabs = [replace(t, agent=renamed(t.agent)) for t in self.control_tabs]

    @on(Button.Pressed, "#builtin-hide")
    def builtin_hide(self) -> None:
        m = self.builtin_at()
        if not m:
            return
        if m.key in self.hidden:
            self.hidden.discard(m.key)
        else:
            if len(self.draft_config().models) == 1:
                self.notify("keep at least one model", severity="error")
                return
            self.hidden.add(m.key)
        self.render_models()
        self.drop_unoffered(m.display)

    @on(Button.Pressed, "#builtin-customize")
    @on(DataTable.RowSelected, "#builtin-table")
    def builtin_customize(self) -> None:
        """Edit a built-in as a custom model with its key, which replaces it;
        if one already does, edit that."""
        m = self.builtin_at()
        if not m:
            return
        i = next((i for i, c in enumerate(self.custom) if c.key == m.key), None)
        if i is not None:
            self.edit_custom(i)
            return

        def done(spec: ModelSpec | None) -> None:
            if spec:
                self.add_custom(spec)

        taken = {c.key for c in self.custom}
        self.app.push_screen(
            ModelEditor(m, self.kinds, taken, self.draft_config().efforts_for, new=True), done
        )

    def add_custom(self, spec: ModelSpec) -> None:
        """Add a custom model, which may replace a built-in that tabs run."""
        self.custom.append(spec)
        self.render_models(custom=len(self.custom) - 1)
        self.render_agents()
        self.render_control()

    @on(Button.Pressed, "#model-add")
    def model_add(self) -> None:

        def done(spec: ModelSpec | None) -> None:
            if spec:
                self.add_custom(spec)

        taken = {m.key for m in self.custom}
        self.app.push_screen(
            ModelEditor(None, self.kinds, taken, self.draft_config().efforts_for), done
        )

    @on(Button.Pressed, "#model-edit")
    @on(DataTable.RowSelected, "#custom-table")
    def model_edit(self) -> None:
        i = self.model_index()
        if i is not None:
            self.edit_custom(i)

    def edit_custom(self, i: int) -> None:
        old = self.custom[i]

        def done(spec: ModelSpec | None) -> None:
            if not spec:
                return
            self.custom[i] = spec
            if spec.key != old.key:
                self.rename_model(old.key, spec.key)
            self.render_models(custom=i)
            self.render_agents()
            self.render_control()

        taken = {m.key for m in self.custom} - {old.key}
        self.app.push_screen(
            ModelEditor(old, self.kinds, taken, self.draft_config().efforts_for), done
        )

    @on(Button.Pressed, "#model-delete")
    def model_delete(self) -> None:
        i = self.model_index()
        if i is None:
            return
        gone = self.custom[i]
        if not self.draft_config(custom=[c for c in self.custom if c is not gone]).models:
            self.notify("keep at least one model", severity="error")
            return
        self.custom.pop(i)
        self.render_models(custom=i)
        self.drop_unoffered(gone.display)

    @on(Button.Pressed, "#model-up")
    @on(Button.Pressed, "#model-down")
    def model_move(self, event: Button.Pressed) -> None:
        step = -1 if event.button.id == "model-up" else 1
        j = _move(self.custom, self.model_index(), step)
        if j is not None:
            self.render_models(custom=j)

    # save / cancel

    def collect(self, check_ranges: bool = True) -> Config:
        """The edited settings as a Config; ConfigError names what's wrong.
        Without `check_ranges`, General's, Agents' and Advanced's numbers can be
        out of range, as they can in the file."""

        def number(widget_id: str, what: str, key: str, unit="", kind=float, scale=1):
            low, high = (n // scale if scale > 1 else n for n in config.RANGES[key])
            text = self.query_one(f"#{widget_id}", Input).value.strip()
            try:
                value = kind(text)
            except ValueError:
                raise ConfigError(f"{what}: '{text}' is not a number") from None
            if check_ranges and not low <= value <= high:
                raise ConfigError(f"{what}: use {low} to {high}{unit}")
            return value

        root_text = self.query_one("#root", Input).value.strip()
        if not root_text:
            raise ConfigError("project root: enter a folder")
        root = config.expand_root(root_text)
        depth = number("scan-depth", "scan depth", "scan_depth", kind=int)
        timeout = number("timeout", "start timeout", "agent_timeout_ms", " seconds", scale=1000)
        shell_timeout = number(
            "shell-timeout", "shell timeout", "shell_timeout_ms", " seconds", scale=1000
        )
        refresh = number("refresh", "refresh interval", "refresh_seconds", " seconds")
        enabled = self.query_one("#util-enabled", Switch).value
        panes = []
        for i, p in enumerate(self.util_layout):
            if i > 0:
                size = self.util_percent(i)
                if size is None:  # checked whatever the switch, as the other numbers are
                    raise ConfigError(f"{p.name} size: use {PERCENT_MIN} to {PERCENT_MAX}%")
                p = replace(p, percent=size)
            panes.append(
                replace(
                    p,
                    command=self.query_one(f"#util-cmd-{i}", Input).value.strip(),
                    git_only=self.query_one(f"#util-git-{i}", Switch).value,
                )
            )
        utility = Utility(enabled, tuple(panes))
        return replace(
            self.orig,
            root=root,
            scan_depth=depth,
            nested_folders=self.query_one("#nested-folders", Switch).value,
            prune=self.read_prune(),
            default_agents=tuple(self.default_agents),
            orchestrator_tab=self.query_one("#orchestrator-tab", Input).value.strip(),
            favorite_commands=tuple(self.commands),
            refresh_seconds=refresh,
            agent_timeout_ms=int(timeout * 1000),
            shell_timeout_ms=int(shell_timeout * 1000),
            utility=utility,
            control_center=ControlCenter(
                tuple(self.control_tabs),
                prefix=self.query_one("#control-prefix", Input).value.strip(),
                name=self.query_one("#control-name", Input).value.strip(),
            ),
            harnesses={h.name: self.harness_settings(h.name) for h in harnesses.HARNESSES},
            custom_models=tuple(self.custom),
            hide_models=frozenset(self.hidden),
            plugin_install=self.query_one("#plugin-install", Switch).value,
            herdr_offer=self.query_one("#herdr-offer", Switch).value,
            upgrade_check=self.query_one("#upgrade-check", Switch).value,
            crew_finished="close" if self.query_one("#crew-close", Switch).value else "keep",
            crew_group=self.query_one("#crew-group", Switch).value,
            crew_pr_toasts=self.query_one("#crew-pr-toasts", Switch).value,
        )

    def dirty(self) -> bool:
        try:
            now = self.collect(check_ranges=False)
            return config.to_data(now) != config.to_data(self.baseline)
        except (ConfigError, OverflowError):  # OverflowError: a timeout like 1e999
            return True

    def unsaved(self) -> bool:
        """Whether quitting corral now could lose an edit: one made here, or in
        an editor open over this screen."""
        editors = (ModelEditor, CommandEditor, ControlTabEditor)
        return self.is_mounted and (
            any(isinstance(s, editors) for s in self.app.screen_stack) or self.dirty()
        )

    # A key pressed just before a question opens or the screen closes can arrive
    # after it, and dismiss() closes whichever screen is on top: hence is_active.

    @on(Button.Pressed, "#save")
    def action_save(self) -> None:
        if not self.is_active:
            return
        try:
            saved = ops.save_settings(self.baseline, self.collect(), self.path)
        except ConfigError as e:
            self.notify(str(e), title="Not saved", severity="error", timeout=8, markup=False)
            return
        self.control_saved = (
            self.query_one(TabbedContent).active == "tab-control"
            or saved.control_center != self.baseline.control_center
        )
        self.dismiss(saved)

    @on(Button.Pressed, "#cancel")
    def action_cancel(self) -> None:
        if not self.is_active:
            return
        if not self.dirty():
            self.dismiss(None)
            return

        def answered(discard: bool | None) -> None:
            if discard and self.is_active:
                self.dismiss(None)

        # Not push_screen_wait: it yields before pushing, so a second press
        # could still ask again.
        self.app.push_screen(DiscardQuestion(), answered)
