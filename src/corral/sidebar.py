"""What herdr's sidebar shows of the crews (DEC-41), and the herdr plugin that
keeps it up to date (DEC-42). No herdr calls here: `corral.ops` makes them.

`agents` works out, from the records and a look at herdr, the name and the
values each agent's pane should have, and `spaces` the values of each
workspace. A value's name starts with `corral_`, and
the user's layout refers to it, so renaming one breaks the layouts in use.
corral owns every `corral_` value in herdr, and clears those it no longer
wants, whichever version of it reported them.
"""

from __future__ import annotations

import os
import re
import sys
import tomllib
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path

import tomlkit

from corral import __version__, labels, selfupgrade
from corral.config import CONTROL_CENTER, Config, expand_user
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
# And on a workspace, where `corral_for` says whose orchestrator opened it.
LEAD = "corral_lead"  # an orchestrator works in it
GOAL = "corral_goal"
GOAL_DONE = "corral_goal_done"  # the same once the run is over, which is dim
BLOCKED = "corral_blocked"  # "1 blocked", in red
BUSY = "corral_busy"  # "2 working · 1 idle"
DONE = "corral_done"  # "3 finished"
# On Control Center only, where those three count every crew.
QUESTIONS = "corral_questions"  # "2 questions for you", in red
# On one workspace, whichever: the tab bar's total over all crews. The command
# in the user's tab bar looks for it by this name.
TOTAL = "corral_total"
# And two on a pane it doesn't: a place in the list, and the name corral gave the agent.
# herdr has one name for a pane, which others can report too, so this tells
# corral's from theirs.
ORDER = "corral_order"
NAME = "corral_name"
PREFIX = "corral_"

BRANCH = "└"
FINISHED = "✓"
ORCHESTRATOR = "💎"  # a space's mark when the settings give the tab no name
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


def _present(crews: list[Crew], snap: Snapshot) -> list[Crew]:
    """The crews as herdr shows them. It lists only agents, so an orchestrator
    that exited counts as gone, though its pane is open and the records keep
    it: its workers would read as those of the one above. A crew that leaves
    with no open worker has nothing to show."""
    crews = [c if c.head and snap.agent_in(c.head.pane) else replace(c, head=None) for c in crews]
    return [c for c in crews if c.head or any(w.open for w in c.workers)]


def agents(crews: list[Crew], snap: Snapshot, cfg: Config) -> dict[str, Shown]:
    """What each pane with an agent should show."""
    names = _names(crews, snap, cfg)
    out = {pane: Shown(name) for pane, name in names.items()}
    crews = _present(crews, snap)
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


def _count(workers: list[Worker], snap: Snapshot) -> dict[str, str]:
    """How `workers` are doing, zeros left out (DEC-41). Finished ones count
    with their tab closed too. One waiting on someone counts as blocked, and
    any other that isn't working as idle, even one that exited."""
    n = dict.fromkeys(("blocked", "working", "idle", "finished"), 0)
    seen = set()
    for w in workers:
        if w.open and w.pane in seen:
            continue  # but a closed one's id may be another's by now
        if w.open:
            seen.add(w.pane)
        agent = snap.agent_in(w.pane) if w.open else None
        status = agent.status if agent else ""
        if w.question or status == "blocked":
            n["blocked"] += 1
        elif w.finished:
            n["finished"] += 1
        else:
            n["working" if status == "working" else "idle"] += 1
    said = {k: f"{v} {k}" if v else "" for k, v in n.items()}
    busy = " · ".join(s for s in (said["working"], said["idle"]) if s)
    return {BLOCKED: said["blocked"], BUSY: busy, DONE: said["finished"]}


def _everyone(crews: list[Crew]) -> list[Worker]:
    return [w for c in crews for w in c.workers]


def _questions(workers: list[Worker]) -> str:
    """How many of `workers` have a question for the user, "" for none."""
    n = len({w.pane for w in workers if w.open and w.question})
    return f"{n} question{'s' if n > 1 else ''} for you" if n else ""


