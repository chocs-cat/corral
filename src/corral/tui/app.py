"""The corral TUI: the project tree under the root, each node's herdr
workspace and agent tabs, and single-key actions.

It reads herdr state itself; every change goes through corral.ops (the same
code the CLI runs), in a worker thread, with progress streamed to the log.
"""

from __future__ import annotations

import asyncio
import contextlib
import subprocess
from collections.abc import Callable, Generator
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TypeVar, cast

from catkit_py.tui import (
    STYLES,
    BarKeys,
    Brand,
    FixedHeader,
    KeysBar,
    KeysPanel,
    LookApp,
    status,
)
from rich.style import Style
from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.content import Content
from textual.coordinate import Coordinate
from textual.css.query import NoMatches
from textual.events import Click, Key
from textual.notifications import Notification, Notify
from textual.widgets import (
    DataTable,
    Input,
    RichLog,
    Static,
)
from textual.worker import get_current_worker

from corral import (
    __version__,
    config,
    labels,
    ops,
    plugin,
    projects,
    releases,
    tools,
)
from corral.config import Config, ConfigError, ControlCenter
from corral.crew import CrewError
from corral.herdr import Agent, Herdr, HerdrError, Workspace
from corral.herdr_config import EditError
from corral.projects import AgentTab, Project, Tree
from corral.tui.connect import change_herdr
from corral.tui.dialogs import (
    AgentPicker,
    CommandPicker,
    Confirm,
    ConfirmAgain,
    HerdrOffer,
    PluginOffer,
    Question,
    StopPicker,
)
from corral.tui.keys import DETAILS, DETAILS_DOWN, GROUPS, MOUSE, MOVE, MOVE_UP, RIGHT
from corral.tui.settings import QuitQuestion, SettingsScreen
from corral.tui.upgrades import ONE_AT_A_TIME, STILL_UPGRADING, Standstill, UpgradeScreen

__all__ = [
    "AgentPicker",
    "CommandPicker",
    "Confirm",
    "CorralApp",
    "HerdrOffer",
    "PluginOffer",
    "StopPicker",
    "run",
]

# Each agent state's status in the shared look, and its glyph, "" being the
# status's own (DEC-62).
AGENT_STATUS = {
    "working": ("busy", ""),
    "idle": ("muted", "●"),
    "done": ("ok", ""),
    "blocked": ("error", "!"),
    "exited": ("muted", ""),
    "unknown": ("muted", "?"),
}
RESCAN_SECONDS = 30.0
RELEASE_SECONDS = 5.0  # between reads of what is known of corral's releases
MARK = " ↑ "  # before a newer release, in the header
BRANCH_WIDTH = 18
T = TypeVar("T")
LEFT_BUTTON = 1
FOLD = "fold"  # in the style of a fold marker, for a click to know it by


@dataclass
class NodeState:
    ws: Workspace | None = None
    agents: list[AgentTab] = field(default_factory=list)


def agent_status(state: str, text: str = "") -> Text:
    """The glyph of an agent's state, then `text`, in the state's colour."""
    word, glyph = AGENT_STATUS.get(state, AGENT_STATUS["unknown"])
    return status(word, text, glyph)


def outcome(ok: bool) -> Text:
    """The log's last line about what ran."""
    return Text("  ").append_text(status("ok", "done") if ok else status("error", "failed"))


class Threads(ThreadPoolExecutor):
    """The threads asyncio.to_thread uses, knowing which calls are still
    running: a cancelled worker leaves its call to finish."""

    def __init__(self) -> None:
        super().__init__(thread_name_prefix="corral")
        self.running: set[Future] = set()

    def submit(self, fn, /, *args, **kwargs):
        call = super().submit(fn, *args, **kwargs)
        self.running.add(call)
        call.add_done_callback(self.running.discard)
        return call


# What a worker group is doing, for someone who has to wait for it.
DOING = {
    "looks": "looking at corral's plugin and its connection to herdr",
    "herdr": "updating herdr's sidebar",
    "herdr-change": "changing herdr's config",
    "favorites": "saving your favorites",
    "theme": "saving the theme",
    "upgrades-check": "checking Claude Code's, Codex's and Antigravity CLI's versions",
    "upgrades-check-corral": "checking corral's version",
    "upgrades-check-herdr": "checking herdr's integrations",
}

# The worker groups that save what was chosen at once, one at a time.
SAVES = ("favorites", "theme")


# --- app ---------------------------------------------------------------------


class ProjectTable(DataTable):
    """DataTable whose left/right fold the tree instead of moving columns.

    With the mouse, a click selects the row, whatever the column, a double click
    builds its project's workspace, and a click on a fold marker folds or unfolds. Only
    the left button does any of it (DEC-45)."""

    clicked: str | None = None  # the project a second click would open

    BINDINGS = [
        Binding("right,l", "expand", "Expand", tooltip="Unfold the row, or go to its first child"),
        Binding("left,h", "collapse", "Collapse", tooltip="Fold the row, or go to its parent"),
        Binding("space", "toggle_fold", "Fold", tooltip="Fold or unfold the row"),
    ]

    @property
    def corral(self) -> CorralApp:
        return cast("CorralApp", self.app)

    def action_expand(self) -> None:
        self.corral.expand_current()

    def action_collapse(self) -> None:
        self.corral.collapse_current()

    def action_toggle_fold(self) -> None:
        self.corral.toggle_current()

    def on_click(self, event: Click) -> None:
        # Instead of DataTable's own handler, which selects a cell clicked twice.
        event.prevent_default()
        event.stop()
        # By project, not by place: a refresh between two clicks can move rows.
        before, self.clicked = self.clicked, None
        row = event.style.meta.get("row", -1)
        if event.button != LEFT_BUTTON or not self.is_valid_row_index(row):
            return
        self.move_cursor(row=row)
        if event.style.meta.get(FOLD):
            self.corral.toggle_current()
        elif event.chain > 1 and before == self.corral.current_rel():
            self.action_select_cursor()
        else:
            self.clicked = self.corral.current_rel()


class FilterBox(Input):
    """The filter: enter or ↓ goes to the list, which shows what it found."""

    BINDINGS = [
        Binding("enter", "submit", "List", key_display="enter", tooltip="Go to the list"),
        Binding("down", "submit", "List", show=False),
    ]


class Log(RichLog, can_focus=False):
    """The log: the wheel scrolls it, and the project list keeps the keys (DEC-45)."""


class Details(VerticalScroll, can_focus=False):
    """The selected project's details: the wheel and the list's keys scroll
    them, and the project list keeps the focus, as with the log (DEC-52)."""


