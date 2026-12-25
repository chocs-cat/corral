#!/usr/bin/env python3
"""Check crews in herdr's sidebar from end to end (DEC-40 to DEC-42).

    python3 tools/crew-check.py            # everything, about a minute
    python3 tools/crew-check.py settings   # one part (see PARTS)

Run by hand, outside the gate: it needs herdr, tmux and uv. It builds corral's
wheel, installs it in a temporary folder, and runs each part at the same time in
a herdr of its own through `tools/isolated-herdr.sh`, so the user's herdr isn't
touched. The agents are that script's stand-ins: no Claude Code or Codex runs.

It looks at what herdr itself holds and draws, not at corral's own answers, and
each wait is for something that was false before the step. It prints every step,
the sidebar where it is worth a look, and what was expected when one fails; the
exit code is 1 then.
"""

from __future__ import annotations

import json
import os
import pty
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

WAIT_S = 20.0
PLUGIN = "chocs-cat.corral"
RED = (0xE5, 0x48, 0x4D)
MINE = """\
# My herdr settings.
onboarding = false  # seen it

[ui]
sidebar_width = 26  # as it comes

[ui.toast]
delivery = "herdr"  # in its window
"""


class Failed(Exception):
    pass


def check(ok: object, what: str) -> None:
    if not ok:
        raise Failed(what)


def same(got: object, want: object, what: str) -> None:
    if got != want:
        raise Failed(f"{what}\n  expected: {want}\n  got:      {got}")


def now(get: Callable[[], object]) -> object:
    """`get()`, None while the line it looks for isn't drawn."""
    try:
        return get()
    except LookupError:
        return None


def until(what: str, get: Callable[[], object], want: object = True) -> None:
    """Wait for `get()` to be `want`."""
    end = time.monotonic() + WAIT_S
    while (got := now(get)) != want:
        if time.monotonic() > end:
            same(got, want, f"{what}: not after {WAIT_S:.0f} s")
        time.sleep(0.1)


@contextmanager
def becomes(what: str, get: Callable[[], object], want: object = True) -> Iterator[None]:
    """What runs inside makes `get()` `want`, which it wasn't before."""
    check(now(get) != want, f"{what}: so before the step already, which would prove nothing")
    yield
    until(what, get, want)


@contextmanager
def step(name: str) -> Iterator[None]:
    start = time.monotonic()
    try:
        yield
    except Failed as e:
        raise Failed(f"FAILED  {name}\n{e}") from e
    print(f"ok  {name}  ({time.monotonic() - start:.1f} s)", flush=True)


def run(*argv: str, pane: str = "", code: int = 0) -> subprocess.CompletedProcess[str]:
    """Run a command, as a pane's session when `pane` is given."""
    env = {**os.environ, "HERDR_PANE_ID": pane} if pane else None
    r = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=60)
    if r.returncode != code:
        raise Failed(f"{' '.join(argv)}: exit {r.returncode}, not {code}\n{r.stdout}{r.stderr}")
    return r


def corral(*argv: str, pane: str = "", code: int = 0):
    return json.loads(run("corral", *argv, "--json", pane=pane, code=code).stdout)


def herdr(*argv: str) -> dict:
    return json.loads(run("herdr", *argv).stdout)["result"]


def panes() -> dict[str, dict]:
    return {p["pane_id"]: p for p in herdr("pane", "list")["panes"]}


def held() -> dict[str, dict]:
    """What of corral's herdr holds: values and names, by pane and workspace."""
    found = {
        **panes(),
        **{w["workspace_id"]: w for w in herdr("workspace", "list")["workspaces"]},
    }
    out = {}
    for i, p in found.items():
        has = {k: v for k, v in p.get("tokens", {}).items() if k.startswith("corral_")}
        if name := p.get("display_agent"):
            has["name"] = name
        if has:
            out[i] = has
    return out


def plugins() -> list[tuple[str, bool]]:
    listed = json.loads(run("herdr", "plugin", "list", "--json").stdout)["result"]["plugins"]
    return [(p["plugin_id"], p["enabled"]) for p in listed]


def agent_is(pane: str, *state: str) -> None:
    run("agent-is", pane, *state)