def _total(crews: list[Crew], snap: Snapshot) -> str:
    """How every crew's workers are doing, "" without a crew. Always with 💎,
    whatever the orchestrators' tabs are called: the tab bar's command reads it
    out of herdr's JSON, where another name could need unescaping."""
    counts = [s for s in _count(_everyone(crews), snap).values() if s]
    return " ".join([ORCHESTRATOR, " · ".join(counts)]) if crews else ""


def spaces(crews: list[Crew], snap: Snapshot, cfg: Config) -> dict[str, dict[str, str]]:
    """The values each workspace should have. An orchestrator's space counts
    its workers in every project; two in one space share the counts, and of
    those still running the goal set last shows. Control Center counts every
    crew instead, also with an orchestrator in it, and the questions left for
    the user. The total stays on the workspace that has it."""
    crews = _present(crews, snap)
    mark = cfg.orchestrator_tab or ORCHESTRATOR
    out: dict[str, dict[str, str]] = {w.id: {} for w in snap.workspaces}
    led: dict[str, list[Crew]] = {}
    for c in crews:
        head = snap.agent_in(c.head.pane) if c.head else None
        ws = snap.workspace(head.workspace_id) if head else None
        if not ws:
            continue
        led.setdefault(ws.id, []).append(c)
        for s in c.spaces:
            if s.id in out and s.id != ws.id:
                out[s.id][FOR] = f"for {mark} {ws.label}"
    for ws_id, here in led.items():
        values = out[ws_id]
        values[LEAD] = mark
        values |= _count([w for c in here for w in c.workers], snap)
        # One still running goes first, even without a goal: "✓" beside agents
        # still at work would read as if all of it were over.
        last = max(here, key=lambda c: (not c.ended, c.goal_no if c.goal else -1))
        if last.ended:
            values[GOAL_DONE] = f"{FINISHED} {last.goal or 'run over'}"
        else:
            values[GOAL] = last.goal
    for w in snap.workspaces:
        if w.label == CONTROL_CENTER:
            out[w.id] |= _count(_everyone(crews), snap)
            out[w.id][QUESTIONS] = _questions(_everyone(crews))
    if snap.workspaces:
        holder = next((w for w in snap.workspaces if TOTAL in w.tokens), snap.workspaces[0])
        out[holder.id][TOTAL] = _total(crews, snap)
    return {
        ws: {k: v for k, value in values.items() if (v := fit(value))} for ws, values in out.items()
    }


def changes(has: Mapping[str, str], want: Mapping[str, str]) -> dict[str, str | None]:
    """What to report so that corral's values go from `has`, all of a pane's
    or a workspace's, to `want`: None clears one."""
    mine = {k: v for k, v in has.items() if k.startswith(PREFIX)}
    values: dict[str, str | None] = {k: v for k, v in want.items() if mine.get(k) != v}
    return values | {k: None for k in mine if k not in want}


def patch(pane: Pane, want: Shown) -> tuple[str | None, dict[str, str | None]]:
    """What to report for `pane` to show `want`: a name ("" clears corral's,
    None leaves it) and values. Both empty when it does."""
    values = changes(pane.tokens, want.values)
    name = want.name if NAME in values or (want.name and not pane.display) else None
    return name, values


# --- the list's order ------------------------------------------------------------


def herdr_config() -> Path | None:
    """The user's herdr config, there or not; None when its path names an
    unknown user."""
    given = os.environ.get("HERDR_CONFIG_PATH")
    base = os.environ.get("XDG_CONFIG_HOME") or "~/.config"
    return expand_user(given or f"{base}/herdr/config.toml")


