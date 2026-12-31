from __future__ import annotations

import io
import os
import select
import subprocess
import sys
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

import pytest
from catkit_py import notice, selfupgrade

from corral import (
    __version__,
    cli,
    config,
    harnesses,
    ops,
    plugin,
    releases,
    sidebar,
    tools,
)
from corral.config import Config, Utility
from corral.tui import dialogs, settings
from tests import install_layouts as layouts
from tests.crew_helpers import session, sit_in
from tests.fake_herdr import FakeHerdr
from tests.install_layouts import NEW, Machine


@pytest.fixture
def herdr() -> FakeHerdr:
    return FakeHerdr()


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """A project root: plain repos, a repo holding nested repos, a folder
    grouping repos, a hidden worktree and a pruned dependency dir."""
    r = tmp_path / "Code"

    def repo(rel: str, branch: str = "main") -> None:
        d = r / rel
        (d / ".git").mkdir(parents=True)
        (d / ".git" / "HEAD").write_text(f"ref: refs/heads/{branch}\n")

    repo("courses")
    repo("shop", "master")
    repo("shop/api", "develop")
    repo("shop/web-app")
    (r / "shop" / "notes").mkdir()  # plain dir: not listed
    repo("Archive/2024/game-jam")
    repo("MCPs/gandi-mcp")
    repo("cSolveWordle")
    repo("cSolveWordle/.claude/worktrees/x")  # hidden: skipped
    repo("cSolveWordle/node_modules/pkg")  # pruned: skipped
    (r / "scratch").mkdir()  # top-level, not a repo
    return r


@pytest.fixture
def worktree(root: Path) -> Path:
    """`courses-fix`, a linked git worktree of `courses`, beside it."""
    meta = root / "courses" / ".git" / "worktrees" / "courses-fix"
    meta.mkdir(parents=True)
    (meta / "HEAD").write_text("ref: refs/heads/fix\n")
    (meta / "commondir").write_text("../..\n")
    tree = root / "courses-fix"
    tree.mkdir()
    (tree / ".git").write_text(f"gitdir: {meta}\n")
    return tree


@pytest.fixture
def cfg(root: Path) -> Config:
    # Utility commands that certainly exist, so tests don't depend on yazi.
    return Config(root=root, utility=Utility.shorthand(top="true", bottom_right="true"))


@pytest.fixture
def run(monkeypatch, herdr, root, tmp_path):
    """The CLI, against the fake herdr and the scratch root."""
    monkeypatch.setattr(cli, "Herdr", lambda: herdr)
    monkeypatch.setenv("CORRAL_CONFIG", str(tmp_path / "none.toml"))
    monkeypatch.setenv("CORRAL_ROOT", str(root))

    def _run(*argv):
        return cli.main(list(argv))

    return _run


@pytest.fixture
def typing(monkeypatch) -> Iterator[Callable[[str, str, str], None]]:
    """typing(early, question, late): a pseudo-terminal on stdin, where someone
    types one line before corral starts and another once it shows `question`."""
    keyboard, tty = os.openpty()
    stdin = os.fdopen(tty, encoding="utf-8")
    monkeypatch.setattr(cli, "_is_terminal", lambda stream: True)

    def _typing(early: str, question: str, late: str) -> None:
        class Screen(io.StringIO):
            def write(self, text: str) -> int:
                if question in text:
                    os.write(keyboard, f"{late}\n".encode())
                return super().write(text)

        monkeypatch.setattr("sys.stdin", stdin)
        monkeypatch.setattr("sys.stderr", Screen())
        os.write(keyboard, f"{early}\n".encode())
        assert select.select([stdin], [], [], 10)[0]  # it has reached the terminal

    yield _typing
    stdin.close()
    os.close(keyboard)


@pytest.fixture
def boss(herdr, cfg, root, monkeypatch) -> str:
    """The pane of an orchestrator, which this process runs in."""
    pane = session(herdr, root)
    sit_in(monkeypatch, herdr, pane)
    ops.name_orchestrator(herdr, cfg)
    return pane


@pytest.fixture
def connected(herdr) -> None:
    """corral's herdr plugin is linked: only then does herdr get anything (DEC-42)."""
    herdr.linked[sidebar.PLUGIN_ID] = True


@pytest.fixture
def sync(run):
    """Sync as the plugin does; returns the exit code."""
    return lambda: run("herdr", "sync")


