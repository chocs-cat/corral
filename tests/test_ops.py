import itertools
import os
import shutil
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

import pytest

from corral import config, goals, ops
from corral.config import PRESETS, ConfigError, ControlTab, Pane, Utility
from corral.herdr import HerdrError
from corral.ops import open_detached as real_open_detached  # before the autouse fixture
from tests.fake_herdr import fail

B = "•"


def labels_in(herdr, ws):
    return [t["label"] for t in herdr.tabs.values() if t["ws"] == ws]


def test_up_builds_utility_and_default_agent(herdr, cfg, root):
    res = ops.up(herdr, cfg, root / "shop" / "api")
    assert res.action == "created"
    assert res.label == "shop/api"
    assert labels_in(herdr, res.workspace) == ["shop/api", f"Sonnet{B}medium"]
    utility_panes = [p for p in herdr.panes.values() if p["tab"].endswith("t2")]
    assert len(utility_panes) == 3
    start = next(c for c in herdr.calls if c[0] == "agent_start")
    assert start[1:3] == ("claude-sonnet-medium", "claude")
    assert start[4] == ("--model", "sonnet", "--effort", "medium")


def test_utility_tab_splits_by_the_configured_sizes(herdr, cfg, root):
    ops.up(herdr, cfg, root / "courses", no_agent=True)
    splits = [c[2:] for c in herdr.calls if c[0] == "split"]
    assert splits == [("down", 0.5), ("right", 0.35)]  # shell 35%, lazygit 65%

    herdr.calls.clear()
    sized = replace(
        cfg,
        utility=Utility.shorthand(
            top="true", bottom_right="true", top_percent=30, bottom_left_percent=70
        ),
    )
    ops.up(herdr, sized, root / "shop", no_agent=True)
    assert [c[2:] for c in herdr.calls if c[0] == "split"] == [("down", 0.3), ("right", 0.7)]


def built_utility(herdr, cfg, root, *panes: Pane):
    """Build `panes` as the utility tab; (split calls, focused pane, panes by
    name, returned pane)."""
    herdr.calls.clear()
    herdr.focused.clear()
    _, tab, pane = herdr.create_workspace(str(root), "x")
    lay = replace(cfg, utility=Utility(panes=panes))
    got, _ = ops.build_utility_tab(herdr, lay, tab, pane, str(root), "x", ops._quiet)
    ids = [p for p, v in herdr.panes.items() if v["tab"] == tab]
    by_name = dict(zip([p.name for p in panes], ids, strict=True))
    splits = [c[1:] for c in herdr.calls if c[0] == "split"]
    return splits, herdr.focused, by_name, got


def test_default_utility_tab_focuses_bottom_left(herdr, cfg, root):
    splits, focused, ids, got = built_utility(herdr, cfg, root, *Utility().panes)
    assert splits == [(ids["top"], "down", 0.5), (ids["bottom_left"], "right", 0.35)]
    assert focused == [ids["bottom_left"]] == [got]


def test_utility_grid_splits_in_list_order(herdr, cfg, root):
    grid = (
        Pane("top_left", "true"),
        Pane("bottom_left", "", "top_left", "down", 40),
        Pane("top_right", "true", "top_left", "right", 70),
        Pane("bottom_right", "true", "bottom_left", "right", 50),
    )
    splits, focused, ids, got = built_utility(herdr, cfg, root, *grid)
    assert splits == [
        (ids["top_left"], "down", 0.6),
        (ids["top_left"], "right", 0.3),
        (ids["bottom_left"], "right", 0.5),
    ]
    assert focused == [ids["bottom_left"]] == [got]  # the first plain shell
    assert [herdr.panes[ids[n]]["ran"] for n in ids] == [["true"], [], ["true"], ["true"]]


# Each preset's splits (DEC-28), written out: (pane split, direction, ratio).
PRESET_SPLITS = {
    "one": [],
    "side": [("left", "right", 0.5)],
    "stacked": [("top", "down", 0.5)],
    "top_two": [("top", "down", 0.5), ("bottom_left", "right", 0.5)],
    "left_two": [("left", "right", 0.5), ("top_right", "down", 0.5)],
    "grid": [
        ("top_left", "down", 0.5),
        ("top_left", "right", 0.5),
        ("bottom_left", "right", 0.5),
    ],
}


@pytest.mark.parametrize("preset", PRESETS, ids=lambda p: p.key)
def test_each_preset_builds_its_splits(herdr, cfg, root, preset):
    splits, _, ids, _ = built_utility(herdr, cfg, root, *preset.panes)
    assert splits == [(ids[n], d, r) for n, d, r in PRESET_SPLITS[preset.key]]


def test_one_pane_utility_tab_makes_no_split(herdr, cfg, root):
    splits, _, ids, got = built_utility(herdr, cfg, root, Pane("main", "true"))
    assert splits == []
    assert got == ids["main"]
    assert herdr.panes[got]["ran"] == ["true"]


def test_utility_focus_setting_and_first_pane_fallback(herdr, cfg, root):
    a, b, c = Pane("a"), Pane("b", "true", "a", "right", 50), Pane("c", "", "b", "down", 50)
    _, focused, ids, got = built_utility(herdr, cfg, root, a, b, replace(c, focus=True))
    assert focused == [ids["c"]] == [got]

    no_shell = (replace(a, command="true"), b, replace(c, command="true"))
    _, focused, ids, got = built_utility(herdr, cfg, root, *no_shell)
    assert got == ids["a"]
    assert focused == []  # no split takes the focus from the first pane


GIT_PANES = (Pane("main"), Pane("git", "lazygit", "main", "right", 50, git_only=True))


@pytest.fixture
def lazygit_installed(monkeypatch):
    real = shutil.which
    monkeypatch.setattr(
        shutil, "which", lambda n, *a, **k: "/bin/lazygit" if n == "lazygit" else real(n, *a, **k)
    )


def git_pane_run(herdr, cfg, cwd: Path, *panes: Pane) -> tuple[list[str], list[str]]:
    """Build `panes` in `cwd`; (what the last pane ran, the error lines)."""
    _, tab, pane = herdr.create_workspace(str(cwd), "x")
    errors = []

    def report(line, error=False):
        if error:
            errors.append(line)

    lay = replace(cfg, utility=Utility(panes=panes or GIT_PANES))
    ops.build_utility_tab(herdr, lay, tab, pane, str(cwd), "x", report)
    last = [p for p, v in herdr.panes.items() if v["tab"] == tab][-1]
    return herdr.panes[last]["ran"], errors


@pytest.fixture
def git_repo(tmp_path) -> Path:
    if not shutil.which("git"):
        pytest.skip("git is not installed")
    repo = tmp_path / "repo"
    (repo / "sub").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    return repo


def test_git_only_pane_runs_inside_a_work_tree(herdr, cfg, git_repo, lazygit_installed):
    assert git_pane_run(herdr, cfg, git_repo) == (["lazygit"], [])
    assert git_pane_run(herdr, cfg, git_repo / "sub") == (["lazygit"], [])  # inside counts


def test_git_only_pane_is_a_shell_outside_one(herdr, cfg, tmp_path, lazygit_installed):
    plain = tmp_path / "plain"
    plain.mkdir()
    ran, errors = git_pane_run(herdr, cfg, plain)
    assert ran == []
    assert errors == ["  skip   lazygit — not in a git work tree (plain shell instead)"]
    # The same command in a pane that isn't git-only runs anyway.
    other = (GIT_PANES[0], replace(GIT_PANES[1], git_only=False))
    assert git_pane_run(herdr, cfg, plain, *other) == (["lazygit"], [])


def test_no_git_on_path_counts_as_outside(herdr, cfg, git_repo, monkeypatch):
    real = shutil.which
    monkeypatch.setattr(
        shutil,
        "which",
        lambda n, *a, **k: None if n == "git" else "/bin/lazygit" if n == "lazygit" else real(n),
    )
    assert ops.in_git_work_tree(str(git_repo)) is False
    ran, errors = git_pane_run(herdr, cfg, git_repo)
    assert ran == []
    assert "not in a git work tree" in errors[0]


def test_git_is_asked_at_most_once_per_build(herdr, cfg, tmp_path, monkeypatch, lazygit_installed):
    asked = []
    monkeypatch.setattr(ops, "in_git_work_tree", lambda path: asked.append(path) or True)
    two = (*GIT_PANES, Pane("more", "lazygit", "git", "down", 50, git_only=True))
    assert git_pane_run(herdr, cfg, tmp_path, *two) == (["lazygit"], [])
    assert asked == [str(tmp_path)]

    asked.clear()
    git_pane_run(herdr, cfg, tmp_path, GIT_PANES[0], replace(GIT_PANES[1], git_only=False))
    git_pane_run(herdr, cfg, tmp_path, GIT_PANES[0], replace(GIT_PANES[1], command=""))
    assert asked == []  # no git-only pane with a command


def test_missing_utility_program_suggests_installing_it(herdr, cfg, root, monkeypatch):
    real = shutil.which
    monkeypatch.setattr(shutil, "which", lambda n, *a, **k: None if n == "lazygit" else real(n))
    monkeypatch.setattr(ops, "in_git_work_tree", lambda path: True)  # lazygit is git-only
    u = Utility.shorthand(top="no-such-program-zz", bottom_right="lazygit")
    lines = []
    ops.up(herdr, replace(cfg, utility=u), root / "courses", no_agent=True,
           report=lambda line, error=False: lines.append(line))  # fmt: skip
    assert any("lazygit" in ln and "corral tools install lazygit" in ln for ln in lines)
    assert any("no-such-program-zz" in ln and "tools install" not in ln for ln in lines)


def test_up_home_is_labelled_tilde(herdr, cfg, home):
    res = ops.up(herdr, cfg, home)
    assert res.label == "~"
    assert labels_in(herdr, res.workspace)[0] == "~"


def test_up_existing_focuses_and_changes_nothing(herdr, cfg, root):
    first = ops.up(herdr, cfg, root / "courses")
    before = labels_in(herdr, first.workspace)
    again = ops.up(herdr, cfg, root / "courses", agents=["sonnet", "opus/high"])
    assert again.action == "focused"
    assert again.workspace == first.workspace
    assert not again.tabs
    assert labels_in(herdr, first.workspace) == before


def test_new_agent_tab_gets_suffix_and_unique_agent_name(herdr, cfg, root):
    ws = ops.up(herdr, cfg, root / "courses").workspace
    r = ops.tab(herdr, cfg, ["sonnet"], ws=ws)
    assert r[0].action == "have"
    r2 = ops.tab(herdr, cfg, ["sonnet", "sonnet"], ws=ws, new=True)
    assert [x.label for x in r2] == [f"Sonnet{B}medium-2", f"Sonnet{B}medium-3"]
    assert [x.agent for x in r2] == ["claude-sonnet-medium-2", "claude-sonnet-medium-3"]


def test_agent_name_collision_falls_back_to_pane_id(herdr, cfg, root):
    ops.up(herdr, cfg, root / "shop")  # takes claude-sonnet-medium
    ws = ops.up(herdr, cfg, root / "courses", no_agent=True).workspace
    res = ops.tab(herdr, cfg, ["sonnet"], ws=ws)
    assert res[0].action == "added"
    assert res[0].agent == "claude-" + res[0].pane.replace(":", "-")


