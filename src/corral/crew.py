"""An orchestrator's crew, as recorded on disk (DEC-40): who heads it, the
agents it opened, and what was reported about each. `corral.ops` holds the
operations; this module holds the records and how they follow herdr.

There is one file per herdr session (per server socket) under corral's XDG
state directory. `changing` is the only way to write it: a lock covers the
read, the caller's look at herdr and the write, so two corral processes can't
undo each other. The look must be taken inside the lock, as an older one would
drop a worker recorded meanwhile. Nothing slow may run in there: starting or
prompting an agent happens outside.

`reconcile` brings the records up to a herdr snapshot. A pane is followed by
its terminal id, which a move to another workspace keeps, or by its pane id,
which a herdr restart keeps. But a restarted herdr also hands a closed
workspace's ids out again, and corral gives a project's tabs the same names
each time, so after a restart only the agent's session proves that a pane is
the recorded one. Without one, matching names keep it listed, as `unproven`:
corral then never closes it.

A crew that is `over` stays in the file while its orchestrator's pane and a
workspace it created are open, only so that `--only-mine` can tell what the
session opened (DEC-54). Nothing else may show it or act on it: `listed` leaves
it out, and `headed_by` passes over it. From its end on, a crew also loses its
workspaces once herdr reports another agent session in its orchestrator's pane.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import time
import uuid
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import IO

from corral.config import expand_user
from corral.herdr import Agent, Pane, Snapshot

VERSION = 1  # of the file's format
LOCK_WAIT_S = 10.0
LOCK_POLL_S = 0.02


class CrewError(Exception):
    """The records can't be read or written."""


class Busy(CrewError):
    """Another corral holds the lock."""


@dataclass
class Seat:
    """A pane corral follows, with its names when last seen."""

    pane: str
    terminal: str = ""
    tab: str = ""
    label: str = ""  # the tab's
    workspace: str = ""
    workspace_label: str = ""
    agent: str = ""  # herdr's agent name, "" when it has none
    session: str = ""  # its agent's, last known while it was surely this pane
    unproven: bool = False  # since a herdr restart, it may be another pane
    was: list[str] = field(default_factory=list)  # pane ids it had before a move

    def look(self, snap: Snapshot) -> bool:
        """Follow this pane to where it is in `snap`; False when it is gone."""
        p = next((p for p in snap.panes if self.terminal and p.terminal_id == self.terminal), None)
        p = p or next((p for p in snap.panes if p.id == self.pane), None)
        if p is None:
            return False
        same_terminal = bool(self.terminal) and p.terminal_id == self.terminal
        if same_terminal and not self.unproven:
            proven = True
        elif self.session and p.session:
            if p.session != self.session:
                return False
            proven = True
        elif same_terminal or self._same_names(p, snap):
            proven = False
        else:
            return False
        self.unproven = not proven
        self.follow(p, snap)
        return True

    def _same_names(self, p: Pane, snap: Snapshot) -> bool:
        """Whether `p`, which has this pane's id but another terminal, looks
        like this pane after a herdr restart."""
        ws, tab = snap.workspace(p.workspace_id), snap.tab(p.tab_id)
        return (p.tab_id, tab and tab.label, ws and ws.label) == (
            self.tab,
            self.label,
            self.workspace_label,
        )

    def follow(self, p: Pane, snap: Snapshot) -> None:
        """Take `p`'s ids and names."""
        if p.id != self.pane:
            self.was = [x for x in self.was if x != p.id] + [self.pane]
        ws, tab = snap.workspace(p.workspace_id), snap.tab(p.tab_id)
        self.pane, self.terminal = p.id, p.terminal_id
        self.tab, self.label = p.tab_id, tab.label if tab else ""
        self.workspace, self.workspace_label = p.workspace_id, ws.label if ws else ""
        if (a := snap.agent_in(p.id)) and a.name:
            self.agent = a.name
        if not self.unproven:
            self.session = p.session or self.session


