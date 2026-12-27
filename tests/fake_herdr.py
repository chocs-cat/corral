"""An in-memory herdr with the same methods as corral.herdr.Herdr.

Errors take the same path as real ones: herdr's {"error": {...}} document on
stderr with exit 1, parsed by corral.herdr.parse_response, so a HerdrError
from the fake carries the code the real wrapper would."""

from __future__ import annotations

import itertools
import json
import os
import re
import tomllib
from collections.abc import Mapping
from pathlib import Path

from corral.herdr import (
    Agent,
    HerdrError,
    Integration,
    Pane,
    Snapshot,
    Tab,
    Workspace,
    parse_response,
)


def fail(code: str, message: str) -> HerdrError:
    """The HerdrError real herdr would produce for this error."""
    stderr = json.dumps({"error": {"code": code, "message": message}, "id": "fake"})
    try:
        parse_response(1, "", stderr)
    except HerdrError as e:
        return e
    raise AssertionError("parse_response accepted an error")


class FakeHerdr:
    binary = "herdr"

    def __init__(self) -> None:
        self._ids = itertools.count(1)
        self.ws: dict[str, dict] = {}  # id -> {label, tokens}
        self.tabs: dict[str, dict] = {}  # id -> {ws, label}
        self.panes: dict[str, dict] = {}  # id -> {ws, tab, cwd, ran}
        self.agents: dict[str, dict] = {}  # pane -> {name, kind, args, status}
        self.focused: list[str] = []
        self.busy_once: set[str] = set()  # panes that report agent_pane_busy once
        self.busy_starts = 0  # how many agent starts, in any pane, report it first
        self.fail_start: set[str] = set()  # agent kinds that fail to start
        self.fail_run: set[str] = set()  # commands that fail to launch in a pane
        # agent name -> the statuses it reports on each read after starting,
        # the last one repeating ("busy then ready"); other agents are idle.
        self.status_seq: dict[str, list[str]] = {}
        self.get_fails: set[str] = set()  # agent names whose agent_get hits a herdr error
        self.prompts: list[tuple[str, str]] = []  # (target, text) submitted
        self.calls: list[tuple] = []
        self.unavailable = False  # the server isn't reachable
        self.server_fails = False  # start_server can't bring it up
        self.socket_path = "/fake/herdr.sock"  # which herdr session this is
        self.moved: dict[str, str] = {}  # a moved pane's old id -> its new one
        self.integrated = True  # herdr's integrations report agents' sessions
        # Its integrations by agent kind, and what installing one fails with.
        self.integrations_: dict[str, Integration] = {}
        self.integration_error = ""
        self.given: set[str] = set()  # every workspace, tab and pane id so far
        self.free: list[str] = []  # those a restart made free again
        self.linked: dict[str, bool] = {}  # herdr plugins, and whether each is enabled
        self.roots: dict[str, str] = {}  # the folder each is linked from
        self.plugins_fail = False
        self.toasts: list[tuple[str, str]] = []  # (title, body)
        self.toasts_fail = False
        self.screens: dict[str, str] = {}  # pane -> what `agent_read` shows of it
        self.view: dict = {}  # the agents list's active view: source, label, sort

    def _id(self, prefix: str) -> str:
        again = next((i for i in self.free if i.removeprefix(prefix).isdigit()), None)
        if again:
            self.free.remove(again)
        new = again or f"{prefix}{next(self._ids)}"
        self.given.add(new)
        return new

    # reads

    def available(self) -> bool:
        return not self.unavailable

    def unreachable(self) -> HerdrError:
        return fail("herdr_unavailable", "herdr is not running")

    def start_server(self, timeout: float = 10.0) -> bool:
        if self.available():
            return True
        if self.server_fails:
            return False
        self.calls.append(("start_server",))
        self.unavailable = False
        return True

    def socket(self) -> str:
        return self.socket_path

    def agent_kinds(self) -> list[str]:
        return ["claude", "codex", "gemini"]

    def integrations(self) -> dict[str, Integration]:
        return dict(self.integrations_)

    def install_integration(self, kind: str) -> None:
        self.calls.append(("install_integration", kind))
        if self.integration_error:
            raise fail("", self.integration_error)
        self.integrations_[kind] = Integration("current", "v11", self.integrations_[kind].path)

    def workspaces(self) -> list[Workspace]:
        if self.unavailable:
            raise fail("herdr_unavailable", "herdr is not running")
        return [
            Workspace(
                i,
                w["label"],
                "idle",
                sum(1 for t in self.tabs.values() if t["ws"] == i),
                tokens=dict(w["tokens"]),
                repo=w.get("repo", ""),
                linked=w.get("linked", False),
            )
            for i, w in self.ws.items()
        ]

    def snapshot(self) -> Snapshot:
        if self.unavailable:
            raise fail("herdr_unavailable", "herdr is not running")
        return Snapshot(
            self.workspaces(),
            [Tab(i, t["ws"], t["label"]) for i, t in self.tabs.items()],
            [self._pane_info(i) for i in self.panes],
            [
                Agent(
                    pane,
                    self.panes[pane]["tab"],
                    self.panes[pane]["ws"],
                    a["kind"],
                    a["status"],
                    a["name"],
                    self.panes[pane]["cwd"],
                    a["seq"],
                    self.panes[pane]["terminal"],
                )
                for pane, a in self.agents.items()
            ],
        )

    def _pane_info(self, pane: str) -> Pane:
        p = self.panes[pane]
        return Pane(
            pane,
            p["ws"],
            p["tab"],
            p["cwd"],
            p["terminal"],
            p["session"],
            p["name"],
            dict(p["tokens"]),
        )

    def plugins(self) -> dict[str, bool]:
        if self.plugins_fail:
            raise fail("", "unrecognized subcommand 'list'")
        return dict(self.linked)

    def version(self) -> str:
        return "0.9.5"

    def server_version(self) -> str | None:
        return None if self.unavailable else "0.9.5"

    def plugin_root(self, plugin: str) -> str | None:
        self.plugins()
        return self.roots.get(plugin, "/elsewhere") if plugin in self.linked else None

    def link_plugin(self, folder: str) -> None:
        plugin = tomllib.loads(Path(folder, "herdr-plugin.toml").read_text())["id"]
        self.linked[plugin], self.roots[plugin] = True, folder

    def drop_plugin(self, plugin: str) -> None:
        self.calls.append(("drop_plugin", plugin))
        if self.linked.pop(plugin, None) and self.view.get("source") == f"plugin:{plugin}":
            self.view = {}

    def check_config(self, path: str | os.PathLike[str]) -> str:
        return ""

    def reload_config(self) -> str:
        return ""

    def agent_view(self) -> tuple[str, str]:
        return self.view.get("source", ""), self.view.get("label", "")

    def own_pane(self) -> Pane:
        if self.unavailable:
            raise fail("herdr_unavailable", "herdr is not running")
        me = os.environ["HERDR_PANE_ID"]
        while me in self.moved:  # herdr keeps the old id as an alias
            me = self.moved[me]
        self._need("pane", self.panes, me)
        return self._pane_info(me)

    def own_tab(self) -> str:
        return self.own_pane().tab_id

    # what happens in herdr without corral

    def turn(self, pane: str, *statuses: str) -> None:
        """The agent goes through `statuses`. completion_seq as herdr 0.9.5
        gives it: set when a working or blocked agent stops, else None."""
        a = self.agents[pane]
        for status in statuses:
            ended = status in ("idle", "done") and a["status"] in ("working", "blocked")
            a["seq"] = next(self._ids) if ended else None
            a["status"] = status

    def group(self, main: str, *worktrees: str) -> None:
        """Make `worktrees` the workspaces of linked worktrees of `main`'s
        repository, as `herdr worktree create` does."""
        self.ws[main].update(repo=f"/{main}/.git", linked=False)
        for ws in worktrees:
            self.ws[ws].update(repo=f"/{main}/.git", linked=True)

    def move_pane(self, pane: str, ws: str) -> str:
        """Move a pane to a new tab of `ws`: a new id, the same terminal."""
        p = self.panes.pop(pane)
        label = self.tabs.pop(p["tab"])["label"]
        tab = self._id(f"{ws}:t")
        self.tabs[tab] = {"ws": ws, "label": label}
        new = self.moved[pane] = self._id(f"{ws}:p")
        self.panes[new] = {**p, "ws": ws, "tab": tab}
        if pane in self.agents:
            self.agents[new] = self.agents.pop(pane)
        return new

    def restart(self) -> None:
        """Restart the server: the same ids, new terminals, and agents resumed
        in their sessions without their names. The ids of what had closed are
        free to be given out again, lowest first."""
        self.moved.clear()
        self.view = {}
        gone = self.given - {*self.ws, *self.tabs, *self.panes}
        self.free = sorted(gone, key=lambda i: int(re.split(r"\D+", i)[-1]))
        for p in self.panes.values():
            p.update(terminal=self._terminal(), name="", tokens={})
        for w in self.ws.values():
            w["tokens"] = {}
        for a in self.agents.values():
            a.update(name="", status="idle", seq=None)

    # writes

    def _need(self, kind: str, table: dict, id_: str) -> dict:
        if id_ not in table:
            raise fail(f"{kind}_not_found", f"{kind} {id_} not found")
        return table[id_]

    def _terminal(self) -> str:
        return f"term{next(self._ids)}"  # never given twice

    def _pane(self, ws: str, tab: str, cwd: str) -> str:
        pid = self._id(f"{ws}:p")
        self.panes[pid] = {
            "ws": ws,
            "tab": tab,
            "cwd": cwd,
            "ran": [],
            "terminal": self._terminal(),
            "session": "",
            "name": "",
            "tokens": {},
        }
        return pid

    def create_workspace(self, cwd: str, label: str) -> tuple[str, str, str]:
        ws = self._id("w")
        self.ws[ws] = {"label": label, "tokens": {}}
        tab = self._id(f"{ws}:t")
        self.tabs[tab] = {"ws": ws, "label": "1"}
        return ws, tab, self._pane(ws, tab, cwd)

    def create_tab(self, ws: str, cwd: str, label: str) -> tuple[str, str]:
        self._need("workspace", self.ws, ws)
        tab = self._id(f"{ws}:t")
        self.tabs[tab] = {"ws": ws, "label": label}
        return tab, self._pane(ws, tab, cwd)

    def split(self, pane: str, direction: str, cwd: str, *, focus: bool, ratio: float = 0.5) -> str:
        p = self._need("pane", self.panes, pane)
        self.calls.append(("split", pane, direction, ratio))
        new = self._pane(p["ws"], p["tab"], cwd)
        if focus:
            self.focused.append(new)
        return new

    def report_pane(
        self, pane: str, source: str, name: str | None, values: Mapping[str, str | None]
    ) -> None:
        self.calls.append(("report_pane", pane))
        p = self._need("pane", self.panes, pane)
        if name is not None:
            p["name"] = name
        self._set_tokens(p, values)

    def report_workspace(self, ws: str, source: str, values: Mapping[str, str | None]) -> None:
        self.calls.append(("report_workspace", ws))
        self._set_tokens(self._need("workspace", self.ws, ws), values)

    @staticmethod
    def _set_tokens(where: dict, values: Mapping[str, str | None]) -> None:
        merged = {**where["tokens"], **values}
        where["tokens"] = {k: v for k, v in merged.items() if v is not None}

    def notify(self, title: str, body: str) -> None:
        self.calls.append(("notify", title))
        if self.toasts_fail:
            raise fail("internal", "no toasts today")
        self.toasts.append((title, body))

    def set_agent_view(self, source: str, label: str, sort: list[dict]) -> None:
        self.calls.append(("set_agent_view", source))
        if not self.linked.get(source.removeprefix("plugin:")):
            raise fail("plugin_not_found", "plugin not found")
        self.view = {"source": source, "label": label, "sort": sort}

    def clear_agent_view(self, source: str) -> None:
        self.calls.append(("clear_agent_view", source))
        if self.view.get("source") == source:
            self.view = {}

    def listed(self) -> list[str]:
        """The panes with an agent, as the agents list orders them."""

        def key(pane: str) -> list:
            out = []
            for s in self.view.get("sort", []):
                f, p = s["field"], self.panes[pane]
                if isinstance(f, dict):
                    v = p["tokens"].get(f["token"])
                    out.append((v is None, v or ""))
                elif f == "attention":
                    out.append((False, self.agents[pane]["status"] != "blocked"))
                elif f == "workspace_order":
                    out.append((False, list(self.ws).index(p["ws"])))
            return out

        return sorted((p for p in self.panes if p in self.agents), key=key)

    def pane_run(self, pane: str, command: str) -> None:
        p = self._need("pane", self.panes, pane)
        if command in self.fail_run:
            raise fail("internal", "can't launch it")
        p["ran"].append(command)

    def rename_workspace(self, ws: str, label: str) -> None:
        self._need("workspace", self.ws, ws)["label"] = label

    def rename_tab(self, tab: str, label: str) -> None:
        self._need("tab", self.tabs, tab)["label"] = label

    def focus_tab(self, tab: str) -> None:
        self._need("tab", self.tabs, tab)
        self.focused.append(tab)

    def focus_workspace(self, ws: str) -> None:
        self._need("workspace", self.ws, ws)
        self.focused.append(ws)

    def close_pane(self, pane: str) -> None:
        self._need("pane", self.panes, pane)
        tab = self.panes.pop(pane)["tab"]
        self.agents.pop(pane, None)
        if not any(p["tab"] == tab for p in self.panes.values()):
            self.tabs.pop(tab, None)

    def close_tab(self, tab: str) -> None:
        self._need("tab", self.tabs, tab)
        self.tabs.pop(tab)
        for pid in [p for p, v in self.panes.items() if v["tab"] == tab]:
            self.panes.pop(pid)
            self.agents.pop(pid, None)

    def close_workspace(self, ws: str) -> None:
        w = self._need("workspace", self.ws, ws)
        if w.get("repo") and not w["linked"]:
            # herdr 0.9.5 refuses only a repository's last main workspace.
            rest = [o for i, o in self.ws.items() if i != ws and o.get("repo") == w["repo"]]
            if rest and all(o["linked"] for o in rest):
                raise fail(
                    "workspace_group_close_required",
                    "workspace has linked worktree workspaces; use --group "
                    "(close_group=true in the API) to close the group",
                )
        self.ws.pop(ws)
        for t in [t for t, v in self.tabs.items() if v["ws"] == ws]:
            self.close_tab(t)

    def close_last(self, workspaces: list[str], timeout: float = 10.0) -> bool:
        for ws in workspaces:
            self.close_workspace(ws)
        return True

    def agent_start(
        self, name: str, kind: str, pane: str, timeout_ms: int, args: list[str]
    ) -> None:
        self.calls.append(("agent_start", name, kind, pane, tuple(args)))
        self._need("pane", self.panes, pane)
        if pane in self.busy_once or self.busy_starts:
            self.busy_once.discard(pane)
            self.busy_starts = max(0, self.busy_starts - 1)
            raise fail("agent_pane_busy", f"pane {pane} is not an available shell")
        if kind in self.fail_start:
            raise fail("agent_start_failed", "did not start")
        if any(a["name"] == name for a in self.agents.values()):
            raise fail("agent_name_taken", f"agent name {name} is already in use")
        self.agents[pane] = {
            "name": name,
            "kind": kind,
            "args": args,
            "status": "idle",
            "seq": None,
        }
        if self.integrated:
            self.panes[pane]["session"] = f"{kind}:session-{next(self._ids)}"

    def _advance(self, pane: str) -> None:
        """One status read of the agent in `pane`: take its next scripted status."""
        seq = self.status_seq.get(self.agents[pane]["name"])
        if seq:
            self.agents[pane]["status"] = seq.pop(0) if len(seq) > 1 else seq[0]

    def _agent(self, target: str) -> Agent:
        for pane, a in self.agents.items():
            if target in (a["name"], pane):
                self._advance(pane)
                p = self.panes[pane]
                return Agent(
                    pane,
                    p["tab"],
                    p["ws"],
                    a["kind"],
                    a["status"],
                    a["name"],
                    p["cwd"],
                    a["seq"],
                    p["terminal"],
                )
        raise fail("agent_not_found", f"agent target {target} not found")

    def agent_focus(self, target: str) -> None:
        self._agent(target)
        self.focused.append(target)

    def agent_get(self, target: str) -> Agent | None:
        if any(
            self.agents[p]["name"] in self.get_fails
            for p in self.agents
            if target in (p, self.agents[p]["name"])
        ):
            raise fail("herdr_unavailable", "herdr is not running")
        try:
            return self._agent(target)
        except HerdrError as e:  # as corral.herdr.Herdr.agent_get
            if e.code == "agent_not_found":
                return None
            raise

    def agent_prompt(self, target: str, text: str) -> None:
        self.calls.append(("agent_prompt", target, text))
        a = self._agent(target)
        if a.status == "blocked":
            raise fail("agent_blocked", f"agent {target} is blocked")
        self.prompts.append((target, text))

    def agent_read(self, target: str, lines: int = 200) -> str:
        a = self._agent(target)
        self.calls.append(("agent_read", target))
        if a.status not in ("idle", "done"):
            raise fail("agent_not_idle", f"cannot read {lines} lines while {target} is {a.status}")
        return self.screens.get(a.pane_id, "")