class CorralApp(LookApp):
    TITLE = "corral"
    BRAND = Brand("corral", "Ω", accent="#c9813d", accent_light="#84491a")
    CSS = """
    #filter { display: none; }
    #filter.visible { display: block; }
    #main { height: 1fr; }
    #projects { width: 3fr; }
    #details { width: 2fr; }
    #details-text { height: auto; }
    #log { height: 10; }
    .-short #log { height: 5; }  /* DEC-52 */
    #error { display: none; background: $error; color: $text; padding: 0 1; }
    #error.visible { display: block; }
    #picker { height: 12; max-height: 100%; }
    #picker OptionList { width: 1fr; height: 100%; }
    #agents, #commands { height: auto; max-height: 100%; }
    .form EditorFoot > .row { margin-top: 0; }  /* right below the error line */
    """

    BINDINGS = [
        # The label is for the keys bar, the tooltip for the ? panel (catkit_py.tui).
        # The list has its own enter (row_selected); this one is for the keys bar
        # and the panel.
        Binding(
            "enter",
            "open",
            "Open",
            key_display="enter",
            tooltip="Build the project's workspace, and stay in corral",
        ),
        Binding("o", "go_to", "Go", tooltip="Switch to the project's open workspace"),
        Binding(
            "a",
            "add_agent",
            "Add agent",
            tooltip="Add an agent tab, with a favorite command if you like",
        ),
        Binding(
            "c",
            "add_command",
            "Command",
            tooltip="Send a favorite command to a new agent tab",
        ),
        Binding("u", "utility", "Utility", tooltip="Build the workspace with only the utility tab"),
        Binding("s", "stop", "Stop", tooltip="Stop running agents: pick which"),
        Binding("x", "close_ws", "Close WS", tooltip="Close the project's workspace; asks first"),
        # These two run only inside herdr (DEC-35, DEC-60; check_action).
        Binding(
            "X",
            "close_inactive",
            "Close inactive",
            tooltip="Close the workspaces with no agent session, but the selected one; asks first",
        ),
        Binding(
            "T",
            "teardown",
            "Teardown",
            tooltip="Stop every agent, close every workspace, and open a new Control Center; "
            "asks first",
        ),
        Binding("r", "reveal", "Reveal", tooltip="Open the folder in the file manager"),
        Binding(
            "f", "favorite", "Favorite", tooltip="Add the project to the favorites, or take it off"
        ),
        Binding(
            "K,shift+up", "move_favorite(-1)", "Move up", tooltip="Move a favorite up", group=MOVE
        ),
        Binding(
            "J,shift+down",
            "move_favorite(1)",
            "Move down",
            tooltip="Move a favorite down",
            group=MOVE,
        ),
        # priority: acted on before the next key is handed to what has the focus
        Binding(
            "slash",
            "filter",
            "Filter",
            tooltip="Filter the list by path; enter or ↓ goes to it",
            priority=True,
        ),
        Binding(
            "ctrl+d",
            "scroll_details(1)",
            "Details down",
            tooltip="Scroll the details down",
            group=DETAILS,
        ),
        Binding(
            "ctrl+u",
            "scroll_details(-1)",
            "Details up",
            tooltip="Scroll the details up",
            group=DETAILS,
        ),
        Binding("g", "rescan", "Refresh", tooltip="Refresh the projects and their workspaces"),
        Binding(
            "U",
            "upgrades",
            "Upgrades",
            tooltip="corral's, Claude Code's, Codex's and Antigravity CLI's versions, and "
            "upgrading them; ↑ in the header names a newer corral",
        ),
        Binding("question_mark", "keys", "Keys", tooltip="Show this list"),
        Binding("comma", "settings", "Settings", tooltip="Change corral's settings"),
        Binding("escape", "clear_filter", "Clear filter", tooltip="Clear the filter"),
        # Not "quit", which Textual's own ctrl+q runs, on every screen (DEC-46).
        Binding("q", "quit_here", "Quit", tooltip="Quit corral; ctrl+q does on any screen"),
    ]

    def __init__(
        self,
        cfg: Config,
        herdr: Herdr | None = None,
        *,
        config_path: Path | None = None,
        root_override: str | None = None,
        look: bool = True,
        tui_command: str = "corral",
    ) -> None:
        super().__init__(look_theme=cfg.tui_theme)
        self.cfg = cfg
        self.tui_command = tui_command  # what a new Control Center runs (DEC-60)
        self.look = look  # whether to look_around at start
        self.herdr = herdr or Herdr()
        # Settings are written here; root_override (--root, $CORRAL_ROOT, or
        # `corral tui DIR`) beats the file's root for this session.
        self.config_path = config_path or cfg.path or config.config_path()
        self.root_override = root_override
        self.scan_tree = Tree(cfg.root, {}, [])  # every project found
        self.ptree = self.scan_tree  # those listed (DEC-44)
        self.favs: list[str] = []  # the favorites shown, in the list's order (DEC-32)
        self.state: dict[str, NodeState] = {}
        self.expanded: set[str] = set()
        self.auto_expanded: set[str] = set()  # unfolded once for an open workspace
        self.busy: set[str] = set()
        self.asking = False  # a close question is being prepared or is on screen
        self.held: list[Notification] = []  # messages waiting for a question's answer
        self.filter_text = ""
        self.detailed = ""  # the project whose details show
        self.self_ws = ops.self_workspace()
        # What Control Center may be labelled with: the settings of this session.
        self.centers: list[ControlCenter] = [cfg.control_center]
        self.center_lock = asyncio.Lock()  # a refresh of the open one
        self.inactive: set[str] = set()  # the workspaces without an open agent session
        self.scanned = False
        self.save_lock = asyncio.Lock()  # a favorite or the theme, or a rescan reading the list
        # The plugin look at start (DEC-33): "" until it starts, then
        # looking, waiting (to ask, behind another screen), asking, done.
        self.plugin_look_state = ""
        self.herdr_look_state = ""  # the same for the connection to herdr (DEC-42)
        # A newer corral (DEC-43): this install, once mounted, the release the
        # header shows, those a notification named, and the look under way.
        self.install: releases.Install | None = None
        self.release: str | None = None
        self.announced: set[str] = set()
        self.release_look: subprocess.Popen[bytes] | None = None
        # corral upgrades itself: nothing new starts (DEC-43)
        self.standstill = False
        self.look_cut = False  # the looks ended early for it
        self.threads = Threads()
        self.installs: set[Future] = set()  # installers running in the background

    # layout

    def format_title(self, title: str, sub_title: str) -> Content:
        name, mark, newer = title.partition(MARK)
        shown = Content.assemble(name, mark[:1], (mark[1:] + newer, "bold $status-warn"))
        if not sub_title:
            return shown
        return Content.assemble(shown, (f" {labels.BULLET} ", "dim"), (sub_title, "dim"))

    def compose(self) -> ComposeResult:
        yield FixedHeader()
        yield Static(id="error")
        yield FilterBox(placeholder="filter projects (matches the path)…", id="filter")
        with Horizontal(id="main"):
            yield ProjectTable(id="projects", cursor_type="row", zebra_stripes=True)
            with Details(id="details", classes="divided-left"):
                yield Static(id="details-text")
        yield Log(
            id="log",
            classes="divided-top",
            markup=False,
            highlight=False,
            wrap=True,
            max_lines=2000,
        )
        yield KeysBar(self.main_keys(), self.bar_keys)

    def on_mount(self) -> None:
        asyncio.get_running_loop().set_default_executor(self.threads)
        self.title = f"corral {__version__}"
        self.sub_title = config.tilde(self.cfg.root)
        table = self.query_one("#projects", DataTable)
        table.add_column(" ", key="dot", width=1)
        table.add_column("Project", key="project")
        table.add_column("WS", key="ws")
        table.add_column("Agents", key="agents")
        table.add_column("Branch", key="branch")
        table.focus()
        details = self.query_one(Details)
        self.watch(details, "show_vertical_scrollbar", self.refresh_bindings, init=False)
        self.action_rescan()
        self.refresh_timer = self.set_interval(self.cfg.refresh_seconds, self.action_refresh)
        self.set_interval(RESCAN_SECONDS, self.action_rescan)
        if not self.cfg.root.is_dir():
            self.notify(
                f"{config.tilde(self.cfg.root)} doesn't exist -- choose your project root",
                severity="warning",
                timeout=10,
                markup=False,
            )
            self.action_settings()
        elif not self.cfg.path:
            self.notify("No settings file yet -- press , to set corral up", timeout=10)
        if self.look:
            self.look_around()
            self.install = releases.detect()
            self.look_for_release()
            self.set_interval(RELEASE_SECONDS, self.look_for_release)
        if self.cfg.utility.enabled and (gone := tools.missing(self.cfg)):
            names = " and ".join(f"{t.name} ({t.summary})" for t in gone)
            verb = "isn't" if len(gone) == 1 else "aren't"
            self.notify(
                f"{names} {verb} installed, so the utility tab opens a plain shell "
                "instead. To install, press , and open the Utility tab.",
                timeout=12,
            )

    # App bindings apply on every screen, so without this, `x` pressed in a
    # dialog or in Settings would act on the project list behind it.
    MAIN_SCREEN_ACTIONS = frozenset(
        {"open", "go_to", "add_agent", "add_command", "utility", "stop", "close_ws",
         "close_inactive", "teardown", "reveal", "favorite", "move_favorite", "filter", "rescan",
         "clear_filter", "upgrades", "keys", "settings", "quit_here", "scroll_details"}
    )  # fmt: skip

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        # False: disabled. What the keys bar shows is bar_keys' business.
        if action in self.MAIN_SCREEN_ACTIONS and len(self.screen_stack) > 1:
            return False
        if action == "command_palette" and self.standstill:
            return False
        if action == "filter":  # in the filter, / is a letter
            return not self.typing()
        if action == "move_favorite":
            with contextlib.suppress(NoMatches):  # before the list is mounted
                return self.current_rel() in self.favs
            return False
        if action in ("close_inactive", "teardown"):
            return bool(self.self_ws)
        return True

    # keys

    def main_keys(self) -> list[Binding]:
        """The main screen's bindings, one per key."""
        palette = Binding(
            self.COMMAND_PALETTE_BINDING,
            "command_palette",
            tooltip="Command palette: themes, screenshots and more",
        )
        return list(Binding.make_bindings([*ProjectTable.BINDINGS, *CorralApp.BINDINGS, palette]))

    def bar_keys(self) -> BarKeys:
        """What the keys bar shows: at its ends always the same keys, but for Go,
        which takes the place of Open on a project whose workspace is open. Between
        them, the actions that would do something on the selected row or in the
        current state, the first ones kept when the bar is short of room. While the
        filter has the focus, its keys only. It disables nothing."""
        out: list[str] = []
        try:
            p = self.current()
            filtering = self.query_one("#filter", Input).has_class("visible")
        except NoMatches:  # before the list is mounted
            return BarKeys()
        s = self.st(p.rel) if p else NodeState()
        if filtering:
            out.append("clear_filter")
        if any(a.running and a.pane_id for a in s.agents):
            out.append("stop")
        if s.ws and s.ws.id != self.self_ws:  # its own workspace it won't close
            out.append("close_ws")
        if p and p.rel in self.favs:
            out.append(MOVE_UP)  # and down: they are a group
        if p and self.shown_children(p.rel) and not self.filter_text:
            out.append("toggle_fold")
        if self.query_one(Details).show_vertical_scrollbar:
            out.append(DETAILS_DOWN)
        if self.self_ws and any(w != self.self_ws for w in self.inactive):
            out.append("close_inactive")
        if p and self.cfg.favorite_commands:  # late: it takes no other key's room
            out.append("add_command")
        if self.release:
            out.append("upgrades")
        return BarKeys(
            left=("go_to" if s.ws else "open", "add_agent"),
            useful=out,
            right=RIGHT,
            only=self.filter_keys(),
        )

    def filter_keys(self) -> list[Binding]:
        """What the keys bar shows instead while the filter has the focus,
        where the other keys only type; none when it hasn't."""
        with contextlib.suppress(NoMatches):  # before the box is mounted
            box = self.query_one("#filter", FilterBox)
            if box.screen.focused is box:
                keys = [*Binding.make_bindings(FilterBox.BINDINGS), *self.main_keys()]
                return [b for b in keys if b.action in ("clear_filter", "submit") and b.show]
        return []

    def action_keys(self) -> None:
        self.push_screen(KeysPanel(self.main_keys(), GROUPS, {"Mouse": MOUSE}))

    # what corral offers at every start, in the background: one question at most

    @work(exclusive=True, group="looks")
    async def look_around(self) -> None:
        """Look at corral's plugin in the harnesses, then, unless that asked
        something, at the connection to herdr; each unless it is turned off."""
        asked = False
        if self.cfg.plugin_install:
            self.plugin_look_state = "looking"
            try:
                asked = await self._plugin_look()
            finally:
                self.plugin_look_state = "done"
        if self.standstill:
            self.look_cut = True
            return
        if self.cfg.herdr_offer and not asked:
            self.herdr_look_state = "looking"
            try:
                await self._herdr_look()
            finally:
                self.herdr_look_state = "done"

    def typing(self) -> bool:
        """Whether the filter has the focus: a key meant for it would answer a
        question that opens."""
        with contextlib.suppress(NoMatches):
            box = self.query_one("#filter", FilterBox)
            return box.screen.focused is box
        return False

    async def may_ask(self, wanted: Callable[[], bool]) -> bool:
        """Wait until a question can open by itself: nothing else is on top
        (the settings a missing root opens) and nobody types. False when it
        isn't `wanted` any more, turned off in the settings meanwhile, or
        corral is about to upgrade itself; that asks again if it fails."""
        while wanted():
            if self.standstill:
                self.look_cut = True
                return False
            if len(self.screen_stack) == 1 and not self.asking and not self.typing():
                return True
            await asyncio.sleep(0.1)
        return False

    async def _plugin_look(self) -> bool:
        """Update a stale plugin, or move one from GitHub, with a notification,
        say what couldn't be read, and offer the plugin to the harnesses that lack it (DEC-33 "What
        the automatic path does"). Returns whether it asked."""
        try:
            decisions = await asyncio.to_thread(plugin.decide)
        except (plugin.PluginError, ConfigError) as e:
            title = "Couldn't look at corral's plugin"
            self.notify(str(e), title=title, severity="warning", markup=False)
            return False
        for d in decisions:
            if d.action == plugin.UNREADABLE:
                self.notify(
                    d.status.error,
                    title=f"Couldn't read {d.title}'s plugins",
                    severity="warning",
                    markup=False,
                )
            elif d.action in (plugin.REFRESH, plugin.MOVE):
                r = await asyncio.to_thread(plugin.refresh, d)
                if r is None:
                    continue  # done meanwhile
                if r.ok and d.action == plugin.MOVE and d.status.source:
                    self.notify(
                        f"corral's plugin in {d.title} came from {d.status.source}; it now "
                        f"comes with corral ({r.after})",
                        markup=False,
                    )
                elif r.ok:
                    self.notify(f"Updated corral's plugin in {d.title} to {r.after}", markup=False)
                else:
                    self.notify(
                        r.error.splitlines()[0] if r.error else r.action,
                        title=f"Couldn't update corral's plugin in {d.title}",
                        severity="error",
                        markup=False,
                    )
        offered = [d for d in decisions if d.action == plugin.OFFER]
        if not offered:
            return False
        self.plugin_look_state = "waiting"
        if not await self.may_ask(lambda: self.cfg.plugin_install):
            return False
        self.plugin_look_state = "asking"
        # Not push_screen_wait, as in ask_to_close: a dialog could open first.
        offer = PluginOffer([d.title for d in offered], __version__)
        answer = await asyncio.shield(self.push_screen(offer, wait_for_dismiss=True))
        if answer == "install":
            results = await asyncio.to_thread(plugin.install_offered, offered)
            for d, r in zip(offered, results, strict=True):
                if r.ok:
                    self.notify(f"Installed corral's plugin in {d.title} ({r.after})", markup=False)
                else:
                    self.notify(
                        r.error.splitlines()[0] if r.error else r.action,
                        title=f"Couldn't install corral's plugin in {d.title}",
                        severity="error",
                        markup=False,
                    )
        elif answer == "never":
            try:
                await asyncio.to_thread(plugin.stop_offering, self.config_path)
            except ConfigError as e:
                self.notify(str(e), title="Not saved", severity="error", markup=False)
                return True
            self.cfg.plugin_install = False
            self.notify(
                "corral won't offer its plugin again; turn it back on in Settings (Harnesses)",
                markup=False,
            )
        return True

    async def _herdr_look(self) -> None:
        """Offer to connect herdr, and keep a connection up to date (DEC-42)."""

        def failed(title: str, error: object) -> None:
            self.notify(str(error), title=title, severity="error", markup=False)

        look = await asyncio.to_thread(ops.herdr_look, self.herdr, self.config_path)
        if look.error:
            failed("Couldn't look at the connection to herdr", look.error)
        if look.refresh:
            try:
                if await asyncio.to_thread(ops.herdr_refresh, self.herdr, self.config_path):
                    self.notify(f"Updated corral's herdr plugin to {__version__}", markup=False)
            except (HerdrError, EditError, ConfigError, OSError) as e:
                failed("Couldn't update corral's herdr plugin", e)
        if not (look.offer or look.update):
            if look.outdated:
                self.notify(
                    f"corral: {ops.outdated_note(look)}",
                    severity="warning",
                    timeout=12,
                    markup=False,
                )
            return
        answer = "later"

        async def ask(change: list[str]) -> bool:
            nonlocal answer
            self.herdr_look_state = "waiting"
            if await self.may_ask(lambda: self.cfg.herdr_offer):
                self.herdr_look_state = "asking"
                # Not push_screen_wait, as in ask_to_close: a dialog could open first.
                offer = HerdrOffer(change, look.update)
                answer = await asyncio.shield(self.push_screen(offer, wait_for_dismiss=True))
            return answer == "install"

        def install(confirm: ops.Confirm, report: ops.Report) -> ops.HerdrChange:
            return ops.herdr_install(
                self.herdr,
                self.config_path,
                confirm=confirm,
                offered=True,
                update=look.update,
                report=report,
            )

        # Waited for first, so that the change shown is of the file as it then is.
        self.herdr_look_state = "waiting"
        if not await self.may_ask(lambda: self.cfg.herdr_offer):
            return
        await change_herdr(self, install, ask)
        if answer == "never":
            try:
                await asyncio.to_thread(ops.stop_offering_herdr, self.config_path)
            except ConfigError as e:
                failed("Not saved", e)
                return
            self.cfg.herdr_offer = False
            self.notify(
                "corral won't ask about herdr again; turn it back on in Settings (Agents)",
                markup=False,
            )

    # corral's own releases (DEC-43)

    def look_for_release(self) -> None:
        """Start the day's look when it is due, and show what is known: from an
        earlier look, this one once it is done, or another corral's. The look is
        a process of its own, so neither the list nor quitting waits for it."""
        if self.install is None:
            return
        if self.release_look is not None and self.release_look.poll() is not None:
            self.release_look = None  # it ended
        if self.cfg.upgrade_check and self.release_look is None and not self.standstill:
            self.release_look = releases.notices().look_if_due(self.install)
        self.show_release()

    def show_release(self) -> None:
        """Mark a newer release in the header while there is one, and name it in a
        notification the first time."""
        on = self.install is not None and self.cfg.upgrade_check
        found = releases.notices().news(self.install) if on and self.install else None
        if found != self.release:
            self.release = found
            self.title = f"corral {__version__}" + (f"{MARK}{found}: press U" if found else "")
            self.refresh_bindings()
        if found and found not in self.announced:
            self.announced.add(found)
            self.notify(
                f"corral {found} is out (this is {__version__}) -- press U to upgrade",
                timeout=10,
                markup=False,
            )

    # messages and questions: a message shown over a question could hide what
    # it asks, so messages wait until it is answered; none is dropped

    def question_open(self) -> bool:
        return any(isinstance(s, Question) for s in self.screen_stack)

    def on_notify(self, event: Notify) -> None:
        if self.question_open():
            event.prevent_default()  # stops App's own handler, which shows it
            self.held.append(event.notification)

    def hold_messages(self) -> None:
        """Take the messages on screen away until the question is answered;
        each then gets the time it had left."""
        self.held += [replace(n, timeout=n.time_left) for n in self._notifications]
        self.clear_notifications()

    def release_messages(self) -> None:
        if self.question_open():
            return
        held, self.held = self.held, []
        for n in held:
            self.notify(
                n.message,
                title=n.title,
                severity=n.severity,
                timeout=n.timeout,
                markup=n.markup,
            )

    # the theme (DEC-62)

    def search_themes(self) -> None:
        """The palette's list of themes, unless corral began to upgrade itself
        after *Theme* was chosen: a pick would be saved under the installer."""
        if not self.standstill:
            super().search_themes()

    def look_theme_picked(self, theme: str) -> None:
        self.save_theme(theme)

    @work(group="theme")
    async def save_theme(self, theme: str) -> str:
        """Save a picked theme at once, off the event loop. When that fails, the
        theme stays on for this session. Returns why it failed, or ""."""
        async with self.save_lock:  # in the order of the picks
            try:
                await asyncio.to_thread(
                    ops.set_setting, self.herdr, "tui.theme", theme, self.config_path
                )
            except (ConfigError, OSError) as e:
                self.notify(str(e), title="Theme not saved", severity="error", markup=False)
                return f"Theme not saved: {e}"
            self.cfg.tui_theme = theme
        return ""

    # upgrades

    def action_upgrades(self) -> None:
        self.push_screen(UpgradeScreen(self.cfg))

    # corral's own upgrade: its files change under it, so it starts nothing new,
    # and what it is doing ends first (DEC-43)

    def stand_still(self) -> None:
        """Start nothing more. The timers go on, and do nothing."""
        self.standstill = True

    async def caught_up(self) -> None:
        """Wait until what is queued for the app, as the palette queues the
        command that was chosen, has begun, so that `unfinished` knows of it."""
        begun = asyncio.Event()
        self.call_later(begun.set)
        await begun.wait()

    def unfinished(self) -> list[str]:
        """What the app is still doing, but for the worker that asks, in words;
        what it has started since `stand_still` too, so ask until there is none."""
        me = get_current_worker()
        out = [f"working on {rel}" for rel in sorted(self.busy - {INACTIVE, TEARDOWN, CENTER})]
        if CENTER in self.busy:
            out.append("refreshing Control Center")
        if self.busy & {INACTIVE, TEARDOWN}:
            out.append("closing workspaces")
        groups = {w.group for w in self.workers if w is not me and not w.is_finished}
        out += [what for group, what in DOING.items() if group in groups]
        if not out and groups:
            out.append("refreshing the project list")
        elif not out and self.threads.running:
            out.append("finishing what was started before")
        return out

    def go_on(self) -> None:
        """As before `stand_still`: the upgrade didn't happen."""
        self.standstill = False
        self.action_rescan()
        if self.look_cut:
            self.look_cut = False
            self.look_around()

    # quitting (DEC-46)

    async def run_installer(self, run: Callable[[], T]) -> T:
        """Run an installer in a thread. corral doesn't quit before it ends, even
        when the screen that started it, and so the caller, is gone."""
        call = self.threads.submit(run)
        self.installs.add(call)
        call.add_done_callback(self.installs.discard)
        return await asyncio.wrap_future(call)

    def still_installing(self) -> bool:
        """Whether an installer runs in the background, saying so if it does: two
        at once could change the same install."""
        if self.installs:
            self.notify(ONE_AT_A_TIME, severity="warning")
        return bool(self.installs)

    def cant_quit(self) -> str:
        """Why corral can't quit now; "" when it can."""
        for s in self.screen_stack:
            if isinstance(s, Standstill):
                return s.cant_quit()
        return STILL_UPGRADING if self.installs else ""

    async def action_quit(self) -> None:
        """Quit from any screen, asking first when that would lose edited
        settings, but never while something is being upgraded."""
        if why := self.cant_quit():
            self.notify(why, severity="warning")
        elif any(isinstance(s, QuitQuestion) for s in self.screen_stack):
            return  # the key again: it is being asked
        elif any(isinstance(s, SettingsScreen) and s.unsaved() for s in self.screen_stack):
            self.push_screen(QuitQuestion(), self.quit_unsaved)
        else:
            self.quit_once_saved()

    def quit_unsaved(self, yes: bool | None) -> None:
        """Quit without saving, unless an installer began while that was asked."""
        if yes and (why := self.cant_quit()):
            self.notify(why, severity="warning")
        elif yes:
            self.quit_once_saved()

    @work(group="quit")
    async def quit_once_saved(self) -> None:
        """Quit when the favorites and themes chosen so far are saved: they are
        saved one at a time, and quitting would drop those still waiting (#324).
        One that fails now is said in the terminal, as the screen is gone."""
        me = get_current_worker()
        if any(w.group == "quit" and w is not me and not w.is_finished for w in self.workers):
            return  # the key again: a new worker in its place would cancel the saves
        failed: list[str] = []
        await self.caught_up()  # a theme just chosen in the palette
        while saves := [w for w in self.workers if w.group in SAVES and not w.is_finished]:
            self.notify("corral quits once your last changes are saved")
            failed += filter(None, await asyncio.gather(*(w.wait() for w in saves)))
        if why := self.cant_quit():  # an upgrade began meanwhile
            self.notify(why, severity="warning")
        else:
            self.exit(message=Text("\n".join(failed)) if failed else None)

    def action_help_quit(self) -> None:
        self.notify("Press ctrl+q to quit corral", title="Do you want to quit?")

    def on_key(self, event: Key) -> None:
        # The app's ctrl+c, like all its keys without priority, stops at a dialog.
        if event.key == "ctrl+c" and self.screen.is_modal:
            self.action_help_quit()

    async def action_quit_here(self) -> None:
        await self.action_quit()

    # settings

    def action_settings(self) -> None:
        if isinstance(self.screen, SettingsScreen):
            return
        try:
            kinds = self.herdr.agent_kinds()
        except (HerdrError, OSError):
            kinds = []
        try:
            screen = SettingsScreen(self.config_path, kinds, self.root_override)
        except ConfigError as e:
            self.notify(
                str(e), title="Can't read the settings file", severity="error", markup=False
            )
            return

        def closed(saved: Config | None) -> None:
            known = tuple(self.centers)
            self.apply_settings(saved)
            if saved and screen.control_saved and self.self_ws:
                known = (*known, screen.baseline.control_center)
                self.refresh_control_center(screen.baseline, saved, known)

        self.push_screen(screen, closed)

    def apply_settings(self, saved: Config | None) -> None:
        """Use settings the settings screen just saved: re-scan the (maybe
        new) root and restart the refresh timer at its (maybe new) interval."""
        if saved is None:
            return
        if self.root_override:
            saved.root = self.cfg.root  # the override, as this session started with it
        self.cfg = saved
        self.centers.append(saved.control_center)
        self.sub_title = config.tilde(saved.root)
        self.scan_tree = self.ptree = Tree(saved.root, {}, [])
        self.favs = []
        self.state = {}
        self.expanded.clear()
        self.auto_expanded.clear()
        self.scanned = False
        self.refresh_timer.stop()
        self.refresh_timer = self.set_interval(saved.refresh_seconds, self.action_refresh)
        self.render_table()
        self.action_rescan()
        self.sync_herdr()
        self.show_release()
        self.notify(f"Saved to {config.tilde(self.config_path)}", markup=False)

    @work(group="ops")
    async def refresh_control_center(
        self, before: Config, saved: Config, known: tuple[ControlCenter, ...]
    ) -> None:
        """Bring the open Control Center in line with the settings saved over
        `before` (DEC-31). One at a time: two at once would each open the same
        tab. Then herdr's sidebar again, which knows it by its label."""
        async with self.center_lock:
            if self.closing_many():
                return
            self.busy.add(CENTER)
            await self._operate(
                CENTER,
                "refresh Control Center",
                ops.refresh_control_center,
                before,
                saved,
                known,
                ws=self.self_ws,
            )
        self.sync_herdr()

    @work(group="herdr")
    async def sync_herdr(self) -> None:
        """Show the saved settings in herdr's sidebar too, if corral is
        connected to it (DEC-42)."""
        try:
            await asyncio.to_thread(ops.herdr_sync, self.herdr, self.config_path)
        except (HerdrError, CrewError, ConfigError) as e:
            # With no herdr running, nothing is wrong: the plugin syncs when it starts.
            if isinstance(e, HerdrError) and not await asyncio.to_thread(self.herdr.available):
                return
            self.notify(
                str(e), title="Couldn't update herdr's sidebar", severity="warning", markup=False
            )

    # data

    def node(self, rel: str) -> Project:
        return self.ptree.nodes[rel]

    def st(self, rel: str) -> NodeState:
        return self.state.get(rel) or NodeState()

    def list_projects(self) -> None:
        """Take the listed projects from the scan again: which worktrees are
        listed depends on the open workspaces and the favorites (DEC-44)."""
        self.ptree = projects.visible(self.scan_tree, {*self.state, *self.favs})

    @work(exclusive=True, group="scan")
    async def action_rescan(self) -> None:
        if self.standstill:
            return
        tree = await asyncio.to_thread(projects.scan, self.cfg)
        # Pick up favorites changed elsewhere (`corral favorite`, an editor):
        # only that key, so the session's root override stays (DEC-5). Under
        # the lock, so a list read before a favorites key saves can't be shown
        # after it (#106).
        async with self.save_lock:
            with contextlib.suppress(ConfigError):  # a file that won't load: keep ours
                file_cfg = await asyncio.to_thread(config.load_file, self.config_path)
                if file_cfg.path:  # and no file at all, too
                    self.cfg.favorites = file_cfg.favorites
            self.favs = await asyncio.to_thread(ops.favorite_projects, self.cfg, tree)
            self.scan_tree = tree
            self.list_projects()
        self.scanned = True
        await self._refresh_herdr()

    @work(exclusive=True, group="refresh")
    async def action_refresh(self) -> None:
        if self.scanned and not self.standstill:
            await self._refresh_herdr()

    async def _refresh_herdr(self) -> None:
        try:
            snap = await asyncio.to_thread(self.herdr.snapshot)
            error = ""
        except HerdrError as e:
            snap, error = None, f"herdr not reachable -- start herdr ({e.message})"
        state: dict[str, NodeState] = {}
        inactive = {w.id for w in snap.workspaces} if snap else set()
        inactive -= {a.workspace_id for a in snap.agents if a.status != "exited"} if snap else set()
        if inactive != self.inactive:
            self.inactive = inactive
            self.refresh_bindings()
        if snap:
            # The tree as it is now: a rescan may have replaced it, without a
            # project that is gone, while herdr was answering (#238).
            for rel, ws in projects.match_workspaces(self.scan_tree, snap).items():
                state[rel] = NodeState(ws, projects.agent_tabs(snap, ws.id, self.cfg))
        self.state = state
        self.list_projects()
        # Unfold down to each open workspace -- once, so a manual fold sticks.
        for rel in state:
            for a in self.shown_ancestors(rel):
                if a not in self.auto_expanded:
                    self.auto_expanded.add(a)
                    self.expanded.add(a)
        with contextlib.suppress(NoMatches):  # the app quit while herdr was answering
            banner = self.query_one("#error", Static)
            banner.update(Text(error))
            banner.set_class(bool(error), "visible")
            self.render_table()

    # tree

    # Favorites (DEC-32) have a section of their own above the normal list:
    # each is a row there and leaves its usual place, so a project is shown
    # once. The helpers below see the tree as shown: a favorite's subtree
    # hangs under it, not under its parent.

    def shown_children(self, rel: str) -> list[str]:
        return [c for c in self.node(rel).children if c not in self.favs]

    def shown_parent(self, rel: str) -> str:
        return "" if rel in self.favs else self.node(rel).parent

    def shown_ancestors(self, rel: str) -> list[str]:
        """The rows above `rel` in its tree, nearest first, up to its top row."""
        out, a = [], self.shown_parent(rel)
        while a:
            out.append(a)
            a = self.shown_parent(a)
        return out

    def shown_descendants(self, rel: str) -> list[str]:
        out, stack = [], self.shown_children(rel)
        while stack:
            c = stack.pop()
            out.append(c)
            stack.extend(self.shown_children(c))
        return out

    def subtree_open(self, rel: str) -> int:
        own = 1 if self.st(rel).ws else 0
        return own + sum(self.subtree_open(c) for c in self.shown_children(rel))

    def below(self, p: Project) -> str:
        """What a folded node holds: its repos, or with none (plain nested
        folders, DEC-24) its folders; a favorite inside counts in its own row."""
        kids = self.shown_descendants(p.rel)
        if repos := sum(1 for c in kids if self.node(c).is_repo):
            return f"{repos} repo{'s' if repos != 1 else ''}"
        return f"{len(kids)} folder{'s' if len(kids) != 1 else ''}"

    def visible_set(self) -> set[str] | None:
        """With a filter: matches, the rows above them and their subtrees."""
        needle = self.filter_text.lower()
        if not needle:
            return None
        keep: set[str] = set()
        for rel in self.ptree.nodes:
            if needle in rel.lower():
                keep.add(rel)
                keep.update(self.shown_ancestors(rel))
                keep.update(self.shown_descendants(rel))
        return keep

    def rows(self) -> list[tuple[Project, str]]:
        keep = self.visible_set()
        favs = [f for f in self.favs if keep is None or f in keep]
        tops = [t for t in self.ptree.tops if t not in self.favs and (keep is None or t in keep)]
        # ~ first, then projects with open workspaces; favorites keep their order
        tops.sort(key=lambda t: (not self.node(t).is_home, not self.subtree_open(t), t.lower()))
        out: list[tuple[Project, str]] = []

        def walk(rel: str, guides: str, last: bool, top: bool) -> None:
            prefix = "" if top else guides + ("└─ " if last else "├─ ")
            out.append((self.node(rel), prefix))
            if keep is None and rel not in self.expanded:
                return
            kids = [c for c in self.shown_children(rel) if keep is None or c in keep]
            below = "" if top else guides + ("   " if last else "│  ")
            for i, c in enumerate(kids):
                walk(c, below, i == len(kids) - 1, False)

        for t in favs + tops:
            walk(t, "", True, True)
        return out

    def render_table(self) -> None:
        table = self.query_one("#projects", DataTable)
        current = self.current_rel()
        table.clear()
        filtering = bool(self.filter_text)
        for p, prefix in self.rows():
            s = self.st(p.rel)
            if p.rel in self.busy:
                dot = status("busy")
            elif s.ws:
                dot = agent_status(s.ws.agent_status or "unknown")
            else:
                dot = status("muted")

            fav = p.rel in self.favs
            # with favorites, a gutter for their star; without, the list as before
            # (styled on its own: a base style would colour the whole cell, #153)
            name = Text()
            if self.favs:
                name.append("★ " if fav else "  ", style=STYLES["warn"])
            name.append(prefix, style="dim")
            has_kids = bool(self.shown_children(p.rel))
            folded = has_kids and not (filtering or p.rel in self.expanded)
            if has_kids:
                marker = Style(dim=True, meta={FOLD: True})
                name.append("▸ " if folded else "▾ ", style=marker)
            elif not prefix:
                name.append("  ")
            style = "bold" if s.ws else ("" if p.is_repo else "italic")
            # a favorite goes by its full label: it may be nested (DEC-32)
            label = p.rel if fav else p.name
            name.append(label + ("" if p.is_repo or p.is_home else "/"), style=style)
            if folded:
                name.append(f" · {self.below(p)}", style="dim")
                n_open = self.subtree_open(p.rel) - (1 if s.ws else 0)
                if n_open:
                    name.append(f" · {n_open} open")

            agents = Text()
            # only what runs: a tab whose agent exited is listed in the details
            for i, a in enumerate(a for a in s.agents if a.running):
                if i:
                    agents.append("  ")
                agents.append_text(agent_status(a.status))
                agents.append(" " + labels.short(a.label))
            branch = p.branch
            if len(branch) > BRANCH_WIDTH:
                branch = branch[: BRANCH_WIDTH - 1] + "…"
            table.add_row(
                dot,
                name,
                Text(s.ws.id if s.ws else "", style="dim"),
                agents,
                Text(branch, style="dim"),
                key=p.rel,
            )
        if current and current in table.rows:
            table.move_cursor(row=table.get_row_index(current))
        self.update_details()
        self.refresh_bindings()

    def current_rel(self) -> str | None:
        table = self.query_one("#projects", DataTable)
        if table.row_count == 0:
            return None
        try:
            return table.coordinate_to_cell_key(Coordinate(table.cursor_row, 0)).row_key.value
        except Exception:
            return None

    def current(self) -> Project | None:
        rel = self.current_rel()
        return self.ptree.nodes.get(rel) if rel else None

    def move_to(self, rel: str) -> None:
        table = self.query_one("#projects", DataTable)
        if rel in table.rows:
            table.move_cursor(row=table.get_row_index(rel))

    def expand_current(self) -> None:
        p = self.current()
        kids = self.shown_children(p.rel) if p else []
        if not p or not kids:
            return
        if self.filter_text or p.rel in self.expanded:
            self.move_to(kids[0])
        else:
            self.expanded.add(p.rel)
            self.render_table()

    def collapse_current(self) -> None:
        p = self.current()
        if not p:
            return
        if self.shown_children(p.rel) and p.rel in self.expanded and not self.filter_text:
            self.expanded.discard(p.rel)
            self.render_table()
        elif parent := self.shown_parent(p.rel):
            self.move_to(parent)

    def toggle_current(self) -> None:
        p = self.current()
        if not p or not self.shown_children(p.rel) or self.filter_text:
            return
        self.expanded.symmetric_difference_update({p.rel})
        self.render_table()

    # details

    @on(DataTable.RowHighlighted, "#projects")
    def row_highlighted(self) -> None:
        self.update_details()
        # The keys bar follows the row. The table can still post this
        # while the app shuts down, when there is no screen left to refresh.
        if self.screen_stack:
            self.refresh_bindings()

    @on(DataTable.RowSelected, "#projects")
    def row_selected(self) -> None:
        self.action_open()

    @work(exclusive=True, group="details")
    async def update_details(self) -> None:
        if self.standstill:
            return
        with contextlib.suppress(NoMatches):  # the app is tearing down its widgets
            await self._update_details()

    async def _update_details(self) -> None:
        details = self.query_one("#details-text", Static)
        p = self.current()
        if (rel := p.rel if p else "") != self.detailed:  # a refresh keeps the place
            self.detailed = rel
            self.query_one(Details).scroll_home(animate=False)
        if not p:
            msg = (
                "no match"
                if self.filter_text
                else ("scanning…" if not self.scanned else "no projects")
            )
            details.update(Text(msg, style="dim"))
            return
        s = self.st(p.rel)
        home = str(Path.home())
        t = Text()
        t.append(f"{p.rel}\n", style="bold")
        t.append(f"{str(p.path).replace(home, '~', 1)}\n\n", style="dim")
        t.append("kind     ")
        if p.is_home:
            t.append("home directory\n")
        elif p.is_repo:
            parent = self.ptree.nodes.get(p.parent)
            nested = f", nested in the {parent.name} repo" if parent and parent.is_repo else ""
            t.append(f"git repo{nested}\n")
        else:
            t.append("folder (not a repo)\n", style="dim")
        if self.shown_children(p.rel):
            t.append(f"nested   {self.below(p)} below\n")
        if p.is_repo:
            dirty = await asyncio.to_thread(_git_dirty_count, p.path)
            t.append("branch   ")
            t.append(p.branch or "?")
            if dirty:
                t.append(f"  {dirty} changed", style=STYLES["warn"])
            t.append("\n")
        t.append("\n")
        if s.ws:
            t.append("workspace ")
            t.append(s.ws.id, style="bold")
            t.append(f"  '{s.ws.label}'  {s.ws.tab_count} tabs\n")
            if not s.agents:
                t.append("  no agent tabs\n", style="dim")
            for a in s.agents:
                t.append("  ")
                state = agent_status(a.status)
                t.append_text(state)
                t.append(f" {a.label}  ")
                t.append(a.status, style=state.style)
                if a.name:
                    t.append(f"  {a.name}", style="dim")
                t.append("\n")
        else:
            default = ", ".join(self.cfg.default_agents) or "no agents"
            t.append("no workspace\n", style="dim")
            t.append(
                f"enter builds '{p.rel}' with {default};\na builds it with the agent you pick.\n",
                style="dim",
            )
        details.update(t)

    def action_scroll_details(self, step: int) -> None:
        """Half the pane down (`step` 1) or up (-1)."""
        pane = self.query_one(Details)
        rows = max(1, pane.size.height // 2)
        pane.scroll_relative(y=step * rows, animate=False)

    # filter

    def action_filter(self) -> None:
        box = self.query_one("#filter", Input)
        box.add_class("visible")
        self.refresh_bindings()
        self.screen.set_focus(box)  # now: box.focus() would let the next key go to the list

    @on(Input.Changed, "#filter")
    def filter_changed(self, event: Input.Changed) -> None:
        self.filter_text = event.value.strip()
        self.render_table()

    @on(Input.Submitted, "#filter")
    def filter_submitted(self) -> None:
        """Go to the list; an empty filter closes too."""
        if self.filter_text:
            self.query_one("#projects", DataTable).focus()
        else:
            self.action_clear_filter()

    def action_clear_filter(self) -> None:
        box = self.query_one("#filter", Input)
        box.value = ""
        box.remove_class("visible")
        self.filter_text = ""
        self.render_table()
        self.query_one("#projects", DataTable).focus()

    # running operations

    def log_line(self, line: str, error: bool = False) -> None:
        self.query_one("#log", RichLog).write(Text(line, style=STYLES["error"] if error else ""))

    def _reporter(self):
        def report(line: str, error: bool = False) -> None:
            self.call_from_thread(self.log_line, line, error)

        return report

    def closing_many(self) -> bool:
        """Whether corral is closing many workspaces, saying so if it is: nothing
        may start in one that is about to go (DEC-35, DEC-60)."""
        if TEARDOWN in self.busy:
            self.notify("corral is tearing everything down", severity="warning")
        elif INACTIVE in self.busy:
            self.notify("corral is closing the inactive workspaces", severity="warning")
        return bool(self.busy & {INACTIVE, TEARDOWN})

    def still_working(self, key: str) -> bool:
        """Whether any operation runs, saying so if one does. What closes many
        workspaces never runs beside another: a workspace being built has no
        agent yet, and is in no question asked before."""
        if self.busy:
            self.notify(
                f"corral is still working in herdr -- press {key} again when it is done",
                severity="warning",
            )
        return bool(self.busy)

    def run_op(self, rel: str, title: str, fn, *args, **kwargs) -> None:
        """Run an ops.* function in a worker, unless what closes many workspaces
        is in the way: a dialog may have been open since before it began. The row
        is busy from this call on, not from when the worker starts, so nothing
        can begin between a caller's check and the mark."""
        if self.closing_many():
            return
        self.busy.add(rel)
        self._run_op(rel, title, fn, *args, **kwargs)

    @work(group="ops")
    async def _run_op(self, rel: str, title: str, fn, *args, **kwargs) -> None:
        await self._operate(rel, title, fn, *args, **kwargs)

    async def _operate(self, rel: str, title: str, fn, *args, **kwargs) -> None:
        """Run an ops.* function in a thread; stream its report lines. The log
        ends in "failed" when it raised or its result says any part failed."""
        self.query_one("#log", RichLog).write(Text(f"$ {title}", style="bold"))
        self.render_table()
        ok = True
        try:
            out = await asyncio.to_thread(fn, self.herdr, *args, report=self._reporter(), **kwargs)
            results = out if isinstance(out, list) else [out]
            ok = all(r.ok for r in results)
            if fn is ops.up and out.action == "focused":  # opened since the last refresh
                self.say_open(rel)
            if isinstance(out, ops.FreshResult) and not out.ok:
                self.notify(
                    out.error, title="Teardown not finished", severity="error", markup=False
                )
            if isinstance(out, ops.ControlResult) and not out.ok:
                self.notify(
                    out.error,
                    title="Control Center not fully refreshed",
                    severity="error",
                    markup=False,
                )
            agent = results[-1] if results else None  # add_agent's tab for it is the last
            if isinstance(agent, ops.TabResult) and agent.failed:
                why = agent.prompt_error or agent.error
                title_ = "Command not sent" if agent.prompt_error else "Agent not started"
                self.notify(
                    f"{rel}, {agent.label}: {why}", title=title_, severity="error", markup=False
                )
        except (HerdrError, ConfigError) as e:
            self.log_line(f"  {e}", error=True)
            ok = False
        finally:
            self.busy.discard(rel)
        self.query_one("#log", RichLog).write(outcome(ok))
        self.action_refresh()

    async def plan(self, fn, *args, **kwargs) -> tuple[bool, str]:
        """Run an ops.* function that returns a list as a dry run: whether all
        of it would work, and its report."""
        lines: list[str] = []
        try:
            out = await asyncio.to_thread(
                fn,
                self.herdr,
                *args,
                dry_run=True,
                report=lambda line, error=False: lines.append(line),
                **kwargs,
            )
        except (HerdrError, ConfigError) as e:
            return False, str(e)
        return all(r.ok for r in out), "\n".join(lines)

    def target(self, need_ws: bool = False) -> Project | None:
        p = self.current()
        if not p:
            return None
        if self.closing_many():
            return None
        if p.rel in self.busy:
            self.notify(f"{p.rel}: an operation is still running", severity="warning", markup=False)
            return None
        if need_ws and not self.st(p.rel).ws:
            self.notify(
                f"{p.rel} has no workspace yet -- press enter to build one",
                severity="warning",
                markup=False,
            )
            return None
        return p

    # actions

    def say_open(self, rel: str) -> None:
        self.notify(f"{rel} is already open -- press o to switch to it", markup=False)

    def build(self, no_agent: bool = False) -> None:
        """Build the project's workspace, never leaving corral (DEC-59)."""
        p = self.target()
        if not p:
            return
        if self.st(p.rel).ws:
            self.say_open(p.rel)
            return
        self.run_op(
            p.rel,
            f"up {p.rel} --no-focus" + (" --no-agent" if no_agent else ""),
            ops.up,
            self.cfg,
            p.path,
            label=p.rel,
            no_agent=no_agent,
            focus=False,
        )

    def action_open(self) -> None:
        self.build()

    def action_utility(self) -> None:
        self.build(no_agent=True)

    def action_go_to(self) -> None:
        if (p := self.target(need_ws=True)) and (ws := self.st(p.rel).ws):
            self.run_op(p.rel, f"go to {p.rel}", ops.go_to, ws.id, ws.label, p.path)

    def action_add_agent(self) -> None:
        """Pick a model and effort, then a favorite command, if there are any.
        Escape goes back a step (DEC-53)."""
        p = self.target()
        if not p:
            return

        def picked(spec: str | None) -> None:
            if not spec:
                return
            if not self.cfg.favorite_commands:
                self.start_agent(p, spec)
                return
            title = Content.assemble(
                "First prompt for ", (self.spec_label(spec), "bold"), " in ", (p.rel, "bold")
            )

            def chosen(command: str | None) -> None:
                if command is None:
                    pick(at=spec)
                else:
                    self.start_agent(p, spec, command)

            self.push_screen(CommandPicker(title, self.cfg.favorite_commands, True), chosen)

        def pick(at: str = "") -> None:
            self.push_screen(AgentPicker(self.cfg, p.rel, at=at), picked)

        pick()

    def action_add_command(self) -> None:
        """Pick a favorite command, then the model and effort to run it.
        Escape goes back a step (DEC-53)."""
        p = self.target()
        if not p:
            return
        if not self.cfg.favorite_commands:
            self.notify(
                "No favorite commands -- press , and open the Agents tab to add one",
                severity="warning",
            )
            return

        def chosen(command: str | None) -> None:
            if not command:
                return

            def picked(spec: str | None) -> None:
                if spec:
                    self.start_agent(p, spec, command)
                else:
                    pick(at=command)

            shown = command if len(command) <= 50 else command[:49] + "…"  # one line of it
            title = Content.assemble(
                "New agent tab for ", (p.rel, "bold"), "\nFirst prompt: ", (shown, "bold")
            )
            self.push_screen(AgentPicker(self.cfg, title=title, after=True), picked)

        def pick(at: str = "") -> None:
            title = Content.assemble("Send a command to a new agent in ", (p.rel, "bold"))
            self.push_screen(CommandPicker(title, self.cfg.favorite_commands, False, at), chosen)

        pick()

    def spec_label(self, spec: str) -> str:
        key, effort = ops.parse_spec(spec)
        return labels.tab_label(self.cfg.model(key).display, effort)

    def start_agent(self, p: Project, spec: str, command: str = "") -> None:
        """Always a new tab, suffixed "-2", "-3", ... beside one of the same
        model and effort; the command goes to it alone (DEC-37)."""
        ws = self.st(p.rel).ws
        self.run_op(
            p.rel,
            f"add {spec} to {p.rel}" + (f": {command}" if command else ""),
            ops.add_agent,
            self.cfg,
            p.path,
            spec,
            label=p.rel,
            ws=ws.id if ws else "",
            command=command or None,
        )

    def action_stop(self) -> None:
        p = self.target(need_ws=True)
        if not p:
            return
        s = self.st(p.rel)
        ws = s.ws
        if not ws:
            return
        running = [a for a in s.agents if a.running and a.pane_id]
        if not running:
            self.notify(f"{p.rel}: no running agents", severity="warning", markup=False)
            return

        def picked(panes: list[str] | None) -> None:
            if panes:
                self.run_op(p.rel, f"stop {' '.join(panes)}", ops.stop, self.cfg, panes, ws=ws.id)

        title = Content.assemble("Stop agents in ", (p.rel, "bold"), f" ({ws.id})")
        self.push_screen(StopPicker(title, running), picked)

    @contextlib.contextmanager
    def asking_once(self) -> Generator[bool]:
        """Around preparing and asking a close question: False when one is
        already under way. herdr takes a moment to answer, and the key pressed
        again meanwhile must not ask a second time."""
        if self.asking:
            yield False
            return
        self.asking = True
        try:
            yield True
        finally:
            self.asking = False

    async def ask_to_close(self, what: str, key: str, question: Confirm) -> bool:
        """Ask a close question, unless another dialog or screen has opened
        while it was being prepared: then drop it, and log that. Asked once
        the other one closes, it would be about a key pressed a while ago."""
        if len(self.screen_stack) > 1:
            self.log_line(f"{what}: not asked, another dialog was open -- press {key} to try again")
            return False
        # Not push_screen_wait: it yields before pushing, so a dialog could
        # still open between the check and the question.
        return await asyncio.shield(self.push_screen(question, wait_for_dismiss=True))

    @work(group="ops")
    async def action_close_ws(self) -> None:
        p = self.target(need_ws=True)
        if not p:
            return
        ws = self.st(p.rel).ws
        if not ws:
            return
        if ws.id == self.self_ws:
            self.notify(
                f"{ws.id} is the workspace corral runs in -- close it from another one",
                severity="error",
                markup=False,
            )
            return
        with self.asking_once() as first:
            if not first:
                return
            ok, plan = await self.plan(ops.close, [ws.id])
            if not ok:
                self.notify(
                    plan.strip(), title=f"Can't close {ws.label}", severity="error", markup=False
                )
                return
            if await self.ask_to_close(
                f"close {ws.id} '{ws.label}'",
                "x",
                Confirm(
                    Content.assemble(
                        "Close workspace ",
                        (ws.id, "bold"),
                        f" '{ws.label}'? Every tab, pane and running agent in it goes too. "
                        "This cannot be undone.",
                    ),
                    plan.strip(),
                ),
            ):
                self.run_op(p.rel, f"close {ws.id}", ops.close, [ws.id])

    @work(group="ops")
    async def action_close_inactive(self) -> None:
        """Close the workspaces without an open agent session (DEC-35), after a
        question naming them and those it keeps. Not beside another operation,
        which can begin while herdr is read."""
        p = self.current()
        selected = self.st(p.rel).ws if p else None
        with self.asking_once() as first:
            if not first or self.still_working("X"):
                return
            try:
                plan = await asyncio.to_thread(
                    ops.plan_close_inactive,
                    self.herdr,
                    selected.id if selected else "",
                    self.self_ws,
                )
            except (HerdrError, ConfigError) as e:
                self.notify(
                    str(e), title="Can't close the inactive ones", severity="error", markup=False
                )
                return
            if self.still_working("X"):
                return
            if not plan.workspaces:
                self.notify("No inactive workspaces to close")
                return
            yes = await self.ask_to_close("close inactive", "X", inactive_question(plan))
            if yes and not self.still_working("X"):
                self.run_op(INACTIVE, "close inactive", ops.close_inactive, plan)

    @work(group="ops")
    async def action_teardown(self) -> None:
        """Stop and close everything, and start over with a new Control Center
        (DEC-60). A yes covers only what the question listed: when more has
        opened by then, it asks again. Not beside another operation, which can
        begin while herdr is read."""
        with self.asking_once() as first:
            if not first or self.still_working("T"):
                return
            asked: ops.TeardownPlan | None = None
            while True:
                try:
                    plan = await asyncio.to_thread(
                        ops.plan_teardown, self.herdr, self.self_ws, asked
                    )
                except (HerdrError, ConfigError) as e:
                    self.notify(str(e), title="Can't tear down", severity="error", markup=False)
                    return
                if self.still_working("T"):  # nothing is awaited from here to run_op
                    return
                if asked and not plan.new_agents and not plan.new_workspaces:
                    break
                question = teardown_question(plan, again=asked is not None)
                if not await self.ask_to_close("teardown", "T", question):
                    return
                asked = plan
            self.run_op(
                TEARDOWN,
                "stop and teardown",
                ops.teardown,
                self.cfg,
                plan,
                tui_command=self.tui_command,
            )

    def action_reveal(self) -> None:
        # Revealing changes nothing in herdr, so a busy row or one without a
        # workspace is fine: no target() check (DEC-25).
        if p := self.current():
            self.reveal_row(p)

    @work(group="reveal")
    async def reveal_row(self, p: Project) -> None:
        """Open the row's folder in the file manager, straight from its path
        (DEC-25). Not run_op: reveal_folder returns a failure instead of
        raising, and herdr needs no refresh afterwards."""
        log = self.query_one("#log", RichLog)
        log.write(Text(f"$ reveal {p.rel}", style="bold"))
        res = await asyncio.to_thread(ops.reveal_folder, p.path, report=self._reporter())
        if res.action == "failed":
            log.write(outcome(False))
            self.notify(res.error, title=f"Couldn't reveal {p.rel}", severity="error", markup=False)
        else:
            log.write(outcome(True))

    # favorites (DEC-32)

    def action_favorite(self) -> None:
        if p := self.current():
            self.save_favorites(p.rel, None)

    def action_move_favorite(self, step: int) -> None:
        p = self.current()
        if p and p.rel in self.favs:
            self.save_favorites(p.rel, step, self.visible_set())

    @work(group="favorites")
    async def save_favorites(
        self, rel: str, step: int | None, among: set[str] | None = None
    ) -> str:
        """Add or remove `rel` as a favorite (`step` None), or move it a place
        (`step` -1 or 1) among those the filter shows (`among`), saving the
        file's list off the event loop. A failed save is reported and changes
        nothing; the cursor follows the row. Returns why it failed, or ""."""
        async with self.save_lock:  # one save at a time, in key order
            if step is None:
                remove = rel in self.favs
                res = await asyncio.to_thread(
                    ops.favorite, self.cfg, [rel], remove=remove, path=self.config_path
                )
            else:
                res = await asyncio.to_thread(
                    ops.move_favorite,
                    self.cfg,
                    rel,
                    step,
                    path=self.config_path,
                    tree=self.scan_tree,
                    among=among,
                )
            r = res.results[0]
            if r.action == "failed":
                self.notify(r.error, title=f"Couldn't change {rel}", severity="error", markup=False)
                return f"Couldn't change {rel}: {r.error}"
            if r.action == "unchanged":
                return ""
            self.cfg.favorites = tuple(res.favorites)
            self.favs = await asyncio.to_thread(ops.favorite_projects, self.cfg, self.scan_tree)
            self.list_projects()
        with contextlib.suppress(NoMatches):  # the app quit while saving
            self.render_table()
            self.move_to(rel)
        return ""


# busy keys for what is no project's row: what works on many workspaces, then
# Control Center's tabs being opened after a save
INACTIVE = "\0inactive"
TEARDOWN = "\0teardown"
CENTER = "\0center"


def _named(w: Workspace) -> str:
    return f"  {w.id} '{w.label}'"


def inactive_question(plan: ops.InactivePlan) -> Confirm:
    n = len(plan.workspaces)
    what = "1 inactive workspace" if n == 1 else f"{n} inactive workspaces"
    lines = ["Closes:", *map(_named, plan.workspaces)]
    lines += ["", "Keeps:", *(f"{_named(w)} — {why}" for w, why in plan.kept)]
    title = f"Close {what}? Every tab and pane in them goes. This cannot be undone."
    return Confirm(Content(title), "\n".join(lines))


def teardown_question(plan: ops.TeardownPlan, again: bool) -> Confirm:
    label = {w.id: w.label for w in plan.workspaces}

    def listed(agents: list[Agent]) -> list[str]:
        return [
            f"  {a.name or a.pane_id} in {a.workspace_id} '{label.get(a.workspace_id, '')}'"
            f" — {a.status}"
            for a in agents
        ]

    lines = []
    if again:
        lines += ["Opened since you were asked:"]
        lines += [*map(_named, plan.new_workspaces), *listed(plan.new_agents), ""]
    lines += ["Closes:"]
    lines += [
        _named(w) + (" — corral runs in it; goes last" if w.id == plan.me else "")
        for w in plan.workspaces
    ]
    if plan.agents:
        lines += ["", "Stops these agents, whatever they are doing:", *listed(plan.agents)]
    title = (
        "Stop every agent, close every workspace and start over with a new Control Center? "
        "This cannot be undone."
    )
    return (ConfirmAgain if again else Confirm)(Content(title), "\n".join(lines))


def _git_dirty_count(path: Path) -> int:
    try:
        out = subprocess.run(
            ["git", "-C", str(path), "status", "--porcelain"],
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        return 0
    return sum(1 for ln in out.splitlines() if ln.strip())


def run(
    cfg: Config,
    config_path: Path | None = None,
    root_override: str | None = None,
    *,
    look: bool,
    tui_command: str = "corral",
) -> releases.Upgraded | None:
    """`look`: whether corral may offer things, and update what it installed, by itself.
    `tui_command` starts this corral again, in a new Control Center.
    Returns what was upgraded, when corral itself was, for the caller to start it again."""
    return CorralApp(
        cfg,
        config_path=config_path,
        root_override=root_override,
        look=look,
        tui_command=tui_command,
    ).run()
