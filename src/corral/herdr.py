"""A thin, typed wrapper over the herdr CLI.

Every call shells out to `herdr ...` and parses its JSON. Failures come back
as {"error": {"code", "message"}} on stderr with a non-zero exit and are
raised as HerdrError with that code, so callers can match on e.g.
"agent_pane_busy".
"""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import time
from collections.abc import Mapping
from dataclasses import dataclass, field

# Agent kinds herdr 0.9.5 can start, for when `herdr agent start --help` can't
# be read.
AGENT_KINDS = (
    "claude", "codex", "gemini", "opencode", "cursor", "copilot", "amp", "pi", "devin",
    "agy", "cline", "omp", "mastracode", "kimi", "kiro", "droid", "grok", "hermes",
    "kilo", "qodercli", "qwen", "letta", "maki", "muse",
)  # fmt: skip


SOCKET_TIMEOUT_S = 5.0

# A line of `herdr integration status`, which has no JSON form (0.9.5):
# "claude: outdated (v9 < v11) (/home/me/.claude/hooks/herdr-agent-state.sh)".
_INTEGRATION = re.compile(
    r"^([\w-]+)(?: \(experimental\))?: (current|outdated|not installed)"
    r"(?: \(([^()/]*)\))? \((.+)\)$",
    re.M,
)


class HerdrError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}" if code else message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Workspace:
    id: str
    label: str
    agent_status: str = ""
    tab_count: int = 0
    focused: bool = False
    # Display only, and lost when herdr restarts: the values reported by name.
    tokens: Mapping[str, str] = field(default_factory=dict, hash=False)
    # The repository whose worktrees herdr groups it with, "" for none, and
    # whether it is one of the linked worktrees or a main workspace.
    repo: str = ""
    linked: bool = False


@dataclass(frozen=True)
class Tab:
    id: str
    workspace_id: str
    label: str
    agent_status: str = ""


@dataclass(frozen=True)
class Pane:
    id: str
    workspace_id: str
    tab_id: str
    cwd: str = ""
    terminal_id: str = ""  # kept when the pane moves; new after a server restart
    # Its agent's own session, when herdr's integration for that agent reports
    # it. A restarted herdr has it before the agent itself is back.
    session: str = ""
    # Display only, and lost when herdr restarts: the agent's name when someone
    # reported one, and the values reported by name.
    display: str = ""
    tokens: Mapping[str, str] = field(default_factory=dict, hash=False)


@dataclass(frozen=True)
class Agent:
    pane_id: str
    tab_id: str
    workspace_id: str
    kind: str
    status: str
    name: str = ""
    cwd: str = ""
    # Changes when another turn ends; None while working, and when idle
    # without having ended one.
    completion_seq: int | None = None
    terminal_id: str = ""  # its pane's


@dataclass(frozen=True)
class Integration:
    """herdr's integration for an agent: the hook that reports its sessions."""

    state: str  # current | outdated | missing
    versions: str = ""  # "v11", or "v9 < v11" when outdated; "" when missing
    path: str = ""  # the hook's file, there or not


@dataclass(frozen=True)
class Snapshot:
    workspaces: list[Workspace]
    tabs: list[Tab]
    panes: list[Pane]
    agents: list[Agent]

    def tabs_in(self, ws: str) -> list[Tab]:
        return [t for t in self.tabs if t.workspace_id == ws]

    def agent_on_tab(self, tab_id: str) -> Agent | None:
        return next((a for a in self.agents if a.tab_id == tab_id), None)

    def agent_in(self, pane: str) -> Agent | None:
        return next((a for a in self.agents if a.pane_id == pane), None)

    def tab(self, tab_id: str) -> Tab | None:
        return next((t for t in self.tabs if t.id == tab_id), None)

    def workspace(self, ws: str) -> Workspace | None:
        return next((w for w in self.workspaces if w.id == ws), None)


def _json_doc(text: str) -> dict:
    text = text.strip()
    try:
        doc = json.loads(text) if text else {}
    except ValueError:
        return {}
    return doc if isinstance(doc, dict) else {}


def parse_response(returncode: int, stdout: str, stderr: str) -> dict:
    """One herdr invocation's output -> its "result", or HerdrError.

    herdr prints results to stdout but its {"error": {"code", "message"}}
    document to stderr, so the error is looked for in stderr, then stdout."""
    out, err = _json_doc(stdout), _json_doc(stderr)
    error = err.get("error") or out.get("error")
    if returncode != 0 or error:
        error = error if isinstance(error, dict) else {}
        raise HerdrError(
            error.get("code") or "",
            error.get("message") or (stderr or stdout).strip() or f"exit {returncode}",
        )
    return out.get("result", {})


