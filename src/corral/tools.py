"""The programs the panes corral builds run: telling which program a command
starts and whether it's installed, and installing the ones corral knows (yazi
and lazygit, the utility tab's defaults) with whichever package manager is at
hand.

corral.ops, the CLI (`corral tools`) and the TUI's settings screen use this."""

from __future__ import annotations

import contextlib
import os
import re
import shlex
import shutil
import signal
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO

from corral.config import Config, expand_user

# Words a shell runs itself, so never looked up on PATH: the keywords and
# builtins of sh, bash, zsh and fish (a pane runs the user's own shell).
SHELL_WORDS = frozenset(
    """
    if then else elif fi for foreach while until do done case esac select
    function time coproc repeat end switch begin and or not nocorrect noglob
    . : alias autoload bg bind bindkey break builtin caller cd chdir command
    compgen complete compopt continue declare dirs disable disown echo emulate
    enable eval exec exit export false fc fg float functions getopts hash help
    history integer jobs kill let limit local logout mapfile popd print printf
    pushd pwd read readarray readonly rehash return sched set setopt shift
    shopt source suspend test times trap true type typeset ulimit umask
    unalias unfunction unhash unlimit unset unsetopt wait whence where which
    zmodload zstyle abbr argparse block contains count emit fish_add_path
    funced funcsave math path random set_color status string
    """.split()  # noqa: SIM905
)
_ESCAPE = re.compile(r"\\.", re.DOTALL)
# The parts of a shell word: bare text, an escaped character, a quoted string.
_PART = re.compile(r"""[^\s;&|<>()'"\\]+|\\.|'[^']*'|"(?:[^"\\]|\\.)*["]""", re.DOTALL)
_ASSIGNMENT = re.compile(r"[A-Za-z_]\w*(\[[^]]*\])?\+?=")
_SUBSTITUTION = re.compile(r"\$[({]|`")
# In bare text: globs and braces anywhere, and what starts a comment, a
# negation, a job or one of zsh's `=name` and `~+` expansions.
_SYNTAX = re.compile(r"[*?\[{}]")
_SYNTAX_START = re.compile(r"[#!%=]|~[-+\d]")
# What matters to finding here-documents: one's start, the end of a line, and
# what may hold a `<<` that starts none (a quoted string, a comment, a
# here-string, arithmetic). Anything else is a character of its own.
_HEREDOC = re.compile(
    rf"""\\.|'[^']*'|"(?:[^"\\]|\\.)*"|(?<![^\s;&|()])\#[^\n]*|<<<|\(\(.*?\)\)
    |<<(?P<dash>-?)[ \t]*(?P<end>(?:{_PART.pattern})+)|(?P<line>\n)|.""",
    re.DOTALL | re.VERBOSE,
)


def _without_heredocs(command: str) -> str:
    """The command without its here-documents' text, which shlex would read as
    shell words. One that never ends is left as it is."""
    out: list[str] = []
    ends: list[tuple[bool, str]] = []  # of those begun on this line: `<<-`, delimiter
    pos = 0
    while m := _HEREDOC.match(command, pos):
        out.append(m.group())
        pos = m.end()
        if m["end"]:
            ends.append((bool(m["dash"]), shlex.split(m["end"])[0]))
        elif m["line"]:
            for dash, end in ends:
                while True:
                    if pos >= len(command):
                        return command
                    line, _, _ = command[pos:].partition("\n")
                    pos += len(line) + 1
                    if (line.lstrip("\t") if dash else line) == end:
                        break
            ends = []
    return "".join(out)


def first_program(command: str) -> str:
    """The program a shell command plainly starts with, a name or a path
    (`~` unexpanded), after any `VAR=x`; "" when there is none to look up: an
    empty command, shell syntax, a shell's own word or a variable.
    ValueError when the command can't be parsed."""
    shlex.split(_without_heredocs(command))
    command = command.replace("\\\n", "")  # a continued line
    pos = 0
    while True:
        while pos < len(command) and command[pos] in " \t":
            pos += 1
        start, parts = pos, []
        while m := _PART.match(command, pos):
            parts.append(m.group())
            pos = m.end()
        word = command[start:pos]
        if not _ASSIGNMENT.match(word):
            break
        if _SUBSTITUTION.search(word):
            return ""  # may hold spaces and quotes of its own
    rest = command[pos:]
    if (
        not word
        or rest.lstrip(" \t").startswith("(")
        or (word.isdigit() and rest[:1] in ("<", ">"))
    ):
        return ""  # an operator, a function's definition, a redirection
    if word in SHELL_WORDS or _SYNTAX_START.match(word):
        return ""
    for part in parts:
        if part[0] not in "'\\" and re.search(r"[$`]", _ESCAPE.sub("", part)):
            return ""
        if part[0] not in "'\"\\" and _SYNTAX.search(part):
            return ""
    name = shlex.split(word)[0]
    if name.startswith("~") and word[0] != "~":
        return f"./{name}"  # quoted, so not the home directory
    return name


