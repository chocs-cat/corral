"""The operations behind every command: build a workspace, open an agent tab,
add an agent to a project (with a favorite command as its first prompt),
name an orchestrator's tab and record its crew, stop agents, close workspaces, reveal a folder in
the file manager, start herdr over with one workspace, close every workspace
but Control Center, mark favorite projects, save edited settings.

Each takes a Herdr (real or fake), reports progress lines through `report`,
and returns a result dataclass that the CLI prints or dumps as JSON.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from collections.abc import Callable, Collection, Generator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field, fields, replace
from pathlib import Path

from corral import closing, config, crew, goals, harnesses, herdr_config, labels, sidebar, tools
from corral.config import (
    CORRAL_TAB,
    Config,
    ConfigError,
    ControlCenter,
    ControlTab,
    expand_user,
)
from corral.crew import Crew, CrewError
from corral.goals import GoalError
from corral.herdr import Agent, Herdr, HerdrError, Integration, Pane, Snapshot, Tab, Workspace
from corral.herdr_config import EditError
from corral.projects import Tree, agent_tabs, find_workspace, label_for, match_workspaces, scan

Report = Callable[..., None]  # report(line, error=False)


def _quiet(line: str, error: bool = False) -> None:
    pass


def self_workspace() -> str:
    """The workspace this process runs in, if it is inside a herdr pane."""
    return os.environ.get("HERDR_WORKSPACE_ID", "")


def parse_spec(spec: str) -> tuple[str, str]:
    """ "opus/high" -> ("opus", "high"); effort defaults to "medium"."""
    model, _, effort = spec.partition("/")
    return model, effort or "medium"


# --- results -----------------------------------------------------------------


@dataclass
class TabResult:
    label: str
    action: str  # have | added | failed | build (dry run)
    agent: str = ""
    pane: str = ""
    error: str = ""
    prompted: bool = False  # got the command's --prompt (DEC-34)
    prompt_error: str = ""  # why an added agent tab that should have been prompted wasn't

    @property
    def failed(self) -> bool:
        """The tab failed, or its agent should have been prompted and wasn't."""
        return self.action == "failed" or bool(self.prompt_error)

    @property
    def ok(self) -> bool:
        return not self.failed


@dataclass
class UpResult:
    workspace: str
    label: str
    path: str
    action: str  # created | focused | planned | failed
    tabs: list[TabResult] = field(default_factory=list)
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.action != "failed" and not any(t.failed for t in self.tabs)


@dataclass
class NameResult:
    """Naming the caller's own tab as an orchestrator's (DEC-36)."""

    action: str  # renamed | off (the setting is empty) | failed
    label: str = ""
    tab: str = ""
    error: str = ""


@dataclass
class SeatView:
    """A crew member's pane, as herdr shows it now or was last seen."""

    pane: str
    agent: str
    label: str  # the tab's
    workspace: str
    workspace_label: str
    project: str  # the workspace's, as `ls` pairs them; "" for none
    status: str  # herdr's agent status, "exited", or "closed" with its pane


@dataclass
class WorkerView(SeatView):
    issue: int | None
    pr: int | None
    question: str  # left for the user
    finished: bool  # its result is recorded
    open: bool  # False: finished, and its tab is closed
    added: bool  # by `crew add`: corral didn't open it
    heads: str  # the id of the crew it heads itself, or ""


@dataclass
class CrewView:
    """One orchestrator's crew (DEC-40)."""

    id: str
    mine: bool  # this process runs in its orchestrator's pane
    goal: str
    ended: bool
    orchestrator: SeatView | None  # None: it is gone
    workspaces: list[crew.Space]  # the ones it created
    workers: list[WorkerView]


@dataclass
class CrewResult:
    """A change to a crew."""

    action: str  # set | added | reported | finished | ended | refused | failed
    pane: str = ""  # the worker's
    closed: bool = False  # finish: the worker's pane is closed
    note: str = ""  # finish: why it wasn't, when it was meant to be
    left: list[str] = field(default_factory=list)  # end: the panes still open
    error: str = ""

    @property
    def ok(self) -> bool:
        return not self.error


@dataclass
class WaitResult:
    """Why a worker stopped (DEC-58)."""

    # done | blocked | dialog | idle | gone | timeout | refused | failed
    action: str
    pane: str = ""  # the worker's, where it is now
    line: str = ""  # done, blocked: the closing line
    tail: str = ""  # idle: the last lines on its screen
    error: str = ""

    @property
    def ok(self) -> bool:
        return not self.error


@dataclass
class StopResult:
    target: str
    pane: str = ""
    agent: str = ""
    action: str = ""  # stopped | would-stop | refused | failed
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.action in ("stopped", "would-stop")


@dataclass
class CloseResult:
    target: str
    workspace: str = ""
    label: str = ""
    tabs: int = 0
    agents: list[str] = field(default_factory=list)
    action: str = ""  # closed | would-close | refused | failed; kept by close_inactive
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.action in ("closed", "would-close", "kept")


@dataclass
class RevealResult:
    target: str
    path: str = ""
    workspace: str = ""  # set when the target named, or defaulted to, a workspace
    command: list[str] = field(default_factory=list)
    action: str = ""  # opened | would-open | failed
    error: str = ""


@dataclass
class FreshResult:
    action: str = ""  # reset | would-reset | cancelled | failed
    started_server: bool = False
    workspace: str = ""
    tab: str = ""  # the Corral tab
    tabs: list[TabResult] = field(default_factory=list)  # the configured ones (DEC-31)
    running: list[str] = field(default_factory=list)
    closed: list[CloseResult] = field(default_factory=list)
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.action in ("reset", "would-reset")


@dataclass
class ControlResult:
    """Bringing the open Control Center up to date with its settings (DEC-31)."""

    workspace: str = ""  # "" when none is open
    tabs: list[TabResult] = field(default_factory=list)  # the configured ones
    error: str = ""  # what went wrong, the tabs' failures included

    @property
    def ok(self) -> bool:
        return not self.error


@dataclass
class InactivePlan:
    """What closing the inactive workspaces would do (DEC-35): those it would
    close, and the others with why each stays open."""

    me: str  # the workspace corral runs in
    selected: str  # the selected project's, if it has one
    workspaces: list[Workspace] = field(default_factory=list)
    kept: list[tuple[Workspace, str]] = field(default_factory=list)


@dataclass
class TeardownPlan:
    """What a teardown would close (DEC-60): every workspace, corral's own
    included, and the agents still running in them."""

    me: str  # the workspace corral runs in
    workspaces: list[Workspace] = field(default_factory=list)
    agents: list[Agent] = field(default_factory=list)
    # Those of each that the question before this one didn't list.
    new_workspaces: list[Workspace] = field(default_factory=list)
    new_agents: list[Agent] = field(default_factory=list)


@dataclass
class FavoriteResult:
    target: str
    project: str = ""  # the project's label, when the target is one
    path: str = ""
    action: str = ""  # added | removed | unchanged | failed
    error: str = ""


@dataclass
class FavoritesResult:
    favorites: list[str] = field(default_factory=list)  # the list after the change
    results: list[FavoriteResult] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(r.action != "failed" for r in self.results)


# --- agent start, with herdr's two sharp edges handled ------------------------


def start_agent(
    h: Herdr,
    name: str,
    kind: str,
    pane: str,
    timeout_ms: int,
    args: list[str],
    shell_timeout_ms: int,
) -> str:
    """Start an agent in `pane`; returns the name it got.

    A just-created pane isn't at its prompt yet and reports agent_pane_busy
    until its shell has started -- retry for `shell_timeout_ms` (DEC-48), then
    say that the shell is what's slow. Agent names are unique across the whole
    herdr session; on agent_name_taken fall back to <kind>-<pane-id>, unique
    by construction."""
    alt = labels.agent_name(kind, pane) or "agent"
    deadline = time.monotonic() + shell_timeout_ms / 1000
    while True:
        try:
            h.agent_start(name, kind, pane, timeout_ms, args)
            return name
        except HerdrError as e:
            if e.code == "agent_pane_busy":
                if time.monotonic() >= deadline:
                    raise HerdrError(
                        e.code,
                        f"the pane's shell wasn't at its prompt after {shell_timeout_ms / 1000:g} "
                        "seconds; check what your shell runs when it starts, or raise "
                        "shell_timeout_ms (Shell timeout in the settings)",
                    ) from e
                time.sleep(0.2)
            elif e.code == "agent_name_taken" and name != alt:
                name = alt
            else:
                raise


# --- the first prompt (DEC-34) -------------------------------------------------

PROMPT_SETTLE_S = 1.0  # how long an agent must stay idle before it counts as ready
PROMPT_POLL_S = 0.25
WAIT_TIMEOUT_MS = 600_000  # of `crew wait`, in all
WAIT_POLL_S = 1.0
WAIT_REREAD_S = 3.0  # when it reads a settled agent's screen a second time


def check_prompt(text: str | None) -> str | None:
    """A first prompt as given, or ConfigError before anything touches herdr.
    Only an empty one is refused: a slash command goes as written (DEC-37)."""
    if text is None:
        return None
    if not text.strip():
        raise ConfigError("the prompt is empty")
    return text


def wait_ready(h: Herdr, target: str, deadline: float) -> str:
    """Wait until the agent `target` is ready for a prompt; "" when it is,
    else why not.

    Ready means idle, and still idle PROMPT_SETTLE_S later: `herdr agent
    start` returns once the agent first looks ready, and a claude, codex or
    agy agent in a new folder turns blocked at the trust dialog right after.
    A blocked agent is waiting on the user, so it fails at once: text typed
    into that dialog could answer it. An agent idle at the deadline still gets
    to settle, however short the wait."""
    idle_since: float | None = None
    status = "unknown"
    while True:
        a = h.agent_get(target)
        if a is None:
            return "the agent exited before it was ready"
        status = a.status
        now = time.monotonic()
        if status == "blocked":
            return "the agent is blocked, likely at the workspace-trust prompt"
        if status == "idle":
            idle_since = now if idle_since is None else idle_since
            if now - idle_since >= PROMPT_SETTLE_S:
                return ""
        else:
            idle_since = None
        if now >= deadline and idle_since is None:
            return f"the agent was not ready in time (status {status})"
        time.sleep(PROMPT_POLL_S)


def prompt_tabs(
    h: Herdr, results: list[TabResult], text: str, timeout_ms: int, report: Report = _quiet
) -> None:
    """Give `text` to the agent of every tab in `results` that this command
    added, once it is ready; mark each prompted, or why not. Tabs only
    focused (have), failed, planned or without an agent get nothing. A
    herdr error for one tab marks it not prompted and moves on. The agents
    share one wait of `timeout_ms`, the one each had to start (DEC-48).
    Submits and returns: the agent's turn is not waited for (DEC-34). A long
    goal for an orchestrator goes in a file, one for each tab (DEC-50)."""
    deadline = time.monotonic() + timeout_ms / 1000
    for r in results:
        if r.action != "added" or not r.agent:
            continue
        # A herdr error, while waiting or prompting, fails this tab only: the
        # other tabs are still handled and the whole result reported (#123).
        try:
            why = wait_ready(h, r.pane or r.agent, deadline)
            if not why:
                h.agent_prompt(r.pane or r.agent, orchestrator_line(text, report))
        except (HerdrError, GoalError) as e:
            why = str(e)
        if why:
            r.prompt_error = why
            report(f"  FAILED {r.label} — not prompted: {why}", error=True)
        else:
            r.prompted = True
            report(f"  prompted {r.label}")


# --- orchestrator tabs (DEC-36) -------------------------------------------------

# What starts the orchestrator skill, by the agent kind that reads it so (DEC-37).
ORCHESTRATOR_COMMANDS = {
    "claude": "/corral:orchestrator",
    "codex": "$corral:orchestrator",
    "agy": "/corral:orchestrator",
}


def is_orchestrator_prompt(kind: str, prompt: str | None) -> bool:
    """Whether `prompt` starts the orchestrator skill in an agent of `kind`:
    its first word is that harness's command, whatever space comes before it
    and whatever goal follows."""
    words = (prompt or "").split(maxsplit=1)
    return bool(words) and words[0] == ORCHESTRATOR_COMMANDS.get(kind)


def command_prompt(kind: str, command: str) -> str:
    """What to send an agent of `kind` for a favorite command (DEC-37). The
    orchestrator command, in any harness's form, takes the one this agent
    reads; anything else goes as written. No space is added before a "/":
    Codex reads the text after one as plain text."""
    words = command.split(maxsplit=1)
    if words and words[0] in ORCHESTRATOR_COMMANDS.values():
        words[0] = ORCHESTRATOR_COMMANDS.get(kind, words[0])
        command = " ".join(words)
    return command


def orchestrator_line(prompt: str, report: Report = _quiet) -> str:
    """What to send for `prompt`: as it is, unless it starts the orchestrator
    skill and an agent CLI would take it for a paste, in which it runs no
    command. Then the goal goes to a file, and one short line runs the command
    and points to it (DEC-50). GoalError when the file can't be written."""
    command, *rest = prompt.split(maxsplit=1)
    if command not in ORCHESTRATOR_COMMANDS.values() or goals.fits(prompt):
        return prompt
    lead = f" {command}" if prompt.startswith(" ") else command  # a space stays (DEC-37)
    goal = rest[0].rstrip() if rest else ""
    line = f"{lead} {goal}".rstrip()
    if goals.fits(line):  # only the space around it was too much
        return line
    path = goals.store(goal)
    report(f"  goal   {path}")
    return f"{lead} {goals.pointer(goal, path)}"


def name_orchestrator(h: Herdr, cfg: Config, *, report: Report = _quiet) -> NameResult:
    """Give the tab this process runs in the orchestrator's tab name, and make
    its session the head of a crew (DEC-40), renamed or not. It takes no
    target, so it can't rename another session's tab. A herdr error is the
    result's, not raised: the session goes on without the name."""
    label = cfg.orchestrator_tab
    if not label:
        report("orchestrator_tab is empty; tab not renamed")
        if in_pane():
            _head_crew(h, cfg, report)
        return NameResult("off")
    if not in_pane():
        raise ConfigError("not running inside a herdr pane; no tab to name")
    tab = error = ""
    try:
        tab = h.own_tab()
        h.rename_tab(tab, label)
    except HerdrError as e:
        report(f"FAILED to name this tab {label} — {e}", error=True)
        error = str(e)
    else:
        report(f"named this tab {label} ({tab})")
    _head_crew(h, cfg, report)  # after the rename: the records hold the tab's name
    return NameResult("failed" if error else "renamed", label, tab, error)


# --- crews (DEC-40) --------------------------------------------------------------


def in_pane() -> bool:
    """Whether this process runs in a herdr pane."""
    return bool(os.environ.get("HERDR_PANE_ID"))


def parse_number(text: str | None, what: str) -> int | None:
    """An issue or pull request number as typed ("149", "#149"); None when it
    wasn't given or is empty. ConfigError before anything touches herdr."""
    text = (text or "").strip()
    if not text:
        return None
    digits = text.removeprefix("#")
    if not (digits.isascii() and digits.isdigit() and int(digits)):
        raise ConfigError(f"{what}: expected a number such as 149, got '{text}'")
    return int(digits)


@contextmanager
def _changing_crews(h: Herdr) -> Generator[tuple[list[Crew], Snapshot]]:
    """The recorded crews, locked and brought up to herdr as it is now, to
    change in place. An exception, herdr's included, leaves the file alone."""
    with crew.changing(h.socket()) as crews:
        snap = h.snapshot()  # inside the lock: an older one would drop a new worker
        crew.reconcile(crews, snap)
        yield crews, snap


def _head_crew(h: Herdr, cfg: Config, report: Report) -> None:
    """Record this session as the head of a crew. Again for one it already
    heads changes nothing, unless its run ended: that starts the next run."""
    try:
        with _changing_crews(h) as (crews, snap):
            me = h.own_pane()
            mine = crew.headed_by(crews, me)
            if mine is None:
                mine = crew.new_crew(crew.Seat(me.id))
                crews.append(mine)
                if mine.head:
                    mine.head.follow(me, snap)
            elif mine.ended:
                mine.ended, mine.goal = False, ""
    except (CrewError, HerdrError) as e:
        report(f"FAILED to record this session's crew — {e}", error=True)
    else:
        _show_crews(h, cfg, report)