@dataclass
class Worker(Seat):
    added: bool = False  # by `crew add`: corral didn't open it, so never closes it
    issue: int | None = None
    pr: int | None = None
    question: str = ""  # left for the user
    asking: bool = False  # the turn that asked `question` hasn't been seen to end
    finished: bool = False  # its result is recorded
    seq: int | None = None  # herdr's completion_seq when it finished or asked
    open: bool = True  # False: finished, and its pane is gone

    def ask(self, question: str, agent: Agent | None, *, mid_turn: bool) -> None:
        """Leave `question` for the user ("" for none any more)."""
        self.question = question
        self.asking = bool(question) and mid_turn
        if question:
            self.finished = False
            self.seq = agent.completion_seq if agent else None

    def finish(self, agent: Agent | None) -> None:
        self.finished = True
        self.seq = agent.completion_seq if agent else None

    def notice(self, agent: Agent | None) -> None:
        """Drop the question, or the finish, once the agent has worked since.
        Work no look saw shows in `completion_seq`: it changes when another
        turn ends, and None (working, or idle since a restart) says nothing."""
        if agent is None or not (self.question or self.finished):
            return
        if self.asking:
            # A worker asks in the middle of a turn, which is not work since.
            if agent.status in ("idle", "done"):
                self.asking, self.seq = False, agent.completion_seq
            return
        worked = agent.status == "working" or agent.completion_seq not in (None, self.seq)
        if worked:
            self.question = ""
        if worked or agent.status == "blocked":
            self.finished = False


@dataclass
class Space:
    """A workspace an orchestrator created."""

    id: str
    label: str = ""


@dataclass
class Crew:
    id: str
    head: Seat | None = None  # None: the orchestrator is gone
    goal: str = ""
    goal_no: int = 0  # which goal set in this session it is: the highest is the latest
    ended: bool = False
    spaces: list[Space] = field(default_factory=list)
    workers: list[Worker] = field(default_factory=list)
    # The terminals of the other panes corral opened for it: utility tabs, and
    # tabs whose agent didn't start. A herdr restart drops them all, as nothing
    # then proves whose pane it is. Kept here and not in Space, whose fields an
    # older corral reads strictly.
    opened: list[str] = field(default_factory=list)
    # The ids of `spaces` recorded before a herdr restart, which may be other
    # workspaces by now: not kept once the crew is over.
    unsure: list[str] = field(default_factory=list)
    # The turn `crew wait` last reported a closing line of (DEC-58), herdr's
    # completion_seq, by the worker's terminal: a pane keeps that when it moves,
    # and a herdr restart, which counts turns anew, gives it another. Kept here
    # and not in Worker, as `opened` is.
    reported: dict[str, int] = field(default_factory=dict)

    @property
    def over(self) -> bool:
        """Whether its run ended and none of its workers is open."""
        return self.ended and not any(w.open for w in self.workers)

    def set_goal(self, text: str, crews: list[Crew]) -> None:
        """Set the run's goal, as the latest of all `crews`'."""
        self.goal = text
        self.goal_no = 1 + max((c.goal_no for c in crews), default=0)

    def worker(self, pane: str) -> Worker | None:
        """The worker in `pane`, or that was before it moved; an open one first."""
        found = [w for w in self.workers if w.pane == pane]
        found += [w for w in self.workers if pane in w.was]
        return next((w for w in found if w.open), found[0] if found else None)

    def unfinished(self) -> list[Worker]:
        return [w for w in self.workers if w.open and not w.finished]

    def not_its_agent(self, pane: str, snap: Snapshot) -> str:
        """Why `pane` can't be taken for one corral saw this crew's session
        open for an agent, with that agent or none in it; "" when it can. The
        records must be reconciled with `snap`."""
        w = next((w for w in self.workers if w.open and w.pane == pane), None)
        if w is None:
            return f"the crew records don't show that this session opened {pane}"
        if w.added:
            return f"{pane} was put in the crew with `add`: corral didn't see it opened"
        if w.unproven:
            return f"herdr restarted, and corral can't tell whether this session opened {pane}"
        # corral names every agent it starts, and herdr drops the name once the
        # agent exits, another takes the pane, or herdr restarts.
        if (a := snap.agent_in(pane)) and not a.name:
            return f"corral can't tell whether it started the agent now in {pane}"
        return ""

    def not_its_space(self, ws: str, snap: Snapshot) -> str:
        """Why workspace `ws` can't be taken for one this crew's session
        created that holds nothing else, or "" when it can."""
        if not any(s.id == ws for s in self.spaces):
            return f"the crew records don't show that this session created {ws}"
        for a in snap.agents:
            if a.workspace_id == ws and (why := self.not_its_agent(a.pane_id, snap)):
                return f"it holds an agent that may not be this session's: {why}"
        tabs = {t.id: t.label for t in snap.tabs_in(ws)}
        panes = [p for p in snap.panes if p.workspace_id == ws]
        for p in panes:
            if not (p.terminal_id and p.terminal_id in self.opened) and self.not_its_agent(
                p.id, snap
            ):
                return (
                    f"it holds a pane the crew records don't show this session opened: {p.id}, "
                    f"in tab '{tabs.get(p.tab_id, p.tab_id)}'"
                )
        if not tabs or tabs.keys() - {p.tab_id for p in panes}:
            return "herdr doesn't say what all its tabs hold"
        return ""


