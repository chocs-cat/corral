"""What herdr's sidebar shows of the crews (DEC-41), and the herdr plugin that
keeps it up to date (DEC-42). No herdr calls here: `corral.ops` makes them.

`agents` works out, from the records and a look at herdr, the name and the
values each agent's pane should have. A value's name starts with `corral_`, and
the user's layout refers to it, so renaming one breaks the layouts in use.
corral owns every `corral_` value on a pane, and clears those it no longer
wants, whichever version of it reported them.
"""

from __future__ import annotations

import sys
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

import tomlkit

from corral import __version__, labels
from corral.config import Config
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
# And one it doesn't: the name corral gave the agent. herdr has one name for a
# pane, which others can report too, so this tells corral's from theirs.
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
    """Each agent's name from its tab. Of several agents on a tab only one is
    who the tab is named after: a crew's, else the first."""
    seats = [c.head.pane for c in crews if c.head]
    seats += [w.pane for c in crews for w in c.workers if w.open]
    first = sorted(snap.agents, key=lambda a: seats.index(a.pane_id) if a.pane_id in seats else 1e9)
    names, taken = {}, set()
    for a in first:
        tab = snap.tab(a.tab_id)
        names[a.pane_id] = tab_name(tab.label, cfg) if tab and a.tab_id not in taken else ""
        taken.add(a.tab_id)
    return names


def _worker(w: Worker, agent: Agent, name: str) -> Shown:
    parts = [BRANCH, FINISHED if w.finished else "", name or agent.kind]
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


def agents(crews: list[Crew], snap: Snapshot, cfg: Config) -> dict[str, Shown]:
    """What each pane with an agent should show."""
    names = _names(crews, snap, cfg)
    out = {pane: Shown(name) for pane, name in names.items()}
    for c in crews:
        orphans = c.head is None
        for w in c.workers:
            agent = snap.agent_in(w.pane) if w.open else None
            if agent is None:
                continue
            out[w.pane] = shown = _worker(w, agent, names[w.pane])
            if orphans:
                shown.values[ORPHAN] = NO_ORCHESTRATOR
                orphans = False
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