def project(name: str) -> str:
    """A git project in the scratch root."""
    path = Path(os.environ["ROOT"]) / name
    path.mkdir(parents=True)
    git = ("git", "-C", str(path), "-c", "user.name=x", "-c", "user.email=x@example.com")
    run(*git, "init", "-q", "-b", "master")
    run(*git, "commit", "-q", "--allow-empty", "-m", "start")
    return str(path)


def opened(res: dict | list) -> str:
    """The pane of the agent `corral up` or `corral tab` opened."""
    tabs = res if isinstance(res, list) else res["tabs"]
    [pane] = [t["pane"] for t in tabs if t["agent"]]
    return pane


def at_terminal(*argv: str, answer: str, before: Callable[[], None]) -> str:
    """Run a command at a terminal, call `before` when it asks, then answer.
    Returns what it said before it asked."""
    leader, follower = pty.openpty()
    p = subprocess.Popen(argv, stdin=follower, stdout=follower, stderr=follower, close_fds=True)
    os.close(follower)
    said = b""

    def read() -> bytes:
        try:
            return os.read(leader, 65536)
        except OSError:  # Linux says so when the other end closes
            return b""

    while not said.endswith(b"[y/N] "):
        got = read()
        check(got, f"{' '.join(argv)} ended without asking:\n{said.decode()}")
        said += got
    before()
    os.write(leader, f"{answer}\n".encode())
    rest = b""
    while got := read():
        rest += got
    os.close(leader)
    same(p.wait(), 0, f"{' '.join(argv)}: exit code\n{rest.decode()}")
    return said.decode().replace("\r\n", "\n")


class Screen:
    """A program drawn in a tmux of its own."""

    def __init__(self, tmux: str, *argv: str, rows: int = 100) -> None:
        self.tmux = (tmux, "-u", "-L", f"crew-check-{os.getpid()}-{id(self)}")
        size = ("-x", "120", "-y", str(rows))
        run(*self.tmux, "-f", "/dev/null", "new-session", "-d", "-s", "v", *size, *argv)

    def close(self) -> None:
        subprocess.run((*self.tmux, "kill-server"), capture_output=True)

    def text(self, *how: str) -> str:
        r = subprocess.run(
            (*self.tmux, "capture-pane", *how, "-p", "-t", "v"), capture_output=True, text=True
        )
        return r.stdout

    def has(self, text: str) -> bool:
        return text in self.text()

    def keys(self, *keys: str) -> None:
        run(*self.tmux, "send-keys", "-t", "v", *keys)

    def click(self, text: str) -> None:
        """Click the middle of the last `text` on the screen."""
        until(f"{text!r} is on the screen", lambda: self.has(text))
        rows = self.text().splitlines()
        row = max(i for i, line in enumerate(rows) if text in line)
        col = rows[row].rindex(text) + len(text) // 2
        for end in "Mm":
            self.keys("-l", f"\x1b[<0;{col + 1};{row + 1}{end}")

    # herdr's sidebar

    def sidebar(self) -> str:
        rows = [line.split("│")[0].rstrip() for line in self.text().splitlines()]
        return re.sub(r"\n{3,}", "\n\n", "\n".join(rows)).rstrip()

    def _entries(self, start: str, end: str) -> list[list[str]]:
        """A list's entries, each its lines without the state's icon."""
        rows = [line.split("│")[0].rstrip() for line in self.text().splitlines()]
        heads = [i for i, r in enumerate(rows) if r.startswith(start)]
        out: list[list[str]] = [[]]
        for row in rows[heads[0] + 1 :] if heads else []:
            if end and row.startswith(end):
                break
            if not row.strip():
                out.append([])
            elif row.strip() != "«":  # the button that folds the sidebar
                out[-1].append(re.sub(r"^ *(?:[^\w└✓💎#] )?", "", row))
        return [e for e in out if e]

    def spaces(self) -> list[list[str]]:
        return self._entries(" spaces", " new ")

    def agents(self) -> list[list[str]]:
        return self._entries(" agents", "")

    def tab_bar(self) -> str:
        """The total at the right end of the tab bar."""
        first = self.text().partition("\n")[0].rstrip()
        last = first[first.rfind("💎") :] if "💎" in first else ""
        return "" if "+" in last else last  # then it is a tab's name

    def style(self, text: str) -> set[str]:
        """How the first `text` in the sidebar is drawn: "red", "bold", "dim"."""
        plain, styles, now = "", [], {}
        beside = True  # in the sidebar, or right of it
        for sgr, char in re.findall(r"\x1b\[([\d;]*)m|([^\x1b])", self.text("-e")):
            if char:
                beside = char == "\n" or (beside and char != "│")
                plain += char if beside else " "
                styles.append({k for k, on in now.items() if on})
                continue
            codes = [int(c or 0) for c in sgr.split(";")]
            while codes:
                c = codes.pop(0)
                if c == 0:
                    now = {}
                elif c in (1, 2):
                    now["bold" if c == 1 else "dim"] = True
                elif c == 22:
                    now["bold"] = now["dim"] = False
                elif c in (38, 48):
                    n = 4 if codes[:1] == [2] else 2
                    color, codes = codes[1:n], codes[n:]
                    if c == 38:
                        now["red"] = tuple(color) == RED
                elif c == 39 or 30 <= c <= 37 or 90 <= c <= 97:
                    now["red"] = False
        check(text in plain, f"{text!r} isn't in the sidebar")
        return styles[plain.index(text)]