def new_crew(head: Seat) -> Crew:
    return Crew(uuid.uuid4().hex[:8], head)


def listed(crews: list[Crew]) -> list[Crew]:
    """The crews to show: all but those that are over."""
    return [c for c in crews if not c.over]


def _all_headed_by(crews: list[Crew], me: Pane) -> list[Crew]:
    def mine(head: Seat) -> bool:
        return head.pane == me.id or (bool(head.terminal) and head.terminal == me.terminal_id)

    return [c for c in crews if c.head and mine(c.head)]


def headed_by(crews: list[Crew], me: Pane) -> Crew | None:
    """The crew the session in pane `me` heads, not one that is over."""
    return next(iter(_all_headed_by(listed(crews), me)), None)


def opened_by(crews: list[Crew], me: Pane) -> Crew | None:
    """All that the records show the session in pane `me` opened, in this run
    and in those that are over, as one crew: a workspace of an earlier run may
    hold agents of this one. None when it heads no crew, and one with an
    `unproven` head when herdr restarted and it can't be told whose they are."""
    mine = _all_headed_by(crews, me)
    known = [c for c in mine if c.head and not c.head.unproven]
    if not known:
        return mine[0] if mine else None
    return Crew(
        known[-1].id,
        known[-1].head,
        spaces=[s for c in known for s in c.spaces],
        workers=[w for c in known for w in c.workers],
        opened=[t for c in known for t in c.opened],
    )


def reconcile(crews: list[Crew], snap: Snapshot) -> None:
    """Follow herdr: panes that moved, went away or worked, spaces that closed."""
    seats = [s for c in crews for s in (c.head, *c.workers) if s]
    terminals = {p.terminal_id for p in snap.panes}
    restarted = not any(s.terminal in terminals for s in seats)
    for c in crews:
        session = c.head.session if c.head else ""
        if c.head and not c.head.look(snap):
            c.head = None
        if c.ended and session and c.head and c.head.session != session:
            # Another agent, or a new conversation, which didn't create them.
            # Dropped now, not when the crew is over: it may start the run again.
            c.spaces = []
        c.opened = [t for t in c.opened if t in terminals]
        c.reported = {t: n for t, n in c.reported.items() if t in terminals}
        # After a restart, an id under another name is another workspace's.
        c.spaces = [
            Space(w.id, w.label)
            for s in c.spaces
            if (w := snap.workspace(s.id)) and (w.label == s.label or not restarted)
        ]
        c.unsure = [s.id for s in c.spaces if restarted or s.id in c.unsure]
        for w in c.workers:
            if not w.open:
                continue
            terminal = w.terminal
            w.open = w.look(snap)
            if w.terminal != terminal:
                w.seq = None  # a restarted herdr counts anew
            if w.open:
                w.notice(snap.agent_in(w.pane))
    prune(crews)


def vacate(crews: list[Crew], *, pane: str = "", space: str = "") -> None:
    """Drop what the records hold under the id of a pane or workspace corral
    just opened: a restarted herdr gave it the id of one that is gone."""
    for c in crews:
        if c.head and c.head.pane == pane:
            c.head = None
        c.spaces = [s for s in c.spaces if s.id != space]
        c.unsure = [i for i in c.unsure if i != space]
        for w in c.workers:
            if w.pane == pane:
                w.open = False