def _record(
    h: Herdr,
    cfg: Config,
    report: Report,
    *,
    pane: str = "",
    space: str = "",
    others: Sequence[str] = (),
    issue: int | None = None,
    pr: int | None = None,
) -> bool:
    """When this session heads a crew, record in it the agent it just opened
    in `pane`, the workspace `space` it created, or the panes `others` it
    opened that hold no agent. Returns whether it did.
    A record that can't be read or written is reported, and never raised: the
    agent matters more than its place in the list."""
    if not in_pane():
        return False
    try:
        # A look without the lock first: most callers head no crew.
        crews = crew.load(h.socket())
        if not crews or not crew.headed_by(crews, h.own_pane()):
            return False
        with _changing_crews(h) as (crews, snap):
            mine = crew.headed_by(crews, h.own_pane())
            if mine is None:
                return False
            crew.vacate(crews, pane=pane, space=space)
            if space and (ws := snap.workspace(space)):
                mine.spaces.append(crew.Space(ws.id, ws.label))
            if p := next((p for p in snap.panes if pane and p.id == pane), None):
                worker = crew.Worker(p.id, issue=issue, pr=pr)
                worker.follow(p, snap)
                mine.workers.append(worker)
                mine.ended = False
            mine.opened += [p.terminal_id for p in snap.panes if p.id in others and p.terminal_id]
    except (CrewError, HerdrError) as e:
        what = pane or space or ", ".join(others)
        report(f"  FAILED to record {what} in this session's crew — {e}", error=True)
        return False
    if pane or space:
        _show_crews(h, cfg, report)
    return True


def _record_tab(
    h: Herdr, cfg: Config, report: Report, res: TabResult, issue: int | None, pr: int | None
) -> None:
    """Record the agent tab `res` when this command added it (DEC-40), or the
    pane it left at a shell when the agent didn't start."""
    if res.action == "failed" and res.pane:
        _record(h, cfg, report, others=[res.pane])
    if res.action != "added" or not res.agent:
        return
    if not _record(h, cfg, report, pane=res.pane, issue=issue, pr=pr) and (issue or pr):
        report(f"  issue and pull request not recorded for {res.label}: it is in no crew")


def crews(h: Herdr, cfg: Config) -> list[CrewView]:
    """This herdr session's crews, brought up to herdr as it is now, without
    those that are over (DEC-40). Raises CrewError when the records can't be
    read or written."""
    if not crew.load(h.socket()):
        return []  # a look alone creates no file
    with _changing_crews(h) as (found, snap):
        pass
    found = crew.listed(found)
    me = ""
    if in_pane():
        with suppress(HerdrError):  # its pane is gone, so no crew is its own
            me = h.own_pane().id
    tree = scan(cfg)
    project = {w.id: rel for rel, w in match_workspaces(tree, snap).items()}
    heads = {c.head.pane: c.id for c in found if c.head}

    def seat(s: crew.Seat, open_: bool = True) -> dict:
        agent = snap.agent_in(s.pane) if open_ else None
        closed_in = s.workspace_label if s.workspace_label in tree.nodes else ""
        return {
            "pane": s.pane,
            "agent": s.agent,
            "label": s.label,
            "workspace": s.workspace,
            "workspace_label": s.workspace_label,
            "project": project.get(s.workspace, "") if open_ else closed_in,
            "status": agent.status if agent else ("exited" if open_ else "closed"),
        }

    def worker(w: crew.Worker) -> WorkerView:
        return WorkerView(
            **seat(w, w.open),
            issue=w.issue,
            pr=w.pr,
            question=w.question,
            finished=w.finished,
            open=w.open,
            added=w.added,
            heads=heads.get(w.pane, "") if w.open else "",
        )

    return [
        CrewView(
            id=c.id,
            mine=bool(me) and c.head is not None and c.head.pane == me,
            goal=c.goal,
            ended=c.ended,
            orchestrator=SeatView(**seat(c.head)) if c.head else None,
            workspaces=c.spaces,
            workers=[worker(w) for w in c.workers],
        )
        for c in found
    ]


class _Refused(Exception):
    """A crew change its caller may not make, or that can't be made now."""


def need_pane() -> None:
    if not in_pane():
        raise ConfigError("not running inside a herdr pane; only a crew's own sessions change it")


def _one_line(text: str) -> str:
    """Reported text on one line, without control characters."""
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())


def _own_crew(found: list[Crew], me: Pane) -> Crew:
    """The crew session `me` heads: only its own orchestrator changes a crew."""
    mine = crew.headed_by(found, me)
    if mine is None:
        raise _Refused("this session heads no crew; `corral name-orchestrator` starts one")
    return mine


def _own_worker(found: list[Crew], me: Pane, pane: str) -> crew.Worker:
    worker = _own_crew(found, me).worker(pane)
    if worker is None:
        raise _Refused(f"{pane} is not in this session's crew")
    return worker


def _change_crew(
    h: Herdr,
    cfg: Config,
    change: Callable[[list[Crew], Snapshot, Pane], CrewResult],
    report: Report,
) -> CrewResult:
    """Run `change` on the records, for the session in this pane. A refusal
    or a record that can't be saved is the result's error, and then nothing
    changed, unless a pane was closed: that can't be taken back, so the result
    still says so."""
    need_pane()
    res = None
    try:
        with _changing_crews(h) as (found, snap):
            res = change(found, snap, h.own_pane())
    except (_Refused, CrewError) as e:
        if res and res.closed:
            res.error = str(e)
            return res
        action = "refused" if isinstance(e, _Refused) else "failed"
        report(f"{action.upper()} — {e}", error=True)
        return CrewResult(action, error=str(e))
    _show_crews(h, cfg, report)
    return res


def _toast(h: Herdr, title: str, body: str, report: Report) -> None:
    """Tell the user of a change a command made, once it is saved (DEC-41);
    only when corral is connected, like all it sends to herdr. Never from a
    sync, which would repeat it. The change stands if it can't be shown."""
    try:
        if herdr_connected(h):
            h.notify(title, body)
    except HerdrError as e:
        report(f"  couldn't show a notification in herdr — {e}", error=True)


def _called(w: crew.Worker) -> str:
    """A worker as a toast names it: "Opus•high · api"."""
    return " · ".join(p for p in (w.label or w.agent, w.workspace_label) if p)


def crew_goal(h: Herdr, cfg: Config, text: str, *, report: Report = _quiet) -> CrewResult:
    """Set the goal of the crew this session heads; "" clears it."""

    def change(found: list[Crew], snap: Snapshot, me: Pane) -> CrewResult:
        _own_crew(found, me).set_goal(_one_line(text), found)
        return CrewResult("set")

    res = _change_crew(h, cfg, change, report)
    if res.ok:
        report("goal set" if _one_line(text) else "goal cleared")
    return res


def crew_add(h: Herdr, cfg: Config, pane: str, *, report: Report = _quiet) -> CrewResult:
    """Put an agent this session opened before it headed a crew in its crew.
    corral didn't see it opened, so it never closes it."""

    def change(found: list[Crew], snap: Snapshot, me: Pane) -> CrewResult:
        mine = _own_crew(found, me)
        if pane == me.id:
            raise _Refused(f"{pane} is this session's own pane")
        p = next((p for p in snap.panes if p.id == pane), None)
        if p is None or snap.agent_in(pane) is None:
            raise _Refused(f"{pane}: no agent runs in a pane with that id")
        heads = [c.head.pane for c in crew.listed(found) if c.head]
        if pane in heads or any(w.open and w.pane == pane for c in found for w in c.workers):
            raise _Refused(f"{pane} is in a crew already")
        worker = crew.Worker(pane, added=True)
        worker.follow(p, snap)
        mine.workers.append(worker)
        mine.ended = False
        return CrewResult("added", pane)

    res = _change_crew(h, cfg, change, report)
    if res.ok:
        report(f"added {pane} to the crew")
    return res


def crew_report(
    h: Herdr,
    cfg: Config,
    pane: str | None = None,
    *,
    issue: str | None = None,
    pr: str | None = None,
    needs_you: str | None = None,
    report: Report = _quiet,
) -> CrewResult:
    """Record what a worker is on, or what it needs the user to answer: this
    session itself by default, in the crew of whoever opened it, or a worker
    of the crew it heads. None leaves a value as it is and "" clears it."""
    if issue is None and pr is None and needs_you is None:
        raise ConfigError("nothing to report: give --issue, --pr or --needs-you")
    numbers = {"issue": parse_number(issue, "--issue"), "pr": parse_number(pr, "--pr")}
    toasts: list[tuple[str, str]] = []

    def change(found: list[Crew], snap: Snapshot, me: Pane) -> CrewResult:
        itself = pane in (None, me.id, os.environ.get("HERDR_PANE_ID"))
        if itself:
            worker = next((w for c in found for w in c.workers if w.open and w.pane == me.id), None)
            if worker is None:
                raise _Refused("this session is in no crew; an orchestrator names a worker's pane")
        else:
            worker = _own_worker(found, me, pane or "")
        if issue is not None:
            worker.issue = numbers["issue"]
        if needs_you is not None:
            question = _one_line(needs_you)
            if question and not worker.open:
                raise _Refused(f"{worker.pane} is finished and closed; it can't be waiting")
            agent = snap.agent_in(worker.pane)
            # herdr itself announces an agent at a dialog.
            at_dialog = agent is not None and agent.status == "blocked"
            if question and question != worker.question and not at_dialog:
                toasts.append((f"Needs you: {_called(worker)}", question))
            # A worker asks in the middle of its turn, whatever herdr shows.
            mid_turn = itself or (agent is not None and agent.status == "working")
            worker.ask(question, agent, mid_turn=mid_turn)
        if pr is not None:
            if cfg.crew_pr_toasts and numbers["pr"] not in (None, worker.pr):
                toasts.append((f"PR #{numbers['pr']}", _called(worker)))
            worker.pr = numbers["pr"]
        return CrewResult("reported", worker.pane)

    res = _change_crew(h, cfg, change, report)
    if res.ok:
        report(f"reported for {res.pane}")
        for title, body in toasts:
            _toast(h, title, body, report)
    return res


def crew_finish(
    h: Herdr, cfg: Config, pane: str, *, close: bool | None = None, report: Report = _quiet
) -> CrewResult:
    """Record that a worker's result is in, and close its pane, as `stop`
    does: a pane the user split beside it stays. `close` overrides the
    [crew] finished setting. Never closed: a worker added by hand, and one
    that may be another session's pane since a herdr restart (DEC-34).

    Refused, whatever `close` says, for a worker that is still busy: working,
    blocked, waiting on the user, or with unfinished workers of its own, which
    it looks idle waiting for."""
    want = cfg.crew_finished == "close" if close is None else close

    def change(found: list[Crew], snap: Snapshot, me: Pane) -> CrewResult:
        worker = _own_worker(found, me, pane)
        agent = snap.agent_in(worker.pane) if worker.open else None
        if agent and agent.status in ("working", "blocked"):
            raise _Refused(f"{worker.pane} is {agent.status}")
        if worker.question:
            raise _Refused(f"{worker.pane} is waiting on the user: {worker.question}")
        heads = next((c for c in found if c.head and c.head.pane == worker.pane), None)
        if worker.open and heads and (busy := heads.unfinished()):
            panes = ", ".join(w.pane for w in busy)
            raise _Refused(f"{worker.pane} heads a crew with unfinished workers: {panes}")
        worker.finish(agent)
        res = CrewResult("finished", worker.pane, closed=not worker.open)
        if not (want and worker.open):
            return res
        if worker.added:
            res.note = "corral didn't open it, so its tab stays"
            return res
        if worker.unproven:
            res.note = "herdr restarted, and corral can't tell it is the tab it opened, so it stays"
            return res
        # Closed right after the look that found it idle, and only once the
        # result is on disk: closing first could lose it.
        crew.save(h.socket(), found)
        try:
            h.close_pane(worker.pane)
        except HerdrError as e:
            if e.code != "pane_not_found":
                res.error = f"finished, but its tab didn't close: {e.message}"
                return res
        worker.open, res.closed = False, True
        return res

    res = _change_crew(h, cfg, change, report)
    if res.action == "finished":
        detail = " and closed" if res.closed else (f" ({res.note})" if res.note else "")
        report(f"finished {res.pane}{detail}")
        if res.error:
            report(f"FAILED — {res.error}", error=True)
    return res


@dataclass
class _Watched:
    """The worker `crew wait` waits for, followed in memory only: other
    commands change the records meanwhile, and may drop it from them."""

    crew: str  # the id of the crew it is in
    seat: crew.Worker
    name: str = ""  # herdr's name for the agent, which another one there won't have

    def look(self, h: Herdr) -> Agent | None:
        """Its agent as it is now; None when that or its pane is gone."""
        agent = h.agent_get(self.seat.pane)
        if agent is None or agent.terminal_id != self.seat.terminal:
            # Gone, moved, or herdr restarted.
            terminal, snap = self.seat.terminal, h.snapshot()
            if not self.seat.look(snap):
                return None
            if self.seat.terminal != terminal:
                self.name = ""  # a restart drops the names
            agent = snap.agent_in(self.seat.pane)
        elif agent.pane_id:
            self.seat.pane = agent.pane_id  # asked for by the id before a move
        if agent is None or (self.name and not agent.name):
            return None
        self.name = agent.name
        return agent


def _watch(h: Herdr, pane: str) -> _Watched | None:
    """The worker of this session's crew in `pane`; None when its pane is gone,
    though the crew still has it."""
    found = crew.load(h.socket())
    workers = {c.id: list(c.workers) for c in found}
    snap = h.snapshot()
    crew.reconcile(found, snap)
    mine = _own_crew(found, h.own_pane())
    mine.workers = workers[mine.id]  # with those that just turned out to be gone
    worker = _own_worker(found, h.own_pane(), pane)
    return _Watched(mine.id, worker) if worker.open else None


def _read_screen(h: Herdr, pane: str) -> str | None:
    """What the agent's screen shows; None when it can't be read just now, as
    it started working or went away."""
    try:
        return h.agent_read(pane)
    except HerdrError as e:
        if e.code in ("agent_not_idle", "agent_not_found", "pane_not_found"):
            return None
        raise


def _claim_turn(h: Herdr, who: _Watched, seq: int) -> bool:
    """Record that the turn `seq` of this worker is reported. False when it was
    before, or when the agent has moved on since its screen was read."""
    with crew.changing(h.socket()) as found:
        agent = who.look(h)
        if agent is None or agent.status not in ("idle", "done") or agent.completion_seq != seq:
            return False
        mine = next((c for c in found if c.id == who.crew), None)
        if mine is None:  # the crew is over, so nobody can wait for it again
            return True
        if mine.reported.get(who.seat.terminal) == seq:
            return False
        mine.reported[who.seat.terminal] = seq
        return True


def crew_wait(
    h: Herdr,
    cfg: Config,
    pane: str,
    *,
    idle_ms: int,
    timeout_ms: int = WAIT_TIMEOUT_MS,
    report: Report = _quiet,
) -> WaitResult:
    """Wait until a worker of this session's crew stops, and say why (DEC-58).
    It holds no lock meanwhile, and changes nothing but which turn was last
    reported."""
    need_pane()
    who = None
    try:
        who = _watch(h, pane)
        res = _wait(h, who, idle_ms / 1000, timeout_ms / 1000) if who else WaitResult("gone")
    except (_Refused, CrewError) as e:
        action = "refused" if isinstance(e, _Refused) else "failed"
        report(f"{action.upper()} — {e}", error=True)
        return WaitResult(action, who.seat.pane if who else "", error=str(e))
    res.pane = who.seat.pane if who else pane
    report(f"{res.pane}: {res.action}")
    return res