def user_sort() -> str:
    """How the user has herdr sort its agents list: "spaces" or "priority"."""
    path = herdr_config()
    try:
        ui = tomllib.loads(path.read_text(encoding="utf-8-sig")).get("ui") if path else None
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
    title: str  # for people
    toml: str
    where: tuple[str, ...] = ()  # the keys that lead to it

    def state(self, config: dict, recorded: str = "") -> str:
        """Whether herdr's `config`, as parsed, has this part: "current",
        "outdated" (as an earlier corral had it: see EARLIER, or the text that
        one `recorded`), "missing" (nothing is set there), or "customized"."""
        has = _given(config, self.where)
        if not has:
            return "missing"
        if self._is(self.toml, has):
            return "current"
        earlier = [*EARLIER.get(self.name, ()), *([recorded] if recorded else [])]
        return "outdated" if any(self._is(t, has) for t in earlier) else "customized"

    def _is(self, toml: str, has: object) -> bool:
        """Whether `has` is what `toml` sets. Of a list, such as the tab bar's
        entries, the user may have others beside corral's."""
        want = _given(tomllib.loads(toml), self.where)
        among = isinstance(want, list) and isinstance(has, list) and all(e in has for e in want)
        return bool(want) and (among or has == want)


def _given(config: object, where: tuple[str, ...]) -> object:
    """What `config` has at `where`, {} for nothing; what is in the way, when
    that isn't a table: herdr refuses it, but the user set it."""
    for key in where:
        if not isinstance(config, dict):
            break
        config = config.get(key, {})
    return config


# What earlier releases printed for a part, by its name. A layout the user put
# in place has no record, so this is how corral tells it from one of their own.
# When a released part changes, its old text goes here (tests/test_sidebar.py
# checks that).
EARLIER: dict[str, tuple[str, ...]] = {
    "spaces": (
        # up to 0.21.0
        """\
[ui.sidebar.spaces]
row_gap = 1
rows = [
  ["state_icon", "$corral_lead", "workspace"],
  ["branch", "git_status"],
  [{ token = "$corral_blocked", fg = "#e5484d", bold = true }],
  ["$corral_busy"],
  [{ token = "$corral_done", dim = true }],
  ["$corral_goal", { token = "$corral_goal_done", dim = true }],
  [{ token = "$corral_for", dim = true }],
]
""",
    ),
}


# For herdr's default sidebar of 26 columns, which leave a line about 21. A
# line whose values are all missing disappears, so an agent outside crews
# takes two. When a line is full herdr cuts each of its values, not the last
# one, so counts are spread over lines. herdr takes colors only as hex, so the
# red isn't the theme's.
RED = "#e5484d"
AGENTS = Part(
    "agents",
    "agents list",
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
  [{{ token = "${ALERT}", fg = "{RED}", bold = true }}],
]
""",
    ("ui", "sidebar", "agents"),
)


# herdr's own two lines, then corral's.
SPACES = Part(
    "spaces",
    "spaces list",
    f"""\
[ui.sidebar.spaces]
row_gap = 1
rows = [
  ["state_icon", "${LEAD}", "workspace"],
  ["branch", "git_status"],
  [{{ token = "${BLOCKED}", fg = "{RED}", bold = true }}],
  [{{ token = "${QUESTIONS}", fg = "{RED}", bold = true }}],
  ["${BUSY}"],
  [{{ token = "${DONE}", dim = true }}],
  ["${GOAL}", {{ token = "${GOAL_DONE}", dim = true }}],
  [{{ token = "${FOR}", dim = true }}],
]
""",
    ("ui", "sidebar", "spaces"),
)


# herdr runs this with `/bin/sh -lc` and shows the last line it prints, or
# nothing. It asks the herdr it runs in, so each session gets its own total,
# and it doesn't start corral, which is too slow to do every few seconds.
TAB_BAR_COMMAND = (
    '"$HERDR_BIN_PATH" workspace list | '
    f"""sed -n 's/.*"{TOTAL}": *"\\([^"]*\\)".*/\\1/p'"""
)
TAB_BAR = Part(
    "tab_bar",
    "tab bar",
    f"""\