@contextmanager
def drawn(tmux: str, *argv: str, rows: int = 100) -> Iterator[Screen]:
    s = Screen(tmux, *argv, rows=rows)
    try:
        yield s
    except Failed as e:
        raise Failed(f"{e}\nThe screen then:\n{s.text().rstrip()}") from e
    finally:
        s.close()


def show(s: Screen) -> None:
    print("\n".join(f"    | {line}" for line in s.sidebar().splitlines()), flush=True)


def config() -> Path:
    return Path(os.environ["HERDR_CONFIG_PATH"])


def write_config(text: str) -> None:
    config().parent.mkdir(parents=True, exist_ok=True)
    config().write_text(text, encoding="utf-8")
    same(herdr("server", "reload-config")["status"], "applied", "herdr reads its config")


def layout_state() -> dict[str, str]:
    return {p["name"]: p["state"] for p in corral("herdr")["parts"]}


# --- the parts -------------------------------------------------------------------


def crew(tmux: str) -> None:
    """Connect, run a crew over two projects, restart herdr, disconnect."""
    courses, notes, api, shop = (project(p) for p in ("courses", "notes", "api", "shop"))
    boss = opened(corral("up", courses, "--agent", "opus/high"))
    home = boss.split(":")[0]
    other = opened(corral("up", notes, "--agent", "opus/high"))  # in no crew
    for_boss = ["for 💎 courses"]

    with step("1  not connected, corral reports nothing to herdr"):
        write_config(MINE)
        corral("name-orchestrator", pane=boss)
        corral("crew", "goal", "Release 0.18", pane=boss)
        fix = opened(
            corral("up", api, "--agent", "opus/high", "--issue", "149", "--pr", "168", pane=boss)
        )
        bump = opened(corral("up", shop, "--agent", "sonnet/medium", "--pr", "170", pane=boss))
        docs = opened(corral("tab", "sonnet/medium", "--new", "-w", bump.split(":")[0], pane=boss))
        same(held(), {}, "what herdr holds of corral's")
        same(plugins(), [], "herdr's plugins")
        same(config().read_text(), MINE, "herdr's config")

    with step("2  install writes what it showed, and links the plugin"):

        def nothing_yet() -> None:
            same(config().read_text(), MINE, "herdr's config before the answer")
            same(plugins(), [], "herdr's plugins before the answer")

        with becomes("the plugin is linked", plugins, [(PLUGIN, True)]):
            said = at_terminal("corral", "herdr", "install", answer="y", before=nothing_yet)
        diff = said[said.index("--- ") : said.rindex("\n") + 1]
        copy = Path.home() / "patched.toml"
        copy.write_text(MINE)
        patch = Path.home() / "shown.diff"
        patch.write_text(diff)
        run("patch", "-s", str(copy), str(patch))
        same(copy.read_text(), config().read_text(), "the change shown, applied to the old file")
        [backup] = config().parent.glob("config.toml.bak-corral-*")
        same(backup.read_text(), MINE, "the backup")
        run("herdr", "config", "check")

    with drawn(tmux, "herdr") as s:
        with step("3  a crew over two projects, in both lists and the tab bar"):
            agent_is(boss, "working", "Release 0.18")
            agent_is(other, "idle", "Take notes")
            agent_is(docs, "idle", "Write the docs")
            agent_is(bump, "working", "Bump lockfile")
            with becomes("the total", s.tab_bar, "💎 1 blocked · 1 working · 1 idle"):
                agent_is(fix, "blocked", "Fix the login")
            until(
                "the agents list",
                s.agents,
                [
                    ["💎 · courses", "Release 0.18"],
                    ["└ Opus•high · api", "#149 · PR #168", "Fix the login", "BLOCKED"],
                    ["└ Sonnet•med · shop", "PR #170", "Bump lockfile"],
                    ["└ Sonnet•med-2 · shop", "Write the docs"],
                    ["Opus•high · notes", "Take notes"],
                ],
            )
            spaces = [
                ["💎 · courses", "master", "1 blocked", "1 working · 1 idle", "Release 0.18"],
                ["notes", "master"],
                ["api", "master", *for_boss],
                ["shop", "master", *for_boss],
            ]
            until("the spaces list", s.spaces, spaces)
            for red in ("BLOCKED", "1 blocked"):
                same(s.style(red), {"red", "bold"}, f"how {red!r} is drawn")
            show(s)

        with step("4  a question: its red line, the count, the toast; gone at work"):
            line, toast = "NEEDS YOU: Push it?", "Needs you: Sonnet•medium-2 · shop"
            until("no toast is left from before", lambda: "┌─" not in s.text()[-900:])
            check(not s.has(toast), "the toast shows already")
            with becomes("the question's line", lambda: line in (s.agents() or [[]])[3]):
                corral("crew", "report", docs, "--needs-you", "Push it?", pane=boss)
            until("the toast", lambda: s.has(toast))
            until("the count", lambda: s.spaces()[0][2:4], ["2 blocked", "1 working"])
            same(s.style("NEEDS YOU"), {"red", "bold"}, "how the question is drawn")
            made = herdr("workspace", "create", "--label", "Control Center", "--no-focus")
            center = ["Control Center", "master", "2 blocked", "1 question for you", "1 working"]
            until("Control Center's counts", lambda: center in s.spaces())
            same(s.style("1 question for you"), {"red", "bold"}, "how the count is drawn")
            show(s)
            with becomes("Control Center goes", lambda: s.has("Control Center"), False):
                run("herdr", "workspace", "close", made["workspace"]["workspace_id"])
            with becomes("the question goes", lambda: s.has(line), False):
                agent_is(docs, "working", "Write the docs")
            until("the count", lambda: s.spaces()[0][2:4], ["1 blocked", "2 working"])

        with step("5  finish: one refused, one closed, one kept"):
            before = held(), sorted(panes())
            res = corral("crew", "finish", bump, "--close", pane=boss, code=1)
            same(res["action"], "refused", "finishing a working agent")
            same((held(), sorted(panes())), before, "what herdr has after the refusal")
            agent_is(docs, "idle", "Write the docs")
            with becomes("its tab closes", lambda: docs in panes(), False):
                corral("crew", "finish", docs, pane=boss)
            agent_is(fix, "idle", "Fix the login")
            with becomes("the finished one", lambda: s.agents()[1][0], "└ ✓ Opus•high · api"):
                corral("crew", "finish", fix, "--keep", pane=boss)
            until("the counts", lambda: s.spaces()[0][2:4], ["1 working", "2 finished"])
            for dim in ("└ ✓ Opus•high", "#149 · PR #168", "2 finished"):
                same(s.style(dim), {"dim"}, f"how {dim!r} is drawn")
            show(s)

        with step("6  a second orchestrator in the space ends its run"):
            second = opened(corral("tab", "sonnet/medium", "--new", "-w", home))
            corral("name-orchestrator", pane=second)
            tidy = opened(corral("up", notes, "--agent", "sonnet/medium", "--new", pane=second))

            def goal() -> str:
                return s.spaces()[0][-1]

            with becomes("the goal set last", goal, "Tidy up"):
                corral("crew", "goal", "Tidy up", pane=second)
            with becomes("the goal of the run still going", goal, "Release 0.18"):
                corral("crew", "end", pane=second)
            until("the toast", lambda: s.has("Crew finished: courses"))
            until("the shared counts", lambda: s.spaces()[0][2], "1 working · 1 idle")
            tab = panes()[second]["tab_id"]
            corral("crew", "finish", tidy, "--close", pane=second)
            with becomes("the second one goes", lambda: second in panes(), False):
                run("herdr", "tab", "close", tab)

    with step("7  herdr restarts"):
        (Path.home() / "no-session").touch()  # one herdr can't tell from another later
        unsure = opened(corral("tab", "opus/high", "--new", "-w", fix.split(":")[0], pane=boss))
        (Path.home() / "no-session").unlink()
        old = {i: p["terminal_id"] for i, p in panes().items()}
        run("herdr", "server", "stop")
        run("herdr-up")
    with drawn(tmux, "herdr") as s:
        with step("7b values, order and total are back"):
            until("every terminal is new", lambda: set(old) == set(panes()))
            new = {i: p["terminal_id"] for i, p in panes().items()}
            check(not set(old.values()) & set(new.values()), "a terminal outlived the restart")
            until("the agents are back", lambda: "agent_session" in panes()[bump])
            until(
                "the agents list",
                lambda: [e[0] for e in s.agents()],
                [
                    "💎 · courses",
                    "└ ✓ Opus•high · api",
                    "└ Sonnet•med · shop",
                    "Opus•high · notes",
                ],
            )
            until("the goal", lambda: s.spaces()[0][-1], "Release 0.18")
            until("the total", s.tab_bar, "💎 2 idle · 2 finished")
            show(s)
        with step("7c finish leaves the tab it can't prove, and closes the other"):
            res = corral("crew", "finish", unsure, "--close", pane=boss)
            same(res["closed"], False, f"{unsure} closed")
            check(unsure in panes(), "the unproven tab is gone")
            with becomes("the proven one closes", lambda: bump in panes(), False):
                corral("crew", "finish", bump, "--close", pane=boss)

        with step("8  the orchestrator goes first"):
            space = bump.split(":")[0]
            late = opened(corral("tab", "sonnet/medium", "--new", "-w", space, pane=boss))
            agent_is(late, "working", "Bump lockfile")
            orphans = ["no orchestrator", "└ ✓ Opus•high · api", "#149 · PR #168", "Claude Code"]
            rest = [
                ["└ Sonnet•med · shop", "Bump lockfile"],
                ["Opus•high · notes", "Claude Code"],
            ]
            tab = panes()[boss]["tab_id"]
            with becomes("its agents, once it has exited", s.agents, [orphans, *rest]):
                run("herdr", "pane", "send-keys", boss, "ctrl+c")
            check(boss in panes(), "the orchestrator's pane is gone too soon")
            unmarked = [["courses", "master"], ["notes", "master"]]
            unmarked += [["api", "master"], ["shop", "master"], ["notes", "master"]]
            until("no space is marked", s.spaces, unmarked)
            with becomes("its tab closes", lambda: boss in panes(), False):
                run("herdr", "tab", "close", tab)
            until("the records follow", lambda: corral("crew")["crews"][0]["orchestrator"], None)
            until("the total", s.tab_bar, "💎 1 working · 4 finished")
            same(s.agents(), [orphans, *rest], "the agents list")
            same(s.spaces(), unmarked, "the spaces list")
            show(s)

        with step("9  remove: the config as it was, and nothing of corral's in herdr"):
            check(re.search(r"agents +crews", s.sidebar()), "the list isn't in corral's order")
            with becomes("what herdr holds of corral's", held, {}):
                run("corral", "herdr", "remove", "--yes")
            same(config().read_bytes(), MINE.encode(), "herdr's config")
            same(plugins(), [], "herdr's plugins")
            until("the list's order", lambda: "crews" in s.sidebar(), False)
            until("the tab bar", s.tab_bar, "")