def _refused(path: str) -> bool:
    """Whether the system forbids this process to connect to a socket, which
    is not the same as nobody listening on it."""
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(SOCKET_TIMEOUT_S)
            s.connect(path)
    except PermissionError:
        return True
    except OSError:
        pass
    return False


def _pane(p: dict) -> Pane:
    s = p.get("agent_session") or {}
    return Pane(
        p["pane_id"],
        p.get("workspace_id") or "",
        p.get("tab_id") or "",
        p.get("cwd") or "",
        p.get("terminal_id") or "",
        f"{s.get('agent') or ''}:{s['value']}" if s.get("value") else "",
        p.get("display_agent") or "",
        p.get("tokens") or {},
    )


def _agent(a: dict) -> Agent:
    return Agent(
        a.get("pane_id") or "",
        a.get("tab_id") or "",
        a.get("workspace_id") or "",
        a.get("agent") or "",
        a.get("agent_status") or "unknown",
        a.get("name") or "",
        a.get("cwd") or "",
        a.get("completion_seq"),
        a.get("terminal_id") or "",
    )


def _workspace(w: dict) -> Workspace:
    tree = w.get("worktree") or {}
    return Workspace(
        w["workspace_id"],
        w.get("label") or "",
        w.get("agent_status") or "",
        w.get("tab_count") or 0,
        bool(w.get("focused")),
        w.get("tokens") or {},
        tree.get("repo_key") or "",
        tree.get("is_linked_worktree") is True,
    )


def _token_options(values: Mapping[str, str | None]) -> list[str]:
    argv = []
    for key, value in values.items():
        argv += ["--clear-token", key] if value is None else ["--token", f"{key}={value}"]
    return argv