@pytest.fixture(autouse=True)
def _packaged_codex_models(monkeypatch):
    """Default models without asking the installed Claude Code, Codex or
    Antigravity CLI, so tests don't depend on the machine."""
    monkeypatch.setattr(config, "claude_help", lambda: None)
    monkeypatch.setattr(config, "codex_catalog", lambda: None)
    monkeypatch.setattr(config, "agy_catalog", lambda *, refresh=False: None)


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """No test reaches the network, whichever function fetches: it is as if
    the machine were offline."""

    def offline(request, *args, **kwargs):
        raise urllib.error.URLError("no network in tests")

    monkeypatch.setattr(urllib.request, "urlopen", offline)


@pytest.fixture(autouse=True)
def _no_harness_versions(monkeypatch):
    """Don't run the installed claude or codex to ask their versions, or ask
    the network for the latest ones."""
    monkeypatch.setattr(harnesses, "version", lambda name: None)
    monkeypatch.setattr(harnesses, "_fetch_json", lambda url: None)


@pytest.fixture(autouse=True)
def _no_real_plugin_commands(monkeypatch):
    """No test runs the machine's claude or codex plugin commands: a harness
    is found only among the stubs tests/harness_stub.py puts on PATH, and is
    missing otherwise. The plugin look's cache goes under the scratch home."""
    real = plugin._which

    def which(name: str) -> str | None:
        return real(name) if os.environ.get("STUB_HARNESS_DIR") else None

    monkeypatch.setattr(plugin, "_which", which)
    monkeypatch.delenv("XDG_STATE_HOME", raising=False)


REAL_LOOK = ops.herdr_look


@pytest.fixture(autouse=True)
def _no_herdr_look(monkeypatch):
    """Every fake herdr lacks corral's plugin, so any test that starts the TUI
    would be asked whether to connect it. `herdr_look` turns it on again."""
    monkeypatch.setattr(ops, "herdr_look", lambda h, config_file: ops.HerdrLook())


@pytest.fixture
def herdr_look(_no_herdr_look, monkeypatch) -> None:
    """corral looks at its connection to herdr, as outside the tests."""
    monkeypatch.setattr(ops, "herdr_look", REAL_LOOK)


@pytest.fixture(autouse=True)
def _no_scan_debounce(monkeypatch):
    """The settings screen scans the root as it opens, and `settle` waits for
    that, so its pause for typing would be waited out in every test."""
    monkeypatch.setattr(settings, "SCAN_DEBOUNCE", 0)


@pytest.fixture(autouse=True)
def _shell_answers(monkeypatch):
    """What the shell said is a test's own. A test that sets a real `SHELL`
    gives it all the time a busy machine may need."""
    monkeypatch.setattr(tools, "_answers", {})
    monkeypatch.setattr(tools, "_slow", {})
    monkeypatch.setattr(tools, "SHELL_ASK_S", 30.0)


@pytest.fixture(autouse=True)
def _no_offer_pause(monkeypatch):
    """An offer's keys count at once, but for the tests about the pause."""
    monkeypatch.setattr(dialogs, "OFFER_PAUSE", 0)


@dataclass
class Opener:
    """Stands in for ops.open_detached: records each command, returns `result`."""

    calls: list[list[str]] = field(default_factory=list)
    result: str = ""

    def __call__(self, cmd: list[str], wait: float = ops.OPEN_WAIT) -> str:
        self.calls.append(cmd)
        return self.result


@pytest.fixture(autouse=True)
def opener(monkeypatch) -> Opener:
    """No test opens a file manager. Tests of the real ops.open_detached
    import it under another name before this replaces it."""
    rec = Opener()
    monkeypatch.setattr(ops, "open_detached", rec)
    return rec


class FakeClock:
    """Stands in for ops.time: sleep() advances monotonic() at once."""

    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, s: float) -> None:
        self.now += s


@pytest.fixture
def clock(monkeypatch) -> FakeClock:
    """ops waits (for an agent to be ready, DEC-34) on a clock that sleeps
    no real time."""
    c = FakeClock()
    monkeypatch.setattr(ops, "time", c)
    return c


@pytest.fixture
def mac(monkeypatch) -> None:
    """Run as on macOS, whatever CI runs on."""
    monkeypatch.setattr(sys, "platform", "darwin")