def by_hand(tmux: str) -> None:
    """The README's route for people who manage herdr's config themselves."""
    boss = opened(corral("up", project("courses"), "--agent", "opus/high"))
    shop = project("shop")
    corral("name-orchestrator", pane=boss)
    pane = opened(corral("up", shop, "--agent", "sonnet/medium", "--issue", "7", pane=boss))
    printed = run("corral", "herdr", "print").stdout
    lists, bar = printed[: printed.index("[ui]\n")], printed[printed.index("[ui]\n") :]
    entry = bar[bar.index("[\n") + 2 : bar.rindex("]")]

    def follow(old: str, new: str) -> None:
        """Connect with `new` in place of `old`, look, disconnect."""
        write_config(old)
        same(set(layout_state().values()) & {"current"}, set(), "a part is there already")

        def config_as_it_was() -> None:
            same(config().read_text(), old, "herdr's config before the answer")

        with becomes("the plugin is linked", plugins, [(PLUGIN, True)]):
            at_terminal(
                "corral", "herdr", "install", "--plugin-only", answer="y", before=config_as_it_was
            )
        config_as_it_was()
        write_config(new)
        run("herdr", "config", "check")
        same(set(layout_state().values()), {"current"}, "what `corral herdr` says of the layout")
        with drawn(tmux, "herdr") as s:
            until("the agent", lambda: ["└ Sonnet•med · shop", "#7", "Claude Code"] in s.agents())
            until("the space", lambda: s.spaces()[0][0], "💎 · courses")
            until("the total", s.tab_bar, "💎 1 idle")
        with becomes("what herdr holds of corral's", held, {}):
            said = run("corral", "herdr", "remove", "--yes")
        same(config().read_text(), new, "herdr's config after remove")
        same(plugins(), [], "herdr's plugins")
        for part in ("agents list", "spaces list", "tab bar"):
            check(part in said.stdout + said.stderr, f"remove doesn't name the {part}:\n{said}")

    with step("10  by hand, all of what is printed, at the end of the file"):
        old = 'onboarding = false\n\n[ui.toast]\ndelivery = "herdr"\n'
        follow(old, f"{old}\n{printed}")
    with step("10a by hand, with a [ui] table that has no tab_bar_right"):
        follow(MINE, MINE.replace("[ui]\n", bar) + "\n" + lists)
    with step("10b by hand, with a [ui] table and lists of one's own"):
        check(pane in panes(), "the agent is gone")
        ui = "onboarding = false\n\n[ui]\ntab_bar_right = [\n%s]\nmouse_capture = true\n\n"
        clock = '  { type = "command", command = "date +%H:%M" },\n'
        own = '[ui.sidebar.agents]\nrows = [["agent"]]\n\n[ui.sidebar.spaces]\nrow_gap = 1\n'
        follow(ui.replace("%s", clock) + own, ui.replace("%s", clock + entry) + lists)
        tomllib.loads(config().read_text())


