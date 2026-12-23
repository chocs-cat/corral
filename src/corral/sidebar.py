"""What herdr's sidebar shows of the crews (DEC-41), and the herdr plugin that
keeps it up to date (DEC-42). No herdr calls here: `corral.ops` makes them.

`agents` works out, from the records and a look at herdr, the name and the
values each agent's pane should have. A value's name starts with `corral_`, and
the user's layout refers to it, so renaming one breaks the layouts in use.
corral owns every `corral_` value on a pane, and clears those it no longer
wants, whichever version of it reported them.
"""

from __future__ import annotations

import os
import sys
import tomllib
import unicodedata
from dataclasses import dataclass, field, replace
from pathlib import Path

import tomlkit

from corral import __version__, labels
from corral.config import Config, expand_user
from corral.crew import Crew, Worker
from corral.herdr import Agent, Pane, Snapshot

PLUGIN_ID = "chocs-cat.corral"
MIN_HERDR = "0.9.5"
SOURCE = "corral"  # who herdr says reported a value

# What can change a line: an agent's state, its pane, or a name it shows.
EVENTS = (
    "pane.agent_detected",
    "pane.agent_status_changed",
    "pane.created",
    "pane.closed",
    "pane.moved",
    "tab.closed",
    "tab.renamed",
    "workspace.closed",
    "workspace.renamed",
)

# The values the layout shows, each on a pane.
ORPHAN = "corral_orphan"  # above the first worker of a crew without an orchestrator
REFS = "corral_refs"  # "#149 · PR #168"
REFS_DONE = "corral_refs_done"  # the same for a finished worker, which is dim
ALERT = "corral_alert"  # who waits on someone, in red
FOR = "corral_for"  # whose worker it is, when crews aren't kept together
# And two it doesn't: a place in the list, and the name corral gave the agent.
# herdr has one name for a pane, which others can report too, so this tells
# corral's from theirs.
ORDER = "corral_order"
NAME = "corral_name"
PREFIX = "corral_"

BRANCH = "└"
FINISHED = "✓"
NO_ORCHESTRATOR = "no orchestrator"
SHORT_EFFORTS = {"minimal": "min", "medium": "med"}  # to fit herdr's 26 columns
VALUE_MAX = 80  # herdr cuts a longer value


def fit(text: str) -> str:
    """`text` as herdr keeps it, so that what it holds compares equal."""
    clean = "".join(" " if unicodedata.category(c) == "Cc" else c for c in text)
    return " ".join(clean.split())[:VALUE_MAX].strip()


@dataclass
class Shown:
    """What an agent's pane should have."""

    name: str = ""  # "" for herdr's own
    values: dict[str, str] = field(default_factory=dict)


def tab_name(label: str, cfg: Config) -> str:
    """The name an agent takes from its tab, "" when the label says nothing
    about it (DEC-41): an orchestrator's, or "Opus•high", "Sonnet•med"."""
    if label and label == cfg.orchestrator_tab:
        return label
    a = labels.parse(labels.normalize(label))
    return labels.tab_label(a.display, SHORT_EFFORTS.get(a.effort, a.effort), a.n) if a else ""


def _names(crews: list[Crew], snap: Snapshot, cfg: Config) -> dict[str, str]:
    """Each agent's name from its tab. Of several panes on a tab only one is
    who the tab is named after: an orchestrator's, even one that exited, then
    a worker's, else the first with an agent."""
    agents = [a.pane_id for a in snap.agents]
    heads = [c.head.pane for c in crews if c.head]
    heads.sort(key=lambda pane: pane not in agents)
    workers = [w.pane for c in crews for w in c.workers if w.open and w.pane in agents]
    tabs = {p.id: p.tab_id for p in snap.panes}
    named: dict[str, str] = {}  # tab -> pane
    for pane in [*heads, *workers, *agents]:
        if pane in tabs:
            named.setdefault(tabs[pane], pane)
    names = {}
    for a in snap.agents:
        tab = snap.tab(a.tab_id)
        mine = tab and named.get(tab.id) == a.pane_id
        names[a.pane_id] = tab_name(tab.label, cfg) if tab and mine else ""
    return names