def _wait(h: Herdr, who: _Watched, idle: float, timeout: float) -> WaitResult:
    deadline = time.monotonic() + timeout
    since: float | None = None  # when it settled, None while it isn't
    turn: int | None = None  # the turn it settled after
    reads: list[float] = []  # when to read its screen for that turn's closing line
    while True:
        agent = who.look(h)
        now = time.monotonic()
        if agent is None:
            return WaitResult("gone")
        if agent.status == "blocked":
            return WaitResult("dialog")
        if agent.status not in ("idle", "done"):
            since = None
        else:
            if since is None or agent.completion_seq != turn:
                since, turn = now, agent.completion_seq
                # Not at every look, as herdr scrolls the agent's screen to
                # read it; twice, as the end may not be drawn yet.
                reads = [now, now + WAIT_REREAD_S]
            settled = now - since >= idle
            if settled or (turn is not None and reads and now >= reads[0]):
                screen = _read_screen(h, who.seat.pane)
                if screen is not None:
                    reads = reads[1:]
                    line = closing.closing_line(screen) if turn is not None else ""
                    if turn is not None and line and _claim_turn(h, who, turn):
                        return WaitResult(
                            "done" if line.startswith("DONE") else "blocked", line=line
                        )
                    # The claim takes a moment, so look again before calling it idle.
                    still = who.look(h) if settled else None
                    if still and still.status in ("idle", "done") and still.completion_seq == turn:
                        return WaitResult("idle", tail=closing.last_lines(screen))
        if now >= deadline:
            return WaitResult("timeout")
        time.sleep(min(WAIT_POLL_S, max(deadline - now, 0)))


def crew_end(h: Herdr, cfg: Config, *, report: Report = _quiet) -> CrewResult:
    """Say the run is over. Workers still open stay listed until their tabs
    close. With none, the crew is over: it shows nowhere, and its workspaces stay
    on record for `--only-mine` alone (DEC-40)."""
    toasts: list[tuple[str, str]] = []

    def change(found: list[Crew], snap: Snapshot, me: Pane) -> CrewResult:
        mine = _own_crew(found, me)
        if not mine.ended and mine.head:
            toasts.append((f"Crew finished: {mine.head.workspace_label}", mine.goal))
        mine.ended = True
        return CrewResult("ended", left=[w.pane for w in mine.workers if w.open])

    res = _change_crew(h, cfg, change, report)
    if res.ok:
        report("run ended" + (f"; still open: {', '.join(res.left)}" if res.left else ""))
        for title, body in toasts:
            _toast(h, title, body, report)
    return res


# --- herdr's sidebar (DEC-41, DEC-42) ----------------------------------------------


@dataclass
class SyncResult:
    """Bringing herdr's sidebar to what the records say."""

    action: str  # synced | waiting (another sync is about to do it) | not-connected | failed
    changed: list[str] = field(default_factory=list)  # the panes reported
    workspaces: list[str] = field(default_factory=list)  # the workspaces reported
    view: str = ""  # the agents list's order: set | cleared | "" (as it was)
    error: str = ""


@dataclass
class PartState:
    """A part of corral's layout, in the user's herdr config."""

    name: str
    state: str  # current | outdated (an earlier corral's) | missing | customized | unknown


@dataclass
class PartChange:
    """What `corral herdr install` or `remove` does with a part of the layout."""

    name: str
    # install: added | updated | current | outdated (left alone) | customized | no-place
    # remove: removed | edited | not-corrals | missing
    action: str


@dataclass
class HerdrChange:
    """Connecting corral to herdr, or disconnecting it (DEC-42). With an action
    of "planned", "needs-yes" or "cancelled" nothing changed, and the rest says
    what would."""

    # installed | removed | current (nothing to do) | planned | needs-yes
    # (it couldn't ask) | cancelled | failed
    action: str
    plugin: str = ""  # install: linked | current; remove: removed | missing | not-corrals
    config: str = ""  # the path of herdr's config, "" when it isn't touched
    # When it failed, none unless herdr's config was changed before that.
    parts: list[PartChange] = field(default_factory=list)
    diff: str = ""  # of herdr's config
    backup: str = ""  # the path of the config as it was
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.action in ("installed", "removed", "current", "planned")


@dataclass
class HerdrStatus:
    """How far corral is connected to herdr (DEC-42)."""

    connected: bool = False  # as a sync decides it
    herdr: str | None = None  # its version; None without a herdr that says
    supported: bool = False  # it is recent enough
    plugin: str = "unknown"  # linked | disabled | missing | unknown
    config: str = ""  # the path of herdr's config
    parts: list[PartState] = field(default_factory=list)
    error: str = ""


def _plugin_state(h: Herdr) -> str:
    """corral's plugin in herdr: "linked", "disabled", "missing", or "unknown"
    when herdr can't say. Raises only without a herdr to ask."""
    try:
        enabled = h.plugins().get(sidebar.PLUGIN_ID)
    except HerdrError as e:
        if e.code == "herdr_missing":
            raise
        return "unknown"
    return "missing" if enabled is None else ("linked" if enabled else "disabled")


def herdr_connected(h: Herdr) -> bool:
    """Whether corral's herdr plugin is linked and enabled. If herdr can't
    say, it isn't: a line missing costs less than changing the sidebar of
    someone who never connected corral."""
    return _plugin_state(h) == "linked"


def _recorded(record: herdr_config.Record | None) -> dict[str, str]:
    """The text corral has on record for each part of its layout."""
    return {p.name: p.toml for p in record.parts} if record else {}