def is_relative(prog: str) -> bool:
    """Whether a program is a path that depends on the folder it runs in."""
    return "/" in prog and not prog.startswith(("/", "~"))


def find_program(prog: str, folder: Path | None = None) -> str | None:
    """Where a program from `first_program` is, or None: a name on PATH, a
    path as the shell would find it from `folder`."""
    if "/" in prog:
        prog = str((folder or Path()) / (expand_user(prog) or prog))
    return shutil.which(prog)


# How long the user's shell gets to say whether it knows a name (DEC-49), and
# how long corral then leaves alone a shell that took longer.
SHELL_ASK_S = 3.0
SHELL_REST_S = 60.0
_FOUND = "corral: the shell knows it"
_answers: dict[tuple[str, str], bool] = {}  # by shell and name
_slow: dict[str, float] = {}  # shell -> when it last ran out of time


def shell_answer(prog: str) -> bool:
    """Whether the user's shell said, when it was last asked, that it runs
    `prog` itself; never asks."""
    return _answers.get((os.environ.get("SHELL", ""), prog), False)


def ask_shell(prog: str) -> bool:
    """Ask the user's shell whether it can run a name that isn't on PATH: an
    alias or a function of theirs, or a program on a PATH their startup files
    set (DEC-49). Those files run, as they do in a pane, but with no terminal.
    False when the shell doesn't say so within SHELL_ASK_S."""
    shell = os.environ.get("SHELL", "")
    if "/" in prog or prog.startswith("-") or not shell:
        return False
    if time.monotonic() - _slow.get(shell, -SHELL_REST_S) < SHELL_REST_S:
        return shell_answer(prog)
    name = shlex.quote(prog)
    script = f"command -v {name} >/dev/null && echo '{_FOUND}'"
    if Path(shell).name == "fish":  # its `command -v` leaves functions out
        script = f"type -q {name}; and echo '{_FOUND}'"
    # A file, not a pipe: something the startup files leave running would hold
    # a pipe open. A session of its own: an interactive shell takes over the
    # terminal it finds, which is corral's.
    with tempfile.TemporaryFile() as out:
        try:
            proc = subprocess.Popen(
                [shell, "-ic", script],
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=subprocess.DEVNULL,
                cwd=Path.home(),
                start_new_session=True,
            )
        except OSError:
            return False
        try:
            proc.wait(SHELL_ASK_S)
        except subprocess.TimeoutExpired:
            _slow[shell] = time.monotonic()
        finally:
            if proc.poll() is None:
                with contextlib.suppress(OSError):
                    os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
        out.seek(0)
        found = _FOUND.encode() in out.read()
    _answers[shell, prog] = found
    return found


def missing_program(command: str, folder: Path, *, ask: bool = False) -> str:
    """The program that keeps a command from running in `folder`, or "" when
    it could run. Only a name or path that plainly isn't there counts (#89),
    and that the user's shell doesn't know either: with `ask` it is asked,
    which takes a moment, else what it last said goes. ValueError when the
    command can't be parsed."""
    prog = first_program(command)
    if not prog or find_program(prog, folder):
        return ""
    return "" if (ask_shell if ask else shell_answer)(prog) else prog


@dataclass(frozen=True)
class Recipe:
    manager: str  # the program that must be on PATH: "brew"
    argv: tuple[str, ...]  # the command that installs the tool


@dataclass(frozen=True)
class Tool:
    name: str
    summary: str  # what it is, in a few words
    detail: str  # what it's for in the utility tab
    homepage: str
    recipes: tuple[Recipe, ...]  # tried in order: the first whose manager exists