def settings(tmux: str) -> None:
    """The TUI's offer, turned down, then Install and Remove in its settings."""
    boss = opened(corral("up", project("courses"), "--agent", "opus/high"))
    corral("name-orchestrator", pane=boss)
    write_config(MINE)
    with drawn(tmux, "corral", "tui", rows=150) as s:
        with step("11  the TUI offers it, and no changes nothing"):
            until("the offer", lambda: s.has("herdr plugin: link"))
            with becomes("the offer closes", lambda: s.has("herdr plugin: link"), False):
                s.keys("n")
            same((config().read_text(), plugins(), held()), (MINE, [], {}), "after a no")
        with step("11b Install in the settings screen"):
            s.keys(",")
            until("the settings", lambda: s.has("Harnesses"))
            s.click("Agents")
            s.click("Install…")
            until("the change", lambda: s.has("Connect corral to herdr this way?"))
            same((config().read_text(), plugins()), (MINE, []), "before the answer")
            with becomes("the plugin is linked", plugins, [(PLUGIN, True)]):
                s.keys("y")
            until("the layout", lambda: set(layout_state().values()), {"current"})
            until("herdr shows the crew", lambda: held().get(boss, {}).get("name"), "💎")
        with step("11c Remove in the settings screen"):
            s.click("Remove…")
            until("the change", lambda: s.has("Disconnect corral from herdr this way?"))
            check(held(), "it went before the answer")
            with becomes("what herdr holds of corral's", held, {}):
                s.keys("y")
            until("the plugin is gone", plugins, [])
            until("herdr's config", config().read_text, MINE)