def herdr_status(h: Herdr) -> HerdrStatus:
    """What is connected. Changes nothing and needs no running server; what
    can't be read is in the result, never raised."""
    res = HerdrStatus()
    errors = []
    try:
        res.herdr = h.version() or None
        res.supported = sidebar.supported(res.herdr or "")
        res.plugin = _plugin_state(h)
        if res.plugin == "unknown":
            errors.append("herdr didn't list its plugins")
    except HerdrError as e:
        errors.append(e.message)
    res.connected = res.plugin == "linked"
    found: dict | None = None
    path = sidebar.herdr_config()
    if path is None:
        errors.append("herdr's config: its path names an unknown user")
    else:
        res.config = str(path)
        try:
            found = tomllib.loads(path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            found = {}
        except (OSError, ValueError) as e:
            errors.append(f"{path}: can't read herdr's config: {e}")
    recorded: dict[str, str] = {}
    if path is not None:
        try:
            recorded = _recorded(herdr_config.load(path))
        except EditError as e:
            errors.append(str(e))
    res.parts = [
        PartState(p.name, "unknown" if found is None else p.state(found, recorded.get(p.name, "")))
        for p in sidebar.layout()
    ]
    res.error = "; ".join(errors)
    return res


def herdr_summary(res: HerdrStatus) -> list[str]:
    """What is connected, in lines for people."""
    old = "" if res.supported or not res.herdr else f" (crews need {sidebar.MIN_HERDR} or later)"
    lines = [
        f"herdr        {res.herdr or 'unknown'}{old}",
        f"plugin       {res.plugin}",
        f"config       {config.tilde(Path(res.config)) if res.config else 'unknown'}",
    ]
    lines += [
        f"{part.title:<12} {p.state}" for part, p in zip(sidebar.layout(), res.parts, strict=True)
    ]
    if res.error:
        lines.append(f"couldn't read everything: {res.error}")
    if not res.connected:
        lines.append(
            "Not connected: corral reports nothing to herdr. `corral herdr install` connects it."
        )
    elif any(p.state != "current" for p in res.parts):
        lines.append(
            "Connected, but a part that isn't current may not show crews. `corral herdr install` "
            "adds what is missing and updates what an earlier corral added; `corral herdr print` "
            "outputs every part."
        )
    else:
        lines.append("Connected.")
    return lines


def herdr_sync(h: Herdr, config_file: Path) -> SyncResult:
    """Bring what herdr shows to what the crew records and herdr's own state
    say, reporting only what differs. The one way corral reports anything to
    herdr's sidebar, but for `herdr_remove` clearing it: nothing goes there
    unless corral is connected. Raises
    CrewError, HerdrError or ConfigError, with nothing cleared, when the
    records, herdr or the settings can't be read. The settings are read here,
    like the records: a caller's may be older than what is on disk."""
    if not herdr_connected(h):
        return SyncResult("not-connected")
    with crew.showing(h.socket()) as mine:
        if not mine:
            return SyncResult("waiting")
        if not herdr_connected(h):  # disconnected while this one waited
            return SyncResult("not-connected")
        cfg = config.load_sidebar(config_file)
        with _changing_crews(h) as (found, snap):
            pass  # reports are slow, so they wait until the records are unlocked
        found = crew.listed(found)
        want = sidebar.agents(found, snap, cfg)
        res = SyncResult("synced")
        _report(h, snap, want, sidebar.spaces(found, snap, cfg), res)
        res.view = _order_agents(h, any(sidebar.ORDER in s.values for s in want.values()))
        return res


def _report(
    h: Herdr,
    snap: Snapshot,
    panes: Mapping[str, sidebar.Shown],
    spaces: Mapping[str, dict[str, str]],
    res: SyncResult,
) -> None:
    """Bring the values and names herdr has to these: none, where nothing is
    given. What changed goes in `res`."""
    for pane in snap.panes:
        name, values = sidebar.patch(pane, panes.get(pane.id) or sidebar.Shown())
        if name is None and not values:
            continue
        try:
            h.report_pane(pane.id, sidebar.SOURCE, name, values)
        except HerdrError as e:
            if e.code != "pane_not_found":  # else it closed since the look
                raise
        else:
            res.changed.append(pane.id)
    for ws in snap.workspaces:
        values = sidebar.changes(ws.tokens, spaces.get(ws.id) or {})
        if not values:
            continue
        try:
            h.report_workspace(ws.id, sidebar.SOURCE, values)
        except HerdrError as e:
            if e.code != "workspace_not_found":  # likewise
                raise
        else:
            res.workspaces.append(ws.id)


def _order_agents(h: Herdr, grouped: bool) -> str:
    """Set corral's view of the agents list, or clear it, unless it is so
    already. Another plugin's is replaced only by a crew, and never cleared."""
    source, label = h.agent_view()
    mine = source == sidebar.VIEW_SOURCE
    if not grouped:
        if mine:
            h.clear_agent_view(sidebar.VIEW_SOURCE)
        return "cleared" if mine else ""
    want, sort = sidebar.view(sidebar.user_sort())
    if mine and label == want:
        return ""
    h.set_agent_view(sidebar.VIEW_SOURCE, want, sort)
    return "set"


def _show_crews(h: Herdr, cfg: Config, report: Report) -> None:
    """Sync after a command changed a crew, which no herdr event tells the
    plugin. Whatever goes wrong here, the command itself worked."""
    try:
        herdr_sync(h, cfg.path or config.config_path())
    except Exception as e:
        report(f"  couldn't update herdr's sidebar — {e}", error=True)


def _herdr_plugin(config_file: Path, corral: list[str] | None = None) -> tuple[Path, str]:
    """The file corral's herdr plugin is in, under the XDG data directory, and
    what it should say for this corral, or the command `corral` for it, its state
    directory and `config_file`."""
    corral = corral or sidebar.own_command(sys.argv[0])
    text = sidebar.manifest(corral, crew.state_home().absolute(), config_file.absolute())
    return config.data_dir() / "herdr-plugin" / sidebar.MANIFEST, text


def write_herdr_plugin(config_file: Path) -> Path:
    """Write corral's herdr plugin; returns its directory, for `herdr plugin
    link`."""
    target, text = _herdr_plugin(config_file)
    tmp = target.with_suffix(".tmp")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(target)
    except OSError as e:
        raise ConfigError(f"{target}: can't write corral's herdr plugin: {e}") from e
    return target.parent


def _delete_herdr_plugin(target: Path) -> None:
    """Delete the plugin's file, and its folder if nothing else is in it."""
    try:
        target.unlink(missing_ok=True)
        target.with_suffix(".tmp").unlink(missing_ok=True)
    except OSError as e:
        raise ConfigError(f"{target}: can't delete corral's herdr plugin: {e}") from e
    with suppress(OSError):
        target.parent.rmdir()


def _same_folder(root: str | None, target: Path) -> bool:
    """Whether the plugin herdr has in `root` is the one corral writes to
    `target`: another may use its id."""
    return root is not None and os.path.realpath(root) == os.path.realpath(target.parent)


Confirm = Callable[[], bool]


# --- herdr's integrations for the harnesses (DEC-55) -------------------------------


@dataclass
class IntegrationResult:
    """Installing herdr's integration for a harness, or updating it."""

    name: str
    # installed | current (nothing to do) | planned | needs-yes (it couldn't
    # ask) | cancelled | not-installed (the harness) | unknown | failed
    action: str
    command: list[str] | None = None
    before: str | None = None  # current | outdated | missing
    after: str | None = None  # the same, once it ran
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.action in ("installed", "current", "planned")


def _resumes_agents() -> bool:
    """Whether herdr is set to resume agents' conversations after a restart,
    which is what its integrations are for here. It is unless its config says
    no; one that can't be read counts as a no, as the user may have said so."""
    path = sidebar.herdr_config()
    if path is None:
        return False
    try:
        session = herdr_config.parse(path.read_bytes()).get("session")
    except FileNotFoundError:
        return True
    except (OSError, ValueError):
        return False
    return not isinstance(session, dict) or session.get("resume_agents_on_restore") is not False


def integrations(h: Herdr) -> dict[str, Integration]:
    """herdr's integration for each installed harness, to report. Empty when
    the user turned resuming agents off, or herdr can't say."""
    if not _resumes_agents():
        return {}
    try:
        found = h.integrations()
    except HerdrError:
        return {}
    return {
        x.name: found[x.integration]
        for x in harnesses.HARNESSES
        if shutil.which(x.name) and x.integration in found
    }


def integration_command(h: Herdr, name: str) -> list[str]:
    harness = harnesses.known(name)
    target = harness.integration if harness else name
    return [h.binary, "integration", "install", target]


def integration_change(h: Herdr, name: str, found: Integration) -> str:
    """What installing or updating an integration does, for the user to agree to."""
    harness = harnesses.known(name)
    title = harness.title if harness else name
    does = "updates its hook in" if found.state == "outdated" else "adds a hook to"
    where = f" ({config.tilde(Path(found.path))})" if found.path else ""
    return f"{shlex.join(integration_command(h, name))}\n    {does} {title}'s settings{where}"


def install_integrations(
    h: Herdr,
    names: Sequence[str] = (),
    *,
    confirm: Confirm | None,
    dry_run: bool = False,
    report: Report = _quiet,
) -> list[IntegrationResult]:
    """Install or update herdr's integration for the named harnesses, by
    default the installed ones, once `confirm` agrees to what `report` showed;
    None when nobody can be asked. It writes the harness's settings, so it
    never runs unasked (DEC-55). Raises HerdrError when herdr can't say what
    is installed."""
    found = h.integrations()
    names = names or [x.name for x in harnesses.HARNESSES if shutil.which(x.name)]
    results = []
    for name in dict.fromkeys(names):
        r = IntegrationResult(name, "planned")
        results.append(r)
        harness = harnesses.known(name)
        if not harness:
            r.action = "unknown"
            r.error = f"corral doesn't start {name} (only {', '.join(config.HARNESS_NAMES)})"
        elif not shutil.which(name):
            r.action, r.error = "not-installed", f"{name} is not installed"
        elif harness.integration not in found:
            r.action, r.error = "failed", f"this herdr lists no integration for {name}"
        else:
            item = found[harness.integration]
            r.before = item.state
            if r.before == "current":
                r.action = "current"
                report(f"{name}: herdr's integration is up to date")
            else:
                r.command = integration_command(h, name)
                report(f"{name}: {integration_change(h, name, item)}")
        if r.error:
            report(f"FAILED {name}: {r.error}", error=True)
    planned = [r for r in results if r.action == "planned"]
    if not planned:
        return results
    if dry_run:
        report("dry run; nothing changed")
        return results
    if confirm is None or not confirm():
        for r in planned:
            r.action = "needs-yes" if confirm is None else "cancelled"
        why = "can't ask here, so rerun with --yes to do this" if confirm is None else "cancelled"
        report(f"nothing changed: {why}", error=True)
        return results
    for r in planned:
        _install_integration(h, r)
        if r.ok:
            report(
                f"{r.name}: herdr's integration is installed; agents already running need it "
                "from their next start"
            )
        else:
            report(f"FAILED {r.name}: {r.error}", error=True)
    return results


def _install_integration(h: Herdr, r: IntegrationResult) -> None:
    harness = harnesses.known(r.name)
    target = harness.integration if harness else r.name
    try:
        h.install_integration(target)
        now = h.integrations().get(target)
    except HerdrError as e:
        r.action, r.error = "failed", e.message
        return
    r.after = now.state if now else None
    if r.after == "current":
        r.action = "installed"
    else:
        r.action, r.error = "failed", f"herdr still says that it is {r.after or 'unknown'}"


def _find_herdr_config() -> herdr_config.Found:
    path = sidebar.herdr_config()
    if path is None:
        raise EditError("herdr's config: its path names an unknown user")
    return herdr_config.read(path)


def _check_herdr_config(h: Herdr, found: herdr_config.Found, data: bytes) -> None:
    """Have herdr check what its config would be, before it is written: one bad
    key makes it drop the whole file."""
    with herdr_config.copy_of(found, data) as copy:
        wrong = h.check_config(copy).replace(str(copy), str(found.path))
    if not wrong:
        return
    if found.data is not None and h.check_config(found.path):
        raise EditError(
            f"{found.path}: `herdr config check` already finds a problem there; "
            f"fix it first:\n{wrong}"
        )
    raise EditError(f"{found.path}: herdr wouldn't accept the result:\n{wrong}")


def _reload_herdr(h: Herdr) -> str:
    """Why herdr didn't take its new config; "" when it did or isn't running."""
    try:
        return h.reload_config()
    except HerdrError as e:
        return "" if e.code == "server_not_running" else e.message or "it gave no reason"


class _Kept(EditError):
    """The new config is still there, though the change failed."""


def _put_herdr_config(h: Herdr, found: herdr_config.Found, data: bytes | None) -> str:
    """Write herdr's config (None deletes it) and have herdr read it; the
    backup's path, "" without a file before. EditError, with the old file back
    in place, when that fails."""
    backup = herdr_config.back_up(found)
    try:
        herdr_config.replace(found, data)
    except EditError:
        if backup:
            backup.unlink(missing_ok=True)
        raise
    wrong = _reload_herdr(h)
    if not wrong:
        return str(backup or "")
    if not herdr_config.put_back(found, data):
        saved = f"; the old one is in {backup}" if backup else ""
        raise _Kept(
            f"{found.path}: herdr didn't take all of the new config ({wrong}), and corral "
            f"couldn't put the old one back{saved}"
        )
    if backup:
        backup.unlink(missing_ok=True)
    _reload_herdr(h)
    raise EditError(
        f"{found.path}: herdr didn't take all of the new config, so the old one is back: {wrong}"
    )


def _show_change(res: HerdrChange, lines: list[str], report: Report) -> None:
    for line in lines:  # first: the diff is long, and a dialog shows its start
        report(line)
    if res.diff:
        report(f"{res.config}:")
        for line in res.diff.splitlines():
            report(line)


def _may_change(res: HerdrChange, confirm: Confirm | None, dry_run: bool, report: Report) -> bool:
    """Whether to go on, now that the change was shown; else `res` says why not."""
    if dry_run:
        report("dry run; nothing changed")
    elif confirm is None:
        res.action = "needs-yes"
        report("nothing changed: can't ask here, so rerun with --yes to do this", error=True)
    elif not confirm():
        res.action = "cancelled"
        report("cancelled; nothing changed", error=True)
    else:
        return True
    return False


def _failed(
    res: HerdrChange, error: object, report: Report, *, config_done: bool = False
) -> HerdrChange:
    res.action, res.error = "failed", str(error)
    if not config_done:
        res.parts = []
    report(f"FAILED: {error}", error=True)
    return res


@dataclass
class _Plan:
    """What `herdr_install` or `herdr_remove` would do, as things are now."""

    res: HerdrChange
    lines: list[str]  # what it does besides the diff, and what it leaves alone
    target: Path  # the plugin's file
    found: herdr_config.Found | None = None  # herdr's config; None when it isn't touched
    new: bytes | None = None  # what to write there; None deletes it
    record: herdr_config.Record | None = None

    def within(self, shown: _Plan) -> bool:
        """Whether this is what was shown, or a part of it: another corral may
        have linked the plugin already."""
        return (
            set(self.lines) <= set(shown.lines)
            and self.found == shown.found
            and (self.res.parts, self.res.diff) == (shown.res.parts, shown.res.diff)
        )


@dataclass
class _InstallPlan(_Plan):
    written: str | None = None  # what the plugin's file says
    added: list[herdr_config.Added] = field(default_factory=list)

    @property
    def idle(self) -> bool:
        return self.res.plugin == "current" and not self.added


@dataclass
class _RemovePlan(_Plan):
    states: dict[str, str] = field(default_factory=dict)
    linked: bool = False  # the plugin herdr has is corral's
    clear: bool = False  # take back what herdr shows

    @property
    def edit(self) -> bool:
        return "removed" in self.states.values()

    @property
    def idle(self) -> bool:
        return not self.edit and self.res.plugin != "removed" and not self.clear


def _changed_meanwhile(res: HerdrChange, report: Report) -> HerdrChange:
    res.plugin = ""
    return _failed(
        res,
        "herdr's config or corral's plugin there changed meanwhile, so corral left "
        "both alone; run this again to see what it would do now",
        report,
    )


def _unasked(part: sidebar.Part, config: dict, record: herdr_config.Record | None) -> bool:
    """Whether an update leaves `part` out: it is missing from herdr's `config`,
    and the corral that put the others there had it. The user took it out, or
    never had it from corral."""
    return part.state(config) == "missing" and (record is None or part.name in record.known)


def _plan_install(
    h: Herdr, config_file: Path, plugin_only: bool, update: bool = False
) -> _InstallPlan:
    target, text = _herdr_plugin(config_file)
    plan = _InstallPlan(HerdrChange("planned", "linked"), [], target)
    res, lines = plan.res, plan.lines
    root = h.plugin_root(sidebar.PLUGIN_ID)
    here = _same_folder(root, target)
    with suppress(OSError, ValueError):
        plan.written = target.read_text(encoding="utf-8")
    if here and herdr_connected(h) and plan.written == text:
        res.plugin = "current"
    else:
        instead = f", in place of the one in {root}" if root and not here else ""
        lines.append(f"herdr plugin: link {target.parent}{instead}")
    if plugin_only:
        return plan

    plan.found = found = _find_herdr_config()
    plan.record = herdr_config.load(found.path)
    layout = sidebar.layout()
    try:
        if update:
            had = herdr_config.parse(found.data or b"")
            layout = [p for p in layout if not _unasked(p, had, plan.record)]
        plan.new, states, plan.added = herdr_config.add(
            found.data or b"", layout, plan.record.parts if plan.record else ()
        )
    except (EditError, ValueError) as e:
        raise EditError(f"{found.path}: {e}") from None
    res.config = str(found.path)
    res.parts = [PartChange(name, action) for name, action in states.items()]
    if plan.added:
        res.diff = herdr_config.diff(found, plan.new)
    why = {
        "customized": "you have your own; `corral herdr print` has corral's",
        "no-place": "the file leaves no place to add it; `corral herdr print` has corral's",
        "outdated": "it is an older version of corral's layout that you put there or edited "
        "yourself, so corral won't change it; `corral herdr print` gives the new one to copy",
    }
    lines += [
        f"{p.title}: left alone, {why[states[p.name]]}" for p in layout if states[p.name] in why
    ]
    return plan


def herdr_install(
    h: Herdr,
    config_file: Path,
    *,
    confirm: Confirm | None,
    dry_run: bool = False,
    plugin_only: bool = False,
    offered: bool = False,
    update: bool = False,
    report: Report = _quiet,
) -> HerdrChange:
    """Link corral's herdr plugin and, unless `plugin_only`, add the layout's
    missing parts to herdr's config and update the ones an earlier corral
    added (DEC-42), once `confirm` agrees to the change shown through `report`;
    None when nobody can be asked. When corral `offered` this unasked, herdr
    checks the result only after the yes, as the copy it checks is a file
    beside its config. An `update` leaves alone a part the user took out.
    `config_file` is corral's own, for the plugin. Raises HerdrError,
    EditError, ConfigError or CrewError before anything changed."""
    version = h.version()
    if not sidebar.supported(version):
        raise EditError(f"crews need herdr {sidebar.MIN_HERDR} or later; this is {version or '?'}")
    server = h.server_version()
    if server is not None and not sidebar.supported(server):
        raise EditError(
            f"the herdr server still running is {server or 'of an unknown version'}, and crews "
            f"need {sidebar.MIN_HERDR} or later; restart it first"
        )

    shown = _plan_install(h, config_file, plugin_only, update)
    if not offered and shown.added and shown.found and shown.new is not None:
        _check_herdr_config(h, shown.found, shown.new)
    _show_change(shown.res, shown.lines, report)
    if shown.idle:
        shown.res.action = "current"
        report("nothing to do")
        return shown.res
    if not _may_change(shown.res, confirm, dry_run, report):
        return shown.res

    with herdr_config.turn():
        plan = _plan_install(h, config_file, plugin_only, update)
        res = plan.res
        if plan.idle:
            res.action = "current"
            report("nothing left to do: another corral did it meanwhile")
            return res
        if not plan.within(shown):
            return _changed_meanwhile(res, report)
        if offered and plan.added and plan.found and plan.new is not None:
            try:
                _check_herdr_config(h, plan.found, plan.new)
            except (EditError, HerdrError) as e:
                res.plugin = ""
                return _failed(res, e, report)
        if res.plugin == "linked":
            try:
                h.link_plugin(str(write_herdr_plugin(config_file)))
            except (HerdrError, ConfigError) as e:
                res.plugin = ""
                if plan.written is None:
                    with suppress(ConfigError):
                        _delete_herdr_plugin(plan.target)
                return _failed(res, f"couldn't link corral's herdr plugin: {e}", report)
        if plan.added and plan.found and plan.new is not None:
            try:
                _put_layout(h, plan.found, plan.new, plan.added, plan.record, res)
            except EditError as e:
                linked = (
                    ""
                    if res.plugin == "current"
                    else ("\ncorral's herdr plugin is linked; `corral herdr remove` takes it out")
                )
                return _failed(res, f"{e}{linked}", report)
    res.action = "installed"
    if h.available():
        try:
            herdr_sync(h, config_file)
        except Exception as e:
            report(f"couldn't show the crews in herdr yet: {e}", error=True)
    report("connected" + (f"; the old config is in {res.backup}" if res.backup else ""))
    return res


@dataclass
class HerdrLook:
    """What corral would do of itself about its connection to herdr (DEC-42)."""

    offer: bool = False  # not connected: ask whether to connect
    refresh: bool = False  # the plugin's file is another version's
    update: bool = False  # ask whether to update the layout
    outdated: list[str] = field(default_factory=list)  # the parts only the user can update
    error: str = ""


def outdated_note(look: HerdrLook) -> str:
    """For someone who put an earlier layout in herdr's config by hand."""
    return (
        f"its layout for herdr has changed since you put it in herdr's config "
        f"({', '.join(look.outdated)}); `corral herdr print` has the new one"
    )


def _keeps_plugin(h: Herdr, config_file: Path) -> bool | None:
    """Whether the plugin herdr has is this corral's to keep up to date, and
    then whether its file is: None when it isn't this corral's. It is when
    herdr has it enabled and it runs this corral, or none that is there."""
    target, text = _herdr_plugin(config_file)
    if not herdr_connected(h) or not _same_folder(h.plugin_root(sidebar.PLUGIN_ID), target):
        return None
    try:
        written = target.read_text(encoding="utf-8")
        runs = sidebar.read_manifest(written)
    except (FileNotFoundError, ValueError):
        return False  # it runs nothing
    mine = sidebar.read_manifest(text)
    if runs is None or mine is None:
        return None
    same = replace(runs, corral=mine.corral) == mine and sidebar.is_this_corral(runs.corral)
    if not same:
        return False if runs.gone() else None
    if len(runs.corral) == 1:  # another name of this corral's command is as good
        text = _herdr_plugin(config_file, runs.corral)[1]
    return written == text


def herdr_look(h: Herdr, config_file: Path) -> HerdrLook:
    """See what there is to offer, refresh, ask or tell. Changes nothing, and
    never raises: what went wrong is in the result."""
    look = HerdrLook()
    try:
        server = h.server_version() if sidebar.supported(h.version()) else ""
        if server is not None and not sidebar.supported(server):
            return look
        if sidebar.PLUGIN_ID not in h.plugins():
            look.offer = True
            return look
        current = _keeps_plugin(h, config_file)
        if current is None:
            return look
        look.refresh = not current
        plan = _plan_install(h, config_file, False, update=True)
    except HerdrError as e:
        look.error = "" if e.code == "herdr_missing" else str(e)
        return look
    except (EditError, ConfigError, CrewError, OSError) as e:
        look.error = str(e)
        return look
    titles = {p.name: p.title for p in sidebar.layout()}
    look.update = bool(plan.added)
    look.outdated = [titles[p.name] for p in plan.res.parts if p.action == "outdated"]
    return look


def herdr_refresh(h: Herdr, config_file: Path) -> bool:
    """Bring the plugin's file to this corral's version, if it still is this
    corral's to keep; whether it did. herdr reads it at each event, so there is
    nothing to tell it. Raises HerdrError, EditError or ConfigError."""
    with herdr_config.turn():
        if _keeps_plugin(h, config_file) is not False:
            return False
        write_herdr_plugin(config_file)
        return True


def stop_offering_herdr(path: Path) -> None:
    """ "Don't ask again": save the offer as off in the config file at `path`
    (DEC-42), from the file as it is now. ConfigError when it can't be saved."""
    with config.WRITING:
        cfg = config.load_file(path)
        cfg.herdr_offer = False
        config.save(cfg, path)


def _put_layout(
    h: Herdr,
    found: herdr_config.Found,
    new: bytes,
    added: list[herdr_config.Added],
    before: herdr_config.Record | None,
    res: HerdrChange,
) -> None:
    """Write the config with corral's parts, on record first: text nothing
    knows about couldn't be taken out again."""
    names = [a.name for a in added]
    kept, created = [], found.data is None
    if before and found.data is not None:
        _, states = herdr_config.take_out(found.data, before.parts, sidebar.layout())
        there = [p for p in before.parts if states[p.name] != "missing"]
        kept = [p for p in there if p.name not in names]
        created = before.created and bool(there)
    if not found.same():
        raise EditError(f"{found.path}: changed meanwhile, so corral left it alone")
    known = [p.name for p in sidebar.layout()]
    herdr_config.save(
        found.path, herdr_config.Record(str(found.real), created, [*kept, *added], known)
    )
    try:
        res.backup = _put_herdr_config(h, found, new)
    except _Kept:
        raise
    except EditError:
        herdr_config.save(found.path, before)
        raise


def _leftovers(h: Herdr) -> bool:
    """Whether herdr still shows values corral reported, though its plugin,
    without which it reports none, is gone."""
    snap = h.snapshot()
    found = [*(p.tokens for p in snap.panes), *(w.tokens for w in snap.workspaces)]
    return any(sidebar.changes(tokens, {}) for tokens in found)


def _clear_sidebar(h: Herdr) -> None:
    """Take back every value, name and order corral gave herdr: the one report
    made while not connected. In the sync's turn, so that one already running
    can't bring them back; any later one finds the plugin gone."""
    with crew.showing(h.socket(), must=True):
        if herdr_connected(h):
            return  # connected again meanwhile
        _report(h, h.snapshot(), {}, {}, SyncResult("synced"))
        _order_agents(h, False)


def _plan_remove(h: Herdr, recent: bool) -> _RemovePlan:
    """`recent`: this herdr is new enough for what corral shows."""
    target, _ = _herdr_plugin(config.config_path())
    plan = _RemovePlan(HerdrChange("planned", "missing"), [], target)
    res, lines = plan.res, plan.lines
    try:
        root = h.plugin_root(sidebar.PLUGIN_ID)
    except HerdrError:
        if recent:
            raise
        root = None  # too old to have plugins
    plan.linked = _same_folder(root, target)
    server = h.server_version()
    plan.clear = server is not None and sidebar.supported(server)
    if root is not None and not plan.linked:
        res.plugin, plan.clear = "not-corrals", False
        lines.append(
            f"herdr plugin: left alone, it is linked from {root}, not {target.parent}; "
            f"`herdr plugin unlink {sidebar.PLUGIN_ID}` takes it out"
        )
    elif plan.linked or target.exists():
        res.plugin = "removed"
        lines.append(f"herdr plugin: take out, and delete {target}")
    elif plan.clear:
        plan.clear = _leftovers(h)
    if plan.clear:
        lines.append("herdr's lists: clear the names, values and order corral gave them")

    plan.found = found = _find_herdr_config()
    plan.record = record = herdr_config.load(found.path)
    recorded = record.parts if record else []
    try:
        left, plan.states = herdr_config.take_out(found.data or b"", recorded, sidebar.layout())
    except EditError as e:
        raise EditError(f"{found.path}: {e}") from None
    res.config = str(found.path)
    res.parts = [PartChange(name, action) for name, action in plan.states.items()]
    plan.new = None if record and record.created and herdr_config.is_blank(left) else left
    if plan.edit:
        res.diff = herdr_config.diff(found, plan.new)
    why = {
        "edited": "it changed since corral added it",
        "not-corrals": "corral has no record of adding it",
    }
    titles = {p.name: p.title for p in sidebar.layout()}
    lines += [
        f"{titles.get(name, name)}: left alone, {why[action]}"
        for name, action in plan.states.items()
        if action in why
    ]
    return plan


def herdr_remove(
    h: Herdr, *, confirm: Confirm | None, dry_run: bool = False, report: Report = _quiet
) -> HerdrChange:
    """Take out what corral added (DEC-42): its text in herdr's config, by the
    record of it, then its plugin and what it reported to herdr. The crew
    records stay. Asks and raises as `herdr_install` does."""
    recent = sidebar.supported(h.version())
    shown = _plan_remove(h, recent)
    if shown.edit and shown.found and shown.new is not None:
        try:
            _check_herdr_config(h, shown.found, shown.new)
        except HerdrError as e:
            if recent or e.code != "no_config_check":
                raise
    _show_change(shown.res, shown.lines, report)
    if shown.idle:
        shown.res.action = "current"
        report("nothing to take out")
        if dry_run or not _stale(shown):
            return shown.res
    elif not _may_change(shown.res, confirm, dry_run, report):
        return shown.res

    with herdr_config.turn():
        plan = _plan_remove(h, recent)
        res, found = plan.res, plan.found
        if plan.idle:
            _forget_parts(plan, report)
            res.action = "current"
            if not shown.idle:
                report("nothing left to take out: another corral did it meanwhile")
            return res
        if shown.idle:
            return shown.res  # an install meanwhile; its record is not stale
        if not plan.within(shown):
            return _changed_meanwhile(res, report)
        if plan.edit and found:
            try:
                res.backup = _put_herdr_config(h, found, plan.new)
            except EditError as e:
                return _failed(res, e, report)
        _forget_parts(plan, report)
        try:
            if plan.linked:
                h.drop_plugin(sidebar.PLUGIN_ID)
            if plan.clear:
                _clear_sidebar(h)
            if res.plugin == "removed":
                _delete_herdr_plugin(plan.target)
        except (HerdrError, CrewError, ConfigError) as e:
            if plan.edit:
                e = f"herdr's config is done, but the rest isn't: {e}"
            return _failed(
                res, f"{e}\nrun `corral herdr remove` again", report, config_done=plan.edit
            )
    res.action = "removed"
    report("disconnected" + (f"; the old config is in {res.backup}" if res.backup else ""))
    return res


def _stale(plan: _RemovePlan) -> bool:
    """Whether the record has parts that aren't in the config any more."""
    return plan.record is not None and any(
        plan.states[p.name] != "edited" for p in plan.record.parts
    )


def _forget_parts(plan: _RemovePlan, report: Report) -> None:
    """Keep on record only the parts still in the config, edited: with the
    others there, one the user puts back later would pass for corral's. Only
    in corral's turn, as an install puts its parts on record first."""
    if plan.record is None or plan.found is None or not _stale(plan):
        return
    kept = [p for p in plan.record.parts if plan.states[p.name] == "edited"]
    try:
        herdr_config.save(plan.found.path, replace(plan.record, parts=kept))
    except EditError as e:
        report(str(e), error=True)


# --- building blocks ----------------------------------------------------------

GIT_TIMEOUT_S = 10


def in_git_work_tree(path: str) -> bool:
    """Whether git sees `path` as inside a work tree (a folder inside a repo
    counts). No git on PATH counts as outside (DEC-27)."""
    git = shutil.which("git")
    if not git:
        return False
    try:
        proc = subprocess.run(
            [git, "-C", path, "rev-parse", "--is-inside-work-tree"],
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT_S,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0 and proc.stdout.strip() == "true"


def can_run(command: str, folder: Path, report: Report) -> bool:
    """Whether a pane starting in `folder` can run a command; reports one that
    can't be parsed or whose program isn't installed, which leaves a plain
    shell (DEC-20). Asks the user's shell about a name not on PATH (DEC-49)."""
    try:
        prog = tools.missing_program(command, folder, ask=True)
    except ValueError:
        shown = " ".join(command.split())
        report(f"  skip   {shown} — can't parse this command (plain shell instead)", error=True)
        return False
    if prog:
        hint = f"; corral tools install {prog}" if tools.known(prog) else ""
        report(f"  skip   {prog} — not installed (plain shell instead{hint})", error=True)
    return not prog


def build_utility_tab(
    h: Herdr,
    cfg: Config,
    tab: str,
    root_pane: str,
    cwd: str,
    label: str,
    report: Report,
    opened: list[str] | None = None,
    *,
    focus: bool = True,
) -> tuple[str, str]:
    """Label the tab and build the configured panes from its single one, in
    list order: each later pane splits an earlier one (DEC-27). Runs each
    pane's command (a git-only pane's only inside a git work tree). Returns
    the pane left with the focus, and the commands herdr wouldn't launch and
    why ("" if none): a failure, unlike a command skipped on purpose. `opened`
    gets every pane of the tab. Without `focus` the first pane keeps the focus:
    herdr can't give it to another without switching to the workspace."""
    u = cfg.utility
    focused = u.focused() if focus else u.panes[0]
    h.rename_tab(tab, label)
    ids = {u.panes[0].name: root_pane}
    for pane in u.panes[1:]:
        # from_dict guarantees a later pane's split, direction and percent.
        assert pane.split
        assert pane.direction
        assert pane.percent
        # herdr's --ratio is the share the split pane keeps; percent is the new pane's.
        ids[pane.name] = h.split(
            ids[pane.split],
            pane.direction,
            cwd,
            focus=pane.name == focused.name,
            ratio=(100 - pane.percent) / 100,
        )
    if opened is not None:
        opened += ids.values()
    errors: list[str] = []
    in_git: bool | None = None  # asked once, and only if a git-only pane needs it
    for pane in u.panes:
        cmd = pane.command
        if not cmd:
            continue
        if pane.git_only:
            if in_git is None:
                in_git = in_git_work_tree(cwd)
            if not in_git:
                report(f"  skip   {cmd} — not in a git work tree (plain shell instead)", error=True)
                continue
        if not can_run(cmd, Path(cwd), report):
            continue
        try:
            h.pane_run(ids[pane.name], cmd)
        except HerdrError as e:
            left = f"pane {ids[pane.name]} left at a shell"
            report(f"  FAILED {cmd} — didn't launch: {e.message}; {left}", error=True)
            errors.append(f"{cmd} didn't launch: {e.message}")
    parts = " / ".join(p.command or "shell" for p in u.panes)
    report(f"  added  {label} ({parts})")
    return ids[focused.name], "; ".join(errors)


def make_agent_tab(
    h: Herdr,
    cfg: Config,
    ws: str,
    cwd: str,
    spec: str,
    *,
    new: bool = False,
    focus: bool = False,
    timeout_ms: int | None = None,
    prompt: str | None = None,
    report: Report = _quiet,
    snap: Snapshot | None = None,
) -> TabResult:
    """Create one agent tab from a "model[/effort]" spec and start its agent.

    If the workspace already has a tab of that model and effort (suffixed or
    legacy-spaced included) it is focused instead, unless `new`, which adds
    another labelled with the next free suffix ("Sonnet•medium-2").

    `prompt` is the first prompt the caller will send (prompt_tabs): a new
    tab it makes an orchestrator gets that name instead (DEC-36)."""
    key, effort = parse_spec(spec)
    try:
        model = cfg.model(key)
    except ConfigError as e:
        report(f"  FAILED {spec} — {e}", error=True)
        return TabResult(spec, "failed", error=str(e))
    snap = snap or h.snapshot()
    existing = snap.tabs_in(ws)
    want = labels.AgentLabel(model.display, effort)
    same = [t for t in existing if (p := labels.parse(t.label)) and p.same_kind(want)]

    if same and not new:
        if focus:
            h.focus_tab(same[0].id)
        report(f"  have   {same[0].label}")
        return TabResult(same[0].label, "have")

    label = labels.next_free([t.label for t in existing], model.display, effort)
    name = labels.agent_name(model.tool, label)
    if cfg.orchestrator_tab and is_orchestrator_prompt(model.tool, prompt):
        # The agent's name still says the model, and leaves the plain tab's free.
        name = labels.agent_name(model.tool, f"orch-{label}")
        label = cfg.orchestrator_tab
    _, pane = h.create_tab(ws, cwd, label)
    try:
        name = start_agent(
            h,
            name,
            model.tool,
            pane,
            timeout_ms or cfg.agent_timeout_ms,
            model.args_for(effort),
            cfg.shell_timeout_ms,
        )
    except HerdrError as e:
        report(
            f"  FAILED {label} — {model.tool} did not start; pane {pane} left at a shell",
            error=True,
        )
        report(f"         {e}", error=True)
        return TabResult(label, "failed", pane=pane, error=str(e))
    if focus:
        h.agent_focus(name)
    report(f"  added  {label} ({name}, {pane})")
    return TabResult(label, "added", agent=name, pane=pane)


# --- the file manager (DEC-25) ------------------------------------------------

OPEN_WAIT = 5.0  # seconds to wait for the opener before counting it as opened


def opener_for(
    path: str, platform: str | None = None, environ: Mapping[str, str] | None = None
) -> tuple[list[str], str]:
    """The command that opens `path` in the file manager -> (command, ""),
    or ([], why not)."""
    platform = sys.platform if platform is None else platform
    environ = os.environ if environ is None else environ
    if platform == "darwin":
        return ["open", path], ""
    if platform.startswith("linux"):
        # Without a display, xdg-open can fall back to a text browser in the terminal.
        if not (environ.get("DISPLAY") or environ.get("WAYLAND_DISPLAY")):
            return [], "no graphical session (neither DISPLAY nor WAYLAND_DISPLAY is set)"
        if not shutil.which("xdg-open"):
            return [], "xdg-open not found; install xdg-utils"
        return ["xdg-open", path], ""
    return [], f"unsupported platform: {platform}"


def open_detached(cmd: list[str], wait: float = OPEN_WAIT) -> str:
    """Run an opener in its own session, sharing no stdin/stdout/stderr with
    corral, and wait up to `wait` seconds. Returns "" when it succeeded or is
    still running, else the error: its last line of stderr.

    stderr goes to a temporary file, not a pipe: a file manager the opener
    starts inherits it, and reading a pipe would block until that quits."""
    with tempfile.TemporaryFile() as err:
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=err,
                start_new_session=True,
            )
        except OSError as e:
            return str(e)
        try:
            code = proc.wait(timeout=wait)
        except subprocess.TimeoutExpired:
            return ""  # still running: count it as opened, and leave it be
        if code == 0:
            return ""
        err.seek(0)
        lines = [ln.strip() for ln in err.read().decode(errors="replace").splitlines()]
        return next((ln for ln in reversed(lines) if ln), f"{cmd[0]} exited {code}")


# --- commands ---------------------------------------------------------------


def up(
    h: Herdr,
    cfg: Config,
    path: Path,
    *,
    label: str | None = None,
    agents: list[str] | None = None,
    no_agent: bool = False,
    dry_run: bool = False,
    new: bool = False,
    focus: bool = True,
    timeout_ms: int | None = None,
    prompt: str | None = None,
    issue: int | None = None,
    pr: int | None = None,
    report: Report = _quiet,
) -> UpResult:
    """Build a project workspace, or focus an existing one.

    no existing workspace   -> build it
    existing                -> focus it, change nothing
    new                     -> build another even if the label is taken
    path has unknown ~user  -> failed

    `prompt` goes to each agent tab built, once its agent is ready (DEC-34);
    a workspace only focused gets nothing (DEC-19).

    Run by an orchestrator, the workspace and the agents built are recorded in
    its crew, each with `issue` and `pr` (DEC-40).
    """
    prompt = check_prompt(prompt)
    expanded = expand_user(path)
    if expanded is None:
        report(f"FAILED '{path}' — no such user", error=True)
        return UpResult("", label or "", str(path), "failed", error="no such user")
    path = expanded.resolve()
    if not path.is_dir():
        raise ConfigError(f"not a directory: {path}")
    label = label or label_for(path, cfg.root)
    specs = [] if no_agent else (agents or list(cfg.default_agents))
    for s in specs:
        cfg.model(parse_spec(s)[0])  # unknown model -> ConfigError before touching herdr
    cwd = str(path)

    snap = h.snapshot()
    existing = None if new else find_workspace(snap, label, path)

    if existing:
        ws = existing.id
        label = existing.label  # a legacy basename-labelled match keeps its label
        report(f"workspace '{label}' already exists ({ws})" + (" — focusing it" if focus else ""))
        if focus and not dry_run:
            h.focus_workspace(ws)
        return UpResult(ws, label, cwd, "focused")

    if dry_run:
        report(f"no workspace '{label}' yet — dry run would build:")
        res = UpResult("", label, cwd, "planned")
        if cfg.utility.enabled:
            report(f"  build  {label} (utility)")
            res.tabs.append(TabResult(label, "build"))
        for s in specs:
            key, effort = parse_spec(s)
            model = cfg.model(key)
            lbl = labels.tab_label(model.display, effort)
            if cfg.orchestrator_tab and is_orchestrator_prompt(model.tool, prompt):
                lbl = cfg.orchestrator_tab
            report(f"  build  {lbl}")
            res.tabs.append(TabResult(lbl, "build"))
        return res

    ws, tab1, pane1 = h.create_workspace(cwd, label)
    report(f"workspace {ws} '{label}' -> {cwd}")
    _record(h, cfg, report, space=ws)
    res = UpResult(ws, label, cwd, "created")
    opened = []
    if cfg.utility.enabled:
        _, error = build_utility_tab(h, cfg, tab1, pane1, cwd, label, report, opened, focus=focus)
        res.tabs.append(TabResult(label, "failed" if error else "added", pane=pane1, error=error))
    else:
        h.rename_tab(tab1, label)
        opened.append(pane1)
    _record(h, cfg, report, others=opened)
    snap = h.snapshot()
    for s in specs:
        res.tabs.append(
            make_agent_tab(
                h, cfg, ws, cwd, s, timeout_ms=timeout_ms, prompt=prompt, report=report, snap=snap
            )
        )
        # Before its prompt: it may report at once.
        _record_tab(h, cfg, report, res.tabs[-1], issue, pr)
        snap = h.snapshot()
    if prompt is not None:
        prompt_tabs(h, res.tabs, prompt, timeout_ms or cfg.agent_timeout_ms, report)
    if focus:
        try:
            h.focus_tab(tab1)
        except HerdrError:
            h.focus_workspace(ws)
    report(f"ready: {ws}")
    return res


def go_to(h: Herdr, ws: str, label: str, path: Path, *, report: Report = _quiet) -> UpResult:
    """Switch to an open workspace, and build nothing when it is gone (DEC-59)."""
    h.focus_workspace(ws)
    report(f"switched to {ws} '{label}'")
    return UpResult(ws, label, str(path), "focused")


def workspace_cwd(snap: Snapshot, ws: str) -> str:
    return next((p.cwd for p in snap.panes if p.workspace_id == ws and p.cwd), "")


def tab(
    h: Herdr,
    cfg: Config,
    specs: list[str],
    *,
    ws: str | None = None,
    cwd: str | None = None,
    new: bool = False,
    focus: bool = True,
    timeout_ms: int | None = None,
    prompt: str | None = None,
    issue: int | None = None,
    pr: int | None = None,
    report: Report = _quiet,
) -> list[TabResult]:
    """Open agent tab(s) in ws (default: the workspace this runs in).
    `prompt` goes to each tab added, once its agent is ready (DEC-34); a tab
    only focused gets nothing. Run by an orchestrator, each tab added is
    recorded in its crew, with `issue` and `pr` (DEC-40)."""
    prompt = check_prompt(prompt)
    ws = ws or self_workspace()
    if not ws:
        raise ConfigError("no --workspace given and not running inside a herdr pane")
    for s in specs:
        cfg.model(parse_spec(s)[0])
    snap = h.snapshot()
    if not snap.workspace(ws):
        raise ConfigError(f"no workspace {ws}")
    if cwd:
        expanded = expand_user(cwd)
        if expanded is None:
            error = f"{cwd}: no such user"
            for s in specs:
                report(f"  FAILED {s} — {error}", error=True)
            return [TabResult(s, "failed", error=error) for s in specs]
        cwd = str(expanded)
    else:
        cwd = workspace_cwd(snap, ws) or str(Path.cwd())
    out = []
    for s in specs:
        out.append(
            make_agent_tab(
                h,
                cfg,
                ws,
                cwd,
                s,
                new=new,
                focus=focus,
                timeout_ms=timeout_ms,
                prompt=prompt,
                report=report,
                snap=snap,
            )
        )
        # Before its prompt: it may report at once.
        _record_tab(h, cfg, report, out[-1], issue, pr)
        snap = h.snapshot()
    if prompt is not None:
        prompt_tabs(h, out, prompt, timeout_ms or cfg.agent_timeout_ms, report)
    if focus and any(r.action == "added" for r in out):
        h.focus_workspace(ws)
    return out


def add_agent(
    h: Herdr,
    cfg: Config,
    path: Path,
    spec: str,
    *,
    label: str,
    ws: str = "",
    command: str | None = None,
    report: Report = _quiet,
) -> list[TabResult]:
    """Open a new agent tab for a project, even beside one of the same model
    and effort: in its workspace (`ws`, else the one found by `label`), or in
    a workspace built with this agent only. Moves no focus. Returns the tabs
    it opened, the agent's last: a built workspace's utility tab comes first.

    A favorite `command` goes to the new agent, and only to it, as its first
    prompt (DEC-37); when it can't, the result says why and the tab stays."""
    kind = cfg.model(parse_spec(spec)[0]).tool
    prompt = None if command is None else command_prompt(kind, command)
    if not ws and (found := find_workspace(h.snapshot(), label, path)):
        ws = found.id
    if not ws:
        built = up(
            h, cfg, path, label=label, agents=[spec], focus=False, prompt=prompt, report=report
        )
        if built.action == "created":
            return built.tabs
        if not built.workspace:
            return [TabResult(spec, "failed", error=built.error)]
        ws = built.workspace  # it appeared since the look above, so up built nothing
    return tab(
        h,
        cfg,
        [spec],
        ws=ws,
        cwd=str(path),
        new=True,
        focus=False,
        prompt=prompt,
        report=report,
    )


def resolve_agent(h: Herdr, snap: Snapshot, target: str, ws: str) -> list[tuple[str, str]]:
    """A live agent name, a pane id hosting one, or a tab label in ws
    ("Sonnet•medium-2"; the spaced legacy form matches too) -> its (pane,
    name). More than one when agent tabs share the label, as orchestrators'
    do (DEC-36)."""
    a = h.agent_get(target)
    if a:
        return [(a.pane_id, a.name)]
    want = labels.normalize(target)
    tabs = [t for t in snap.tabs_in(ws) if labels.normalize(t.label) == want] if ws else []
    return [(a.pane_id, a.name) for t in tabs if (a := snap.agent_on_tab(t.id))]


def _look_for_mine(h: Herdr) -> tuple[Snapshot, Crew | None, str]:
    """herdr as it is now, and what this session opened, in its ended runs too,
    as one crew, for `only_mine` (DEC-54); or no crew, and why nothing can be
    shown to be this session's.
    Changes no record. They are read before herdr is, so an agent recorded
    meanwhile is refused, never one that has gone taken for another."""
    if not in_pane():
        raise ConfigError("--only-mine: not running inside a herdr pane")
    found, unknown = [], ""
    try:
        found = crew.load(h.socket())
    except CrewError as e:
        unknown = str(e)
    snap = h.snapshot()
    crew.reconcile(found, snap)
    mine = crew.opened_by(found, h.own_pane())
    if mine and mine.head and mine.head.unproven:
        mine, unknown = None, "herdr restarted, and corral can't tell whose crew this session heads"
    return snap, mine, unknown or "this session heads no crew, so no record shows what it opened"


def stop(
    h: Herdr,
    cfg: Config,
    targets: list[str],
    *,
    ws: str | None = None,
    all_: bool = False,
    only_mine: bool = False,
    dry_run: bool = False,
    report: Report = _quiet,
) -> list[StopResult]:
    """Stop agents by closing the panes hosting them -- herdr's own way to
    stop an agent; there is no `herdr agent stop`.

    `all_` stops the running "Model•effort" tabs and reports every other
    agent in the workspace, such as an orchestrator, as left running (DEC-36).

    `only_mine` refuses each agent the crew records don't show this session
    opened (DEC-54)."""
    ws = ws or self_workspace()
    if all_ and targets:
        raise ConfigError("--all and explicit targets are mutually exclusive")
    if not all_ and not targets:
        raise ConfigError(
            "give a target, or --all to stop every running <Model>•<effort> tab in the workspace"
        )
    if all_ and not ws:
        raise ConfigError("no --workspace given and not running inside a herdr pane")
    snap, mine, unknown = _look_for_mine(h) if only_mine else (h.snapshot(), None, "")

    todo: list[tuple[str, str, str]] = []  # (target, pane, name)
    out: list[StopResult] = []
    left: list[str] = []  # what --all doesn't stop
    if all_:
        for t in agent_tabs(snap, ws, cfg):
            p = labels.parse(t.label)
            if t.running and p and cfg.model_by_display(p.display):
                todo.append((t.label, t.pane_id, t.name))
        stopping = {pane for _, pane, _ in todo}
        tab_label = {t.id: t.label for t in snap.tabs_in(ws)}
        for a in snap.agents:
            if a.workspace_id == ws and a.pane_id not in stopping:
                label = tab_label.get(a.tab_id, "")
                left.append(
                    " ".join(filter(None, [label, a.name and f"({a.name})", f"({a.pane_id})"]))
                )
        if not todo and not left:
            report(f"  nothing running in {ws}")
    else:
        for target in targets:
            hits = resolve_agent(h, snap, target, ws)
            if len(hits) > 1:
                panes = ", ".join(pane for pane, _ in hits)
                report(
                    f"  FAILED  {target} — label is shared by {panes}; pass a pane id", error=True
                )
                out.append(StopResult(target, action="failed", error=f"ambiguous: {panes}"))
                continue
            if not hits:
                report(
                    f"  FAILED  {target} — no live agent by that name/pane/tab-label", error=True
                )
                out.append(StopResult(target, action="failed", error="not found"))
                continue
            todo.append((target, *hits[0]))

    for target, pane, name in todo:
        tag = f"{target} ({name})" if name and name != target else target
        if only_mine and (why := mine.not_its_agent(pane, snap) if mine else unknown):
            report(f"  REFUSED {tag} ({pane}) — {why} (--only-mine)", error=True)
            out.append(StopResult(target, pane, name, "refused", why))
            continue
        if dry_run:
            report(f"  would stop {tag} ({pane})")
            out.append(StopResult(target, pane, name, "would-stop"))
            continue
        try:
            h.close_pane(pane)
            report(f"  stopped {tag} ({pane})")
            out.append(StopResult(target, pane, name, "stopped"))
        except HerdrError as e:
            report(f"  FAILED  {tag} ({pane}): {e.message}", error=True)
            out.append(StopResult(target, pane, name, "failed", e.message))
    for tag in left:
        report(f"  {'would leave' if dry_run else 'left'} running: {tag}")
    return out


def _worktrees_first(workspaces: list[Workspace]) -> list[Workspace]:
    """The order to close them in: a linked worktree's before its repository's
    main one, which herdr doesn't close while they are open."""
    return sorted(workspaces, key=lambda w: not w.linked)


def _kept_open_by(w: Workspace, still_open: list[Workspace]) -> list[Workspace]:
    """The linked worktrees' workspaces that keep herdr (0.9) from closing `w`:
    those of its repository, when `w` is the last main workspace it has."""
    if not w.repo or w.linked:
        return []
    others = [o for o in still_open if o.repo == w.repo and o.id != w.id]
    return others if all(o.linked for o in others) else []


def _worktrees_open(worktrees: list[Workspace]) -> str:
    named = ", ".join(f"{w.id} '{w.label}'" for w in worktrees)
    return "its repository's worktrees have open workspaces" + (f": {named}" if named else "")


def _why_not_closed(h: Herdr, w: Workspace, e: HerdrError) -> str:
    """What to say about herdr refusing to close `w`. Its own words for a
    worktree opened since corral looked name an option corral doesn't have."""
    if e.code != "workspace_group_close_required":
        return e.message
    try:
        now = h.workspaces()
    except HerdrError:
        now = []
    return _worktrees_open(_kept_open_by(next((o for o in now if o.id == w.id), w), now))


def close(
    h: Herdr,
    targets: list[str],
    *,
    include_self: bool = False,
    only_mine: bool = False,
    dry_run: bool = False,
    report: Report = _quiet,
) -> list[CloseResult]:
    """Close whole workspaces -- every tab, pane and agent in them. A target
    is a workspace id or an exact label; a label several workspaces share is
    refused. The workspace this runs in is refused unless include_self.

    Linked worktrees' workspaces close before their repository's main one,
    whatever the order of `targets`; the results are in that order. A main one
    fails while worktrees not closed here have workspaces: they are named, and
    never closed unasked.

    `only_mine` refuses each workspace the crew records don't show this session
    created, or that holds a pane or agent they don't show it opened (DEC-54)."""
    if not targets:
        raise ConfigError("name a workspace")
    snap, mine, unknown = _look_for_mine(h) if only_mine else (h.snapshot(), None, "")
    me = self_workspace()
    out: list[CloseResult] = []
    found: list[tuple[Workspace, CloseResult]] = []
    for target in targets:
        hits = [w for w in snap.workspaces if w.id == target] or [
            w for w in snap.workspaces if w.label == target
        ]
        res = CloseResult(target)
        out.append(res)
        if not hits:
            report(f"  FAILED '{target}' — no workspace with that id or label", error=True)
            res.action, res.error = "failed", "not found"
        elif len(hits) > 1:
            ids = ", ".join(w.id for w in hits)
            report(f"  FAILED '{target}' — label is shared by {ids}; pass an id", error=True)
            res.action, res.error = "failed", f"ambiguous: {ids}"
        else:
            found.append((hits[0], res))

    still_open = list(snap.workspaces)
    for w, res in sorted(found, key=lambda f: not f[0].linked):
        live = [a.name or a.pane_id for a in snap.agents if a.workspace_id == w.id]
        res.workspace, res.label, res.tabs, res.agents = w.id, w.label, w.tab_count, live
        detail = f"{w.tab_count} tabs, {len(live)} agent{'s' if len(live) != 1 else ''} running"
        if live:
            detail += ": " + ", ".join(live)
        if w.id == me and not include_self:
            report(
                f"  REFUSED {w.id} '{w.label}' — this is the workspace you are running "
                "from (--include-self)",
                error=True,
            )
            res.action = "refused"
        elif only_mine and (why := mine.not_its_space(w.id, snap) if mine else unknown):
            report(f"  REFUSED {w.id} '{w.label}' — {why} (--only-mine)", error=True)
            res.action, res.error = "refused", why
        elif worktrees := _kept_open_by(w, still_open):
            res.action, res.error = "failed", _worktrees_open(worktrees)
            verb = "can't close" if dry_run else "FAILED to close"
            report(f"  {verb} {w.id} '{w.label}': {res.error}", error=True)
        elif dry_run:
            report(f"  would close {w.id} '{w.label}' — {detail}")
            res.action = "would-close"
        else:
            try:
                h.close_workspace(w.id)
                report(f"  closed {w.id} '{w.label}' — {detail}")
                res.action = "closed"
            except HerdrError as e:
                res.action, res.error = "failed", _why_not_closed(h, w, e)
                report(f"  FAILED to close {w.id} '{w.label}': {res.error}", error=True)
        if res.ok:
            still_open = [o for o in still_open if o.id != w.id]
    return out


def control_tab_labels(cfg: Config) -> list[str]:
    """The labels Control Center's configured tabs get: their names, and
    `Model•effort` for an unnamed agent, with DEC-9's "-2" when a tab has it."""
    tabs = cfg.control_center.tabs
    taken = [t.name for t in tabs if t.name]
    out = []
    for t in tabs:
        label = t.name
        if not label:
            key, effort = parse_spec(t.agent)
            label = labels.next_free(taken, cfg.model(key).display, effort)
            taken.append(label)
        out.append(label)
    return out


def start_folder(folder: str) -> Path | None:
    """The folder a Control Center tab's `folder` names (DEC-31), home when
    it is unset, or None when it isn't there."""
    path = expand_user(folder or "~")
    try:
        return path if path is not None and path.is_dir() else None
    except OSError:  # a folder above it can't be read
        return None


def build_control_tab(
    h: Herdr, cfg: Config, ws: str, t: ControlTab, label: str, report: Report
) -> TabResult:
    """Open one configured Control Center tab (DEC-31). A missing folder or a
    herdr error fails this tab only, so it never raises HerdrError; a command
    whose program isn't installed leaves a plain shell and isn't a failure."""
    folder = start_folder(t.folder)
    if folder is None:
        error = f"no such folder: {t.folder or '~'}"
        report(f"  FAILED {label} — {error}", error=True)
        return TabResult(label, "failed", error=error)

    pane = agent = ""
    try:
        _, pane = h.create_tab(ws, str(folder), label)
        if t.agent:
            key, effort = parse_spec(t.agent)
            model = cfg.model(key)
            agent = start_agent(
                h,
                labels.agent_name(model.tool, label),
                model.tool,
                pane,
                cfg.agent_timeout_ms,
                model.args_for(effort),
                cfg.shell_timeout_ms,
            )
        elif t.command and can_run(t.command, folder, report):
            h.pane_run(pane, t.command)
    except HerdrError as e:
        left = f"; pane {pane} left at a shell" if pane else ""
        report(f"  FAILED {label} — {e.message}{left}", error=True)
        return TabResult(label, "failed", pane=pane, error=str(e))
    report(f"  added  {label} ({f'{agent}, {pane}' if agent else pane})")
    return TabResult(label, "added", agent=agent, pane=pane)


def _not_built(cfg: Config, res: FreshResult, e: HerdrError, report: Report) -> FreshResult:
    res.action, res.error = "failed", e.message
    report(f"FAILED to build '{cfg.control_center.label}': {e.message}", error=True)
    return res


def _build_control_center(
    h: Herdr,
    cfg: Config,
    res: FreshResult,
    tui_command: str,
    tab_labels: list[str],
    report: Report,
) -> bool:
    """Build Control Center with its Corral tab and the configured ones, into
    `res`, without switching to it. On a failure a partly built workspace is
    left as it is."""
    home = str(Path.home())
    try:
        ws, tab, pane = h.create_workspace(home, cfg.control_center.label)
        res.workspace, res.tab = ws, tab
        h.rename_tab(tab, CORRAL_TAB)
        h.pane_run(pane, tui_command)
        for t, label in zip(cfg.control_center.tabs, tab_labels, strict=True):
            res.tabs.append(build_control_tab(h, cfg, ws, t, label, report))
    except HerdrError as e:
        _not_built(cfg, res, e, report)
        return False
    report(f"built {ws} '{cfg.control_center.label}' -> {home}")
    return True


def fresh(
    h: Herdr,
    cfg: Config,
    *,
    confirm: Callable[[list[str]], bool],
    tui_command: str,
    dry_run: bool = False,
    report: Report = _quiet,
) -> FreshResult:
    """Start herdr over with one workspace (DEC-26 steps 1-5): refuse inside
    herdr, start the server if it isn't running, read every workspace, ask
    `confirm` with the working or blocked agents' names (only when there are
    any), build Control Center with a Corral tab running `tui_command` and
    the configured tabs (DEC-31), then close every workspace read before it.
    A configured tab that fails is in `tabs` and stops nothing. A dry run
    changes nothing, starts no server and asks nothing."""
    if self_workspace() or os.environ.get("HERDR_ENV") == "1":
        raise ConfigError("--fresh can't run inside herdr; run it from a plain terminal")
    tab_labels = control_tab_labels(cfg)
    res = FreshResult(started_server=not h.available())
    snap: Snapshot | None = None
    if res.started_server and dry_run:
        report("would start the herdr server")
    else:
        if res.started_server:
            if not h.start_server():
                raise HerdrError(
                    "herdr_unavailable",
                    "herdr is not on PATH, or its server didn't answer within 10 seconds",
                )
            report("started the herdr server")
        snap = h.snapshot()
        res.running = [
            a.name or a.pane_id for a in snap.agents if a.status in ("working", "blocked")
        ]
        if res.running:
            if dry_run:
                report("would ask first: " + ", ".join(res.running) + " working or blocked")
            elif not confirm(res.running):
                res.action = "cancelled"
                report("cancelled; nothing changed", error=True)
                return res

    home = str(Path.home())
    if dry_run:
        report(
            f"would build '{cfg.control_center.label}' in {home}, tab '{CORRAL_TAB}' "
            f"running {tui_command}"
        )
        for label in tab_labels:
            report(f"  build  {label}")
            res.tabs.append(TabResult(label, "build"))
    else:
        if not _build_control_center(h, cfg, res, tui_command, tab_labels, report):
            return res
        try:
            h.focus_workspace(res.workspace)
            h.focus_tab(res.tab)
        except HerdrError as e:
            return _not_built(cfg, res, e, report)

    ids = [w.id for w in snap.workspaces] if snap else []
    if ids:
        res.closed = close(h, ids, dry_run=dry_run, report=report)
    if dry_run:
        res.action = "would-reset"
    elif any(c.action != "closed" for c in res.closed):
        res.action, res.error = "failed", "some workspaces didn't close"
    else:
        res.action = "reset"
    return res


def _find_control_center(
    snap: Snapshot, known: Collection[ControlCenter], me: str
) -> Workspace | None:
    """The open Control Center, by the labels it may have been given (`known`).
    As it is about to be relabelled, a prefix alone isn't enough: another
    workspace can start with the same characters, so there has to be a Corral
    tab too. Of several, corral's own (`me`) or the only one with a full label."""
    exact = {c.label for c in known}
    found = [
        w
        for w in snap.workspaces
        if w.label in exact
        or (
            any(c.has_label(w.label) for c in known)
            and any(t.label == CORRAL_TAB for t in snap.tabs_in(w.id))
        )
    ]
    for some in (
        [w for w in found if w.id == me],
        [w for w in found if w.label in exact],
        found,
    ):
        if len(some) == 1:
            return some[0]
    if found:
        ids = ", ".join(w.id for w in found)
        raise ConfigError(f"several workspaces could be Control Center ({ids}); none was changed")
    return None


def _open_control_tabs(
    snap: Snapshot, ws: str, before: Config, cfg: Config, tab_labels: list[str]
) -> list[Tab | None]:
    """The open tab of each configured one, None for one that isn't open. A tab
    is known by its label: the one its entry had `before`, while the entry still
    runs the same or keeps that label, else the one it has now. An agent's may
    since have been renamed as an orchestrator's (DEC-36). Its agent's name then
    tells whose it is, but not that it is nobody's: herdr's name is the one it was
    started with, if corral started it. So an entry whose tab isn't found takes an
    orchestrator's of its kind that is left, rather than open a second agent."""
    tabs = cfg.control_center.tabs
    left = [t for t in snap.tabs_in(ws) if t.label != CORRAL_TAB]
    out: list[Tab | None] = [None] * len(tabs)

    def claim(i: int, is_it: Callable[[Tab], bool]) -> None:
        if out[i] is None and (tab := next(filter(is_it, left), None)):
            out[i] = tab
            left.remove(tab)

    def labelled(label: str) -> Callable[[Tab], bool]:
        return lambda tab: labels.normalize(tab.label) == labels.normalize(label)

    def led(kind: str, label: str = "") -> Callable[[Tab], bool]:
        """An orchestrator's tab with an agent of `kind`, "" for one that exited,
        started under `label` if given."""

        def is_it(tab: Tab) -> bool:
            if not tab.label or tab.label != before.orchestrator_tab:
                return False
            a = snap.agent_on_tab(tab.id)
            if a is None:
                return not kind
            return a.kind == kind and (not label or a.name == labels.agent_name(kind, label))

        return is_it

    was: dict[int, str] = {}  # the labels of the entries that had a tab before
    kinds: dict[int, str] = {}  # and what their agents are
    old = list(zip(before.control_center.tabs, control_tab_labels(before), strict=True))
    for i, t in enumerate(tabs):
        if not t.origin or t.origin[0] >= len(old):
            continue
        entry, label = old[t.origin[0]]
        same = (entry.command, entry.agent) == (t.command, t.agent) or label == tab_labels[i]
        if entry == t.origin[1] and same:
            was[i] = label
            if entry.agent:
                kinds[i] = before.model(parse_spec(entry.agent)[0]).tool
    for i, label in was.items():
        claim(i, labelled(label))
    for i, label in enumerate(tab_labels):
        claim(i, labelled(label))

    for i, kind in kinds.items():
        claim(i, led(kind, was[i]))
    for i, kind in kinds.items():
        claim(i, led(kind))
    for i in kinds:
        claim(i, led(""))
    for i, t in enumerate(tabs):  # taken out of the list and put back, say
        if t.agent and i not in was:
            claim(i, led(cfg.model(parse_spec(t.agent)[0]).tool, tab_labels[i]))
    return out


def refresh_control_center(
    h: Herdr,
    before: Config,
    cfg: Config,
    known: Collection[ControlCenter],
    *,
    ws: str | None = None,
    report: Report = _quiet,
) -> ControlResult:
    """Bring the open Control Center in line with `cfg`, just saved over
    `before` (DEC-31, DEC-61): label it, and open the configured tabs that
    aren't. `known` has the prefixes and names it may carry until then. An open
    tab is left alone whatever runs in it, but for its label when its entry was
    renamed; nothing is closed, stopped or restarted. With no Control Center
    open it does nothing. Failures are in the result, and don't stop the rest."""
    me = _own_workspace(ws, "refreshing Control Center")
    res = ControlResult()
    snap = h.snapshot()
    try:
        center = _find_control_center(snap, known, me)
    except ConfigError as e:
        res.error = str(e)
        report(f"  FAILED — {e}", error=True)
        return res
    if center is None:
        report("  no Control Center is open")
        return res

    res.workspace = center.id
    failed = []
    if center.label != (label := cfg.control_center.label):
        try:
            h.rename_workspace(center.id, label)
            report(f"  renamed {center.id} '{center.label}' to '{label}'")
        except HerdrError as e:
            failed.append(f"not renamed: {e.message}")
            report(f"  FAILED to rename {center.id} '{center.label}' — {e.message}", error=True)

    tab_labels = control_tab_labels(cfg)
    tabs = _open_control_tabs(snap, center.id, before, cfg, tab_labels)
    mine = {t.id for t in tabs if t}
    others = {labels.normalize(t.label) for t in snap.tabs_in(center.id) if t.id not in mine}
    # Every label first: a new tab may take one that an open tab gives up.
    done: dict[int, TabResult] = {}
    for i, (tab, label) in enumerate(zip(tabs, tab_labels, strict=True)):
        if tab is None:
            continue
        done[i] = TabResult(label, "have")
        want = labels.normalize(label)
        same = labels.normalize(tab.label) == want
        if same or tab.label == before.orchestrator_tab or want in others:
            continue
        try:
            h.rename_tab(tab.id, label)
            report(f"  renamed tab {tab.label} to {label}")
        except HerdrError as e:
            done[i] = TabResult(label, "failed", error=e.message)
            report(f"  FAILED to rename tab {tab.label} to {label} — {e.message}", error=True)
    for i, (t, label) in enumerate(zip(cfg.control_center.tabs, tab_labels, strict=True)):
        res.tabs.append(done.get(i) or build_control_tab(h, cfg, center.id, t, label, report))
    failed += [f"{t.label}: {t.error}" for t in res.tabs if t.failed]
    res.error = "; ".join(failed)
    return res


def _inactive(snap: Snapshot, me: str, selected: str) -> InactivePlan:
    if not snap.workspace(me):
        raise ConfigError(f"herdr doesn't list the workspace corral runs in ({me})")
    why: dict[str, str] = {}
    for w in snap.workspaces:
        running = [a for a in snap.agents if a.workspace_id == w.id and a.status != "exited"]
        if w.id == me:
            why[w.id] = "corral runs in it"
        elif running:
            why[w.id] = ", ".join(f"{a.name or a.pane_id} ({a.status})" for a in running)
        elif w.id == selected:
            why[w.id] = "selected"
    still_open = list(snap.workspaces)
    for w in _worktrees_first([w for w in snap.workspaces if w.id not in why]):
        if worktrees := _kept_open_by(w, still_open):
            why[w.id] = _worktrees_open(worktrees)
        else:
            still_open.remove(w)
    return InactivePlan(
        me,
        selected,
        [w for w in snap.workspaces if w.id not in why],
        [(w, why[w.id]) for w in snap.workspaces if w.id in why],
    )


def _own_workspace(ws: str | None, what: str) -> str:
    if me := ws or self_workspace():
        return me
    raise ConfigError(f"{what} runs only inside herdr")


def plan_close_inactive(h: Herdr, selected: str = "", ws: str | None = None) -> InactivePlan:
    """Read which workspaces have no open agent session (DEC-35), whatever the
    agents' status: only an exited one doesn't count. corral's own, `selected`,
    and a main workspace that a worktree keeps open stay too."""
    return _inactive(h.snapshot(), _own_workspace(ws, "closing the inactive ones"), selected)


def close_inactive(h: Herdr, plan: InactivePlan, *, report: Report = _quiet) -> list[CloseResult]:
    """Close the workspaces `plan` names, and only those (DEC-35). herdr is read
    again before each: one that an agent has started in since is kept. A failure
    is reported and the rest still go."""
    out = []
    for w in _worktrees_first(plan.workspaces):
        res = CloseResult(w.id, w.id, w.label, w.tab_count)
        out.append(res)
        try:
            snap = h.snapshot()
            if not snap.workspace(w.id):
                res.action = "closed"
                report(f"  {w.id} '{w.label}' was closed already")
                continue
            now = _inactive(snap, plan.me, plan.selected)
            if why := next((why for k, why in now.kept if k.id == w.id), ""):
                res.action, res.error = "kept", why
                report(f"  kept {w.id} '{w.label}' open: {why}")
                continue
            h.close_workspace(w.id)
            res.action = "closed"
            report(f"  closed {w.id} '{w.label}'")
        except HerdrError as e:
            res.action, res.error = "failed", _why_not_closed(h, w, e)
            report(f"  FAILED to close {w.id} '{w.label}': {res.error}", error=True)
    return out


def plan_teardown(
    h: Herdr, ws: str | None = None, asked: TeardownPlan | None = None
) -> TeardownPlan:
    """Read what a teardown would close (DEC-60). After a yes to `asked`, what
    it didn't list is in `new_workspaces` and `new_agents`: while there is any,
    the user has to be asked again."""
    me = _own_workspace(ws, "a teardown")
    snap = h.snapshot()
    if not snap.workspace(me):
        raise ConfigError(f"herdr doesn't list the workspace corral runs in ({me})")
    plan = TeardownPlan(me, snap.workspaces, [a for a in snap.agents if a.status != "exited"])
    if asked:
        # herdr can start another agent in the same pane
        listed = {(a.pane_id, a.kind, a.name) for a in asked.agents}
        named = {w.id for w in asked.workspaces}
        plan.new_agents = [a for a in plan.agents if (a.pane_id, a.kind, a.name) not in listed]
        plan.new_workspaces = [w for w in plan.workspaces if w.id not in named]
    return plan


def teardown(
    h: Herdr, cfg: Config, plan: TeardownPlan, *, tui_command: str, report: Report = _quiet
) -> FreshResult:
    """What `fresh` does, from inside herdr (DEC-60): build a new Control Center,
    close every workspace `plan` names with the agents in it, then switch to the
    new one and close corral's own, which ends this process. When anything didn't
    close, corral's own stays open, and nothing switches, so the log can be read."""
    res = FreshResult()
    if not _build_control_center(h, cfg, res, tui_command, control_tab_labels(cfg), report):
        return res
    me = next(w for w in plan.workspaces if w.id == plan.me)
    # herdr closes a repository's main workspace after its worktrees': after
    # corral's own, when that is one.
    after = [w for w in plan.workspaces if me.linked and w.repo == me.repo and not w.linked]
    last = [me.id, *(w.id for w in after)]
    first = [w.id for w in plan.workspaces if w.id not in last]
    if first:
        res.closed = close(h, first, report=report)
    if any(not c.ok and c.error != "not found" for c in res.closed):  # gone since is fine
        res.action, res.error = "failed", "some workspaces didn't close; corral's own stays open"
        report(f"  {res.error}", error=True)
        return res
    try:
        h.focus_workspace(res.workspace)
        h.focus_tab(res.tab)
        report("  closing corral's own workspace")
        gone = h.close_last(last)
    except HerdrError as e:
        res.action, res.error = "failed", e.message
    else:
        res.action, res.error = ("reset", "") if gone else ("failed", f"{me.id} didn't close")
    if res.error:
        report(f"FAILED to close corral's own workspace: {res.error}", error=True)
    return res


def reveal(
    h: Herdr,
    cfg: Config,
    target: str | None,
    *,
    dry_run: bool = False,
    report: Report = _quiet,
) -> RevealResult:
    """Open a folder in the file manager (DEC-25). The target is a workspace
    id, a project label, the label of a workspace that belongs to no project,
    or a directory, tried in that order; with none, the workspace this runs
    in, else the current directory. herdr is needed only to look up
    workspaces: when it isn't reachable, those steps are skipped."""
    try:
        snap: Snapshot | None = h.snapshot()
    except HerdrError:
        snap = None
    tree = scan(cfg)
    matched = match_workspaces(tree, snap) if snap else {}
    res = RevealResult(target or "")

    def folder_of(ws: str) -> str:
        """The project the workspace belongs to, else its first pane's directory."""
        rel = next((rel for rel, w in matched.items() if w.id == ws), None)
        if rel is not None:
            return str(tree.nodes[rel].path)
        return workspace_cwd(snap, ws) if snap else ""

    ws, path, err = "", "", ""
    if not target:
        me = self_workspace()
        if me and snap and snap.workspace(me):
            ws = me
        else:
            path = str(Path.cwd())
    elif snap and snap.workspace(target):
        ws = target
    elif target in tree.nodes:
        path = str(tree.nodes[target].path)
    else:
        owned = {w.id for w in matched.values()}
        orphans = (
            [w for w in snap.workspaces if w.label == target and w.id not in owned] if snap else []
        )
        if len(orphans) > 1:
            err = "ambiguous: " + ", ".join(w.id for w in orphans)
        elif orphans:
            ws = orphans[0].id
        elif (d := expand_user(target)) is not None and d.is_dir():
            path = str(d.resolve())
        elif snap:
            err = "not found"
        else:
            err = "not found; herdr isn't running, so workspaces weren't looked up"
    if ws:
        res.workspace = ws
        path = folder_of(ws)
        if not path:
            err = f"workspace {ws} has no folder"
    return _open_folder(res, path, err, dry_run=dry_run, report=report)


def reveal_folder(
    path: str | Path, *, dry_run: bool = False, report: Report = _quiet
) -> RevealResult:
    """Open this folder in the file manager as `reveal` does, with no target
    lookup and no herdr (DEC-25: the TUI's `r`). `target` and `workspace` stay
    empty, so a failure is reported by its path. It doesn't check that `path`
    is a directory: the TUI passes a scanned project's."""
    return _open_folder(RevealResult(""), str(path), "", dry_run=dry_run, report=report)


def _open_folder(
    res: RevealResult, path: str, err: str, *, dry_run: bool, report: Report
) -> RevealResult:
    """Open `path` (unless `err` already failed the target), fill in `res` and
    report its one line."""
    if not err:
        res.path = str(Path(path).resolve())
        res.command, err = opener_for(res.path)
    if not err:
        if dry_run:
            res.action = "would-open"
        else:
            err = open_detached(res.command)
            res.action = "opened"
    if err:
        res.action, res.error = "failed", err
        report(f"FAILED '{res.target or res.path or '.'}' — {err}", error=True)
        return res
    suffix = f" (workspace {res.workspace})" if res.workspace else ""
    if res.action == "opened":
        report(f"opened {res.path}{suffix}")
    else:
        report(f"would open {res.path}: {shlex.join(res.command)}{suffix}")
    return res


# --- favorites (DEC-32) --------------------------------------------------------


def _real(path: str | Path) -> Path | None:
    """path with ~ expanded and symlinks resolved, relative to the current
    directory; None for an unknown ~user (#50) or a link loop."""
    p = expand_user(path)
    try:
        return p.resolve() if p is not None else None
    except (OSError, RuntimeError):
        return None


def _by_path(tree: Tree) -> dict[Path, str]:
    """Each project's resolved path -> its label."""
    out: dict[Path, str] = {}
    for rel, p in tree.nodes.items():
        if (real := _real(p.path)) is not None:
            out.setdefault(real, rel)
    return out


def _merge_settings(base: Config, edited: Config, current: Config) -> Config:
    """`current` with the settings that differ between `base` and `edited`
    taken from `edited`. A list is one setting; the utility tab's switch and
    its panes are two, Control Center's prefix, name and tabs three, and each
    harness's is one."""

    def pick(b, e, c):
        return c if e == b else e

    def pick_fields(b, e, c, skip: tuple[str, ...] = ()):
        names = [f.name for f in fields(c) if f.name not in skip]
        return replace(c, **{n: pick(getattr(b, n), getattr(e, n), getattr(c, n)) for n in names})

    apart = ("utility", "control_center", "harnesses", "builtin_models", "path")
    merged = pick_fields(base, edited, current, apart)
    merged.utility = pick_fields(base.utility, edited.utility, current.utility)
    merged.control_center = pick_fields(
        base.control_center, edited.control_center, current.control_center
    )
    merged.harnesses = {
        name: pick(base.harnesses.get(name), edited.harnesses.get(name, h), h)
        for name, h in current.harnesses.items()
    }
    return merged


def _check_settings(cfg: Config) -> None:
    config.from_dict(config.to_data(cfg))
    if not cfg.root.is_dir():
        raise ConfigError(f"project root: {config.tilde(cfg.root)} is not a folder")


def save_settings(base: Config, edited: Config, path: Path) -> Config:
    """Save what was edited between `base` and `edited` to the config file at
    `path`, and return the settings it then holds. The file is re-read and
    only those settings change, so edits made to it since `base` was loaded
    are kept; where both changed the same setting, `edited` wins (DEC-6).
    ConfigError, with nothing written, when the file can't be read any more or
    the result isn't valid."""
    with config.WRITING:
        current = config.load_file(path)
        if base.path and not current.path:
            raise ConfigError(f"{path}: the file is gone")
        merged = _merge_settings(base, edited, current)
        try:
            _check_settings(merged)
        except ConfigError as e:
            _check_settings(edited)  # wrong whatever the file says now: say just that
            raise ConfigError(f"{e} (the config file has changed since it was opened)") from None
        config.save(merged, path)
    merged.path = path
    return merged


# --- single settings (DEC-56) --------------------------------------------------

# What `corral config get` and `set` take, and where Config has it: its field,
# or None for one of a table within it (_setting and _with_setting).
SETTINGS: dict[str, str | None] = {
    "root": "root",
    "scan_depth": "scan_depth",
    "nested_folders": "nested_folders",
    "orchestrator_tab": "orchestrator_tab",
    "refresh_seconds": "refresh_seconds",
    "agent_timeout_ms": "agent_timeout_ms",
    "shell_timeout_ms": "shell_timeout_ms",
    "utility.enabled": None,
    **{f"control_center.{key}": None for key in config.LABEL_KEYS},
    **{f"harnesses.{name}.command": None for name in config.HARNESS_NAMES},
    "plugin.install": "plugin_install",
    "herdr.offer": "herdr_offer",
    "upgrade.check": "upgrade_check",
    "tui.theme": "tui_theme",
    "crew.finished": "crew_finished",
    "crew.group": "crew_group",
    "crew.pr_toasts": "crew_pr_toasts",
}

# The lists, which they leave out, and where to change each instead.
_SCREEN = "in the TUI's settings screen (`,`), {} tab"
LISTS = {
    "favorites": "with `corral favorite [--remove] TARGET`",
    "favorite_commands": _SCREEN.format("Agents"),
    "default_agents": _SCREEN.format("Agents"),
    "models": _SCREEN.format("Models"),
    "hide_models": _SCREEN.format("Models"),
    "prune": _SCREEN.format("Advanced"),
    "prune_extra": _SCREEN.format("Advanced"),
    "control_center.tabs": _SCREEN.format("Control Center"),
    **{f"utility.{key}": _SCREEN.format("Utility") for key in ("panes", *config.SHORTHAND_KEYS)},
}

# The settings herdr's sidebar shows at once (config.load_sidebar).
_SIDEBAR_SETTINGS = ("orchestrator_tab", "crew.group")


@dataclass
class SettingResult:
    key: str
    value: bool | int | float | str  # the config file's, or the default
    file: str | None = None  # None: there is no config file
    override: str | None = None  # for `root`: what this run uses instead (DEC-5)


@dataclass
class SettingChange(SettingResult):
    before: bool | int | float | str = ""
    action: str = "unchanged"  # changed | unchanged


def _check_key(key: str) -> None:
    """ConfigError, saying where to look instead, unless `key` is in SETTINGS."""
    if key in SETTINGS:
        return
    for name, where in LISTS.items():
        if key == name or key.startswith((f"{name}.", f"{name}[")):
            raise ConfigError(
                f"{key}: `corral config get` and `set` take single values only; change "
                f"{name} {where}, or in the config file. `corral config show` prints it"
            )
    inside = [k for k in SETTINGS if k.startswith(f"{key}.")]
    if inside:
        raise ConfigError(f"{key}: a group of settings; name one: {', '.join(inside)}")
    raise ConfigError(f"unknown setting '{key}' (known: {', '.join(SETTINGS)})")


def _setting(cfg: Config, key: str) -> bool | int | float | str:
    if name := SETTINGS[key]:
        value = getattr(cfg, name)
        return str(value) if isinstance(value, Path) else value
    if key == "utility.enabled":
        return cfg.utility.enabled
    if key.startswith("control_center."):
        return getattr(cfg.control_center, key.split(".")[1])
    return cfg.harnesses[key.split(".")[1]].command


def _with_setting(cfg: Config, key: str, value: bool | int | float | str | Path) -> Config:
    if name := SETTINGS[key]:
        return replace(cfg, **{name: value})
    if key == "utility.enabled":
        return replace(cfg, utility=replace(cfg.utility, enabled=bool(value)))
    if key.startswith("control_center."):
        center = replace(cfg.control_center, **{key.split(".")[1]: str(value)})
        return replace(cfg, control_center=center)
    harness = key.split(".")[1]
    command = config.HarnessSettings(str(value))
    return replace(cfg, harnesses={**cfg.harnesses, harness: command})


def _parse_setting(key: str, text: str) -> bool | int | float | str | Path:
    """`text` as a value for `key`, held to what the settings screen's field for
    it can hold; save_settings checks the rest."""
    text = text.strip()
    default = _setting(Config(builtin_models=()), key)
    if isinstance(default, bool):
        if text not in ("true", "false"):
            raise ConfigError(f"{key}: expected true or false, got '{text}'")
        return text == "true"
    if isinstance(default, int | float):
        try:
            value = type(default)(text)
        except ValueError:
            kind = "whole number" if isinstance(default, int) else "number"
            raise ConfigError(f"{key}: expected a {kind}, got '{text}'") from None
        low, high = config.RANGES[key]
        if not low <= value <= high:
            raise ConfigError(f"{key}: use {low} to {high}")
        return value
    if any(ord(c) < 32 or ord(c) == 127 for c in text):
        raise ConfigError(f"{key}: expected one line of plain text")
    if key == "crew.finished" and text not in config.CREW_FINISHED:
        raise ConfigError(f"{key}: expected {' or '.join(config.CREW_FINISHED)}, got '{text}'")
    if key == "tui.theme" and text not in config.THEMES:
        raise ConfigError(f"{key}: expected {' or '.join(config.THEMES)}, got '{text}'")
    if key == "root":
        if not text:
            raise ConfigError("root: enter a folder")
        # Absolute: a relative one would mean another folder at the next run.
        return config.expand_root(text).absolute()
    return text


def get_setting(key: str, path: Path, override: str | None = None) -> SettingResult:
    """A single setting as the settings screen shows it: the config file's, or
    the default. `override` is the root this run uses instead, if any."""
    _check_key(key)
    cfg = config.load_file(path)
    return SettingResult(
        key,
        _setting(cfg, key),
        str(cfg.path) if cfg.path else None,
        override if key == "root" else None,
    )


def set_setting(
    h: Herdr,
    key: str,
    text: str,
    path: Path,
    override: str | None = None,
    *,
    report: Report = _quiet,
) -> SettingChange:
    """Change a single setting in the config file at `path`, checked and saved
    as the settings screen does (DEC-56). Everything starts from the file, never
    from the session's settings, so a root override can't reach it (DEC-5).
    ConfigError, with nothing written, when the value or the file is no good.
    herdr's sidebar then shows the change, if herdr runs and corral is connected."""
    _check_key(key)
    value = _parse_setting(key, text)
    base = config.load_file(path)
    saved = save_settings(base, _with_setting(base, key, value), path)
    res = SettingChange(
        key,
        _setting(saved, key),
        str(path),
        override if key == "root" else None,
        before=_setting(base, key),
    )
    if res.value != res.before:
        res.action = "changed"
        if key in _SIDEBAR_SETTINGS and h.available():
            _show_crews(h, saved, report)
    return res


def favorite_projects(cfg: Config, tree: Tree) -> list[str]:
    """The labels of the scanned projects that are favorites, in the list's
    order, each once. An entry that matches no project is skipped (DEC-32)."""
    by_path = _by_path(tree)
    out: list[str] = []
    for entry in cfg.favorites:
        rel = by_path.get(real) if (real := _real(entry)) is not None else None
        if rel is not None and rel not in out:
            out.append(rel)
    return out


def favorite(
    cfg: Config,
    targets: list[str],
    *,
    remove: bool = False,
    path: Path | None = None,
    report: Report = _quiet,
) -> FavoritesResult:
    """Add favorites, or with `remove` remove them (DEC-32). A target is a
    project label in the scan, else a directory path (~ expanded, relative to
    the current directory); `remove` also takes the path of an entry that
    matches no project, and removes every entry that matches. A new favorite
    goes last, as a ~ or absolute path. The file at `path` (default: the
    config's) is re-read and saved with only `favorites` changed, so a
    session's root override is never written (DEC-5) and edits made since
    loading are kept. When it can't be read or written, every target that
    would have changed fails and the file is untouched. One failed target
    doesn't stop the others. No herdr."""
    path = path or cfg.path or config.config_path()
    tree = scan(cfg)
    by_path = _by_path(tree)
    with config.WRITING:
        try:
            file_cfg: Config | None = config.load_file(path)
            load_error = ""
        except ConfigError as e:
            file_cfg, load_error = None, str(e)
        before = list(file_cfg.favorites if file_cfg else cfg.favorites)
        entries = list(before)
        res = FavoritesResult()
        for target in targets:
            r = FavoriteResult(target)
            res.results.append(r)
            real = _real(tree.nodes[target].path if target in tree.nodes else target)
            project = by_path.get(real) if real is not None else None
            r.project, r.path = project or "", str(real or "")
            matching = [e for e in entries if e == target or (real and _real(e) == real)]
            if real is None and not matching:  # ~nosuchuser (#50)
                r.action, r.error = "failed", "no such user"
                continue
            if remove:
                if matching:
                    entries = [e for e in entries if e not in matching]
                    r.action = "removed"
                elif project is not None:
                    r.action = "unchanged"
                else:
                    r.action, r.error = "failed", "not a project corral lists, or a favorite"
            elif project is None:
                r.action, r.error = "failed", "not a project corral lists"
            elif matching:
                r.action = "unchanged"
            else:
                entries.append(config.tilde(tree.nodes[project].path))
                r.action = "added"
        changed = [r for r in res.results if r.action in ("added", "removed")]
        error = load_error
        if changed and not error and file_cfg is not None:
            file_cfg.favorites = tuple(entries)
            try:
                config.save(file_cfg, path)
            except ConfigError as e:
                error = str(e)
        if changed and error:
            for r in changed:
                r.action, r.error = "failed", error
            entries = before
    res.favorites = entries
    for r in res.results:
        name = r.project or r.path or r.target
        if r.action == "failed":
            report(f"FAILED '{r.target}' — {r.error}", error=True)
        elif r.action == "unchanged":
            state = "a favorite" if not remove else "not a favorite"
            report(f"{name}: already {state}")
        else:
            report(f"{r.action} {name}")
    return res


def move_favorite(
    cfg: Config,
    project: str,
    step: int,
    *,
    path: Path | None = None,
    tree: Tree | None = None,
    among: Collection[str] | None = None,
) -> FavoritesResult:
    """Move the favorite `project` (a label in the scan) one place up
    (`step` -1) or down (+1) among the favorites shown, saving the list the
    way `favorite` does (DEC-32, DEC-6): the file is re-read and only
    `favorites` changes; entries that match no project keep their places.
    `among` names the projects a filter shows (None: no filter): the favorite
    trades places with the next of those, and the others keep theirs.
    The one result's action is `moved`, `unchanged` (already at that end:
    nothing is written) or `failed` (not a favorite, or the file can't be
    read or written: the list is unchanged). No herdr."""
    path = path or cfg.path or config.config_path()
    tree = tree or scan(cfg)
    by_path = _by_path(tree)
    res = FavoritesResult()
    r = FavoriteResult(project, project=project if project in tree.nodes else "")
    res.results.append(r)
    with config.WRITING:
        try:
            file_cfg = config.load_file(path)
        except ConfigError as e:
            res.favorites = list(cfg.favorites)
            r.action, r.error = "failed", str(e)
            return res
        entries = list(file_cfg.favorites)
        res.favorites = entries
        # Each entry's project, None for one that isn't shown (no match, a repeat
        # of an earlier entry's, or filtered out).
        shown: list[str | None] = []
        for e in entries:
            rel = by_path.get(real) if (real := _real(e)) is not None else None
            shown.append(rel if rel is not None and rel not in shown else None)
        if project not in shown:
            r.action, r.error = "failed", "not a favorite"
            return res
        if among is not None:
            shown = [rel if rel == project or rel in among else None for rel in shown]
        i = shown.index(project)
        j = i + step
        while 0 <= j < len(shown) and shown[j] is None:
            j += step
        if not 0 <= j < len(shown):
            r.action = "unchanged"
            return res
        moved = list(entries)
        moved[i], moved[j] = moved[j], moved[i]
        file_cfg.favorites = tuple(moved)
        try:
            config.save(file_cfg, path)
        except ConfigError as e:
            r.action, r.error = "failed", str(e)
            return res
    res.favorites = moved
    r.action = "moved"
    return res