def _order(crews: list[Crew], names: dict[str, str], cfg: Config) -> list[str]:
    """The panes of every crew as the list shows them: each orchestrator, then
    its workers as they were opened. An orchestrator opened by another comes
    after its opener's other workers, with its own right after it: the list
    is flat, so each worker belongs to the nearest orchestrator above it.
    That goes for one whose own crew is over too, as it keeps its name."""
    headed = {c.head.pane: c for c in crews if c.head}
    leads = {p for p, name in names.items() if name and name == cfg.orchestrator_tab} | {*headed}
    out: list[str] = []

    def place(c: Crew) -> None:
        if c.head:
            out.append(c.head.pane)
        workers = [w.pane for w in c.workers if w.open]
        out.extend(p for p in workers if p not in leads)
        for p in workers:
            if p in leads and p not in out:
                if p in headed:
                    place(headed[p])
                else:
                    out.append(p)

    opened = {w.pane for c in crews for w in c.workers if w.open}
    for c in sorted(crews, key=lambda c: c.head is not None and c.head.pane in opened):
        if not c.head or c.head.pane not in out:
            place(c)
    return out


def _worker(w: Worker, agent: Agent, name: str, group: bool) -> Shown:
    parts = [BRANCH if group else "", FINISHED if w.finished else "", name]
    if not name and any(parts):
        parts.append(agent.kind)
    refs = [f"#{w.issue}" if w.issue else "", f"PR #{w.pr}" if w.pr else ""]
    alert = "BLOCKED" if agent.status == "blocked" else ""
    if w.question:
        alert = f"NEEDS YOU: {w.question}"
    return Shown(
        " ".join(p for p in parts if p),
        {
            REFS_DONE if w.finished else REFS: " · ".join(r for r in refs if r),
            ALERT: alert,
        },
    )


def _whose(c: Crew, snap: Snapshot, names: dict[str, str]) -> str:
    head = snap.agent_in(c.head.pane) if c.head else None
    if not head:
        return NO_ORCHESTRATOR
    ws = snap.workspace(head.workspace_id)
    return f"for {names[head.pane_id] or head.kind} {ws.label if ws else ''}"


def agents(crews: list[Crew], snap: Snapshot, cfg: Config) -> dict[str, Shown]:
    """What each pane with an agent should show. herdr lists only agents, so
    an orchestrator that exited counts as gone here, though its pane is open
    and the records keep it: its workers would read as the one above's."""
    names = _names(crews, snap, cfg)
    out = {pane: Shown(name) for pane, name in names.items()}
    crews = [c if c.head and c.head.pane in out else replace(c, head=None) for c in crews]
    places = [pane for pane in _order(crews, names, cfg) if pane in out]
    for c in crews:
        workers = {w.pane: w for w in c.workers if w.open and w.pane in out}
        for pane, w in workers.items():
            agent = snap.agent_in(pane)
            if agent:
                out[pane] = _worker(w, agent, names[pane], cfg.crew_group)
            if not cfg.crew_group:
                out[pane].values[FOR] = _whose(c, snap, names)
        if cfg.crew_group and not c.head and workers:
            out[min(workers, key=places.index)].values[ORPHAN] = NO_ORCHESTRATOR
    if cfg.crew_group:
        for i, pane in enumerate(places):
            out[pane].values[ORDER] = f"{i:04}"  # herdr compares them as text
    for shown in out.values():
        shown.name = fit(shown.name)
        shown.values[NAME] = shown.name
        shown.values = {k: v for k, value in shown.values.items() if (v := fit(value))}
    return out


def patch(pane: Pane, want: Shown) -> tuple[str | None, dict[str, str | None]]:
    """What to report for `pane` to show `want`: a name ("" clears corral's,
    None leaves it) and values (None clears one). Both empty when it does."""
    has = {k: v for k, v in pane.tokens.items() if k.startswith(PREFIX)}
    values: dict[str, str | None] = {k: v for k, v in want.values.items() if has.get(k) != v}
    values |= {k: None for k in has if k not in want.values}
    name = want.name if NAME in values or (want.name and not pane.display) else None
    return name, values


