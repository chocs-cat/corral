"""The main screen's keys: the bar at its foot, and the panel listing them all.

A key's label in the bar is its binding's description, and its line in the
panel is the binding's tooltip. What the bar leaves out still works: whether a
key runs is up to the app's bindings and `check_action`, not the bar."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from rich.table import Table
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, VerticalScroll
from textual.events import Resize
from textual.screen import ModalScreen
from textual.widgets import Static

from corral.tui.dialogs import KeyHints
from corral.tui.mouse import Footer, FooterKey

# Always in the bar, at its left and right ends. Go takes the place of Open
# on a project whose workspace is open.
LEFT = ("open", "add_agent")
RIGHT = ("keys", "settings", "quit_here")

WIDE = 120  # columns from which the bar spaces its keys out

MOVE_UP, MOVE_DOWN = "move_favorite(-1)", "move_favorite(1)"
DETAILS_UP, DETAILS_DOWN = "scroll_details(-1)", "scroll_details(1)"

# The panel's groups, by the bindings' actions.
GROUPS: dict[str, tuple[str, ...]] = {
    "Agents": ("add_agent", "add_command", "stop"),
    "Workspace": ("open", "go_to", "utility", "close_ws", "close_inactive", "reveal", "teardown"),
    "List": (
        "expand",
        "collapse",
        "toggle_fold",
        "favorite",
        MOVE_UP,
        MOVE_DOWN,
        "filter",
        "clear_filter",
        "rescan",
        DETAILS_DOWN,
        DETAILS_UP,
    ),
    "App": ("keys", "settings", "upgrades", "command_palette", "quit_here"),
}


# The panel's last group: what the mouse does in the project list (DEC-45).
MOUSE = (
    ("click", "Select a project; on ▸ or ▾, unfold or fold it"),
    ("double click", "Build the project's workspace, as enter does"),
)


class KeysBar(Footer):
    """The keys worth showing now. `useful` names the actions that would do
    something, most useful first; the bar takes those that fit its width
    beside the ones it always shows, and leaves the rest to the panel. While
    `instead` gives any keys, the bar shows those and no others."""

    DEFAULT_CSS = """
    KeysBar .keys-gap { width: 1fr; min-width: 1; height: 1; }
    KeysBar.-compact FooterKey.-joined, KeysBar.-compact FooterKey.-end { margin-right: 0; }
    """

    def __init__(
        self,
        bindings: Iterable[Binding],
        useful: Callable[[], list[str]],
        instead: Callable[[], list[Binding]],
    ) -> None:
        super().__init__(compact=True, show_command_palette=False)
        self.first: dict[str, Binding] = {}
        for b in bindings:
            self.first.setdefault(b.action, b)
        self.useful = useful
        self.instead = instead
        self.fitted_width = 0

    def compose(self) -> ComposeResult:
        if only := self.instead():
            yield from (self._key(b, b.description) for b in only)
            return
        useful = self.useful()
        fixed = LEFT
        if "go_to" in useful:
            useful.remove("go_to")
            fixed = tuple("go_to" if a == "open" else a for a in LEFT)
        room = self.size.width - sum(self._width(a) for a in fixed + RIGHT) + self.gap
        shown = []
        for action in useful:
            if (width := self._width(action)) <= room:
                shown.append(action)
                room -= width
        left = [k for action in (*fixed, *shown) for k in self._keys(action)]
        right = [k for action in RIGHT for k in self._keys(action)]
        for end in (left[-1], right[-1]):
            end.add_class("-end")  # the gap is its margin
        yield from left
        yield Static(classes="keys-gap")
        yield from right

    def _keys(self, action: str) -> list[FooterKey]:
        if action == "move_favorite":  # one entry for the pair: "KJ Move"
            up, down = self.first[MOVE_UP], self.first[MOVE_DOWN]
            return [self._key(up, "", "-joined"), self._key(down, "Move")]
        if action == "scroll_details":
            down, up = self.first[DETAILS_DOWN], self.first[DETAILS_UP]
            return [self._key(down, "", "-joined"), self._key(up, "Scroll")]
        b = self.first[action]
        return [self._key(b, b.description)]

    def _key(self, b: Binding, label: str, classes: str = "") -> FooterKey:
        key = FooterKey(
            b.key, self.app.get_key_display(b), label, b.action, tooltip=b.tooltip, classes=classes
        )
        return key.data_bind(compact=Footer.compact)

    @property
    def gap(self) -> int:
        """Columns between two keys, as CorralApp.CSS has them."""
        return 3 if self.app.size.width >= WIDE else 1

    def _width(self, action: str) -> int:
        """Columns the action takes in the bar, with the gap after it."""
        return self.gap + sum(
            len(k.key_display) + (len(k.description) + 1 if k.description else 0)
            for k in self._keys(action)
        )

    def on_resize(self, event: Resize) -> None:
        if event.size.width != self.fitted_width:
            self.fitted_width = event.size.width
            self.refresh(recompose=True)


class KeysPanel(ModalScreen[None]):
    """Every key of the main screen, grouped by purpose, and the mouse."""

    BINDINGS = [Binding("escape,question_mark,q", "close", "Close")]

    DEFAULT_CSS = """
    KeysPanel .dialog { border-title-style: bold; }
    KeysPanel #keys { height: auto; max-height: 100%; }
    KeysPanel #keys Static { height: auto; }
    """

    def __init__(self, bindings: Iterable[Binding]) -> None:
        super().__init__()
        self.keys: dict[str, list[Binding]] = {}
        for b in bindings:
            self.keys.setdefault(b.action, []).append(b)

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog") as panel:
            panel.border_title = "Keys"
            with VerticalScroll(id="keys"):
                yield Static(self.listing())
            yield KeyHints(("↑/↓: scroll", ""), ("esc: close", "close"), classes="dim")

    def listing(self) -> Table:
        table = Table.grid(padding=(0, 2))
        table.add_column(no_wrap=True)
        table.add_column()
        for i, (group, actions) in enumerate(GROUPS.items()):
            if i:
                table.add_row()
            table.add_row(Text(group, style="bold underline"))
            for action in actions:
                bound = self.keys[action]
                names = [self.app.get_key_display(b) for b in bound]
                table.add_row(Text(", ".join(names), style="bold"), Text(bound[0].tooltip))
        table.add_row()
        table.add_row(Text("Mouse", style="bold underline"))
        for gesture, does in MOUSE:
            table.add_row(Text(gesture, style="bold"), Text(does))
        return table

    def action_close(self) -> None:
        self.dismiss(None)