class Herdr:
    """Real herdr, via subprocess. Tests substitute a fake with the same
    methods (tests/fake_herdr.py)."""

    def __init__(self, binary: str = "herdr") -> None:
        self.binary = binary
        self._socket = ""
        self._status_failure = ""  # why the last `herdr status` said nothing

    # plumbing

    def _server_status(self) -> dict:
        """The "server" part of `herdr status --json`, {} when herdr can't
        say. The document is top-level, with no "result" wrapper."""
        self._status_failure = ""
        if not shutil.which(self.binary):
            return {}
        try:
            r = subprocess.run(
                [self.binary, "status", "--json"],
                capture_output=True,
                text=True,
                timeout=10,
                stdin=subprocess.DEVNULL,
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            self._status_failure = str(e)
            return {}
        server = _json_doc(r.stdout).get("server") if r.returncode == 0 else None
        if not isinstance(server, dict):
            said = r.stderr.strip().splitlines()
            self._status_failure = said[-1] if said else f"exit {r.returncode}"
            return {}
        self._socket = str(server.get("socket") or "") or self._socket
        return server

    def available(self) -> bool:
        """Whether a herdr server is running, by `herdr status --json`'s
        `server.running`: `herdr status` exits 0 either way (#62)."""
        return self._server_status().get("running") is True

    def unreachable(self) -> HerdrError:
        """Why `available`, just asked, said no, as far as this process can know.
        Being refused the socket says nothing about the server: an agent's
        sandbox does that while herdr runs (#222)."""
        if not shutil.which(self.binary):
            return HerdrError("herdr_unavailable", f"{self.binary} is not on PATH")
        # A herdr that is refused doesn't name its socket; a pane's environment does.
        path = self._socket or os.environ.get("HERDR_SOCKET_PATH")
        if path and _refused(path):
            return HerdrError(
                "herdr_unavailable",
                f"this process isn't allowed to connect to herdr's socket ({path}), so corral "
                "can't tell whether herdr is running -- an agent's sandbox, such as Codex's "
                "or Antigravity CLI's, does this: the command has to come from outside it",
            )
        if self._status_failure:
            return HerdrError(
                "herdr_unavailable",
                f"herdr couldn't say whether its server is running ({self._status_failure}) "
                "-- start herdr if it isn't; an agent's sandbox can also cause this",
            )
        return HerdrError("herdr_unavailable", "herdr's server isn't running -- start herdr")

    def server_version(self) -> str | None:
        """The running server's own version, which an upgrade of herdr leaves
        behind until it restarts; "" when it doesn't say, None without one."""
        server = self._server_status()
        return str(server.get("version") or "") if server.get("running") is True else None

    def socket(self) -> str:
        """The socket of the server these commands reach: what tells one herdr
        session from another, inside its panes and outside."""
        if not self._socket and not self._server_status():
            raise HerdrError("herdr_unavailable", "herdr is not on PATH or didn't answer")
        # A herdr that doesn't say: inside a pane, it is in the environment.
        return self._socket or os.environ.get("HERDR_SOCKET_PATH") or "default"

    def start_server(self, timeout: float = 10.0) -> bool:
        """Start `herdr server` unless one is already running, then wait up
        to `timeout` seconds for it to be (DEC-26 step 2). Returns whether a
        server is running. A server this starts outlives corral: it runs in
        its own session and shares none of corral's stdin, stdout or stderr."""
        if not shutil.which(self.binary):
            return False
        if self.available():
            return True
        try:
            subprocess.Popen(
                [self.binary, "server"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError:
            return False
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.available():
                return True
            time.sleep(0.1)
        return False

    def agent_kinds(self) -> list[str]:
        """The agent kinds this herdr can start (`--kind` values)."""
        try:
            out = subprocess.run(
                [self.binary, "agent", "start", "--help"],
                capture_output=True,
                text=True,
                timeout=10,
                stdin=subprocess.DEVNULL,
            ).stdout
        except (OSError, subprocess.TimeoutExpired):
            return list(AGENT_KINDS)
        m = re.search(r"--kind\b.*?\[possible values: ([^\]]+)\]", out, re.S)
        return [k.strip() for k in m.group(1).split(",")] if m else list(AGENT_KINDS)

    def version(self) -> str:
        """The installed herdr's version, "" when it doesn't say. Works
        without a server."""
        try:
            out = subprocess.run(
                [self.binary, "--version"],
                capture_output=True,
                text=True,
                timeout=10,
                stdin=subprocess.DEVNULL,
            ).stdout
        except FileNotFoundError as e:
            raise HerdrError("herdr_missing", f"{self.binary} is not on PATH") from e
        except (OSError, subprocess.TimeoutExpired) as e:
            raise HerdrError("", f"{self.binary} --version: {e}") from e
        m = re.search(r"\d+\.\d+\.\d+\S*", out)
        return m.group() if m else ""

    def call(self, *args: str) -> dict:
        try:
            proc = subprocess.run(
                [self.binary, *args], capture_output=True, text=True, stdin=subprocess.DEVNULL
            )
        except FileNotFoundError as e:
            raise HerdrError("herdr_missing", f"{self.binary} is not on PATH") from e
        return parse_response(proc.returncode, proc.stdout, proc.stderr)

    def request(self, method: str, params: dict) -> dict:
        """Call the socket API, for the methods no command wraps."""
        line = json.dumps({"id": "corral", "method": method, "params": params}) + "\n"
        try:
            with socket.socket(socket.AF_UNIX) as s:
                s.settimeout(SOCKET_TIMEOUT_S)
                s.connect(self.socket())
                s.sendall(line.encode())
                with s.makefile(encoding="utf-8") as f:
                    answer = f.readline()
        except (OSError, UnicodeDecodeError) as e:
            raise HerdrError("herdr_unavailable", f"{method}: {e}") from e
        if not _json_doc(answer):
            raise HerdrError("herdr_unavailable", f"{method}: no answer")
        return parse_response(0, answer, "")

    # reads

    def workspaces(self) -> list[Workspace]:
        return [_workspace(w) for w in self.call("workspace", "list").get("workspaces", [])]

    def tabs(self) -> list[Tab]:
        return [
            Tab(
                t["tab_id"],
                t.get("workspace_id") or "",
                t.get("label") or "",
                t.get("agent_status") or "",
            )
            for t in self.call("tab", "list").get("tabs", [])
        ]

    def panes(self) -> list[Pane]:
        return [_pane(p) for p in self.call("pane", "list").get("panes", [])]

    def agents(self) -> list[Agent]:
        """Only panes actually hosting an agent. (`pane list` reports
        agent_status "unknown" for plain shells, so it can't say "no agent".)"""
        return [_agent(a) for a in self.call("agent", "list").get("agents", []) if a.get("agent")]

    def snapshot(self) -> Snapshot:
        return Snapshot(self.workspaces(), self.tabs(), self.panes(), self.agents())

    def plugins(self) -> dict[str, bool]:
        """The plugins linked or installed in herdr, by id, and whether each
        is enabled. Works without a server."""
        found = self.call("plugin", "list", "--json").get("plugins") or []
        return {p["plugin_id"]: p.get("enabled") is True for p in found if "plugin_id" in p}

    def plugin_root(self, plugin: str) -> str | None:
        """The folder a plugin is linked from, None when it isn't there."""
        found = self.call("plugin", "list", "--json").get("plugins") or []
        roots = [p.get("plugin_root") or "" for p in found if p.get("plugin_id") == plugin]
        return roots[0] if roots else None

    def _integration(self, *args: str) -> str:
        argv = [self.binary, "integration", *args]
        try:
            r = subprocess.run(
                argv, capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL
            )
        except FileNotFoundError as e:
            raise HerdrError("herdr_missing", f"{self.binary} is not on PATH") from e
        except (OSError, subprocess.TimeoutExpired) as e:
            raise HerdrError("", f"{' '.join(argv)}: {e}") from e
        parse_response(r.returncode, r.stdout, r.stderr)  # raises what went wrong
        return r.stdout

    def integrations(self) -> dict[str, Integration]:
        """herdr's integrations by agent kind. Works without a server."""
        return {
            name: Integration("missing" if state == "not installed" else state, versions, path)
            for name, state, versions, path in _INTEGRATION.findall(self._integration("status"))
        }

    def install_integration(self, kind: str) -> None:
        """Install an integration, or update it. It writes the agent's own
        settings. Works without a server."""
        self._integration("install", kind)

    def check_config(self, path: str | os.PathLike[str]) -> str:
        """What herdr finds wrong with a config file, "" for nothing. Needs no
        server and changes nothing. HerdrError "no_config_check" from a herdr
        too old to have the command."""
        try:
            r = subprocess.run(
                [self.binary, "config", "check"],
                capture_output=True,
                text=True,
                timeout=30,
                stdin=subprocess.DEVNULL,
                env={**os.environ, "HERDR_CONFIG_PATH": str(path)},
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            raise HerdrError("", f"{self.binary} config check: {e}") from e
        said = (r.stdout + r.stderr).strip()
        if r.returncode == 2:  # what herdr exits with for a command it doesn't know
            raise HerdrError("no_config_check", said)
        return "" if r.returncode == 0 else said or f"exit {r.returncode}"

    def agent_view(self) -> tuple[str, str]:
        """Who set the agents list's active view, and its label; empty for
        none. herdr has no way to ask, but answers with the active one when
        told to clear a view of someone who set none."""
        r = self.request("agent.view.clear", {"source": "corral:look"})
        return (r.get("source") or "", r.get("label") or "") if r.get("active") else ("", "")

    def own_pane(self) -> Pane:
        """The pane this process runs in. herdr resolves the caller itself, so
        it is right after the pane moved and $HERDR_PANE_ID is out of date.
        Only for a process inside a pane ($HERDR_PANE_ID set)."""
        return _pane(self.call("pane", "current", "--current")["pane"])

    def own_tab(self) -> str:
        """The tab of the pane this process runs in, likewise."""
        return self.own_pane().tab_id

    # writes

    def report_pane(
        self, pane: str, source: str, name: str | None, values: Mapping[str, str | None]
    ) -> None:
        """Set what herdr displays for `pane`: its agent's name (None leaves
        it, "" takes back the one `source` gave) and values by name (None
        clears one)."""
        argv = ["pane", "report-metadata", pane, "--source", source]
        if name is not None:
            argv += ["--display-agent", name] if name else ["--clear-display-agent"]
        self.call(*argv, *_token_options(values))

    def report_workspace(self, ws: str, source: str, values: Mapping[str, str | None]) -> None:
        """Set the values herdr displays for a workspace, likewise."""
        self.call("workspace", "report-metadata", ws, "--source", source, *_token_options(values))

    def notify(self, title: str, body: str) -> None:
        """Show a toast, if the user's herdr shows any. It may well not, as
        when another came just before; herdr then answers all the same."""
        self.call("notification", "show", title, *(["--body", body] if body else []))

    def set_agent_view(self, source: str, label: str, sort: list[dict]) -> None:
        """Order the agents list, in place of any other view. herdr shows
        `label` above it, and refuses a "plugin:<id>" source whose plugin
        isn't enabled."""
        self.request("agent.view.set", {"source": source, "label": label, "sort": sort})

    def clear_agent_view(self, source: str) -> None:
        """Go back to herdr's own order, if the active view is `source`'s."""
        self.request("agent.view.clear", {"source": source})

    def link_plugin(self, folder: str) -> None:
        """Link the plugin in `folder`, enabled, in place of any other with its
        id. Works without a server."""
        self.call("plugin", "link", folder)

    def drop_plugin(self, plugin: str) -> None:
        """Take a plugin out of herdr, leaving its files. herdr has one command
        for this that needs a server and one that doesn't."""
        if self.available():
            self.call("plugin", "unlink", plugin)
            return
        try:
            self.call("plugin", "uninstall", plugin)
        except HerdrError as e:
            if "not installed" not in e.message:
                raise

    def reload_config(self) -> str:
        """Have the server read its config again: what is wrong with it, "" when
        herdr took all of it. It answers without an error either way."""
        r = self.call("server", "reload-config")
        if r.get("status") == "applied":
            return ""
        return "; ".join(r.get("diagnostics") or []) or f"status {r.get('status')}"

    def create_workspace(self, cwd: str, label: str) -> tuple[str, str, str]:
        r = self.call("workspace", "create", "--cwd", cwd, "--label", label, "--no-focus")
        return (r["workspace"]["workspace_id"], r["tab"]["tab_id"], r["root_pane"]["pane_id"])

    def create_tab(self, ws: str, cwd: str, label: str) -> tuple[str, str]:
        r = self.call(
            "tab", "create", "--workspace", ws, "--cwd", cwd, "--label", label, "--no-focus"
        )
        return r["tab"]["tab_id"], r["root_pane"]["pane_id"]

    def split(self, pane: str, direction: str, cwd: str, *, focus: bool, ratio: float = 0.5) -> str:
        r = self.call(
            "pane",
            "split",
            "--pane",
            pane,
            "--direction",
            direction,
            "--ratio",
            str(ratio),
            "--cwd",
            cwd,
            "--focus" if focus else "--no-focus",
        )
        return r["pane"]["pane_id"]

    def pane_run(self, pane: str, command: str) -> None:
        self.call("pane", "run", pane, command)

    def rename_workspace(self, ws: str, label: str) -> None:
        self.call("workspace", "rename", ws, label)

    def rename_tab(self, tab: str, label: str) -> None:
        self.call("tab", "rename", tab, label)

    def focus_tab(self, tab: str) -> None:
        self.call("tab", "focus", tab)

    def focus_workspace(self, ws: str) -> None:
        self.call("workspace", "focus", ws)

    def close_pane(self, pane: str) -> None:
        self.call("pane", "close", pane)

    def close_tab(self, tab: str) -> None:
        self.call("tab", "close", tab)

    def close_workspace(self, ws: str) -> None:
        self.call("workspace", "close", ws)

    def close_last(self, workspaces: list[str], timeout: float = 10.0) -> bool:
        """Close these in order, the first being the one this process runs in, which
        ends it: a process of its own does it, so the rest still close. Returns
        False when this process is still there and the first still open after
        `timeout` seconds."""
        try:
            subprocess.Popen(
                ["sh", "-c", 'for w; do "$0" workspace close "$w"; done', self.binary, *workspaces],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError as e:
            raise HerdrError("herdr_unavailable", str(e)) from e
        deadline = time.monotonic() + timeout
        while any(w.id == workspaces[0] for w in self.workspaces()):
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.1)
        return True

    def agent_start(
        self, name: str, kind: str, pane: str, timeout_ms: int, args: list[str]
    ) -> None:
        argv = [
            "agent",
            "start",
            name,
            "--kind",
            kind,
            "--pane",
            pane,
            "--timeout",
            str(timeout_ms),
        ]
        if args:
            argv += ["--", *args]
        self.call(*argv)

    def agent_focus(self, target: str) -> None:
        self.call("agent", "focus", target)

    def agent_prompt(self, target: str, text: str) -> None:
        """Submit `text` to the agent and return without waiting for its turn.
        herdr refuses a blocked agent (agent_blocked) before typing
        anything."""
        self.call("agent", "prompt", target, text)

    def agent_get(self, target: str) -> Agent | None:
        try:
            a = self.call("agent", "get", target).get("agent") or {}
        except HerdrError as e:
            if e.code == "agent_not_found":
                return None
            raise
        if not a.get("agent"):
            return None
        return _agent(a)

    def agent_read(self, target: str, lines: int = 200) -> str:
        """The last `lines` of what the agent's screen shows, as plain text
        with the terminal's own line breaks undone. HerdrError
        "agent_not_idle" for a full-screen agent that is working: herdr has to
        scroll it to read it."""
        argv = [self.binary, "agent", "read", target, "--source", "recent-unwrapped"]
        try:
            r = subprocess.run(
                [*argv, "--lines", str(lines)],
                capture_output=True,
                text=True,
                errors="replace",
                stdin=subprocess.DEVNULL,
            )
        except FileNotFoundError as e:
            raise HerdrError("herdr_missing", f"{self.binary} is not on PATH") from e
        # Never looked for in what the agent wrote, which may hold any JSON.
        if r.returncode != 0 or _json_doc(r.stderr).get("error"):
            parse_response(r.returncode, "", r.stderr)
        return r.stdout