[ui]
tab_bar_right = [
  {{ type = "command", command = {tomlkit.item(TAB_BAR_COMMAND).as_string()}, \
interval_seconds = 5, timeout_seconds = 2 }},
]
""",
    ("ui", "tab_bar_right"),
)


def layout() -> list[Part]:
    return [AGENTS, SPACES, TAB_BAR]


def supported(version: str) -> bool:
    """Whether this herdr can show crews (DEC-42)."""

    def numbers(v: str) -> list[int]:
        return [int(n) for n in re.findall(r"\d+", v)[:3]]

    return numbers(version) >= numbers(MIN_HERDR)


# --- the plugin's files -----------------------------------------------------------

MANIFEST = "herdr-plugin.toml"


def own_command(argv0: str) -> list[str]:
    """What runs this corral from anywhere: its command, also when it was started
    as `python -m corral`, or its interpreter for an install corral knows no
    command of. Links aren't followed: an upgrade moves what Homebrew's and uv's
    point to."""
    path = Path(argv0)
    if path.name == "corral" and path.is_file():
        return [str(path.absolute())]
    command = Path(next(iter(selfupgrade.detect().ask), ""))
    if command.name == "corral" and command.is_file():
        return [str(command)]
    # -P: not a `corral` folder in the current directory.
    return [sys.executable, "-P", "-m", "corral"]


def is_this_corral(recorded: list[str]) -> bool:
    """Whether a command from `own_command`, this version's or an earlier one's,
    runs the corral that is running (DEC-33, DEC-42)."""
    me = own_command(sys.argv[0])
    if recorded == me:
        return True
    if len(recorded) == len(me) == 1:  # it may be on PATH by two names
        return os.path.realpath(recorded[0]) == os.path.realpath(me[0])
    # Up to 0.20.0 any install could be on record as `<python> -m corral`.
    if recorded[1:] in (["-m", "corral"], ["-P", "-m", "corral"]):
        return _same_environment(recorded[0], sys.executable)
    return False


def _same_environment(a: str, b: str) -> bool:
    """Whether two interpreters are one environment's. What they link to can't
    tell: different environments' can be links to the same one."""

    def folder(python: str) -> tuple[str, int]:
        found = os.path.realpath(Path(python).parent)
        # Every version of a Homebrew install is in a folder of its own.
        return re.subn(rf"/Cellar/{selfupgrade.PACKAGE}/[^/]+/", "/", found)

    (in_a, keg), (in_b, _) = folder(a), folder(b)
    # A folder such as /usr/bin may have several Pythons, each with its packages.
    return in_a == in_b and (bool(keg) or os.path.realpath(a) == os.path.realpath(b))


def command_gone(corral: list[str]) -> bool:
    """Whether the corral a command from `own_command` runs isn't there any more."""
    try:
        Path(corral[0]).stat()
    except (FileNotFoundError, NotADirectoryError):
        return True
    except OSError:
        pass  # there, or no way to tell
    return False


@dataclass
class Runs:
    """What a plugin's file has herdr run."""

    corral: list[str]
    state_home: str
    config_file: str

    def gone(self) -> bool:
        """Whether that corral is no longer there."""
        return command_gone(self.corral)


def read_manifest(text: str) -> Runs | None:
    """What a plugin's file, as `manifest` writes it, has herdr run; None when
    it says something else. ValueError when it isn't TOML."""
    data = tomllib.loads(text)
    try:
        env, state, *rest = data["startup"][0]["command"]
        at = rest.index("--config")
        found = Runs(rest[:at], state.removeprefix("XDG_STATE_HOME="), rest[at + 1])
    except (LookupError, TypeError, ValueError, AttributeError):
        return None
    ours = env == "/usr/bin/env" and state.startswith("XDG_STATE_HOME=") and found.corral
    return found if ours else None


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