# --- the list's order ------------------------------------------------------------


def user_sort() -> str:
    """How the user has herdr sort its agents list: "spaces" or "priority"."""
    given = os.environ.get("HERDR_CONFIG_PATH")
    base = os.environ.get("XDG_CONFIG_HOME") or "~/.config"
    path = expand_user(given or f"{base}/herdr/config.toml")
    try:
        ui = tomllib.loads(path.read_text(encoding="utf-8")).get("ui") if path else None
    except (OSError, ValueError):
        ui = None
    found = ui.get("agent_panel_sort") if isinstance(ui, dict) else None
    return "priority" if found == "priority" else "spaces"


VIEW_SOURCE = f"plugin:{PLUGIN_ID}"  # herdr drops the view with the plugin


def view(sort: str) -> tuple[str, list[dict]]:
    """The agents list's view while there is a crew: crews first, then the
    other agents by the user's `sort`. The label, which herdr shows above the
    list, tells one from the other: it is all herdr says of the active view."""
    crews = {"field": {"token": ORDER}, "order": "asc"}
    if sort == "priority":
        rest = [("attention", "desc"), ("state_change_seq", "desc")]
    else:
        rest = [("workspace_order", "asc"), ("tab_order", "asc"), ("pane_order", "asc")]
    label = "crews, priority" if sort == "priority" else "crews"
    return label, [crews, *({"field": f, "order": o} for f, o in rest)]


# --- the layout, in herdr's config ---------------------------------------------------


@dataclass
class Part:
    """A part of herdr's config that corral lays out. Each stands on its own:
    a user may have customized one and not another (DEC-42)."""

    name: str
    toml: str


# For herdr's default sidebar of 26 columns, which leave a line about 21. A
# line whose values are all missing disappears, so an agent outside crews
# takes two. herdr takes colors only as hex, so the red isn't the theme's.
AGENTS = Part(
    "agents",
    f"""\
[ui.sidebar.agents]
row_gap = 1
rows = [
  [{{ token = "${ORPHAN}", dim = true }}],
  [
    "state_icon",
    {{ token = "agent", rules = [
      {{ starts_with = "{BRANCH} {FINISHED}", dim = true }},
      {{ starts_with = "{FINISHED}", dim = true }},
    ] }},
    "machine",
    "workspace",
  ],
  [{{ token = "${FOR}", dim = true }}],
  ["${REFS}", {{ token = "${REFS_DONE}", dim = true }}],
  ["terminal_title_stripped"],
  [{{ token = "${ALERT}", fg = "#e5484d", bold = true }}],
]
""",
)


def layout() -> list[Part]:
    return [AGENTS]


# --- the plugin's files -----------------------------------------------------------

MANIFEST = "herdr-plugin.toml"


def own_command(argv0: str) -> list[str]:
    """What runs this corral from anywhere. Links aren't followed: an upgrade
    moves what Homebrew's and uv's point to."""
    path = Path(argv0)
    if path.name == "corral" and path.is_file():
        return [str(path.absolute())]
    return [sys.executable, "-m", "corral"]


def manifest(corral: list[str], state_home: Path, config_file: Path) -> str:
    """The plugin: every event runs `corral herdr sync`. herdr's server may
    have another PATH and other XDG directories than the user's shell, and
    there corral would find no crews, so the command says where everything is."""
    command = ["/usr/bin/env", f"XDG_STATE_HOME={state_home}", *corral]
    command += ["--config", str(config_file), "herdr", "sync"]
    return tomlkit.dumps(
        {
            "id": PLUGIN_ID,
            "name": "corral",
            "version": __version__,
            "min_herdr_version": MIN_HERDR,
            "description": "Shows each orchestrator's crew in herdr's sidebar",
            "platforms": ["linux", "macos"],
            "startup": [{"command": command}],
            "events": [{"on": event, "command": command} for event in EVENTS],
        }
    )