@pytest.fixture(autouse=True)
def _no_self_ws(monkeypatch):
    """In a pane these name the real herdr, its config and its session, and
    HERDR_BIN_PATH is what `corral herdr sync` runs."""
    for name in [n for n in os.environ if n.startswith("HERDR_")]:
        monkeypatch.delenv(name)


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch) -> Path:
    """A scratch home directory (the "~" project), outside the root."""
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    # The commands to run by hand go by its name; it doesn't exist, so that it
    # can't know a program of the machine's that a test says is missing.
    monkeypatch.setenv("SHELL", "/no-such-folder/sh")
    # The default config path is then under it: the TUI's rescan reads the
    # file, so it must never be the machine's own.
    monkeypatch.delenv("CORRAL_CONFIG", raising=False)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    return h


# --- an installed corral, and stub installers that upgrade it (DEC-43) -------------


@pytest.fixture
def machine(tmp_path, monkeypatch) -> Machine:
    m = Machine(tmp_path, tmp_path / "path")
    m.bin.mkdir()
    monkeypatch.setenv("PATH", f"{m.bin}:/usr/bin:/bin")
    return m


@pytest.fixture
def use(machine, monkeypatch):
    """Runs `corral upgrade` as the corral of a layout, with `newest` out."""

    def _use(at: layouts.Layout, newest: str | None = NEW) -> None:
        monkeypatch.setattr(releases, "detect", at.detect)

        def latest(tool: selfupgrade.Tool, install: selfupgrade.Install) -> str:
            if newest is None:
                raise selfupgrade.LookupFailed("couldn't reach it")
            return newest

        monkeypatch.setattr(selfupgrade, "latest", latest)

    return _use


@pytest.fixture
def uv(machine, use) -> layouts.Layout:
    """A uv tool, and a uv that upgrades it."""
    at = layouts.uv_tool(machine.top)
    machine.installed(at.prefix / "bin/corral")
    machine.installer(machine.bin / "uv", machine.sets_new)
    use(at)
    return at


@pytest.fixture
def brewed(machine, use) -> layouts.Layout:
    at = layouts.homebrew(machine.top)
    machine.installed(machine.top.resolve() / "opt/corral-herdr/bin/corral")
    machine.installer(machine.bin / "brew", f'[ "$1" = update ] || {machine.sets_new}')
    use(at)
    return at


@pytest.fixture
def pipx(machine, use) -> layouts.Layout:
    at = layouts.pipx(machine.top)
    machine.installed(at.prefix / "bin/corral")
    machine.installer(machine.bin / "pipx", machine.sets_new)
    use(at)
    return at


@pytest.fixture
def pip(machine, use) -> layouts.Layout:
    """The environment's own Python does both: upgrading, and saying the version."""
    at = layouts.environment(machine.top / "venv", "pip")
    says = f'case "$*" in *--version) cat "{machine.top}/version"; exit;; esac'
    machine.says(__version__)
    machine.installer(at.python, machine.sets_new, first=says)
    at.python.write_text(at.python.read_text().replace('echo "installer output"', "", 1))
    use(at)
    return at


@pytest.fixture
def project(machine, monkeypatch) -> Path:
    """The user's folder, whose files no installer may see."""
    folder = machine.top / "project"
    folder.mkdir()
    monkeypatch.chdir(folder)
    return folder


@pytest.fixture(autouse=True)
def looks(monkeypatch) -> list[list[str]]:
    """No test starts a process that looks for a release, which would use the
    network: the commands are kept instead, each as one that has ended."""
    started: list[list[str]] = []

    def popen(argv: list[str], **kw: object) -> SimpleNamespace:
        started.append(argv)
        return SimpleNamespace(poll=lambda: 0)

    fake = SimpleNamespace(Popen=popen, DEVNULL=subprocess.DEVNULL)
    monkeypatch.setattr(notice, "subprocess", fake)
    return started


@pytest.fixture(autouse=True)
def _no_exec(monkeypatch):
    """The TUI's restart would replace the test runner."""

    def execv(path, argv):
        raise AssertionError(f"a test would have become {argv}")

    monkeypatch.setattr(os, "execv", execv)


def git_available() -> bool:
    try:
        return subprocess.run(["git", "--version"], capture_output=True).returncode == 0
    except OSError:
        return False
