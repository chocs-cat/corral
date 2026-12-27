import io
import json
import shlex
import sys

import pytest

from corral import cli, ops
from tests.fake_herdr import fail


def test_up_json(run, root, capsys):
    assert run("up", str(root / "courses"), "--json", "--no-focus") == 0
    out = json.loads(capsys.readouterr().out)
    assert out["action"] == "created"
    assert out["label"] == "courses"
    assert [t["action"] for t in out["tabs"]] == ["added", "added"]


def test_up_on_a_symlinked_projects_path_opens_that_project(run, root, tmp_path, capsys):
    (tmp_path / "elsewhere").mkdir()
    (root / "linked").symlink_to(tmp_path / "elsewhere")
    assert run("up", str(tmp_path / "elsewhere"), "--no-focus") == 0
    capsys.readouterr()
    assert run("ls", "--open", "--json") == 0
    out = json.loads(capsys.readouterr().out)
    assert [p["project"] for p in out["projects"]] == ["linked"]
    assert out["other_workspaces"] == []


def test_up_reports_a_utility_command_that_doesnt_launch(run, herdr, root, capsys):
    herdr.fail_run.add("true")
    conf = root.parent / "utility.toml"
    conf.write_text(
        '[[utility.panes]]\nname = "files"\ncommand = "true"\n'
        '[[utility.panes]]\nname = "gone"\ncommand = "no-such-program"\n'
        'split = "files"\ndirection = "down"\npercent = 50\n'
    )
    args = ("--json", "--no-focus", "--config", str(conf))
    assert run("up", str(root / "courses"), *args) == cli.EXIT_FAILED
    out = json.loads(capsys.readouterr().out)
    utility, agent = out["tabs"]
    assert (out["action"], utility["action"], agent["action"]) == ("created", "failed", "added")
    assert utility["error"].startswith("true ")
    assert "no-such-program" not in utility["error"]  # not installed: a plain shell, no failure
    assert out["workspace"] in herdr.ws
    assert utility["pane"] in herdr.panes


def test_ls_json_matches_workspaces(run, root, capsys):
    run("up", str(root / "shop" / "api"), "--no-focus")
    capsys.readouterr()
    assert run("ls", "--json", "--open") == 0
    out = json.loads(capsys.readouterr().out)
    assert [p["project"] for p in out["projects"]] == ["shop/api"]
    assert out["projects"][0]["workspace"]["agents"][0]["status"] == "idle"


def test_exit_codes(run, capsys):
    assert run("tab", "nope", "-w", "w1") == cli.EXIT_USAGE  # unknown model
    assert run("close", "ghost") == cli.EXIT_FAILED
    assert run("stop") == cli.EXIT_USAGE  # no target, no --all


def test_config_init_and_show(run, tmp_path, capsys):
    target = tmp_path / "cfg" / "config.toml"
    assert run("config", "init", "--config", str(target)) == 0
    assert target.exists()
    assert run("config", "init", "--config", str(target)) == cli.EXIT_FAILED
    capsys.readouterr()
    assert run("config", "show", "--config", str(target)) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["file"] == str(target)
    assert shown["nested_folders"] is False
    assert shown["crew"] == {"finished": "close", "group": True, "pr_toasts": False}
    assert shown["shell_timeout_ms"] == 90000
    assert list(shown).index("nested_folders") == list(shown).index("scan_depth") + 1


def test_config_show_prints_the_control_center_tabs(run, tmp_path, capsys):
    assert run("config", "show", "--json") == 0
    assert json.loads(capsys.readouterr().out)["control_center"] == {
        "prefix": "🟪",
        "name": "Control Center",
        "tabs": [],
    }
    cfg = tmp_path / "c.toml"
    cfg.write_text(
        '[control_center]\nprefix = "★"\nname = ""\n'
        '[[control_center.tabs]]\nname = "Logs"\ncommand = "x"\nfolder = "~/logs"\n'
        '[[control_center.tabs]]\nagent = "opus"\n'
    )
    assert run("--config", str(cfg), "config", "show", "--json") == 0
    assert json.loads(capsys.readouterr().out)["control_center"] == {
        "prefix": "★",
        "name": "",
        "tabs": [
            {"name": "Logs", "command": "x", "agent": "", "folder": "~/logs"},
            {"name": "", "command": "", "agent": "opus", "folder": ""},
        ],
    }
    cfg.write_text('[[control_center.tabs]]\ncommand = "x"\n')
    assert run("--config", str(cfg), "config", "show", "--json") == cli.EXIT_USAGE
    assert "control_center.tabs[0]: name is required" in capsys.readouterr().err