def skill(tmux: str) -> None:
    """What the orchestrator skill says to do when something is off."""
    courses, api = project("courses"), project("api")
    file = Path(os.environ["CORRAL_CONFIG"])
    file.parent.mkdir(parents=True)
    crews = Path(os.environ["XDG_STATE_HOME"]) / "corral" / "crews"

    with step("12  no pane and no tab name: exit 0, and no crew"):
        file.write_text('orchestrator_tab = ""\n')
        same(corral("name-orchestrator")["action"], "off", "name-orchestrator")
        run("corral", "crew", "goal", "x", code=2)
        file.unlink()
        run("corral", "name-orchestrator", code=2)

    with step("12b a crew that wasn't recorded at the start"):
        boss = opened(corral("up", courses, "--agent", "opus/high"))
        home = boss.split(":")[0]
        shutil.rmtree(crews, ignore_errors=True)
        crews.parent.mkdir(parents=True, exist_ok=True)
        crews.touch()  # a file in the way of the records
        r = run("corral", "name-orchestrator", "--json", pane=boss)
        same(json.loads(r.stdout)["action"], "renamed", "name-orchestrator")
        check("FAILED to record" in r.stderr, "it doesn't say that it isn't recorded")
        worker = opened(corral("tab", "sonnet", "--new", "-w", home, pane=boss))
        crews.unlink()
        res = corral("crew", "finish", worker, pane=boss, code=1)
        check("this session heads no crew" in res["error"], f"finish: {res}")
        corral("name-orchestrator", pane=boss)
        corral("crew", "goal", "Again", pane=boss)
        corral("crew", "add", worker, pane=boss)
        res = corral("crew", "finish", worker, pane=boss)
        same((res["action"], res["closed"]), ("finished", False), "finishing an added agent")
        check(worker in panes(), "its tab closed")

    with step("12c an agent whose own agents all wait on the user"):
        nested = opened(corral("tab", "sonnet", "--new", "-w", home, pane=boss))
        corral("name-orchestrator", pane=nested)
        deep = opened(corral("up", api, "--agent", "opus/high", pane=nested))
        corral("crew", "report", deep, "--needs-you", "Push it?", pane=nested)
        res = corral("crew", "finish", nested, pane=boss, code=1)
        check("heads a crew with unfinished workers" in res["error"], f"finish: {res}")
        corral("crew", "report", nested, "--needs-you", "Its agent: push it?", pane=boss)
        res = corral("crew", "end", pane=boss)
        check(nested in res["left"], f"the end of the run doesn't list it: {res}")
        check({nested, deep} <= set(panes()), "a waiting agent's tab closed")