def prune(crews: list[Crew]) -> None:
    """Forget workers whose pane is gone, except the finished ones of a run
    still going, and crews nothing is left of. One that is over is kept for the
    workspaces that are surely its own, while its orchestrator's pane is open."""
    for c in crews:
        c.workers = [w for w in c.workers if w.open or (w.finished and not c.ended)]
        if c.over:
            sure = c.head is not None and not c.head.unproven
            c.spaces = [s for s in c.spaces if sure and s.id not in c.unsure]
    crews[:] = [
        c for c in crews if (c.head and (not c.ended or c.spaces)) or any(w.open for w in c.workers)
    ]


# --- the file ------------------------------------------------------------------


def state_home() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or "~/.local/state"
    state = expand_user(base)
    if state is None:
        raise CrewError(f"$XDG_STATE_HOME: {base}: no such user")
    return state


def records_file(socket: str) -> Path:
    """The file for the herdr session behind `socket`."""
    name = hashlib.sha256(os.path.realpath(socket).encode()).hexdigest()[:16]
    return state_home() / "corral" / "crews" / f"{name}.json"


def _from_data(data: dict) -> list[Crew]:
    if data["version"] != VERSION:
        raise CrewError(f"written by another version of corral (format {data['version']})")
    return [
        Crew(
            id=c["id"],
            head=Seat(**c["head"]) if c["head"] else None,
            goal=c["goal"],
            goal_no=c.get("goal_no", 0),  # older records have none
            ended=c["ended"],
            spaces=[Space(**s) for s in c["spaces"]],
            workers=[Worker(**w) for w in c["workers"]],
            opened=c.get("opened", []),  # as goal_no
            unsure=c.get("unsure", []),
            reported=c.get("reported", {}),
        )
        for c in data["crews"]
    ]


def load(socket: str) -> list[Crew]:
    """The crews recorded for a herdr session, as last written."""
    path = records_file(socket)
    try:
        return _from_data(json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return []
    except CrewError as e:
        raise CrewError(f"{path}: {e}") from None
    except (OSError, ValueError, LookupError, TypeError, AttributeError) as e:
        raise CrewError(f"{path}: can't read the crew records: {e}") from e


def save(socket: str, crews: list[Crew]) -> None:
    """Replace the file. Only while holding the lock (inside `changing`)."""
    path = records_file(socket)
    data = {"version": VERSION, "socket": socket, "crews": [asdict(c) for c in crews]}
    tmp = path.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    except OSError as e:
        raise CrewError(f"{path}: can't write the crew records: {e}") from e


def lock(path: Path, wait: float = LOCK_WAIT_S, what: str = "the crew records") -> IO[str]:
    """Take the lock file `path`, which guards `what`; closing it unlocks. Busy
    after `wait` seconds."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        held = path.open("w")
    except OSError as e:
        raise CrewError(f"{path}: can't write {what}: {e}") from e
    deadline = time.monotonic() + wait
    try:
        while True:
            try:
                fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return held
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise Busy(f"{path}: another corral is holding {what}") from None
                time.sleep(LOCK_POLL_S)
    except OSError as e:
        held.close()
        raise CrewError(f"{path}: can't lock {what}: {e}") from e
    except BaseException:
        held.close()
        raise


@contextmanager
def changing(socket: str) -> Generator[list[Crew]]:
    """The crews, locked, to change in place; written when the block ends
    without an exception, and only if something changed."""
    with lock(records_file(socket).with_suffix(".lock")):
        crews = load(socket)
        before = [asdict(c) for c in crews]
        yield crews
        prune(crews)
        if [asdict(c) for c in crews] != before:
            save(socket, crews)


@contextmanager
def showing(socket: str, *, must: bool = False) -> Generator[bool]:
    """One corral at a time tells herdr what the records say, and must read
    them inside: then the last to write has read the newest. At most one more
    waits for its turn. False for any other, with nothing left to do: the one
    waiting has yet to read, so it will show whatever this one would. With
    `must`, wait behind that one too: Busy instead of False.

    Not the records' own lock, which nothing slow may hold."""
    records = records_file(socket)
    try:
        queue = lock(records.with_suffix(".next"), wait=LOCK_WAIT_S if must else 0)
    except Busy:
        if must:
            raise
        queue = None
    if queue is None:
        yield False
        return
    with queue:
        turn = lock(records.with_suffix(".turn"))
    with turn:  # only now may another wait: this one is about to read
        yield True