def test_agent_start_busy_pane_is_retried(herdr):
    herdr.create_workspace("/tmp", "x")
    pane = next(iter(herdr.panes))
    herdr.busy_once.add(pane)
    assert ops.start_agent(herdr, "claude-a", "claude", pane, 1000, [], 5000) == "claude-a"
    assert sum(1 for c in herdr.calls if c[0] == "agent_start") == 2


def test_an_agent_waits_out_a_shell_that_takes_a_minute_to_start(herdr, cfg, root, clock):
    herdr.busy_starts = 310  # 62 s of retries: `pyenv rehash` waits 60 for its lock (#65)
    res = ops.up(herdr, cfg, root / "courses")
    assert res.tabs[-1].action == "added"
    assert clock.now > 60


def test_a_shell_slower_than_the_setting_fails_the_tab_and_is_named(herdr, cfg, root, clock):
    ws, _, _ = herdr.create_workspace(str(root / "courses"), "courses")
    herdr.busy_starts = 10_000
    cfg.shell_timeout_ms = 5000
    [res] = ops.tab(herdr, cfg, ["sonnet"], ws=ws, timeout_ms=60000)
    assert res.action == "failed"
    assert res.error.startswith("agent_pane_busy: ")
    assert "shell_timeout_ms" in res.error
    assert 5 <= clock.now < 6  # --timeout isn't this wait


def test_failed_agent_leaves_shell_and_reports(herdr, cfg, root):
    herdr.fail_start.add("claude")
    res = ops.up(herdr, cfg, root / "courses")
    assert not res.ok
    assert res.tabs[-1].action == "failed"


def test_unknown_model_fails_before_touching_herdr(herdr, cfg, root):
    with pytest.raises(ConfigError, match="unknown model"):
        ops.up(herdr, cfg, root / "courses", agents=["nope"])
    assert not herdr.ws


def test_stop_by_label_name_and_all(herdr, cfg, root):
    ws = ops.up(herdr, cfg, root / "courses", agents=["sonnet", "opus/high"]).workspace
    r = ops.stop(herdr, cfg, [f"Opus {B} high"], ws=ws, dry_run=True)
    assert r[0].action == "would-stop"
    r = ops.stop(herdr, cfg, ["claude-sonnet-medium"], ws=ws)
    assert r[0].action == "stopped"
    assert ops.stop(herdr, cfg, ["ghost"], ws=ws)[0].action == "failed"
    r = ops.stop(herdr, cfg, [], ws=ws, all_=True)
    assert [x.target for x in r] == [f"Opus{B}high"]
    assert not herdr.agents
    with pytest.raises(ConfigError):
        ops.stop(herdr, cfg, ["x"], ws=ws, all_=True)


def test_close_by_label_and_refusals(herdr, cfg, root, monkeypatch):
    a = ops.up(herdr, cfg, root / "courses").workspace
    herdr.create_workspace("/tmp", "dup")
    herdr.create_workspace("/tmp", "dup")
    assert ops.close(herdr, ["dup"])[0].action == "failed"  # ambiguous
    monkeypatch.setenv("HERDR_WORKSPACE_ID", a)
    assert ops.close(herdr, ["courses"])[0].action == "refused"
    r = ops.close(herdr, ["courses"], dry_run=True, include_self=True)[0]
    assert r.action == "would-close"
    assert r.agents == ["claude-sonnet-medium"]
    assert ops.close(herdr, [a], include_self=True)[0].action == "closed"
    assert a not in herdr.ws


def repo_with_worktree(herdr, *agents: tuple[str, str]) -> tuple[str, str]:
    """A repository's main workspace, listed before its worktree's."""
    main, tree = old_workspace(herdr, "api", *agents), old_workspace(herdr, "wt1")
    herdr.group(main, tree)
    return main, tree


@pytest.mark.parametrize("dry_run", [True, False])
def test_close_names_the_worktrees_that_keep_a_main_workspace_open(herdr, dry_run):
    main, tree = repo_with_worktree(herdr, ("a1", "idle"))
    lines = []
    [res] = ops.close(
        herdr, ["api"], dry_run=dry_run, report=lambda s, error=False: lines.append(s)
    )
    assert res.action == "failed"
    for said in (res.error, *lines):
        assert f"{tree} 'wt1'" in said
    assert list(herdr.ws) == [main, tree]
    assert res.agents == ["a1"]
    assert len(herdr.agents) == 1


def test_close_takes_worktrees_first_whatever_the_order_named(herdr):
    main, tree = repo_with_worktree(herdr)
    planned = ops.close(herdr, ["api", "wt1"], dry_run=True)
    assert [(r.workspace, r.action) for r in planned] == [
        (main, "would-close"),
        (tree, "would-close"),
    ]
    done = ops.close(herdr, ["api", "wt1"])
    assert [(r.workspace, r.action) for r in done] == [(main, "closed"), (tree, "closed")]
    assert not herdr.ws


@pytest.mark.parametrize("dry_run", [True, False])
def test_close_fails_a_main_workspace_whose_worktree_is_refused(herdr, monkeypatch, dry_run):
    main, tree = repo_with_worktree(herdr)
    monkeypatch.setenv("HERDR_WORKSPACE_ID", tree)
    res = ops.close(herdr, [main, tree], dry_run=dry_run)
    assert [r.action for r in res] == ["failed", "refused"]
    assert list(herdr.ws) == [main, tree]


def test_close_one_of_two_main_workspaces_with_a_worktree_open(herdr):
    main, tree = repo_with_worktree(herdr)
    second = old_workspace(herdr, "api again")
    herdr.ws[second].update(repo=herdr.ws[main]["repo"], linked=False)
    planned = ops.close(herdr, [main, second], dry_run=True)
    assert [r.action for r in planned] == ["would-close", "failed"]
    assert [r.action for r in ops.close(herdr, [main, second])] == ["closed", "failed"]
    assert list(herdr.ws) == [tree, second]


def test_close_names_a_worktree_opened_after_it_looked(herdr, monkeypatch):
    main = old_workspace(herdr, "api")
    real = herdr.close_workspace

    def late(ws):
        herdr.group(main, old_workspace(herdr, "wt1"))
        real(ws)

    monkeypatch.setattr(herdr, "close_workspace", late)
    [res] = ops.close(herdr, [main])
    assert res.action == "failed"
    assert "'wt1'" in res.error
    assert "--group" not in res.error


# --- the file manager (DEC-25) ------------------------------------------------


def py(code: str) -> list[str]:
    return [sys.executable, "-c", code]


def test_open_detached_failure_reports_the_last_stderr_line():
    code = "import sys; sys.stderr.write('first\\nlast line\\n'); sys.exit(3)"
    assert real_open_detached(py(code)) == "last line"


def test_open_detached_failure_without_stderr_names_the_exit():
    assert real_open_detached(py("import sys; sys.exit(3)")) == f"{sys.executable} exited 3"


def test_open_detached_success_ignores_stderr():
    assert real_open_detached(py("import sys; sys.stderr.write('noise\\n')")) == ""


def test_open_detached_still_running_counts_as_opened():
    start = time.monotonic()
    assert real_open_detached(py("import time; time.sleep(3)"), wait=0.2) == ""
    assert time.monotonic() - start < 1


def test_open_detached_runs_in_its_own_session(tmp_path):
    out = tmp_path / "sid"
    real_open_detached(py(f"import os; open({str(out)!r}, 'w').write(str(os.getsid(0)))"))
    deadline = time.monotonic() + 5
    while not (out.exists() and out.read_text()) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert int(out.read_text()) != os.getsid(0)


def test_open_detached_missing_program_is_an_error():
    assert real_open_detached(["no-such-opener-zz", "/tmp"])


def test_opener_for_macos():
    assert ops.opener_for("/p", platform="darwin", environ={}) == (["open", "/p"], "")


@pytest.mark.parametrize("env", [{"DISPLAY": ":0"}, {"WAYLAND_DISPLAY": "wayland-0"}])
def test_opener_for_linux_desktop(monkeypatch, env):
    monkeypatch.setattr(shutil, "which", lambda n, *a, **k: "/usr/bin/xdg-open")
    assert ops.opener_for("/p", platform="linux", environ=env) == (["xdg-open", "/p"], "")


@pytest.mark.parametrize("env", [{}, {"DISPLAY": ""}])
def test_opener_for_linux_without_a_display(monkeypatch, env):
    monkeypatch.setattr(shutil, "which", lambda n, *a, **k: "/usr/bin/xdg-open")
    cmd, err = ops.opener_for("/p", platform="linux", environ=env)
    assert cmd == []
    assert err == "no graphical session (neither DISPLAY nor WAYLAND_DISPLAY is set)"


def test_opener_for_linux_without_xdg_open(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda n, *a, **k: None)
    cmd, err = ops.opener_for("/p", platform="linux", environ={"DISPLAY": ":0"})
    assert (cmd, err) == ([], "xdg-open not found; install xdg-utils")


def test_opener_for_other_platforms():
    assert ops.opener_for("/p", platform="win32", environ={}) == (
        [],
        "unsupported platform: win32",
    )


def real(p) -> str:
    return str(p.resolve())


def test_reveal_workspace_id_reveals_its_project(mac, herdr, cfg, root, opener):
    api = root / "shop" / "api"
    ws, _, _ = herdr.create_workspace(str(api), "shop/api")
    res = ops.reveal(herdr, cfg, ws)
    assert (res.path, res.workspace, res.action) == (real(api), ws, "opened")
    assert opener.calls == [["open", real(api)]]


def test_reveal_legacy_workspace_reveals_its_project(mac, herdr, cfg, root, tmp_path, monkeypatch):
    api = root / "shop" / "api"
    ws, _, _ = herdr.create_workspace(real(api), "api")
    res = ops.reveal(herdr, cfg, ws)
    assert (res.path, res.workspace) == (real(api), ws)
    # it belongs to shop/api, so its own label isn't an orphan's (step 3)
    monkeypatch.chdir(tmp_path)
    assert ops.reveal(herdr, cfg, "api").error == "not found"


def test_reveal_project_path_beats_the_pane(mac, herdr, cfg, root, tmp_path):
    (tmp_path / "elsewhere").mkdir()
    ws, _, _ = herdr.create_workspace(str(tmp_path / "elsewhere"), "courses")
    res = ops.reveal(herdr, cfg, ws)
    assert res.path == real(root / "courses")


@pytest.mark.parametrize("label", ["shop/api", "~"])
def test_reveal_project_label(mac, herdr, cfg, root, home, label):
    herdr.create_workspace(str(root / "shop" / "api"), "shop/api")
    res = ops.reveal(herdr, cfg, label)
    assert res.path == real(root / "shop" / "api" if label == "shop/api" else home)
    assert res.workspace == ""


def test_reveal_orphan_workspace_label_reveals_its_pane(mac, herdr, cfg, tmp_path):
    (tmp_path / "elsewhere").mkdir()
    ws, _, _ = herdr.create_workspace(str(tmp_path / "elsewhere"), "scratchpad")
    res = ops.reveal(herdr, cfg, "scratchpad")
    assert (res.path, res.workspace) == (real(tmp_path / "elsewhere"), ws)