PARTS = {"crew": crew, "by-hand": by_hand, "settings": settings, "skill": skill}


def main(names: list[str]) -> int:
    """Build corral, and run the parts at the same time, each in its own herdr."""
    if unknown := set(names) - set(PARTS):
        print(f"no such part: {', '.join(unknown)}; there are {', '.join(PARTS)}")
        return 2
    here = Path(__file__).resolve()
    needs = {n: shutil.which(n) for n in ("herdr", "tmux", "uv")}
    if missing := [n for n, path in needs.items() if not path]:
        print(f"not on PATH: {', '.join(missing)}")
        return 2
    start = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="crew-check-") as tmp:
        venv = Path(tmp) / "venv"
        python = str(venv / "bin" / "python")
        for argv in (
            ["build", "-q", "--wheel", "-o", tmp, str(here.parent.parent)],
            ["venv", "-q", str(venv)],
        ):
            subprocess.run(["uv", *argv], check=True)
        [wheel] = Path(tmp).glob("*.whl")
        subprocess.run(["uv", "pip", "install", "-q", "--python", python, str(wheel)], check=True)
        env = {**os.environ, "CORRAL_BIN": str(venv / "bin" / "corral")}
        script = str(here.with_name("isolated-herdr.sh"))
        runs = {}
        for name in names or PARTS:
            out = (Path(tmp) / f"{name}.out").open("w+", encoding="utf-8")
            argv = [script, python, str(here), "--inside", name, str(needs["tmux"])]
            runs[name] = subprocess.Popen(argv, env=env, stdout=out, stderr=out), out
        failed = []
        for name, (p, out) in runs.items():
            if p.wait():
                failed.append(name)
            out.seek(0)
            print(f"== {name}: {PARTS[name].__doc__}\n{out.read()}", flush=True)
            out.close()
    print(f"{'FAILED: ' + ', '.join(failed) if failed else 'all passed'}", end=" ")
    print(f"({wheel.name}, {time.monotonic() - start:.0f} s)")
    return 1 if failed else 0


def inside(name: str, tmux: str) -> int:
    """Run one part; `isolated-herdr.sh` calls this."""
    try:
        PARTS[name](tmux)
    except Failed as e:
        print(e)
        return 1
    return 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--inside"]:
        sys.exit(inside(*sys.argv[2:]))
    sys.exit(main(sys.argv[1:]))