def test_config_show_prints_the_utility_panes(run, tmp_path, capsys):
    assert run("config", "show") == 0
    u = json.loads(capsys.readouterr().out)["utility"]
    assert list(u) == ["enabled", "panes"]
    assert u["enabled"] is True
    assert [p["name"] for p in u["panes"]] == ["top", "bottom_left", "bottom_right"]
    assert u["panes"][0] == {
        "name": "top",
        "command": "yazi",
        "split": None,
        "direction": None,
        "percent": None,
        "focus": False,
        "git_only": False,
    }
    assert u["panes"][2] == {
        "name": "bottom_right",
        "command": "lazygit",
        "split": "bottom_left",
        "direction": "right",
        "percent": 65,
        "focus": False,
        "git_only": True,
    }


def test_bad_utility_pane_is_a_usage_error(run, tmp_path, capsys):
    cfg = tmp_path / "bad.toml"
    cfg.write_text('[[utility.panes]]\nname = "a"\n[[utility.panes]]\nname = "a"\n')
    assert run("--config", str(cfg), "config", "show") == cli.EXIT_USAGE
    assert "utility.panes[1] 'a': duplicate name" in capsys.readouterr().err


def test_ls_json_lists_plain_nested_folders_when_asked(run, root, tmp_path, capsys):
    (root / "scratch" / "drafts").mkdir()
    cfg = tmp_path / "cfg.toml"
    cfg.write_text("nested_folders = true\n")
    assert run("ls", "--json", "--config", str(cfg)) == 0
    rows = {p["project"]: p for p in json.loads(capsys.readouterr().out)["projects"]}
    assert rows["scratch/drafts"]["is_repo"] is False
    assert run("ls", "--json") == 0  # off by default
    rows = {p["project"]: p for p in json.loads(capsys.readouterr().out)["projects"]}
    assert "scratch/drafts" not in rows


@pytest.mark.parametrize("before", [True, False])
def test_global_options_either_side_of_the_command(run, root, tmp_path, capsys, before):
    """--root/--config/--json work before the subcommand as well as after."""
    other = tmp_path / "Other"
    (other / "solo" / ".git").mkdir(parents=True)
    cfg = tmp_path / "cfg.toml"
    cfg.write_text("scan_depth = 1\n")
    opts = ["--root", str(other), "--config", str(cfg), "--json"]
    argv = [*opts, "ls"] if before else ["ls", *opts]
    assert run(*argv) == 0
    out = json.loads(capsys.readouterr().out)  # --json honoured
    assert out["root"] == str(other)  # --root honoured, not $CORRAL_ROOT
    assert [p["project"] for p in out["projects"]] == ["~", "solo"]
    assert run(*(["--config", str(cfg), "config", "show"])) == 0
    assert json.loads(capsys.readouterr().out)["file"] == str(cfg)


def test_option_after_the_command_wins(run, root, tmp_path, capsys):
    other = tmp_path / "Other"
    other.mkdir()
    assert run("--root", str(root), "ls", "--json", "--root", str(other)) == 0
    assert json.loads(capsys.readouterr().out)["root"] == str(other)


def test_tools_json_and_install_dry_run(run, capsys, monkeypatch):
    from corral import tools

    monkeypatch.setattr(tools.shutil, "which", lambda n: "/bin/brew" if n == "brew" else None)
    assert run("tools", "--json") == 0
    out = json.loads(capsys.readouterr().out)
    lazygit = next(t for t in out["tools"] if t["name"] == "lazygit")
    assert lazygit["path"] is None
    assert lazygit["panes"] == ["bottom_right"]
    assert lazygit["install"] == ["brew", "install", "lazygit"]

    assert run("tools", "install", "--dry-run", "--json") == 0
    out = json.loads(capsys.readouterr().out)
    assert [(r["name"], r["action"]) for r in out] == [("yazi", "planned"), ("lazygit", "planned")]
    assert run("tools", "install", "nano") == cli.EXIT_USAGE


LIST_LAYOUT = """\
[[utility.panes]]
name = "files"
command = "yazi"
[[utility.panes]]
name = "git"
command = "lazygit"
split = "files"
direction = "right"
percent = 40
"""


