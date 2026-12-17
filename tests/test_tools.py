import subprocess
from dataclasses import replace

import pytest

from corral import tools
from corral.config import Config, Pane, Utility


@pytest.fixture
def path(monkeypatch):
    """The programs "on PATH": name -> location. Installing adds to it."""
    found: dict[str, str] = {}
    monkeypatch.setattr(tools.shutil, "which", lambda name: found.get(name))
    return found


@pytest.fixture
def runs(monkeypatch, path):
    """Record installer commands; each installs the tool it names unless
    the test sets runs.fail or runs.lands = False."""

    class Runs(list):
        fail = False
        lands = True

    calls = Runs()

    def run(argv, **kwargs):
        calls.append(argv)
        if calls.fail:
            return subprocess.CompletedProcess(
                argv, 1, stdout="boom\n" if kwargs["stdout"] else None
            )
        if calls.lands:
            name = next(t.name for t in tools.TOOLS if any(t.name in a for a in argv))
            path[name] = f"/bin/{name}"
        return subprocess.CompletedProcess(argv, 0, stdout="")

    monkeypatch.setattr(tools.subprocess, "run", run)
    return calls


@pytest.mark.parametrize(
    ("command", "prog"),
    [
        ("lazygit -p .", "lazygit"),
        ("A=1 B= C='x y' D=\"$HOME\" lazygit", "lazygit"),
        ("btop; zsh", "btop"),
        ("ls|less", "ls"),
        ("ls>out", "ls"),
        ("'my prog' x", "my prog"),
        ("~/my\\ bin/x -v", "~/my bin/x"),
        ("'~/x'", "./~/x"),
        ("A=1 \\\n  ./dev.sh", "./dev.sh"),
        ("prog '$x' *.md", "prog"),
    ],
)
def test_first_program(command, prog):
    assert tools.first_program(command) == prog


@pytest.mark.parametrize(
    "command",
    [
        "",
        "A=1",
        "A=1; nope",
        "cd web && npm run dev",
        "set -x",
        "while true; do date; sleep 5; done",
        "for f in *; do echo $f; done",
        "if true; then date; fi",
        "{ ls; }",
        "(ls)",
        "! ls",
        "[ -f x ] && ls",
        "[[ -f x ]] && ls",
        "$EDITOR todo.md",
        '"$HOME/bin/x"',
        "$(which ls) -l",
        "`which ls` -l",
        'A="$(date "+%s x")" nope',
        "A=$(date) nope",
        "A=(1 2) nope",
        "> out nope",
        "2>/dev/null nope",
        "f() { ls; }; f",
        "f () { ls; }; f",
        "# a note",
        "./*.sh",
    ],
)
def test_shell_syntax_has_no_program_to_look_up(command, tmp_path):
    assert tools.first_program(command) == ""
    assert tools.missing_program(command, tmp_path) == ""


def test_missing_program_looks_paths_up_from_the_folder(tmp_path, home):
    for d in (tmp_path, home):
        (d / "run.sh").write_text("")
        (d / "run.sh").chmod(0o755)
    for command in ("env", "A=1 B= env", "./run.sh -x", "~/run.sh", f"{home}/run.sh"):
        assert tools.missing_program(command, tmp_path) == ""
    assert tools.missing_program("A=1 nope-x --y", tmp_path) == "nope-x"
    assert tools.missing_program("nope-x;ls", tmp_path) == "nope-x"
    assert tools.missing_program("./gone.sh", tmp_path) == "./gone.sh"
    assert tools.missing_program("~nosuchuser/x", tmp_path) == "~nosuchuser/x"
    assert tools.missing_program('echo "open', tmp_path) == 'echo "open'


def test_status_lists_only_programs_that_dont_depend_on_the_project(home):
    (home / "dash").write_text("")
    (home / "dash").chmod(0o755)
    commands = ["A=1 lazygit", "./dev.sh", "bin/x", "cd web && x", "$EDITOR", "~/dash", "'open"]
    panes = [Pane(f"p{i}", c) for i, c in enumerate(commands)]
    rows = {s.name: s for s in tools.status(Config(utility=Utility(True, tuple(panes))))}
    assert list(rows) == ["yazi", "lazygit", "~/dash"]
    assert rows["lazygit"].panes == ["p0"]
    assert rows["~/dash"].path == str(home / "dash")


def test_status_lists_known_tools_then_other_pane_programs(path):
    path["yazi"] = "/bin/yazi"
    path["brew"] = "/bin/brew"
    cfg = Config(
        utility=Utility.shorthand(top="yazi", bottom_left="htop -d 5", bottom_right="lazygit")
    )
    rows = {s.name: s for s in tools.status(cfg)}
    assert list(rows) == ["yazi", "lazygit", "htop"]
    assert rows["yazi"].installed
    assert rows["yazi"].panes == ["top"]
    assert rows["lazygit"].summary == "a terminal UI for git"
    assert rows["lazygit"].install == ["brew", "install", "lazygit"]
    assert rows["htop"].panes == ["bottom_left"]
    assert rows["htop"].summary == ""
    assert rows["htop"].install is None
    assert [s.name for s in tools.missing(cfg)] == ["lazygit"]  # htop: not ours to install
    unused = replace(cfg, utility=Utility.shorthand(bottom_left="htop -d 5", bottom_right=""))
    assert tools.missing(unused) == []


def test_install_picks_the_first_manager_found(path, runs):
    path["go"] = "/bin/go"
    res = tools.install("lazygit")
    assert res.action == "installed"
    assert runs == [["go", "install", "github.com/jesseduffield/lazygit@latest"]]
    path["pacman"] = "/bin/pacman"
    assert tools.install("yazi", dry_run=True).command == [
        "sudo", "pacman", "-S", "--needed", "yazi",
    ]  # fmt: skip


def test_install_outcomes(path, runs):
    assert tools.install("nano").action == "unknown"
    assert tools.install("yazi").action == "no-installer"
    assert "yazi-rs.github.io" in tools.install("yazi").error
    path["brew"] = "/bin/brew"
    assert tools.install("yazi", dry_run=True).action == "planned"
    assert runs == []

    runs.fail = True
    res = tools.install("yazi", capture=True)
    assert res.action == "failed"
    assert "exited with status 1" in res.error
    assert "boom" in res.error

    runs.fail, runs.lands = False, False
    res = tools.install("yazi")
    assert res.action == "failed"
    assert "isn't on PATH" in res.error

    runs.lands = True
    assert tools.install("yazi").action == "installed"
    assert tools.install("yazi").action == "have"
    assert len(runs) == 3
