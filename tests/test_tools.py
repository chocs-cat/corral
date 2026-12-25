import os
import shutil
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
    with pytest.raises(ValueError, match="No closing quotation"):
        tools.missing_program('echo "open', tmp_path)


@pytest.mark.parametrize(
    "command",
    [
        "cat <<'EOF'\nit's here\nEOF",
        "cat <<EOF >out\nit's $x\nEOF\necho 'done'",
        "cat <<-\\EOF\n\tit's\n\tEOF\n",
        "cat <<A - <<\"B C\"\nit's\nA\nit's\nB C\n",
    ],
)
def test_a_here_documents_text_is_not_shell_words(command):
    assert tools.first_program(command) == "cat"


@pytest.mark.parametrize(
    "command",
    [
        "cat <<< x\necho 'open",
        "cat '<<EOF'\necho 'open\nEOF",
        "cat $((1 <<EOF))\necho 'open\nEOF",
        "cat # <<EOF\necho 'open\nEOF",
        "cat <<EOF\nx\nEOF\necho 'open",
        "cat <<EOF\nit's not over",
    ],
)
def test_an_open_quote_outside_a_here_document_still_counts(command):
    with pytest.raises(ValueError, match="No closing quotation"):
        tools.first_program(command)


RC = {
    "bash": (".bashrc", "alias ll='ls -l'\ndev() { ls; }\n"),
    "zsh": (".zshrc", "alias ll='ls -l'\ndev() { ls; }\n"),
    "fish": (".config/fish/config.fish", "alias ll 'ls -l'\nfunction dev; ls; end\n"),
}


@pytest.mark.parametrize("shell", RC)
def test_the_users_shell_is_asked_about_a_name_not_on_path(shell, home, tmp_path, monkeypatch):
    exe = shutil.which(shell)
    if not exe:
        pytest.skip(f"{shell} is not installed")
    monkeypatch.setenv("SHELL", exe)
    monkeypatch.delenv("ZDOTDIR", raising=False)
    rc, text = RC[shell]
    (home / rc).parent.mkdir(parents=True, exist_ok=True)
    (home / rc).write_text(f"echo hello\n{text}")
    assert tools.missing_program("ll -a", tmp_path) == "ll"  # not asked yet
    assert tools.missing_program("ll -a", tmp_path, ask=True) == ""
    assert tools.missing_program("ll -a", tmp_path) == ""
    assert tools.missing_program("dev", tmp_path, ask=True) == ""
    assert tools.missing_program("nope-x", tmp_path, ask=True) == "nope-x"
    assert tools.missing_program("'a b;echo'", tmp_path, ask=True) == "a b;echo"


def test_a_shell_that_takes_too_long_is_stopped_and_left_alone(home, tmp_path, monkeypatch):
    shell = tmp_path / "slowsh"
    shell.write_text(f"#!/bin/sh\necho $$ >>{tmp_path}/pids\nsleep 600\n")
    shell.chmod(0o755)
    monkeypatch.setenv("SHELL", str(shell))
    monkeypatch.setattr(tools, "SHELL_ASK_S", 0.5)
    assert tools.missing_program("ll", tmp_path, ask=True) == "ll"
    assert tools.missing_program("gs", tmp_path, ask=True) == "gs"
    pids = (tmp_path / "pids").read_text().split() if (tmp_path / "pids").exists() else []
    assert len(pids) <= 1  # asked once; none if it hadn't even begun
    for pid in pids:
        with pytest.raises(ProcessLookupError):
            os.kill(int(pid), 0)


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