def test_tools_names_the_panes_by_their_names(run, tmp_path, capsys, monkeypatch):
    from corral import tools

    monkeypatch.setattr(tools.shutil, "which", lambda n: None)
    assert run("tools") == 0
    assert "runs in the bottom-right pane" in capsys.readouterr().out  # the shorthand's display
    cfg = tmp_path / "list.toml"
    cfg.write_text(LIST_LAYOUT)
    assert run("--config", str(cfg), "tools", "--json") == 0
    out = {t["name"]: t["panes"] for t in json.loads(capsys.readouterr().out)["tools"]}
    assert out == {"yazi": ["files"], "lazygit": ["git"]}
    assert run("--config", str(cfg), "tools") == 0
    text = capsys.readouterr().out
    assert "runs in the files pane" in text
    assert "runs in the git pane" in text
    # Shell syntax and a project's own script are no program to list (#89).
    one = '[[utility.panes]]\nname = "main"\ncommand = "{}"\n'
    for command, listed in (("cd web && x", []), ("./dev.sh", []), ("A=1 btop", ["btop"])):
        cfg.write_text(one.format(command))
        assert run("--config", str(cfg), "tools", "--json") == 0
        rows = json.loads(capsys.readouterr().out)["tools"]
        assert [t["name"] for t in rows if t["panes"]] == listed


def test_reveal_json(run, root, mac, opener, capsys):
    assert run("reveal", "shop/api", "--json") == 0
    out = json.loads(capsys.readouterr().out)
    assert list(out) == ["target", "path", "workspace", "command", "action", "error"]
    assert out["action"] == "opened"
    assert opener.calls == [["open", str((root / "shop" / "api").resolve())]]