TOOLS = (
    Tool(
        "yazi",
        "a terminal file manager",
        "browse, preview, open and rename the project's files",
        "https://yazi-rs.github.io",
        (
            Recipe("brew", ("brew", "install", "yazi")),
            Recipe("pacman", ("sudo", "pacman", "-S", "--needed", "yazi")),
        ),
    ),
    Tool(
        "lazygit",
        "a terminal UI for git",
        "stage, commit, branch, rebase and push with single keys",
        "https://github.com/jesseduffield/lazygit",
        (
            Recipe("brew", ("brew", "install", "lazygit")),
            Recipe("pacman", ("sudo", "pacman", "-S", "--needed", "lazygit")),
            Recipe("go", ("go", "install", "github.com/jesseduffield/lazygit@latest")),
        ),
    ),
)


def known(name: str) -> Tool | None:
    return next((t for t in TOOLS if t.name == name), None)


def recipe(tool: Tool) -> Recipe | None:
    """How to install tool here: the first recipe whose manager is on PATH."""
    return next((r for r in tool.recipes if shutil.which(r.manager)), None)


@dataclass
class ToolStatus:
    name: str
    summary: str  # "" for a program corral doesn't know
    detail: str
    homepage: str
    path: str | None  # where it's installed, or None
    panes: list[str] = field(default_factory=list)  # utility panes that run it
    install: list[str] | None = None  # the command that would install it

    @property
    def installed(self) -> bool:
        return self.path is not None


def status_of(name: str, panes: list[str] | None = None) -> ToolStatus:
    tool = known(name)
    r = recipe(tool) if tool else None
    return ToolStatus(
        name=name,
        summary=tool.summary if tool else "",
        detail=tool.detail if tool else "",
        homepage=tool.homepage if tool else "",
        path=find_program(name),
        panes=panes or [],
        install=list(r.argv) if r else None,
    )


def status(cfg: Config) -> list[ToolStatus]:
    """The tools corral knows, then any other program a utility pane runs,
    unless it is a path that depends on the project."""
    used: dict[str, list[str]] = {t.name: [] for t in TOOLS}
    for pane in cfg.utility.panes:
        try:
            prog = first_program(pane.command)
        except ValueError:
            continue
        if prog and not is_relative(prog):
            used.setdefault(prog, []).append(pane.name)
    return [status_of(name, panes) for name, panes in used.items()]


def missing(cfg: Config) -> list[ToolStatus]:
    """Known tools the utility tab runs that aren't installed."""
    return [s for s in status(cfg) if s.panes and s.summary and not s.installed]


@dataclass
class InstallResult:
    name: str
    action: str  # installed | have | failed | no-installer | unknown | planned
    command: list[str] | None = None
    path: str | None = None
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.action in ("installed", "have", "planned")


def install(
    name: str,
    *,
    dry_run: bool = False,
    stdout: IO[str] | None = None,
    capture: bool = False,
) -> InstallResult:
    """Install one known tool with the first package manager found. The
    installer runs in the foreground with the terminal's stdin, so sudo and
    package-manager prompts work; `stdout` redirects its output (the CLI
    sends it to stderr in --json mode), and `capture` collects it instead,
    for a caller with no terminal to hand over."""
    tool = known(name)
    if not tool:
        choices = ", ".join(t.name for t in TOOLS)
        return InstallResult(name, "unknown", error=f"corral can't install {name} (only {choices})")
    if found := shutil.which(name):
        return InstallResult(name, "have", path=found)
    r = recipe(tool)
    if not r:
        managers = ", ".join(dict.fromkeys(x.manager for x in tool.recipes))
        return InstallResult(
            name,
            "no-installer",
            error=f"none of {managers} is installed; see {tool.homepage}",
        )
    argv = list(r.argv)
    if dry_run:
        return InstallResult(name, "planned", command=argv)
    try:
        proc = subprocess.run(
            argv,
            stdout=subprocess.PIPE if capture else stdout,
            stderr=subprocess.STDOUT if capture else None,
            text=True,
            check=False,
        )
    except OSError as e:
        return InstallResult(name, "failed", command=argv, error=str(e))
    if proc.returncode != 0:
        tail = (proc.stdout or "").strip().splitlines()[-3:] if capture else []
        why = f"{shlex.join(argv)} exited with status {proc.returncode}"
        return InstallResult(name, "failed", argv, error="\n".join([why, *tail]))
    found = shutil.which(name)
    if not found:
        return InstallResult(
            name,
            "failed",
            argv,
            error=f"{shlex.join(argv)} finished, but {name} isn't on PATH yet"
            + (" (go installs to $(go env GOPATH)/bin)" if r.manager == "go" else ""),
        )
    return InstallResult(name, "installed", argv, path=found)