def test_reveal_paths(mac, herdr, cfg, tmp_path, home, monkeypatch):
    (home / "sub").mkdir()
    (tmp_path / "elsewhere" / "rel").mkdir(parents=True)
    assert ops.reveal(herdr, cfg, str(tmp_path / "elsewhere")).path == real(tmp_path / "elsewhere")
    assert ops.reveal(herdr, cfg, "~/sub").path == real(home / "sub")
    monkeypatch.chdir(tmp_path / "elsewhere")
    assert ops.reveal(herdr, cfg, "rel").path == real(tmp_path / "elsewhere" / "rel")


def test_reveal_project_label_beats_a_relative_path(mac, herdr, cfg, root, tmp_path, monkeypatch):
    (tmp_path / "elsewhere" / "shop" / "api").mkdir(parents=True)
    monkeypatch.chdir(tmp_path / "elsewhere")
    assert ops.reveal(herdr, cfg, "shop/api").path == real(root / "shop" / "api")


def test_reveal_project_label_beats_its_workspace_label(mac, herdr, cfg, root):
    herdr.create_workspace(str(root / "courses"), "courses")
    res = ops.reveal(herdr, cfg, "courses")
    assert (res.path, res.workspace) == (real(root / "courses"), "")


def test_reveal_defaults_to_the_cwd(mac, herdr, cfg, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    res = ops.reveal(herdr, cfg, None)
    assert (res.target, res.path, res.workspace) == ("", real(tmp_path), "")


def test_reveal_defaults_to_the_workspace_it_runs_in(mac, herdr, cfg, root, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    ws, _, _ = herdr.create_workspace(str(root / "courses"), "courses")
    monkeypatch.setenv("HERDR_WORKSPACE_ID", ws)
    res = ops.reveal(herdr, cfg, None)
    assert (res.path, res.workspace) == (real(root / "courses"), ws)


def test_reveal_ignores_a_dead_or_unreachable_own_workspace(
    mac, herdr, cfg, root, tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w99")
    assert ops.reveal(herdr, cfg, None).path == real(tmp_path)
    ws, _, _ = herdr.create_workspace(str(root / "courses"), "courses")
    monkeypatch.setenv("HERDR_WORKSPACE_ID", ws)
    herdr.unavailable = True
    res = ops.reveal(herdr, cfg, None)
    assert (res.path, res.workspace, res.action) == (real(tmp_path), "", "opened")


def test_reveal_refuses_a_shared_orphan_label(mac, herdr, cfg, tmp_path, opener):
    w1, _, _ = herdr.create_workspace(str(tmp_path), "notes")
    w2, _, _ = herdr.create_workspace(str(tmp_path), "notes")
    res = ops.reveal(herdr, cfg, "notes")
    assert (res.action, res.error) == ("failed", f"ambiguous: {w1}, {w2}")
    assert opener.calls == []


def test_reveal_workspace_without_a_folder_fails(mac, herdr, cfg):
    ws, _, _ = herdr.create_workspace("", "scratchpad")
    res = ops.reveal(herdr, cfg, ws)
    assert (res.action, res.error, res.workspace) == (
        "failed",
        f"workspace {ws} has no folder",
        ws,
    )


def test_reveal_not_found(mac, herdr, cfg, root, tmp_path, monkeypatch, opener):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "file.txt").write_text("")
    for target in ("ghost", "file.txt"):
        res = ops.reveal(herdr, cfg, target)
        assert (res.action, res.error, res.path, res.command) == ("failed", "not found", "", [])
    assert opener.calls == []


def test_reveal_without_herdr(mac, herdr, cfg, root, tmp_path, monkeypatch, opener):
    monkeypatch.chdir(tmp_path)
    herdr.unavailable = True
    assert ops.reveal(herdr, cfg, str(root / "courses")).action == "opened"
    assert ops.reveal(herdr, cfg, "shop/api").path == real(root / "shop" / "api")
    res = ops.reveal(herdr, cfg, "w3")
    assert (res.action, res.error) == (
        "failed",
        "not found; herdr isn't running, so workspaces weren't looked up",
    )


def test_reveal_unknown_user_is_not_found(mac, herdr, cfg, tmp_path, monkeypatch, opener):
    monkeypatch.chdir(tmp_path)
    res = ops.reveal(herdr, cfg, "~nosuchuser-zz")
    assert (res.action, res.error) == ("failed", "not found")
    herdr.unavailable = True
    res = ops.reveal(herdr, cfg, "~nosuchuser-zz")
    assert (res.action, res.error) == (
        "failed",
        "not found; herdr isn't running, so workspaces weren't looked up",
    )
    assert opener.calls == []


def test_reveal_orphan_label_like_an_unknown_user(mac, herdr, cfg, tmp_path):
    (tmp_path / "elsewhere").mkdir()
    ws, _, _ = herdr.create_workspace(str(tmp_path / "elsewhere"), "~nosuchuser-zz")
    res = ops.reveal(herdr, cfg, "~nosuchuser-zz")
    assert (res.action, res.path, res.workspace) == ("opened", real(tmp_path / "elsewhere"), ws)


def test_reveal_on_linux_uses_xdg_open(herdr, cfg, root, monkeypatch, opener):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setattr(shutil, "which", lambda n, *a, **k: f"/usr/bin/{n}")
    ops.reveal(herdr, cfg, "courses")
    assert opener.calls == [["xdg-open", real(root / "courses")]]


def test_reveal_opener_failure(mac, herdr, cfg, root, opener):
    opener.result = "boom"
    res = ops.reveal(herdr, cfg, "courses")
    assert (res.action, res.error, res.command) == (
        "failed",
        "boom",
        ["open", real(root / "courses")],
    )


def test_reveal_dry_run_runs_nothing(mac, herdr, cfg, root, opener):
    res = ops.reveal(herdr, cfg, "courses", dry_run=True)
    assert (res.action, res.command) == ("would-open", ["open", real(root / "courses")])
    assert opener.calls == []


def test_reveal_unsupported_platform_fails_even_in_a_dry_run(herdr, cfg, monkeypatch, opener):
    monkeypatch.setattr(sys, "platform", "win32")
    res = ops.reveal(herdr, cfg, "courses", dry_run=True)
    assert (res.action, res.error, res.command) == ("failed", "unsupported platform: win32", [])


def test_reveal_reports_one_line(mac, herdr, cfg, root, opener):
    lines = []
    report = lambda line, error=False: lines.append((line, error))  # noqa: E731
    courses = real(root / "courses")
    ws, _, _ = herdr.create_workspace(courses, "courses")
    ops.reveal(herdr, cfg, "courses", report=report)
    ops.reveal(herdr, cfg, ws, report=report)
    ops.reveal(herdr, cfg, "courses", dry_run=True, report=report)
    ops.reveal(herdr, cfg, "ghost", report=report)
    opener.result = "boom"
    ops.reveal(herdr, cfg, None, report=report)
    assert lines == [
        (f"opened {courses}", False),
        (f"opened {courses} (workspace {ws})", False),
        (f"would open {courses}: open {courses}", False),
        ("FAILED 'ghost' — not found", True),
        (f"FAILED '{real(Path.cwd())}' — boom", True),
    ]


def test_reveal_folder_opens_the_folder(mac, root, opener):
    lines = []
    report = lambda line, error=False: lines.append((line, error))  # noqa: E731
    courses = real(root / "courses")
    res = ops.reveal_folder(root / "courses", report=report)
    assert (res.action, res.path, res.target, res.workspace) == ("opened", courses, "", "")
    assert opener.calls == [["open", courses]]
    assert lines == [(f"opened {courses}", False)]


def test_reveal_folder_dry_run_runs_nothing(mac, root, opener):
    lines = []
    report = lambda line, error=False: lines.append((line, error))  # noqa: E731
    courses = real(root / "courses")
    res = ops.reveal_folder(root / "courses", dry_run=True, report=report)
    assert (res.action, res.command) == ("would-open", ["open", courses])
    assert opener.calls == []
    assert lines == [(f"would open {courses}: open {courses}", False)]


def test_reveal_folder_opener_failure(mac, root, opener):
    lines = []
    report = lambda line, error=False: lines.append((line, error))  # noqa: E731
    courses = real(root / "courses")
    opener.result = "boom"
    res = ops.reveal_folder(root / "courses", report=report)
    assert (res.action, res.error) == ("failed", "boom")
    assert lines == [(f"FAILED '{courses}' — boom", True)]


def test_reveal_folder_unsupported_platform(root, monkeypatch, opener):
    monkeypatch.setattr(sys, "platform", "win32")
    res = ops.reveal_folder(root / "courses")
    assert (res.action, res.error) == ("failed", "unsupported platform: win32")
    assert opener.calls == []


# --- fresh (DEC-26) ------------------------------------------------------------

TUI = "corral --root /r"


class Confirm:
    """Stands in for fresh's confirm: records each call, answers `answer`."""

    def __init__(self, answer: bool = True) -> None:
        self.answer = answer
        self.calls: list[list[str]] = []

    def __call__(self, running: list[str]) -> bool:
        self.calls.append(list(running))
        return self.answer


def old_workspace(herdr, label: str, *agents: tuple[str, str]) -> str:
    """A workspace with one tab per (agent name, status)."""
    ws, _, _ = herdr.create_workspace("/old", label)
    for name, status in agents:
        _, pane = herdr.create_tab(ws, "/old", name)
        herdr.agent_start(name, "claude", pane, 0, [])
        herdr.agents[pane]["status"] = status
    return ws


def control_centers(herdr) -> list[str]:
    return [i for i, w in herdr.ws.items() if w["label"] == config.ControlCenter().label]


class Untouchable:
    def __getattr__(self, name):
        pytest.fail(f"fresh touched herdr ({name}) before refusing")


@pytest.mark.parametrize(("var", "value"), [("HERDR_WORKSPACE_ID", "w1"), ("HERDR_ENV", "1")])
def test_fresh_refuses_inside_herdr_before_touching_it(monkeypatch, var, value):
    monkeypatch.setenv(var, value)
    with pytest.raises(ConfigError, match="inside herdr"):
        ops.fresh(Untouchable(), config.Config(), confirm=Confirm(), tui_command=TUI)  # ty: ignore[invalid-argument-type]


def test_fresh_herdr_env_other_than_1_does_not_refuse(herdr, monkeypatch):
    monkeypatch.setenv("HERDR_ENV", "0")
    assert ops.fresh(herdr, config.Config(), confirm=Confirm(), tui_command=TUI).action == "reset"


def test_fresh_starts_the_server_when_it_is_not_running(herdr):
    herdr.unavailable = True
    res = ops.fresh(herdr, config.Config(), confirm=Confirm(), tui_command=TUI)
    assert res.started_server
    assert ("start_server",) in herdr.calls
    assert control_centers(herdr) == [res.workspace]
    assert res.action == "reset"


def test_fresh_leaves_a_running_server_alone(herdr):
    res = ops.fresh(herdr, config.Config(), confirm=Confirm(), tui_command=TUI)
    assert not res.started_server
    assert ("start_server",) not in herdr.calls


def test_fresh_server_that_wont_start_is_herdr_unavailable(herdr):
    herdr.unavailable = herdr.server_fails = True
    with pytest.raises(HerdrError) as e:
        ops.fresh(herdr, config.Config(), confirm=Confirm(), tui_command=TUI)
    assert e.value.code == "herdr_unavailable"
    assert herdr.ws == {}


def test_fresh_dry_run_does_not_start_the_server(herdr):
    herdr.unavailable = True
    res = ops.fresh(herdr, config.Config(), confirm=Confirm(), tui_command=TUI, dry_run=True)
    assert res.started_server
    assert ("start_server",) not in herdr.calls
    assert not herdr.available()
    assert res.closed == []
    assert res.action == "would-reset"


def test_fresh_does_not_ask_about_idle_done_or_exited_agents(herdr):
    old_workspace(herdr, "a", ("a1", "idle"), ("a2", "done"), ("a3", "exited"))
    confirm = Confirm(answer=False)
    res = ops.fresh(herdr, config.Config(), confirm=confirm, tui_command=TUI)
    assert confirm.calls == []
    assert res.running == []
    assert res.action == "reset"


def test_fresh_asks_once_about_working_and_blocked_agents(herdr):
    old_workspace(herdr, "a", ("a1", "idle"), ("a2", "blocked"))
    old_workspace(herdr, "b", ("b1", "working"), ("b2", "done"))
    confirm = Confirm()
    res = ops.fresh(herdr, config.Config(), confirm=confirm, tui_command=TUI)
    assert confirm.calls == [["a2", "b1"]]
    assert res.running == ["a2", "b1"]
    assert res.action == "reset"


def test_fresh_declined_changes_nothing(herdr):
    old = [old_workspace(herdr, "a", ("a1", "working")), old_workspace(herdr, "b")]
    res = ops.fresh(herdr, config.Config(), confirm=Confirm(answer=False), tui_command=TUI)
    assert res.action == "cancelled"
    assert list(herdr.ws) == old
    assert control_centers(herdr) == []
    assert res.closed == []
    assert res.workspace == res.tab == ""


def test_fresh_dry_run_does_not_ask(herdr):
    old_workspace(herdr, "a", ("a1", "working"))
    confirm = Confirm()
    res = ops.fresh(herdr, config.Config(), confirm=confirm, tui_command=TUI, dry_run=True)
    assert confirm.calls == []
    assert res.running == ["a1"]
    assert res.action == "would-reset"


def test_fresh_builds_control_center(herdr, home):
    old_workspace(herdr, "a", ("a1", "idle"))
    res = ops.fresh(herdr, config.Config(), confirm=Confirm(), tui_command=TUI)
    assert list(herdr.ws) == [res.workspace]
    assert herdr.ws[res.workspace]["label"] == "🟪 Control Center"
    tabs = [i for i, t in herdr.tabs.items() if t["ws"] == res.workspace]
    assert tabs == [res.tab]
    assert herdr.tabs[res.tab]["label"] == "Corral"
    panes = [p for p in herdr.panes.values() if p["tab"] == res.tab]
    assert [(p["cwd"], p["ran"]) for p in panes] == [(str(home), [TUI])]
    assert res.workspace in herdr.focused


@pytest.mark.parametrize(("name", "label"), [("Home base", "★ Home base"), ("", "★")])
def test_fresh_labels_control_center_as_the_config_says(herdr, name, label):
    cfg = config.Config(control_center=config.ControlCenter(prefix="★", name=name))
    res = ops.fresh(herdr, cfg, confirm=Confirm(), tui_command=TUI)
    assert herdr.ws[res.workspace]["label"] == label


def test_fresh_builds_before_it_closes(herdr, monkeypatch):
    old_workspace(herdr, "a")
    old_workspace(herdr, "b", ("b1", "idle"))
    seen = []
    real = herdr.close_workspace

    def recording(ws):
        seen.append(control_centers(herdr))
        real(ws)

    monkeypatch.setattr(herdr, "close_workspace", recording)
    res = ops.fresh(herdr, config.Config(), confirm=Confirm(), tui_command=TUI)
    assert seen == [[res.workspace], [res.workspace]]
    assert control_centers(herdr) == [res.workspace]


def test_fresh_closes_every_old_workspace_an_earlier_control_center_too(herdr):
    old = [
        old_workspace(herdr, config.CONTROL_CENTER),
        old_workspace(herdr, "a", ("a1", "idle"), ("a2", "exited")),
        old_workspace(herdr, "b", ("b1", "done")),
    ]
    res = ops.fresh(herdr, config.Config(), confirm=Confirm(), tui_command=TUI)
    assert res.workspace not in old
    assert list(herdr.ws) == [res.workspace]
    assert [(c.workspace, c.action) for c in res.closed] == [(w, "closed") for w in old]
    assert res.closed[1].agents == ["a1", "a2"]
    assert herdr.agents == {}
    assert res.action == "reset"


def test_fresh_reports_a_failed_close_and_closes_the_rest(herdr, monkeypatch):
    _, b, _ = (old_workspace(herdr, x) for x in "abc")
    real = herdr.close_workspace

    def flaky(ws):
        if ws == b:
            raise fail("workspace_busy", "can't close b")
        real(ws)

    monkeypatch.setattr(herdr, "close_workspace", flaky)
    lines = []
    res = ops.fresh(
        herdr,
        config.Config(),
        confirm=Confirm(),
        tui_command=TUI,
        report=lambda s, error=False: lines.append(s),
    )
    assert [x.action for x in res.closed] == ["closed", "failed", "closed"]
    assert res.closed[1].error == "can't close b"
    assert set(herdr.ws) == {b, res.workspace}
    assert any("FAILED to close" in x and "can't close b" in x for x in lines)
    assert (res.action, res.error) == ("failed", "some workspaces didn't close")


@pytest.mark.parametrize("step", ["create_workspace", "rename_tab", "pane_run", "focus_workspace"])
def test_fresh_failed_build_closes_nothing(herdr, monkeypatch, step):
    old = [old_workspace(herdr, "a", ("a1", "idle")), old_workspace(herdr, "b")]

    def broken(*args, **kwargs):
        raise fail("boom", f"{step} failed")

    monkeypatch.setattr(herdr, step, broken)
    res = ops.fresh(herdr, config.Config(), confirm=Confirm(), tui_command=TUI)
    assert all(w in herdr.ws for w in old)
    assert res.closed == []
    assert (res.action, res.error) == ("failed", f"{step} failed")
    if step != "create_workspace":  # the partly built workspace is left as it is
        assert control_centers(herdr) == [res.workspace]
        assert res.tab


def test_fresh_dry_run_changes_nothing(herdr):
    old = [old_workspace(herdr, "a", ("a1", "idle")), old_workspace(herdr, "b")]
    before = (dict(herdr.ws), dict(herdr.tabs), dict(herdr.panes))
    res = ops.fresh(herdr, config.Config(), confirm=Confirm(), tui_command=TUI, dry_run=True)
    assert (herdr.ws, herdr.tabs, herdr.panes) == before
    assert res.workspace == res.tab == ""
    assert [(c.workspace, c.action) for c in res.closed] == [(w, "would-close") for w in old]
    assert res.action == "would-reset"


def test_fresh_with_no_workspaces(herdr):
    res = ops.fresh(herdr, config.Config(), confirm=Confirm(), tui_command=TUI)
    assert control_centers(herdr) == [res.workspace]
    assert res.closed == []
    assert res.action == "reset"


def test_fresh_reports(herdr, home, monkeypatch):
    def run(h, confirm=None, dry_run=False):
        lines = []
        report = lambda s, error=False: lines.append((s, error))  # noqa: E731
        ops.fresh(
            h,
            config.Config(),
            confirm=confirm or Confirm(),
            tui_command=TUI,
            dry_run=dry_run,
            report=report,
        )
        return lines

    build = f"would build '🟪 Control Center' in {home}, tab 'Corral' running {TUI}"
    herdr.unavailable = True
    assert run(herdr, dry_run=True) == [("would start the herdr server", False), (build, False)]

    lines = run(herdr)
    ws = control_centers(herdr)[0]
    assert lines == [
        ("started the herdr server", False),
        (f"built {ws} '🟪 Control Center' -> {home}", False),
    ]

    old_workspace(herdr, "a", ("a1", "working"))
    assert run(herdr, dry_run=True)[0] == ("would ask first: a1 working or blocked", False)
    assert run(herdr, confirm=Confirm(answer=False)) == [("cancelled; nothing changed", True)]

    def broken(*args):
        raise fail("x", "nope")

    monkeypatch.setattr(herdr, "rename_tab", broken)
    assert run(herdr) == [("FAILED to build '🟪 Control Center': nope", True)]


# --- fresh: the configured tabs (DEC-31) ---------------------------------------


def with_tabs(*tabs: ControlTab) -> config.Config:
    return config.Config(control_center=config.ControlCenter(tabs))


def control_tabs(herdr, ws: str) -> list[tuple[str, str, list[str]]]:
    """(label, folder, what ran) for each tab of the workspace, in order."""
    return [
        (t["label"], p["cwd"], p["ran"])
        for i, t in herdr.tabs.items()
        for p in herdr.panes.values()
        if t["ws"] == ws and p["tab"] == i
    ]


def test_fresh_opens_the_configured_tabs_after_corral(herdr, home):
    (home / "work").mkdir()
    cfg = with_tabs(
        ControlTab("Logs", command="true --follow"),
        ControlTab(agent="opus/high"),
        ControlTab("Shell", folder="~/work"),
        ControlTab(agent="opus/high", folder=str(home / "work")),
        ControlTab("Review", agent="sonnet"),
    )
    old = old_workspace(herdr, "a", ("claude-opus-high", "idle"))  # its name is taken
    res = ops.fresh(herdr, cfg, confirm=Confirm(), tui_command=TUI)
    work = str(home / "work")
    assert control_tabs(herdr, res.workspace) == [
        ("Corral", str(home), [TUI]),
        ("Logs", str(home), ["true --follow"]),
        ("Opus•high", str(home), []),
        ("Shell", work, []),
        ("Opus•high-2", work, []),
        ("Review", str(home), []),
    ]
    assert [(t.label, t.action) for t in res.tabs] == [
        (label, "added") for label in ("Logs", "Opus•high", "Shell", "Opus•high-2", "Review")
    ]
    assert herdr.focused[-1] == res.tab
    assert old not in herdr.ws
    assert res.action == "reset"

    agents = {t.label: herdr.agents[t.pane] for t in res.tabs if t.agent}
    assert agents["Opus•high"]["args"] == ["--model", "opus", "--effort", "high"]
    assert agents["Review"]["args"] == ["--model", "sonnet", "--effort", "medium"]
    assert agents["Review"]["name"] == "claude-review"
    assert res.tabs[1].agent == agents["Opus•high"]["name"] != "claude-opus-high"


def test_an_unnamed_agent_tab_leaves_a_later_tabs_name_alone(herdr):
    cfg = with_tabs(ControlTab(agent="opus/high"), ControlTab("Opus•high", command="true"))
    res = ops.fresh(herdr, cfg, confirm=Confirm(), tui_command=TUI)
    assert [t.label for t in res.tabs] == ["Opus•high-2", "Opus•high"]


def failing(herdr, monkeypatch, method: str, when) -> None:
    """Make one herdr method fail for the calls `when` accepts."""
    real = getattr(herdr, method)

    def flaky(*args, **kwargs):
        if when(*args):
            raise fail("boom", f"{method} failed")
        return real(*args, **kwargs)

    monkeypatch.setattr(herdr, method, flaky)


@pytest.mark.parametrize(
    ("bad", "error"),
    [
        (ControlTab("Bad", folder="~/gone"), "no such folder: ~/gone"),
        (ControlTab("Bad", folder="~nosuchuser/x"), "no such folder: ~nosuchuser/x"),
        (ControlTab("Bad", agent="sol"), "did not start"),
        (ControlTab("Bad", command="false"), "pane_run failed"),
        (ControlTab("Bad"), "create_tab failed"),
    ],
    ids=["folder", "user", "agent", "run", "create"],
)
def test_a_configured_tab_that_fails_stops_nothing(herdr, monkeypatch, bad, error):
    herdr.fail_start.add("codex")
    failing(herdr, monkeypatch, "pane_run", lambda pane, cmd: cmd == "false")
    if error == "create_tab failed":
        failing(herdr, monkeypatch, "create_tab", lambda ws, cwd, label: label == "Bad")
    old = old_workspace(herdr, "a", ("a1", "idle"))
    lines = []
    res = ops.fresh(
        herdr,
        with_tabs(bad, ControlTab("Good", command="true")),
        confirm=Confirm(),
        tui_command=TUI,
        report=lambda s, error=False: lines.append((s, error)),
    )
    assert [(t.label, t.action) for t in res.tabs] == [("Bad", "failed"), ("Good", "added")]
    assert error in res.tabs[0].error
    assert any("FAILED Bad" in s and is_error for s, is_error in lines)
    assert bool(res.tabs[0].pane) == (error in ("did not start", "pane_run failed"))
    assert (res.action, res.error) == ("reset", "")
    assert old not in herdr.ws
    assert herdr.focused[-1] == res.tab


def test_a_configured_command_that_is_not_installed_opens_a_shell(herdr):
    lines = []
    res = ops.fresh(
        herdr,
        with_tabs(ControlTab("Gone", command="no-such-program -x")),
        confirm=Confirm(),
        tui_command=TUI,
        report=lambda s, error=False: lines.append(s),
    )
    assert [t.action for t in res.tabs] == ["added"]
    assert herdr.panes[res.tabs[0].pane]["ran"] == []
    assert any("no-such-program — not installed" in s for s in lines)


# Commands from #89: valid in a shell, though their first word is on no PATH.
RUNNABLE = [
    "A=1 env",
    "~/run.sh",
    "./run.sh",
    "cd sub && ./run.sh",
    "while true; do date; done",
    "true;x",
]


def scripts(*folders: Path) -> None:
    for d in folders:
        (d / "run.sh").write_text("")
        (d / "run.sh").chmod(0o755)


def test_up_runs_any_command_that_could_run(herdr, cfg, root, home):
    scripts(root / "courses", home)  # ./run.sh is the project's, not corral's
    panes = [Pane("p0", RUNNABLE[0])]
    panes += [Pane(f"p{i}", c, "p0", "down", 50) for i, c in enumerate(RUNNABLE) if i]
    panes.append(Pane("gone", "A=1 ./gone.sh", "p0", "down", 50))
    cfg.utility = Utility(True, tuple(panes))
    lines: list[str] = []
    ops.up(
        herdr, cfg, root / "courses", no_agent=True, report=lambda s, error=False: lines.append(s)
    )
    assert [p["ran"] for p in herdr.panes.values()] == [*([c] for c in RUNNABLE), []]
    assert [s for s in lines if "skip" in s] == [
        "  skip   ./gone.sh — not installed (plain shell instead)"
    ]


def test_up_runs_what_only_the_shell_knows_and_says_what_it_cant_parse(
    herdr, cfg, root, home, monkeypatch
):
    monkeypatch.setenv("SHELL", "/bin/bash")
    (home / ".bashrc").write_text("alias ll='ls -l'\n")
    commands = ["ll -a", "cat <<'E'\nit's\nE", 'echo "open']
    panes = [Pane("p0", commands[0])]
    panes += [Pane(f"p{i}", c, "p0", "down", 50) for i, c in enumerate(commands) if i]
    cfg.utility = Utility(True, tuple(panes))
    lines: list[str] = []
    ops.up(
        herdr, cfg, root / "courses", no_agent=True, report=lambda s, error=False: lines.append(s)
    )
    assert [p["ran"] for p in herdr.panes.values()] == [[commands[0]], [commands[1]], []]
    assert [s for s in lines if "skip" in s] == [
        "  skip   echo \"open — can't parse this command (plain shell instead)"
    ]


def test_fresh_runs_any_command_that_could_run(herdr, home, monkeypatch):
    scripts(home)
    real = shutil.which
    monkeypatch.setattr(shutil, "which", lambda n, *a, **k: None if n == "yazi" else real(n))
    tabs = [ControlTab(f"t{i}", c) for i, c in enumerate([*RUNNABLE, "B=2 yazi ."])]
    lines: list[str] = []
    res = ops.fresh(
        herdr,
        with_tabs(*tabs),
        confirm=Confirm(),
        tui_command=TUI,
        report=lambda s, error=False: lines.append(s),
    )
    assert [herdr.panes[t.pane]["ran"] for t in res.tabs] == [*([c] for c in RUNNABLE), []]
    assert [s for s in lines if "skip" in s] == [
        "  skip   yazi — not installed (plain shell instead; corral tools install yazi)"
    ]


def test_fresh_dry_run_lists_the_configured_tabs(herdr):
    old = old_workspace(herdr, "a")
    cfg = with_tabs(ControlTab("Logs", folder="/gone"), ControlTab(agent="opus/high"))
    res = ops.fresh(herdr, cfg, confirm=Confirm(), tui_command=TUI, dry_run=True)
    assert res.tabs == [ops.TabResult("Logs", "build"), ops.TabResult("Opus•high", "build")]
    assert list(herdr.ws) == [old]


# --- the first prompt (DEC-34) ------------------------------------------------


def test_tab_prompts_the_agent_it_added_once_ready(herdr, cfg, root, clock):
    ws, _, _ = herdr.create_workspace(str(root / "courses"), "courses")
    [res] = ops.tab(herdr, cfg, ["opus/high"], ws=ws, prompt="fix the tests")
    assert (res.action, res.prompted, res.prompt_error) == ("added", True, "")
    assert not res.failed
    assert herdr.prompts == [(res.pane, "fix the tests")]
    assert clock.now >= ops.PROMPT_SETTLE_S  # idle long enough to count as ready


def test_a_busy_agent_is_prompted_once_it_turns_idle(herdr, cfg, root, clock):
    ws, _, _ = herdr.create_workspace(str(root / "courses"), "courses")
    herdr.status_seq["claude-sonnet-medium"] = ["working", "working", "unknown", "idle"]
    [res] = ops.tab(herdr, cfg, ["sonnet"], ws=ws, prompt="go")
    assert res.prompted
    # Nothing was typed while it was busy: the prompt is the last call.
    assert herdr.calls[-1] == ("agent_prompt", res.pane, "go")
    assert herdr.status_seq["claude-sonnet-medium"] == ["idle"]  # every status was read


def test_an_agent_idle_then_blocked_is_not_prompted(herdr, cfg, root, clock):
    ws, _, _ = herdr.create_workspace(str(root / "courses"), "courses")
    herdr.status_seq["claude-sonnet-medium"] = ["idle", "blocked"]  # the trust dialog shows up
    [res] = ops.tab(herdr, cfg, ["sonnet"], ws=ws, prompt="go")
    assert res.action == "added"
    assert not res.prompted
    assert "trust" in res.prompt_error
    assert res.failed
    assert herdr.prompts == []
    assert not any(c[0] == "agent_prompt" for c in herdr.calls)


@pytest.mark.parametrize(("option", "waited"), [(None, 40), (90000, 90)])
def test_an_agent_never_ready_times_out(herdr, cfg, root, clock, option, waited):
    cfg.agent_timeout_ms = 40000
    ws, _, _ = herdr.create_workspace(str(root / "courses"), "courses")
    herdr.status_seq["claude-sonnet-medium"] = ["working"]
    [res] = ops.tab(herdr, cfg, ["sonnet"], ws=ws, prompt="go", timeout_ms=option)
    assert not res.prompted
    assert "not ready in time" in res.prompt_error
    assert waited <= clock.now < waited + 1
    assert herdr.prompts == []


def test_idle_agents_are_prompted_however_short_the_wait(herdr, cfg, root, clock):
    agents = ["opus/high", "sonnet"]
    res = ops.up(herdr, cfg, root / "courses", agents=agents, prompt="go", timeout_ms=500)
    assert [t.prompted for t in res.tabs[1:]] == [True, True]


def test_a_herdr_error_while_waiting_fails_that_tab_only(herdr, cfg, root, clock):
    ws, _, _ = herdr.create_workspace(str(root / "courses"), "courses")
    herdr.get_fails.add("claude-opus-high")  # #123
    first, second = ops.tab(herdr, cfg, ["opus/high", "sonnet"], ws=ws, prompt="go")
    assert (first.action, first.prompted) == ("added", False)
    assert "not running" in first.prompt_error
    assert first.failed
    assert second.prompted
    assert herdr.prompts == [(second.pane, "go")]


def test_up_keeps_the_result_when_a_wait_fails(herdr, cfg, root, clock):
    herdr.get_fails.add("claude-opus-high")
    res = ops.up(herdr, cfg, root / "courses", agents=["opus/high", "sonnet"], prompt="go")
    assert [t.prompted for t in res.tabs[1:]] == [False, True]
    assert not res.ok


def test_tab_only_focused_gets_no_prompt(herdr, cfg, root, clock):
    ws, _, _ = herdr.create_workspace(str(root / "courses"), "courses")
    ops.tab(herdr, cfg, ["sonnet"], ws=ws)
    [res] = ops.tab(herdr, cfg, ["sonnet"], ws=ws, prompt="go")
    assert (res.action, res.prompted, res.prompt_error) == ("have", False, "")
    assert not res.failed
    assert herdr.prompts == []


def test_failed_start_gets_no_prompt(herdr, cfg, root, clock):
    ws, _, _ = herdr.create_workspace(str(root / "courses"), "courses")
    herdr.fail_start.add("claude")
    [res] = ops.tab(herdr, cfg, ["sonnet"], ws=ws, prompt="go")
    assert (res.action, res.prompted, res.prompt_error) == ("failed", False, "")
    assert herdr.prompts == []


def test_up_prompts_every_agent_tab_and_not_the_utility_tab(herdr, cfg, root, clock):
    res = ops.up(herdr, cfg, root / "courses", agents=["opus/high", "sonnet"], prompt="plan it")
    assert res.ok
    utility, *agents = res.tabs
    assert not utility.prompted
    assert [t.prompted for t in agents] == [True, True]
    assert sorted(herdr.prompts) == sorted((t.pane, "plan it") for t in agents)


def test_up_with_a_blocked_agent_is_not_ok(herdr, cfg, root, clock):
    herdr.status_seq["claude-sonnet-medium"] = ["blocked"]
    res = ops.up(herdr, cfg, root / "courses", agents=["opus/high", "sonnet"], prompt="go")
    assert [t.prompted for t in res.tabs[1:]] == [True, False]
    assert not res.ok


def test_up_on_an_existing_workspace_prompts_nothing(herdr, cfg, root, clock):
    ops.up(herdr, cfg, root / "courses")
    res = ops.up(herdr, cfg, root / "courses", prompt="go")
    assert res.action == "focused"
    assert res.ok
    assert herdr.prompts == []


def test_up_dry_run_prompts_nothing(herdr, cfg, root, clock):
    res = ops.up(herdr, cfg, root / "courses", dry_run=True, prompt="go")
    assert res.action == "planned"
    assert not any(t.prompted or t.prompt_error for t in res.tabs)
    assert herdr.calls == []


@pytest.mark.parametrize("text", ["", "   "])
def test_a_refused_prompt_touches_no_herdr(herdr, cfg, root, text):
    herdr.unavailable = True  # any herdr call would raise HerdrError, not ConfigError
    with pytest.raises(ConfigError):
        ops.up(herdr, cfg, root / "courses", prompt=text)
    with pytest.raises(ConfigError):
        ops.tab(herdr, cfg, ["sonnet"], ws="w1", prompt=text)
    assert herdr.calls == []


@pytest.mark.parametrize("text", ["/compact", " /compact", "/tmp is full", "!ls", "/a\nb "])
def test_a_prompt_is_sent_exactly_as_written(herdr, cfg, root, clock, text):
    ws, _, _ = herdr.create_workspace(str(root / "courses"), "courses")
    [res] = ops.tab(herdr, cfg, ["sonnet"], ws=ws, prompt=text)
    assert herdr.prompts == [(res.pane, text)]


# --- orchestrator tabs (DEC-36) -------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "prompt", "expected"),
    [
        ("claude", "/corral:orchestrator", True),
        ("claude", " /corral:orchestrator", True),
        ("claude", " /corral:orchestrator unattended ship it", True),
        ("claude", "\n/corral:orchestrator\nship it", True),
        ("codex", "$corral:orchestrator ship it", True),
        ("codex", " $corral:orchestrator", True),
        ("agy", "/corral:orchestrator", True),
        ("agy", " /corral:orchestrator unattended ship it", True),
        ("agy", "$corral:orchestrator", False),
        ("claude", "$corral:orchestrator", False),  # the other harness's form starts nothing
        ("codex", " /corral:orchestrator", False),
        ("gemini", " /corral:orchestrator", False),
        ("claude", " /corral:orchestrators", False),
        ("claude", "explain /corral:orchestrator", False),
        ("claude", "", False),
        ("claude", None, False),
    ],
)
def test_the_orchestrator_command_in_each_harness(kind, prompt, expected):
    assert ops.is_orchestrator_prompt(kind, prompt) is expected


def test_a_tab_opened_for_the_orchestrator_gets_its_name(herdr, cfg, root, clock):
    ws, _, _ = herdr.create_workspace(str(root / "courses"), "courses")
    go = "/corral:orchestrator unattended ship it"
    [orch] = ops.tab(herdr, cfg, ["sonnet"], ws=ws, prompt=go)
    assert (orch.label, orch.agent, orch.prompted) == ("💎", "claude-orch-sonnet-medium", True)
    assert herdr.prompts == [(orch.pane, go)]
    # It isn't the plain Sonnet•medium tab: asking for that opens one.
    [plain] = ops.tab(herdr, cfg, ["sonnet"], ws=ws)
    assert (plain.label, plain.action) == (f"Sonnet{B}medium", "added")
    assert plain.agent == "claude-sonnet-medium"
    assert labels_in(herdr, ws)[1:] == ["💎", f"Sonnet{B}medium"]


def test_an_agy_tab_opened_for_the_orchestrator_gets_its_name(herdr, cfg, root, clock):
    ws, _, _ = herdr.create_workspace(str(root / "courses"), "courses")
    go = "/corral:orchestrator unattended ship it"
    [orch] = ops.tab(herdr, cfg, ["neon/high"], ws=ws, prompt=go)
    assert (orch.label, orch.agent, orch.prompted) == ("💎", "agy-orch-neon-high", True)
    assert herdr.prompts == [(orch.pane, go)]
    # Another command is sent as written and keeps the model's own tab name.
    [other] = ops.tab(herdr, cfg, ["neon/high"], ws=ws, prompt="/review")
    assert (other.label, other.agent, other.prompted) == (f"Neon{B}high", "agy-neon-high", True)
    assert herdr.prompts[-1] == (other.pane, "/review")


def test_up_names_only_the_tabs_whose_harness_reads_the_command(herdr, cfg, root, clock):
    agents, go = ["opus/high", "sol/high"], "$corral:orchestrator go"
    want = ["courses", f"Opus{B}high", "💎"]
    planned = ops.up(herdr, cfg, root / "courses", agents=agents, prompt=go, dry_run=True)
    assert [t.label for t in planned.tabs] == want
    res = ops.up(herdr, cfg, root / "courses", agents=agents, prompt=go)
    assert [t.label for t in res.tabs] == want
    assert labels_in(herdr, res.workspace) == want


# --- an orchestrator's long goal (DEC-50) ---------------------------------------

LONG = "fix the login\n\nThen:\n" + "- look at every issue\n" * 100


@pytest.mark.parametrize(
    ("spec", "command", "goal", "words"),
    [
        ("opus/high", "/corral:orchestrator", f"unattended keep {LONG}", "unattended keep "),
        ("sol/high", "$corral:orchestrator", f"close unattended {LONG}", "close unattended "),
        ("neon/high", "/corral:orchestrator", f"unattended keep {LONG}", "unattended keep "),
        ("opus/high", "/corral:orchestrator", "two\nlines", ""),
        ("opus/high", "/corral:orchestrator", "x" * 600, ""),
        ("opus/high", " /corral:orchestrator", "x" * 600, ""),  # a space stays (DEC-37)
        # Only the skill can tell this isn't the word: the file has it all.
        ("opus/high", "/corral:orchestrator", "close old issues\nand PRs", "close "),
        (
            "opus/high",
            "/corral:orchestrator",
            "unattended upgrades fail on Debian\nfix them",
            "unattended ",
        ),
        # Only the words the goal starts with are on the line.
        ("opus/high", "/corral:orchestrator", "keep fix it\nunattended close", "keep "),
        ("opus/high", "/corral:orchestrator", "fix it\nunattended\nkeep going", ""),
    ],
)
def test_a_long_orchestrator_goal_goes_in_a_file(
    herdr, cfg, root, clock, tmp_path, monkeypatch, spec, command, goal, words
):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    ws, _, _ = herdr.create_workspace(str(root / "courses"), "courses")
    [res] = ops.tab(herdr, cfg, [spec], ws=ws, prompt=f"{command} {goal}")
    assert (res.label, res.prompted) == ("💎", True)
    [file] = (tmp_path / "state/corral/goals").iterdir()
    assert herdr.prompts == [(res.pane, f"{command} {words}{goals.POINTER}{file}")]
    assert file.read_text() == goal.rstrip() + "\n"
    assert file.stat().st_mode & 0o777 == 0o600
    assert file.parent.stat().st_mode & 0o777 == 0o700


@pytest.mark.parametrize(
    ("prompt", "sent"),
    [
        ("/corral:orchestrator keep fix it", "/corral:orchestrator keep fix it"),
        ("\n/corral:orchestrator\nfix it\n", "/corral:orchestrator fix it"),
        (f"Do this: {LONG}", f"Do this: {LONG}"),  # any other prompt goes as written
        (f" /review {LONG}", f" /review {LONG}"),
    ],
)
def test_other_prompts_need_no_file(herdr, cfg, root, clock, tmp_path, monkeypatch, prompt, sent):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    ws, _, _ = herdr.create_workspace(str(root / "courses"), "courses")
    [res] = ops.tab(herdr, cfg, ["opus/high"], ws=ws, prompt=prompt)
    assert herdr.prompts == [(res.pane, sent)]
    assert not (tmp_path / "state").exists()


def test_a_goal_that_cannot_be_written_is_reported(herdr, cfg, root, clock, tmp_path, monkeypatch):
    (tmp_path / "state").write_text("in the way")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    ws, _, _ = herdr.create_workspace(str(root / "courses"), "courses")
    [res] = ops.tab(herdr, cfg, ["opus/high"], ws=ws, prompt=f"/corral:orchestrator {LONG}")
    assert (res.action, res.prompted, res.failed) == ("added", False, True)
    assert "can't write the goal" in res.prompt_error
    assert herdr.prompts == []


def test_writing_a_goal_clears_out_old_ones(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    old, recent = goals.store("old"), goals.store("recent")
    os.utime(old, (0, 0))
    new = goals.store("new")
    assert set(new.parent.iterdir()) == {recent, new}


# --- favorite commands (DEC-37) -------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "command", "sent"),
    [
        ("claude", "/corral:orchestrator", "/corral:orchestrator"),
        ("codex", "/corral:orchestrator", "$corral:orchestrator"),
        (
            "codex",
            "/corral:orchestrator unattended ship it",
            "$corral:orchestrator unattended ship it",
        ),
        ("claude", "$corral:orchestrator go", "/corral:orchestrator go"),
        ("agy", "/corral:orchestrator", "/corral:orchestrator"),
        ("agy", "$corral:orchestrator go", "/corral:orchestrator go"),
        ("agy", "/review", "/review"),
        ("gemini", "/corral:orchestrator", "/corral:orchestrator"),  # reads neither form
        ("codex", "/review", "/review"),
        ("claude", " /review  now", " /review  now"),
        ("codex", "fix the tests in /src", "fix the tests in /src"),
    ],
)
def test_a_favorite_command_as_each_agent_reads_it(kind, command, sent):
    assert ops.command_prompt(kind, command) == sent


@pytest.mark.parametrize(
    ("spec", "command", "sent"),
    [
        ("opus/high", "/corral:orchestrator", "/corral:orchestrator"),
        ("sol/high", "/corral:orchestrator", "$corral:orchestrator"),
        ("neon/high", "/corral:orchestrator", "/corral:orchestrator"),
        ("neon/high", "$corral:orchestrator", "/corral:orchestrator"),
    ],
)
def test_the_orchestrator_command_works_on_either_harness(
    herdr, cfg, root, clock, spec, command, sent
):
    *_, res = ops.add_agent(herdr, cfg, root / "courses", spec, label="courses", command=command)
    assert (res.label, res.prompted) == ("💎", True)
    assert herdr.prompts == [(res.pane, sent)]
    assert [w["label"] for w in herdr.ws.values()] == ["courses"]  # built for it
    assert len(herdr.agents) == 1  # not the default agents too


def test_a_command_opens_a_new_tab_beside_the_same_model(herdr, cfg, root, clock):
    path = root / "courses"
    ws = ops.up(herdr, cfg, path, agents=["sonnet"]).workspace
    # `ws` unknown, as when the workspace opened after the caller last looked
    for known, suffix in ((ws, "-2"), ("", "-3")):
        *_, res = ops.add_agent(
            herdr, cfg, path, "sonnet/medium", label="courses", ws=known, command="go"
        )
        assert (res.label, res.prompted) == (f"Sonnet{B}medium{suffix}", True)
        assert herdr.prompts[-1] == (res.pane, "go")
    assert len(herdr.prompts) == 2
    assert list(herdr.ws) == [ws]


def test_add_agent_uses_a_workspace_that_appears_while_it_looks(
    herdr, cfg, root, clock, monkeypatch
):
    path = root / "courses"
    look = herdr.snapshot
    opened: list[str] = []

    def snapshot():
        snap = look()
        if not opened:  # someone else opens the project right after the first look
            opened.append(herdr.create_workspace(str(path), "courses")[0])
        return snap

    monkeypatch.setattr(herdr, "snapshot", snapshot)
    [res] = ops.add_agent(herdr, cfg, path, "sonnet/medium", label="courses", command="go")
    assert (res.action, res.label, res.prompted) == ("added", f"Sonnet{B}medium", True)
    assert herdr.prompts == [(res.pane, "go")]
    assert list(herdr.ws) == opened
    assert herdr.panes[res.pane]["ws"] == opened[0]
    assert not herdr.focused


def test_an_empty_orchestrator_tab_leaves_names_alone(herdr, cfg, root, clock, monkeypatch):
    cfg.orchestrator_tab = ""
    ws, tab, pane = herdr.create_workspace(str(root / "courses"), "courses")
    [res] = ops.tab(herdr, cfg, ["sonnet"], ws=ws, prompt="/corral:orchestrator")
    assert res.label == f"Sonnet{B}medium"
    monkeypatch.setenv("HERDR_PANE_ID", pane)
    assert ops.name_orchestrator(herdr, cfg).action == "off"
    assert herdr.tabs[tab]["label"] == "1"


def test_stop_refuses_a_label_two_orchestrators_share(herdr, cfg, root, clock):
    ws, _, _ = herdr.create_workspace(str(root / "courses"), "courses")
    go = "/corral:orchestrator"
    a, b = ops.tab(herdr, cfg, ["opus/high", "sonnet"], ws=ws, prompt=go)
    [res] = ops.stop(herdr, cfg, ["💎"], ws=ws)
    assert (res.action, res.error) == ("failed", f"ambiguous: {a.pane}, {b.pane}")
    assert set(herdr.agents) == {a.pane, b.pane}
    [res] = ops.stop(herdr, cfg, [a.pane], ws=ws)
    assert res.action == "stopped"
    [res] = ops.stop(herdr, cfg, ["💎"], ws=ws)  # one left: the label is enough
    assert (res.action, res.pane) == ("stopped", b.pane)


def test_stop_all_leaves_an_orchestrator_running(herdr, cfg, root, clock):
    ws, _, _ = herdr.create_workspace(str(root / "courses"), "courses")
    [orch] = ops.tab(herdr, cfg, ["opus/high"], ws=ws, prompt="/corral:orchestrator")
    [plain] = ops.tab(herdr, cfg, ["opus/high"], ws=ws)
    assert [r.pane for r in ops.stop(herdr, cfg, [], ws=ws, all_=True)] == [plain.pane]
    assert set(herdr.agents) == {orch.pane}


def test_stop_all_names_the_agents_it_leaves_running(herdr, cfg, root, clock):
    ws, _, _ = herdr.create_workspace(str(root / "courses"), "courses")
    [orch] = ops.tab(herdr, cfg, ["opus/high"], ws=ws, prompt="/corral:orchestrator")
    other = ops.up(herdr, cfg, root / "shop", agents=["sonnet"]).tabs[-1]
    lines: list[str] = []

    def stop_all() -> str:
        lines.clear()
        ops.stop(herdr, cfg, [], ws=ws, all_=True, report=lambda s, error=False: lines.append(s))
        return "\n".join(lines)

    said = stop_all()  # only the orchestrator is there
    assert "💎" in said
    assert orch.pane in said
    assert "nothing running" not in said
    assert other.pane not in said  # another workspace's agent
    herdr.close_pane(orch.pane)
    assert "nothing running" in stop_all()


# --- close the inactive workspaces (DEC-35) --------------------------------------


@pytest.fixture
def me(herdr, monkeypatch) -> str:
    """The workspace this process runs in."""
    ws, _, _ = herdr.create_workspace("/home", "blog")
    monkeypatch.setenv("HERDR_WORKSPACE_ID", ws)
    return ws


@pytest.mark.parametrize("plan", [ops.plan_close_inactive, ops.plan_teardown])
def test_closing_many_runs_only_inside_herdr(herdr, monkeypatch, plan):
    old_workspace(herdr, "a")
    with pytest.raises(ConfigError, match="only inside herdr"):
        plan(herdr)
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w99")
    with pytest.raises(ConfigError, match="w99"):
        plan(herdr)


def test_close_inactive_keeps_open_agents_the_selected_one_and_its_own(herdr, me):
    kept = [old_workspace(herdr, s, (s, s)) for s in ("idle", "done", "working", "blocked")]
    selected = old_workspace(herdr, "selected")
    ended = old_workspace(herdr, "ended", ("e1", "exited"))
    bare = old_workspace(herdr, config.CONTROL_CENTER)
    plan = ops.plan_close_inactive(herdr, selected)
    assert [w.id for w in plan.workspaces] == [ended, bare]
    assert [w.id for w, _ in plan.kept] == [me, *kept, selected]
    assert {w.id: why for w, why in plan.kept}[kept[0]] == "idle (idle)"
    late = old_workspace(herdr, "late")  # opened after the question
    assert all(r.action == "closed" for r in ops.close_inactive(herdr, plan))
    assert list(herdr.ws) == [me, *kept, selected, late]


def test_close_inactive_keeps_one_an_agent_started_in_since(herdr, me):
    a, b, c = (old_workspace(herdr, x) for x in "abc")
    plan = ops.plan_close_inactive(herdr)
    _, pane = herdr.create_tab(a, "/", "late")
    herdr.agent_start("late", "claude", pane, 0, [])
    herdr.close_workspace(b)
    res = ops.close_inactive(herdr, plan)
    assert [(r.workspace, r.action) for r in res] == [(a, "kept"), (b, "closed"), (c, "closed")]
    assert all(r.ok for r in res)
    assert "late" in res[0].error
    assert list(herdr.ws) == [me, a]


def test_close_inactive_failures_do_not_stop_the_rest(herdr, me, monkeypatch):
    a, b = old_workspace(herdr, "a"), old_workspace(herdr, "b")
    real = herdr.close_workspace

    def flaky(ws):
        if ws == a:
            raise fail("workspace_busy", "can't close a")
        real(ws)

    monkeypatch.setattr(herdr, "close_workspace", flaky)
    res = ops.close_inactive(herdr, ops.plan_close_inactive(herdr))
    assert [(r.workspace, r.action) for r in res] == [(a, "failed"), (b, "closed")]


@pytest.mark.parametrize("active", [True, False])
def test_close_inactive_and_worktrees(herdr, me, active):
    """A main workspace goes after its worktrees', or stays with them."""
    main = old_workspace(herdr, "api")
    tree = old_workspace(herdr, "wt1", *([("t1", "idle")] if active else []))
    herdr.group(main, tree)
    plan = ops.plan_close_inactive(herdr)
    if active:
        assert plan.workspaces == []
        assert f"{tree} 'wt1'" in next(why for w, why in plan.kept if w.id == main)
    assert all(r.action == "closed" for r in ops.close_inactive(herdr, plan))
    assert set(herdr.ws) == ({me, main, tree} if active else {me})


# --- refreshing the open Control Center (DEC-31, DEC-61) ---------------------------


def saved_with(tmp_path, *tabs: ControlTab, **label: str) -> config.Config:
    """The settings as loaded from a file, whose tabs know where they come from."""
    cfg = with_tabs(*tabs)
    cfg.control_center = replace(cfg.control_center, **label)
    path = tmp_path / "saved.toml"
    path.unlink(missing_ok=True)
    config.save(cfg, path)
    return config.load_file(path)


def edited(before: config.Config, *tabs: ControlTab, **label: str) -> config.Config:
    return replace(before, control_center=replace(before.control_center, tabs=tabs, **label))


def center(herdr, cfg) -> str:
    """An open Control Center, as `--fresh` builds it."""
    res = ops.FreshResult()
    assert ops._build_control_center(
        herdr, cfg, res, TUI, ops.control_tab_labels(cfg), lambda *a, **k: None
    )
    return res.workspace


def refresh(herdr, before, after, *known) -> ops.ControlResult:
    return ops.refresh_control_center(herdr, before, after, [before.control_center, *known])


def test_refresh_relabels_control_center_and_opens_what_is_missing(herdr, me, tmp_path):
    before = saved_with(tmp_path, ControlTab("Logs", command="true --old"), ControlTab("Gone"))
    ws = center(herdr, before)
    logs, gone = (i for i, t in herdr.tabs.items() if t["label"] in ("Logs", "Gone"))
    herdr.close_tab(gone)
    panes = {k: dict(v) for k, v in herdr.panes.items()}
    after = edited(
        before,
        replace(before.control_center.tabs[0], command="true --new"),  # open: left alone
        before.control_center.tabs[1],
        ControlTab("New", command="true"),
        ControlTab(agent="opus/high"),
        prefix="★",
        name="Base",
    )
    res = refresh(herdr, before, after)
    assert res.ok
    assert (res.workspace, herdr.ws[ws]["label"]) == (ws, "★ Base")
    assert [(t.label, t.action) for t in res.tabs] == [
        ("Logs", "have"),
        ("Gone", "added"),
        ("New", "added"),
        ("Opus•high", "added"),
    ]
    assert {k: v for k, v in herdr.panes.items() if k in panes} == panes
    assert herdr.tabs[logs]["label"] == "Logs"
    assert herdr.focused == []
    assert herdr.ws[me]["label"] == "blog"

    n = len(herdr.tabs)
    assert [t.action for t in refresh(herdr, after, after).tabs] == ["have"] * 4
    assert len(herdr.tabs) == n


def test_refresh_never_closes_a_tab_taken_out(herdr, me, tmp_path):
    before = saved_with(tmp_path, ControlTab("Logs", command="true"), ControlTab(agent="opus"))
    ws = center(herdr, before)
    was = control_tabs(herdr, ws)
    assert refresh(herdr, before, edited(before)).ok
    assert control_tabs(herdr, ws) == was
    assert len(herdr.agents) == 1


def test_refresh_knows_a_renamed_or_moved_entrys_tab(herdr, me, tmp_path):
    opus = ControlTab(agent="opus/high")
    before = saved_with(tmp_path, ControlTab("Logs", command="true"), opus, opus)
    ws = center(herdr, before)
    logs, first, second = before.control_center.tabs
    # A third agent before the second takes its label; Logs gets another name.
    after = edited(before, first, opus, second, replace(logs, name="Tail"))
    res = refresh(herdr, before, after)
    assert [(t.label, t.action) for t in res.tabs] == [
        ("Opus•high", "have"),
        ("Opus•high-2", "added"),
        ("Opus•high-3", "have"),
        ("Tail", "have"),
    ]
    assert [label for label, _, _ in control_tabs(herdr, ws)] == [
        "Corral",
        "Tail",
        "Opus•high",
        "Opus•high-3",
        "Opus•high-2",
    ]


def test_refresh_opens_an_entry_that_now_runs_another_model(herdr, me, tmp_path):
    before = saved_with(tmp_path, ControlTab(agent="opus/high"))
    ws = center(herdr, before)
    after = edited(before, replace(before.control_center.tabs[0], agent="sonnet/low"))
    assert [t.action for t in refresh(herdr, before, after).tabs] == ["added"]
    assert [t[0] for t in control_tabs(herdr, ws)] == ["Corral", "Opus•high", "Sonnet•low"]


@pytest.mark.parametrize("exited", [False, True])
def test_refresh_knows_an_agent_tab_renamed_as_an_orchestrators(herdr, me, tmp_path, exited):
    before = saved_with(tmp_path, ControlTab(agent="opus/high"))
    center(herdr, before)
    tab = next(i for i, t in herdr.tabs.items() if t["label"] == "Opus•high")
    herdr.rename_tab(tab, before.orchestrator_tab)
    if exited:
        herdr.agents.clear()
    after = edited(before, *before.control_center.tabs, ControlTab(agent="opus/high"))
    res = refresh(herdr, before, after)
    assert [(t.label, t.action) for t in res.tabs] == [
        ("Opus•high", "have"),
        ("Opus•high-2", "added"),
    ]
    assert herdr.tabs[tab]["label"] == before.orchestrator_tab


def lead(herdr, cfg, label: str) -> str:
    """The session in the tab `label` becomes an orchestrator."""
    tab = next(i for i, t in herdr.tabs.items() if t["label"] == label)
    herdr.rename_tab(tab, cfg.orchestrator_tab)
    return tab


def saves(herdr, *cfgs: config.Config) -> list[list[str]]:
    """What refreshing does to the tabs at each save, one after the other."""
    return [
        [t.action for t in refresh(herdr, before, after).tabs]
        for before, after in itertools.pairwise(cfgs)
    ]


def reloaded(tmp_path, cfg: config.Config) -> config.Config:
    return saved_with(tmp_path, *cfg.control_center.tabs)


def test_refresh_knows_an_orchestrators_tab_after_its_entry_is_named(herdr, me, tmp_path):
    before = saved_with(tmp_path, ControlTab(agent="opus/high"))
    center(herdr, before)
    lead(herdr, before, "Opus•high")
    named = edited(before, replace(before.control_center.tabs[0], name="Boss"))
    assert refresh(herdr, before, named).ok
    n = len(herdr.tabs)
    named = reloaded(tmp_path, named)
    assert saves(herdr, named, named, named) == [["have"], ["have"]]
    assert (len(herdr.tabs), len(herdr.agents)) == (n, 1)


def test_refresh_knows_a_renamed_tab_that_becomes_an_orchestrators(herdr, me, tmp_path):
    before = saved_with(tmp_path, ControlTab(agent="opus/high"))
    center(herdr, before)
    named = edited(before, replace(before.control_center.tabs[0], name="Boss"))
    assert refresh(herdr, before, named).ok
    lead(herdr, before, "Boss")
    n = len(herdr.tabs)
    named = reloaded(tmp_path, named)
    assert saves(herdr, named, named) == [["have"]]
    assert (len(herdr.tabs), len(herdr.agents)) == (n, 1)


def test_refresh_knows_an_orchestrator_started_again_by_hand(herdr, me, tmp_path):
    before = saved_with(tmp_path, ControlTab(agent="opus/high"))
    center(herdr, before)
    lead(herdr, before, "Opus•high")
    next(iter(herdr.agents.values()))["name"] = ""
    n = len(herdr.tabs)
    assert saves(herdr, before, before) == [["have"]]
    # An entry added now has never had a tab, so the orchestrator's isn't its.
    opus = ControlTab(agent="opus/high")
    assert saves(herdr, before, edited(before, *before.control_center.tabs, opus)) == [
        ["have", "added"]
    ]
    assert (len(herdr.tabs), len(herdr.agents)) == (n + 1, 2)


def test_refresh_gives_each_orchestrators_tab_to_one_entry(herdr, me, tmp_path):
    before = saved_with(tmp_path, ControlTab(agent="astra/high"), ControlTab(agent="opus/high"))
    center(herdr, before)
    labels_ = ops.control_tab_labels(before)
    tabs = [lead(herdr, before, label) for label in labels_]
    for pane, agent in list(herdr.agents.items()):
        agent["name"] = ""
        if herdr.panes[pane]["tab"] == tabs[1]:
            del herdr.agents[pane]  # the first entry's harness still tells its own
    assert saves(herdr, before, before) == [["have", "have"]]
    herdr.close_tab(tabs[1])
    assert saves(herdr, before, before) == [["have", "added"]]


def test_refresh_leaves_an_orchestrators_tab_whose_entry_keeps_its_label(herdr, me, tmp_path):
    before = saved_with(tmp_path, ControlTab("Boss", agent="opus/high"))
    center(herdr, before)
    lead(herdr, before, "Boss")
    other_model = edited(before, replace(before.control_center.tabs[0], agent="sonnet/low"))
    put_back = edited(before, ControlTab("Boss", agent="opus/high"))  # removed, then added
    assert saves(herdr, before, other_model) == [["have"]]
    assert saves(herdr, before, put_back) == [["have"]]
    assert len(herdr.agents) == 1


def test_refresh_knows_a_tab_whose_name_has_a_spaced_bullet(herdr, me, tmp_path):
    before = saved_with(tmp_path, ControlTab("Logs • api", command="true"), ControlTab("Web"))
    ws = center(herdr, before)
    was = control_tabs(herdr, ws)
    assert saves(herdr, before, before, before) == [["have", "have"]] * 2
    assert control_tabs(herdr, ws) == was

    # Its label is taken while its tab is open, however the bullet is spaced.
    _, web = before.control_center.tabs
    after = edited(before, replace(web, name="Logs•api"))
    assert saves(herdr, before, after) == [["have"]]
    assert control_tabs(herdr, ws) == was


def test_refresh_leaves_other_workspaces_alone(herdr, me, tmp_path):
    before = saved_with(tmp_path, ControlTab("Logs"))
    after = edited(before, *before.control_center.tabs, prefix="★")
    for label in ("🟪 notes", "★ notes", "★ Control Center"):
        old_workspace(herdr, label)
    was = [w["label"] for w in herdr.ws.values()]
    res = refresh(herdr, before, after)
    assert (res.ok, res.workspace, res.tabs) == (True, "", [])
    assert [w["label"] for w in herdr.ws.values()] == was

    ws = center(herdr, before)
    herdr.rename_workspace(ws, "🟪 Mine")  # by hand: its prefix and Corral tab still tell
    assert refresh(herdr, before, after).workspace == ws
    assert herdr.ws[ws]["label"] == "★ Control Center"


def test_refresh_changes_nothing_when_it_cannot_tell(herdr, me, tmp_path, monkeypatch):
    before = saved_with(tmp_path)
    one, two = center(herdr, before), center(herdr, before)
    after = edited(before, ControlTab("Logs"), name="Base")
    res = refresh(herdr, before, after)
    assert not res.ok
    assert one in res.error
    assert {herdr.ws[w]["label"] for w in (one, two)} == {"🟪 Control Center"}
    monkeypatch.setenv("HERDR_WORKSPACE_ID", two)  # corral runs in it
    assert refresh(herdr, before, after).workspace == two
    assert herdr.ws[one]["label"] == "🟪 Control Center"


def test_refresh_says_what_failed_and_does_the_rest(herdr, me, tmp_path, monkeypatch):
    before = saved_with(tmp_path)
    ws = center(herdr, before)
    failing(herdr, monkeypatch, "rename_workspace", lambda *a: True)
    after = edited(before, ControlTab("Bad", folder="~/gone"), ControlTab("Good"), name="Base")
    res = refresh(herdr, before, after)
    assert "rename_workspace failed" in res.error
    assert "Bad: no such folder" in res.error
    assert [t.action for t in res.tabs] == ["failed", "added"]
    assert [t[0] for t in control_tabs(herdr, ws)] == ["Corral", "Good"]


def test_refresh_runs_only_inside_herdr(herdr, tmp_path):
    before = saved_with(tmp_path)
    with pytest.raises(ConfigError, match="only inside herdr"):
        refresh(herdr, before, before)


# --- stop and teardown (DEC-60) ----------------------------------------------------


def test_teardown_leaves_only_a_new_control_center(herdr, me, monkeypatch):
    a = old_workspace(herdr, "a", ("a1", "working"))
    cc = old_workspace(herdr, config.CONTROL_CENTER)
    plan = ops.plan_teardown(herdr)
    assert {w.id for w in plan.workspaces} == {me, a, cc}
    assert [x.name for x in plan.agents] == ["a1"]
    order = []
    real = herdr.close_workspace
    monkeypatch.setattr(
        herdr, "close_workspace", lambda w: (order.append((w, list(herdr.focused))), real(w))
    )
    res = ops.teardown(herdr, with_tabs(ControlTab(name="Logs")), plan, tui_command=TUI)
    assert res.ok
    assert list(herdr.ws) == [res.workspace]
    assert herdr.ws[res.workspace]["label"] == config.ControlCenter().label
    assert [t["label"] for t in herdr.tabs.values()] == ["Corral", "Logs"]
    assert herdr.agents == {}
    # corral's own goes last, once herdr shows the new one
    assert order == [(a, []), (cc, []), (me, [res.workspace, res.tab])]


def test_teardown_asked_again_lists_what_opened_since(herdr, me):
    a = old_workspace(herdr, "a", ("a1", "idle"))
    asked = ops.plan_teardown(herdr)
    again = ops.plan_teardown(herdr, asked=asked)
    assert (again.new_agents, again.new_workspaces) == ([], [])
    _, pane = herdr.create_tab(a, "/", "a2")
    herdr.agent_start("a2", "claude", pane, 0, [])
    late = old_workspace(herdr, "late")
    again = ops.plan_teardown(herdr, asked=asked)
    assert [x.name for x in again.new_agents] == ["a2"]
    assert [w.id for w in again.new_workspaces] == [late]


@pytest.mark.parametrize("step", ["build", "close"])
def test_teardown_keeps_corrals_own_workspace_when_something_fails(herdr, me, monkeypatch, step):
    a, b = old_workspace(herdr, "a"), old_workspace(herdr, "b")
    plan = ops.plan_teardown(herdr)
    real = herdr.close_workspace

    def stuck(ws):
        if ws == a:
            raise fail("workspace_busy", "won't close")
        real(ws)

    def unbuilt(*args):
        raise fail("internal", "no")

    if step == "close":
        monkeypatch.setattr(herdr, "close_workspace", stuck)
    else:
        monkeypatch.setattr(herdr, "create_workspace", unbuilt)
    res = ops.teardown(herdr, config.Config(), plan, tui_command=TUI)
    assert res.action == "failed"
    assert res.error
    assert herdr.focused == []
    assert set(herdr.ws) == ({me, a, res.workspace} if step == "close" else {me, a, b})


def test_teardown_from_a_worktrees_workspace(herdr, me):
    """Its repository's main one can only close after corral's own."""
    main, tree = old_workspace(herdr, "api"), old_workspace(herdr, "wt1")
    herdr.group(main, me, tree)
    res = ops.teardown(herdr, config.Config(), ops.plan_teardown(herdr), tui_command=TUI)
    assert res.ok
    assert list(herdr.ws) == [res.workspace]


def test_fresh_closes_worktrees_before_their_main_workspace(herdr):
    repo_with_worktree(herdr, ("a1", "idle"))
    res = ops.fresh(herdr, config.Config(), confirm=Confirm(), tui_command=TUI)
    assert res.action == "reset"
    assert list(herdr.ws) == [res.workspace]