def test_reveal_not_found_fails(run, mac, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert run("reveal", "ghost") == cli.EXIT_FAILED
    assert "FAILED 'ghost' — not found" in capsys.readouterr().err


def test_reveal_unknown_user_fails(run, mac, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert run("reveal", "~nosuchuser-zz") == cli.EXIT_FAILED
    assert "FAILED '~nosuchuser-zz' — not found" in capsys.readouterr().err


def test_reveal_dry_run_defaults_to_the_cwd(run, mac, opener, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert run("reveal", "--dry-run", "--json") == 0
    out = json.loads(capsys.readouterr().out)
    assert (out["action"], out["path"]) == ("would-open", str(tmp_path.resolve()))
    assert opener.calls == []


def test_reveal_without_herdr_never_exits_3(run, herdr, root, mac, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    herdr.unavailable = True
    assert run("reveal", "w3") == cli.EXIT_FAILED
    assert "herdr isn't running" in capsys.readouterr().err
    assert run("reveal", str(root / "courses")) == 0


def test_reveal_help(run, capsys):
    with pytest.raises(SystemExit) as e:
        run("reveal", "--help")
    assert e.value.code == 0
    assert "Open a folder in the file manager" in capsys.readouterr().out


# --- --fresh (DEC-26) -----------------------------------------------------------
# Every --fresh test goes through `run` (FakeHerdr) with os.execvp patched.


@pytest.fixture
def exec_calls(monkeypatch):
    calls = []
    monkeypatch.setattr(cli.os, "execvp", lambda file, args: calls.append((file, args)))
    return calls


@pytest.fixture
def terminal(monkeypatch):
    monkeypatch.setattr(cli, "_on_terminal", lambda: True)


class TtyInput(io.StringIO):
    def isatty(self) -> bool:
        return True


def working(herdr, label="a", name="a1", status="working") -> str:
    ws, _, _ = herdr.create_workspace("/old", label)
    _, pane = herdr.create_tab(ws, "/old", name)
    herdr.agent_start(name, "claude", pane, 0, [])
    herdr.agents[pane]["status"] = status
    herdr.calls.clear()
    return ws


@pytest.mark.parametrize(
    "argv", [["--fresh", "ls"], ["--yes"], ["-y"], ["--dry-run"], ["-n", "up", "x"]]
)
def test_fresh_usage_errors(run, herdr, exec_calls, capsys, argv):
    with pytest.raises(SystemExit) as e:
        run(*argv)
    assert e.value.code == cli.EXIT_USAGE
    assert "--fresh" in capsys.readouterr().err
    assert (herdr.calls, herdr.ws, exec_calls) == ([], {}, [])


def test_subcommand_dry_run_is_not_fresh_dry_run(run, herdr, root, capsys):
    assert run("up", str(root / "courses"), "-n", "--json") == 0
    assert json.loads(capsys.readouterr().out)["action"] == "planned"
    assert herdr.ws == {}
    ws = working(herdr, status="idle")
    assert run("close", ws, "--dry-run", "--json") == 0
    assert json.loads(capsys.readouterr().out)[0]["action"] == "would-close"
    assert ws in herdr.ws


def tui_command(*argv: str) -> str:
    return cli._tui_command(cli.Ctx(cli.build_parser().parse_args(["--fresh", *argv])))


@pytest.fixture
def no_overrides(run, monkeypatch):
    monkeypatch.delenv("CORRAL_ROOT")
    monkeypatch.delenv("CORRAL_CONFIG")


@pytest.fixture
def on_path(monkeypatch):
    monkeypatch.setattr(cli.shutil, "which", lambda n: "/bin/corral" if n == "corral" else None)


def test_tui_command_without_overrides(no_overrides, monkeypatch):
    monkeypatch.setattr(cli.shutil, "which", lambda n: "/bin/corral" if n == "corral" else None)
    assert tui_command() == "corral"
    monkeypatch.setattr(cli.shutil, "which", lambda n: None)
    assert tui_command() == shlex.join([sys.executable, "-P", "-m", "corral"])


def test_tui_command_root_and_config_are_absolute(
    no_overrides, on_path, root, tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    assert tui_command("--root", "Code") == shlex.join(["corral", "--root", str(root)])
    assert tui_command("--config", "c.toml") == shlex.join(
        ["corral", "--config", str(tmp_path / "c.toml")]
    )
    ctx = cli.Ctx(cli.build_parser().parse_args(["tui", "Code"]))
    ctx.cfg.root = root  # as cmd_tui sets it
    assert cli._tui_command(ctx, "Code") == shlex.join(["corral", "--root", str(root)])
    monkeypatch.setenv("CORRAL_ROOT", "Code")
    monkeypatch.setenv("CORRAL_CONFIG", "e.toml")
    assert tui_command() == shlex.join(
        ["corral", "--root", str(root), "--config", str(tmp_path / "e.toml")]
    )


def test_fresh_corral_tab_runs_the_tui_command(run, herdr, on_path, exec_calls, capsys):
    assert run("--fresh", "--json") == 0
    out = json.loads(capsys.readouterr().out)
    ran = [p["ran"] for p in herdr.panes.values() if p["tab"] == out["tab"]]
    assert ran == [[tui_command("--json")]]
    assert "--root" in ran[0][0]
    assert "--config" in ran[0][0]


def test_fresh_json_output(run, herdr, exec_calls, capsys):
    old = working(herdr, status="idle")
    assert run("--fresh", "--json") == 0
    out = json.loads(capsys.readouterr().out)
    assert list(out) == [
        "action", "started_server", "workspace", "tab", "tabs", "running", "closed", "error"
    ]  # fmt: skip
    assert out["action"] == "reset"
    assert [c["workspace"] for c in out["closed"]] == [old]


def test_fresh_json_with_a_working_agent_cancels_without_asking(
    run, herdr, exec_calls, terminal, monkeypatch, capsys
):
    old = working(herdr)
    stdin = TtyInput("y\n")
    monkeypatch.setattr(sys, "stdin", stdin)
    assert run("--fresh", "--json") == cli.EXIT_FAILED
    io_ = capsys.readouterr()
    out = json.loads(io_.out)
    assert (out["action"], out["running"]) == ("cancelled", ["a1"])
    assert "a1 working or blocked; rerun with --yes" in io_.err
    assert "[y/N]" not in io_.err
    assert stdin.read() == "y\n"  # nothing asked
    assert list(herdr.ws) == [old]
    assert exec_calls == []


@pytest.mark.parametrize("yes", ["--yes", "-y"])
def test_fresh_yes_closes_working_agents(run, herdr, exec_calls, terminal, capsys, yes):
    old = working(herdr)
    assert run("--fresh", yes, "--json") == 0
    out = json.loads(capsys.readouterr().out)
    assert out["action"] == "reset"
    assert old not in herdr.ws
    assert exec_calls == []  # --json never attaches


@pytest.mark.parametrize(
    ("answer", "code", "action"),
    [("y\n", 0, "reset"), ("n\n", 1, "cancelled"), ("", 1, "cancelled")],
)
def test_fresh_prompt(run, herdr, exec_calls, monkeypatch, capsys, answer, code, action):
    monkeypatch.setattr(cli, "_on_terminal", lambda: False)
    working(herdr)
    working(herdr, "b", "b1", "blocked")
    monkeypatch.setattr(sys, "stdin", TtyInput(answer))
    assert run("--fresh") == code
    err = capsys.readouterr().err
    assert "a1, b1 working or blocked. Close every workspace anyway? [y/N] " in err
    assert len(herdr.ws) == (1 if action == "reset" else 2)
    assert exec_calls == []


def test_fresh_without_a_terminal_on_stdin_cancels_without_reading(
    run, herdr, exec_calls, monkeypatch, capsys
):
    old = working(herdr)
    stdin = io.StringIO("y\n")
    monkeypatch.setattr(sys, "stdin", stdin)
    assert run("--fresh") == cli.EXIT_FAILED
    assert "rerun with --yes" in capsys.readouterr().err
    assert stdin.read() == "y\n"
    assert list(herdr.ws) == [old]


def test_fresh_attaches_on_a_terminal(run, herdr, exec_calls, terminal, capsys):
    working(herdr, status="idle")
    assert run("--fresh") == 0
    assert exec_calls == [("herdr", ["herdr"])]
    assert "attaching to herdr" in capsys.readouterr().out


def test_fresh_does_not_attach_off_a_terminal(run, herdr, exec_calls, monkeypatch):
    monkeypatch.setattr(cli, "_on_terminal", lambda: False)
    assert run("--fresh") == 0
    assert exec_calls == []


def test_fresh_does_not_attach_after_a_failed_close(
    run, herdr, exec_calls, terminal, monkeypatch, capsys
):
    old = working(herdr, status="idle")
    real = herdr.close_workspace

    def flaky(ws):
        if ws == old:
            raise fail("workspace_busy", "can't close it")
        real(ws)

    monkeypatch.setattr(herdr, "close_workspace", flaky)
    assert run("--fresh") == cli.EXIT_FAILED
    assert exec_calls == []
    assert "FAILED to close" in capsys.readouterr().err


@pytest.fixture
def control_config(tmp_path) -> str:
    """A config whose first Control Center tab can't be opened."""
    f = tmp_path / "control.toml"
    f.write_text(
        '[[control_center.tabs]]\nname = "Gone"\nfolder = "~/gone"\n'
        '[[control_center.tabs]]\nname = "Shell"\n'
    )
    return str(f)


def test_fresh_json_reports_a_failed_tab_and_exits_1(
    run, herdr, exec_calls, terminal, control_config, capsys
):
    old = working(herdr, status="idle")
    assert run("--fresh", "--json", "--config", control_config) == cli.EXIT_FAILED
    out = json.loads(capsys.readouterr().out)
    assert (out["action"], out["error"]) == ("reset", "")
    gone, shell = out["tabs"]
    assert gone == {
        "label": "Gone",
        "action": "failed",
        "agent": "",
        "pane": "",
        "error": "no such folder: ~/gone",
        "prompted": False,
        "prompt_error": "",
    }
    assert (shell["label"], shell["action"]) == ("Shell", "added")
    assert old not in herdr.ws
    assert exec_calls == []


def test_fresh_attaches_after_a_failed_tab(
    run, herdr, exec_calls, terminal, monkeypatch, control_config, capsys
):
    run("--fresh", "--config", control_config)
    assert exec_calls == [("herdr", ["herdr"])]
    assert "FAILED Gone" in capsys.readouterr().err

    monkeypatch.setattr(cli, "_on_terminal", lambda: False)
    assert run("--fresh", "--config", control_config) == cli.EXIT_FAILED
    assert len(exec_calls) == 1


def test_fresh_dry_run_does_not_attach(run, herdr, exec_calls, terminal, capsys):
    old = working(herdr)
    assert run("--fresh", "--dry-run") == 0
    capsys.readouterr()
    assert run("--fresh", "-n", "--json") == 0
    assert json.loads(capsys.readouterr().out)["action"] == "would-reset"
    assert list(herdr.ws) == [old]
    assert exec_calls == []


def test_fresh_attach_failure(run, herdr, terminal, monkeypatch, capsys):
    def boom(file, args):
        raise FileNotFoundError(2, "No such file or directory", file)

    monkeypatch.setattr(cli.os, "execvp", boom)
    assert run("--fresh") == cli.EXIT_FAILED
    assert "FAILED to attach:" in capsys.readouterr().err


def test_fresh_herdr_unavailable_exits_3(run, herdr, exec_calls):
    herdr.unavailable = herdr.server_fails = True
    assert run("--fresh") == cli.EXIT_HERDR
    assert exec_calls == []


def test_fresh_refuses_inside_herdr(run, herdr, exec_calls, monkeypatch, capsys):
    monkeypatch.setenv("HERDR_ENV", "1")
    assert run("--fresh", "--yes") == cli.EXIT_USAGE
    assert "can't run inside herdr" in capsys.readouterr().err
    assert (herdr.calls, herdr.ws, exec_calls) == ([], {}, [])


def test_help_mentions_fresh(run, capsys):
    with pytest.raises(SystemExit) as e:
        run("--help")
    assert e.value.code == 0
    out = capsys.readouterr().out
    assert all(flag in out for flag in ("--fresh", "--yes", "--dry-run"))


@pytest.mark.parametrize(
    ("value", "says"),
    [
        ('["shop/api"]', "favorites[0]: 'shop/api' is relative"),
        ('["~/x", 3]', "favorites[1]: expected a path as text"),
        ('""', "favorites: expected list"),
    ],
)
def test_a_bad_favorites_entry_is_a_config_error(run, tmp_path, capsys, value, says):
    cfg = tmp_path / "c.toml"
    cfg.write_text(f"favorites = {value}\n")
    assert run("--config", str(cfg), "config", "show", "--json") == cli.EXIT_USAGE
    assert says in capsys.readouterr().err


def test_config_show_prints_favorites_as_written(run, tmp_path, capsys):
    cfg = tmp_path / "c.toml"
    cfg.write_text('favorites = ["~/b", "/nowhere/a", "~/b", "~nosuchuser/x"]\n')
    assert run("--config", str(cfg), "config", "show", "--json") == 0
    assert json.loads(capsys.readouterr().out)["favorites"] == [
        "~/b",
        "/nowhere/a",
        "~/b",
        "~nosuchuser/x",
    ]


# --- favorites (DEC-32) --------------------------------------------------------


def test_favorite_json_and_exit_codes(run, herdr, root, tmp_path, capsys):
    herdr.unavailable = True  # favorites don't need herdr
    cfg = tmp_path / "none.toml"
    assert run("favorite", "shop/api", "courses", "--json") == 0
    out = json.loads(capsys.readouterr().out)
    assert out["favorites"] == [str(root / "shop" / "api"), str(root / "courses")]
    assert out["results"][0] == {
        "target": "shop/api",
        "project": "shop/api",
        "path": str(root / "shop" / "api"),
        "action": "added",
        "error": "",
    }
    assert cfg.is_file()

    assert run("favorite", "--remove", "courses", "nope", "--json") == cli.EXIT_FAILED
    out = json.loads(capsys.readouterr().out)
    assert out["favorites"] == [str(root / "shop" / "api")]
    assert [(r["action"], bool(r["error"])) for r in out["results"]] == [
        ("removed", False),
        ("failed", True),
    ]

    assert run("favorite", "shop/api") == 0
    assert "already a favorite" in capsys.readouterr().out
    with pytest.raises(SystemExit):  # argparse: a target is required
        run("favorite")


def ls_lines(run, capsys, *flags) -> list[str]:
    assert run("ls", *flags) == 0
    return capsys.readouterr().out.splitlines()


def test_ls_marks_favorites_without_moving_them(run, herdr, root, capsys):
    herdr.unavailable = True
    before = ls_lines(run, capsys)
    assert not any("★" in line for line in before)
    run("favorite", "shop/api", "Archive", "~")
    capsys.readouterr()
    after = ls_lines(run, capsys)
    assert [line.split()[0] for line in after] == [line.split()[0] for line in before]
    marked = [line.split()[:2] for line in after if "★" in line]
    assert marked == [["~/", "★"], ["Archive/", "★"], ["api", "★"]]

    assert run("ls", "--json") == 0
    projects = json.loads(capsys.readouterr().out)["projects"]
    assert [p["project"] for p in projects if p["favorite"]] == ["~", "Archive", "shop/api"]
    assert not next(p for p in projects if p["project"] == "Archive/2024")["favorite"]

    only = ls_lines(run, capsys, "--favorites")
    assert [line.split()[0] for line in only] == ["~/", "Archive/", "api"]


def test_ls_favorites_composes_with_open(run, herdr, root, capsys):
    run("favorite", "shop/api", "courses")
    run("up", str(root / "courses"), "--no-focus")
    run("up", str(root / "shop"), "--no-focus")
    capsys.readouterr()
    assert run("ls", "--json", "--favorites", "--open") == 0
    assert [p["project"] for p in json.loads(capsys.readouterr().out)["projects"]] == ["courses"]


def test_the_help_covers_favorites(capsys):
    with pytest.raises(SystemExit):
        cli.main(["favorite", "--help"])
    assert "--remove" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        cli.main(["ls", "--help"])
    assert "--favorites" in capsys.readouterr().out


# --- --prompt (DEC-34) --------------------------------------------------------


def test_tab_prompt_json_reports_prompted_per_tab(run, herdr, root, clock, capsys):
    ws, _, _ = herdr.create_workspace(str(root / "courses"), "courses")
    herdr.status_seq["claude-sonnet-medium"] = ["blocked"]
    code = run("tab", "opus/high", "sonnet", "-w", ws, "--prompt", "fix it", "--json")
    out = json.loads(capsys.readouterr().out)
    assert [(t["label"], t["prompted"]) for t in out] == [
        ("Opus•high", True),
        ("Sonnet•medium", False),
    ]
    assert out[0]["prompt_error"] == ""
    assert "trust" in out[1]["prompt_error"]
    assert code == cli.EXIT_FAILED
    assert [t for t, _ in herdr.prompts] == [out[0]["pane"]]


def test_tab_prompt_all_prompted_exits_0(run, herdr, root, clock, capsys):
    ws, _, _ = herdr.create_workspace(str(root / "courses"), "courses")
    assert run("tab", "sonnet", "-w", ws, "--prompt", "go", "--json") == cli.EXIT_OK
    [t] = json.loads(capsys.readouterr().out)
    assert (t["action"], t["prompted"]) == ("added", True)
    # Run again without --new: the tab is only focused, not prompted, and that's fine.
    assert run("tab", "sonnet", "-w", ws, "--prompt", "go", "--json") == cli.EXIT_OK
    [t] = json.loads(capsys.readouterr().out)
    assert (t["action"], t["prompted"], t["prompt_error"]) == ("have", False, "")
    assert len(herdr.prompts) == 1


def test_up_prompt_json(run, herdr, root, clock, capsys):
    code = run(
        "up", str(root / "courses"), "--agent", "opus/high", "--agent", "sonnet",
        "--prompt", "plan it", "--json", "--no-focus",
    )  # fmt: skip
    assert code == cli.EXIT_OK
    out = json.loads(capsys.readouterr().out)
    assert [t["prompted"] for t in out["tabs"]] == [False, True, True]  # utility, agents
    assert len(herdr.prompts) == 2


def test_tab_prompt_wait_error_prints_every_tab_and_exits_1(run, herdr, root, clock, capsys):
    ws, _, _ = herdr.create_workspace(str(root / "courses"), "courses")
    herdr.get_fails.add("claude-opus-high")  # #123
    code = run("tab", "opus/high", "sonnet", "-w", ws, "--prompt", "go", "--json")
    out = json.loads(capsys.readouterr().out)
    assert [(t["label"], t["prompted"]) for t in out] == [
        ("Opus•high", False),
        ("Sonnet•medium", True),
    ]
    assert out[0]["prompt_error"]
    assert code == cli.EXIT_FAILED


def test_dash_leading_prompt_text_goes_with_equals(run, herdr, root, clock, capsys):
    ws, _, _ = herdr.create_workspace(str(root / "courses"), "courses")
    assert run("tab", "sonnet", "-w", ws, "--prompt=-v is verbose", "--json") == cli.EXIT_OK
    [t] = json.loads(capsys.readouterr().out)
    assert herdr.prompts == [(t["pane"], "-v is verbose")]  # #121


def test_up_prompt_not_ready_exits_1(run, herdr, root, clock, capsys):
    herdr.status_seq["claude-sonnet-medium"] = ["working"]
    assert run("up", str(root / "courses"), "--prompt", "go", "--json") == cli.EXIT_FAILED
    [_, agent] = json.loads(capsys.readouterr().out)["tabs"]
    assert (agent["action"], agent["prompted"]) == ("added", False)
    assert "not ready" in agent["prompt_error"]


@pytest.mark.parametrize(
    "argv",
    [
        ("tab", "sonnet", "-w", "w1", "--prompt", ""),
        ("up", ".", "--prompt", ""),
        ("up", ".", "--no-agent", "--prompt", "go"),
    ],
)
def test_refused_prompts_are_usage_errors_before_herdr(run, herdr, argv, capsys):
    herdr.unavailable = True  # would be exit 3 if herdr were reached
    assert run(*argv) == cli.EXIT_USAGE
    assert "corral:" in capsys.readouterr().err
    assert herdr.calls == []


# --- name-orchestrator (DEC-36) -----------------------------------------------


def test_name_orchestrator_renames_only_its_own_tab(run, herdr, root, monkeypatch, capsys):
    ws, first, _ = herdr.create_workspace(str(root / "courses"), "courses")
    mine, pane = herdr.create_tab(ws, str(root), "Opus•high")
    monkeypatch.setenv("HERDR_PANE_ID", pane)
    assert run("name-orchestrator", "--json") == cli.EXIT_OK
    out = json.loads(capsys.readouterr().out)
    assert out == {"action": "renamed", "label": "💎", "tab": mine, "error": ""}
    assert {t: v["label"] for t, v in herdr.tabs.items()} == {first: "1", mine: "💎"}
    with pytest.raises(SystemExit):  # it takes no target
        run("name-orchestrator", first)


def test_name_orchestrator_reports_a_failed_rename(run, herdr, monkeypatch, capsys):
    monkeypatch.setenv("HERDR_PANE_ID", "w9:p9")
    assert run("name-orchestrator", "--json") == cli.EXIT_FAILED
    out = json.loads(capsys.readouterr().out)
    assert out["action"] == "failed"
    assert "not found" in out["error"]


def test_name_orchestrator_outside_herdr_is_a_usage_error(run, capsys):
    assert run("name-orchestrator", "--json") == cli.EXIT_USAGE
    assert "herdr pane" in capsys.readouterr().err


# --- an unknown ~user in a path (#50) ------------------------------------------


def test_up_with_an_unknown_user_is_a_failed_target(run, herdr, capsys):
    assert run("up", "~nosuchuser-zz/x", "--json") == cli.EXIT_FAILED
    out, err = capsys.readouterr()
    res = json.loads(out)
    assert (res["action"], res["error"]) == ("failed", "no such user")
    assert "FAILED '~nosuchuser-zz/x'" in err
    assert not herdr.snapshot().workspaces


def test_tab_with_an_unknown_user_cwd_fails_each_tab(run, herdr, root, capsys):
    run("up", str(root / "courses"), "--no-agent", "--json")
    ws = json.loads(capsys.readouterr().out)["workspace"]
    before = len(herdr.snapshot().tabs_in(ws))
    argv = ("tab", "opus", "sonnet", "-w", ws, "--cwd", "~nosuchuser-zz", "--json")
    assert run(*argv) == cli.EXIT_FAILED
    res = json.loads(capsys.readouterr().out)
    assert [r["action"] for r in res] == ["failed", "failed"]
    assert "no such user" in res[0]["error"]
    assert len(herdr.snapshot().tabs_in(ws)) == before


@pytest.mark.parametrize(
    "argv",
    [
        ("--config", "~nosuchuser-zz/c.toml", "ls"),
        ("--config", "~nosuchuser-zz/c.toml", "config", "path"),
        ("--root", "~nosuchuser-zz", "ls"),
        ("tui", "~nosuchuser-zz"),
    ],
)
def test_an_unknown_user_in_the_config_file_or_root_is_a_config_error(run, argv, capsys):
    assert run(*argv) == cli.EXIT_USAGE
    assert "no such user" in capsys.readouterr().err


@pytest.mark.parametrize("var", ["CORRAL_CONFIG", "CORRAL_ROOT", "XDG_CONFIG_HOME"])
def test_an_unknown_user_in_the_environment_is_a_config_error(run, var, monkeypatch, capsys):
    if var == "XDG_CONFIG_HOME":
        monkeypatch.delenv("CORRAL_CONFIG")
    monkeypatch.setenv(var, "~nosuchuser-zz")
    assert run("ls") == cli.EXIT_USAGE
    assert "no such user" in capsys.readouterr().err


def test_ls_lists_a_linked_worktree_with_a_workspace_or_as_a_favorite(
    run, herdr, cfg, worktree, tmp_path, capsys
):
    def listed():
        capsys.readouterr()
        assert run("ls", "--json") == 0
        return "courses-fix" in [
            p["project"] for p in json.loads(capsys.readouterr().out)["projects"]
        ]

    assert not listed()
    ws = ops.up(herdr, cfg, worktree).workspace
    assert listed()
    herdr.close_workspace(ws)
    assert not listed()
    (tmp_path / "none.toml").write_text(f'favorites = ["{worktree}"]\n')
    assert listed()
