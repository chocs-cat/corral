"""corral's agent plugin in each harness (DEC-33): `corral plugin` reads its
state through the harness's own plugin commands, and `corral plugin install`
installs it from corral's own folder. Run against stub `claude` and `codex`
executables (tests/harness_stub.py), never the real ones."""

import json
import re
import shutil
import threading
import time

import pytest

from corral import __version__, cli, plugin
from corral.crew import lock
from tests.harness_stub import checkout, make, own_files, run_as, text

REPO = "chocs-cat/corral"
SKILL = "skills/corral/SKILL.md"


@pytest.fixture
def stubs(tmp_path, monkeypatch):
    return make(tmp_path, monkeypatch)


@pytest.fixture
def both(stubs):
    """Both harnesses, without the plugin."""
    stubs.install("claude")
    stubs.install("codex")
    return stubs


@pytest.fixture
def folder(home):
    return home / ".local/share/corral/agent-plugin"


@pytest.fixture
def record(home):
    return home / ".local/state/corral/agent-plugin.json"


def plugin_json(capsys) -> dict:
    assert cli.main(["plugin", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["version"] == __version__
    assert out["folder"] == str(plugin.folder())
    return {h["name"]: h for h in out["harnesses"]}


def install_json(capsys, *args) -> tuple[int, dict]:
    code = cli.main(["plugin", "install", *args, "--json"])
    return code, {r["name"]: r for r in json.loads(capsys.readouterr().out)}


def installed(capsys) -> None:
    code, res = install_json(capsys)
    assert code == 0, res


# --- corral plugin ----------------------------------------------------------------


def test_a_missing_harness_and_a_missing_plugin(stubs, capsys):
    stubs.install("codex")
    rows = plugin_json(capsys)
    assert rows["claude"]["installed"] is False
    assert rows["claude"]["plugin_installed"] is False
    assert rows["codex"]["installed"] is True
    assert rows["codex"]["plugin_installed"] is False
    assert rows["codex"]["source"] is None
    assert not rows["codex"]["current"]


def test_the_json_is_what_the_skill_says(both, capsys):
    skill_dir = plugin.SHIPPED / "skills" / "corral"
    skill = "\n\n".join(
        p.read_text(encoding="utf-8")
        for p in [skill_dir / "SKILL.md", *sorted((skill_dir / "references").glob("*.md"))]
    )
    shown = re.search(r"`(\{version, folder, harnesses: \[\{.*?\}\]\})`", skill, re.S)
    result = re.search(r"one\s+`(\{name, action, commands.*?\})`\s+per\s+harness", skill, re.S)
    assert shown
    assert result
    assert cli.main(["plugin", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    keys = [*out, *out["harnesses"][0]]
    assert re.findall(r"\w+", shown[1]) == keys
    _, res = install_json(capsys)
    assert re.findall(r"\w+", result[1]) == list(res["claude"])


def test_a_github_install_is_found_and_not_current(stubs, capsys):
    for name in ("claude", "codex"):
        stubs.install(name, source=REPO, ref=f"v{__version__}", plugin=__version__)
    rows = plugin_json(capsys)
    for name in ("claude", "codex"):
        row = rows[name]
        assert (row["source"], row["local"]) == (REPO, False)
        assert (row["plugin_version"], row["current"]) == (__version__, False)


def test_a_failing_listing_is_reported_not_raised(stubs, capsys):
    stubs.install("claude", fail=("list",))
    rows = plugin_json(capsys)
    assert rows["claude"]["installed"]
    assert "exited with status 1" in rows["claude"]["error"]


def test_the_human_listing_says_what_to_run(stubs, capsys):
    stubs.install("claude", source=REPO, ref="v0.1.0", plugin="0.1.0")
    assert cli.main(["plugin"]) == 0
    out = capsys.readouterr().out
    assert "plugin 0.1.0 from chocs-cat/corral" in out
    assert "codex — Codex\n  not installed" in out
    assert "corral plugin install" in out


def test_a_missing_folder_is_said_and_only_install_mends_it(both, capsys, folder, record):
    installed(capsys)
    shutil.rmtree(folder)
    before = record.read_text()
    rows = plugin_json(capsys)
    assert not rows["claude"]["current"]
    assert "corral plugin install" in rows["codex"]["error"]
    assert cli.main(["plugin"]) == 0
    out = capsys.readouterr().out
    assert "agent-plugin, is missing" in out
    assert "`corral plugin install`" in out
    code, res = install_json(capsys, "--dry-run")
    assert (code, res["codex"]["action"]) == (0, "planned")
    assert (folder.exists(), record.read_text()) == (False, before)

    installed(capsys)
    rows = plugin_json(capsys)
    assert all(rows[n]["current"] for n in ("claude", "codex"))


# --- corral plugin install ----------------------------------------------------------


def test_a_fresh_install_comes_from_corrals_folder(both, capsys, folder):
    code, res = install_json(capsys)
    assert code == 0
    assert both.changes("claude") == [
        ["plugin", "marketplace", "add", str(folder), "--scope", "user"],
        ["plugin", "install", "corral@corral", "--scope", "user"],
    ]
    assert both.changes("codex") == [
        ["plugin", "marketplace", "add", str(folder)],
        ["plugin", "add", "corral@corral"],
    ]
    for name in ("claude", "codex"):
        r = res[name]
        assert (r["action"], r["before"], r["after"]) == ("installed", None, __version__)
    assert res["agy"]["action"] == "skipped"
    rows = plugin_json(capsys)
    for name in ("claude", "codex"):
        row = rows[name]
        assert (row["source"], row["local"], row["current"]) == (str(folder), True, True)
        assert both.reads(name) == text(plugin.SHIPPED)


def test_without_a_name_a_missing_harness_is_skipped(stubs, capsys):
    stubs.install("codex")
    code, res = install_json(capsys)
    assert code == 0
    assert res["claude"]["action"] == "skipped"
    assert res["codex"]["action"] == "installed"


def test_a_named_missing_harness_fails_and_writes_nothing(stubs, capsys, folder, record):
    stubs.install("codex")
    code, res = install_json(capsys, "claude")
    assert code == 1
    assert list(res) == ["claude"]
    assert res["claude"]["action"] == "not-installed"
    assert stubs.calls("codex") == []
    assert not folder.exists()
    assert not record.exists()


def test_an_unknown_name_is_a_usage_error(stubs, capsys):
    code, res = install_json(capsys, "gemini")
    assert code == 2
    assert res["gemini"]["action"] == "unknown"


def test_a_failed_install_exits_1_with_the_other_done(stubs, capsys):
    stubs.install("claude", fail=("install",))
    stubs.install("codex")
    code, res = install_json(capsys)
    assert code == 1
    assert res["claude"]["action"] == "failed"
    assert "exited with status 1" in res["claude"]["error"]
    assert res["codex"]["action"] == "installed"
    assert plugin.status_of("codex").current


def test_a_current_plugin_is_left_alone(both, capsys):
    installed(capsys)
    before = both.changes("claude"), both.changes("codex")
    code, res = install_json(capsys)
    assert code == 0
    assert {res[n]["action"] for n in ("claude", "codex")} == {"current"}
    assert (both.changes("claude"), both.changes("codex")) == before


@pytest.mark.parametrize("version", ["0.1.0", __version__], ids=["older", "same-version"])
@pytest.mark.parametrize("where", ["github", "checkout"])
def test_another_source_is_replaced(stubs, capsys, tmp_path, folder, where, version):
    source = REPO if where == "github" else str(checkout(tmp_path))
    if where == "checkout":
        manifest = tmp_path / "checkout/.claude-plugin/plugin.json"
        manifest.write_text(manifest.read_text().replace(__version__, version))
    for name in ("claude", "codex"):
        stubs.install(name, source=source, ref=None, plugin=version)
    code, res = install_json(capsys)
    assert code == 0
    # Claude Code's marketplace is never removed, nor the plugin installed again (#142).
    assert [c[1:3] for c in stubs.changes("claude")] == [
        ["marketplace", "add"],
        ["update", "corral@corral"],
    ]
    assert [c[1:3] for c in stubs.changes("codex")] == [
        ["marketplace", "remove"],
        ["marketplace", "add"],
        ["add", "corral@corral"],
    ]
    for name in ("claude", "codex"):
        r = res[name]
        assert (r["action"], r["before"], r["after"]) == ("updated", version, __version__)
        assert stubs.state(name)["market"]["source"] == str(folder)
        assert stubs.reads(name) == text(plugin.SHIPPED)


def test_a_marketplace_codex_cant_load_is_replaced(stubs, capsys, tmp_path, folder):
    gone = checkout(tmp_path)
    stubs.install("codex", source=str(gone), plugin="0.1.0")
    shutil.rmtree(gone)
    row = plugin_json(capsys)["codex"]
    assert str(gone) in row["error"]
    assert "corral plugin install codex" in row["error"]
    code, res = install_json(capsys, "codex", "--dry-run")
    assert (code, res["codex"]["action"], stubs.changes("codex")) == (0, "planned", [])

    # Stopped after the removal, it is finished by a second run.
    stubs.set("codex", fail=["add"])
    assert install_json(capsys, "codex")[0] == 1
    stubs.set("codex", fail=[])
    code, res = install_json(capsys, "codex")
    assert (code, res["codex"]["after"]) == (0, __version__)
    assert [c[1:3] for c in stubs.changes("codex")] == [
        ["marketplace", "remove"],
        ["marketplace", "add"],
        ["marketplace", "add"],
        ["add", "corral@corral"],
    ]
    assert stubs.state("codex")["market"]["source"] == str(folder)
    assert plugin_json(capsys)["codex"]["current"]


def test_a_disabled_plugin_stays_so_in_claude_code_only(stubs, capsys):
    for name in ("claude", "codex"):
        stubs.install(name, source=REPO, ref="v0.1.0", plugin="0.1.0", enabled=False)
    code, res = install_json(capsys)
    assert code == 0
    assert "still disabled" in res["claude"]["note"]
    assert "turns it on" in res["codex"]["note"]
    rows = plugin_json(capsys)
    assert (rows["claude"]["enabled"], rows["claude"]["current"]) == (False, True)
    assert (rows["codex"]["enabled"], rows["codex"]["current"]) == (True, True)


def test_changed_files_at_the_same_version_reach_both(both, capsys, tmp_path, monkeypatch):
    mine = own_files(tmp_path, monkeypatch)
    installed(capsys)
    (mine / SKILL).write_text("new text")
    (mine / "skills/orchestrator/agents/openai.yaml").unlink()
    assert not any(r["current"] for r in plugin_json(capsys).values())
    code, res = install_json(capsys)
    assert code == 0
    assert {res[n]["action"] for n in ("claude", "codex")} == {"updated"}
    for name in ("claude", "codex"):
        assert both.reads(name) == text(mine)
        assert both.reads(name)[SKILL] == "new text"
    assert not (plugin.folder() / "skills/orchestrator/agents").exists()
    rows = plugin_json(capsys)
    assert all(rows[n]["current"] for n in ("claude", "codex"))


@pytest.mark.parametrize("step", ["remove", "add", "install"])
def test_a_failed_step_is_finished_by_a_second_run(stubs, capsys, step):
    # At corral's own version, so only the record tells that Codex's copy is old.
    stubs.install("codex", source=REPO, plugin=__version__, fail=(step,))
    code, res = install_json(capsys, "codex")
    assert (code, res["codex"]["action"]) == (1, "failed")
    assert f"{step} failed" in res["codex"]["error"]
    assert not plugin_json(capsys)["codex"]["current"]
    stubs.set("codex", fail=[])
    code, res = install_json(capsys, "codex")
    assert code == 0
    assert plugin_json(capsys)["codex"]["current"]
    assert stubs.reads("codex") == text(plugin.SHIPPED)


def test_a_folder_only_halfway_written_is_finished(both, capsys, tmp_path, monkeypatch, folder):
    mine = own_files(tmp_path, monkeypatch)
    installed(capsys)
    old = text(folder)
    for name in old:
        (mine / name).write_text((mine / name).read_text() + "\n")
    real, left = plugin._write, [2]

    def full_disk(*args):
        if not left[0]:
            raise OSError("disk full")
        left[0] -= 1
        real(*args)

    with monkeypatch.context() as m:
        m.setattr(plugin, "_write", full_disk)
        code, res = install_json(capsys)
    assert (code, res["claude"]["action"]) == (1, "failed")
    assert "disk full" in res["claude"]["error"]
    has = text(folder)
    assert has.keys() == old.keys()  # nothing missing, and every file whole
    assert all(has[n] in (old[n], old[n] + "\n") for n in old)
    assert not any(r["current"] for r in plugin_json(capsys).values())
    installed(capsys)
    assert text(folder) == text(mine)


def test_a_link_in_place_of_the_folder_isnt_written_through(both, capsys, tmp_path, folder):
    other = checkout(tmp_path)
    (other / SKILL).write_text("theirs")
    folder.parent.mkdir(parents=True)
    folder.symlink_to(other)
    installed(capsys)
    assert (other / SKILL).read_text() == "theirs"
    assert text(folder) == text(plugin.SHIPPED)


@pytest.mark.parametrize("source", [None, REPO], ids=["fresh", "from-github"])
def test_dry_run_changes_nothing(stubs, capsys, home, source):
    for name in ("claude", "codex"):
        stubs.install(name, source=source, plugin=source and "0.1.0")
    code, res = install_json(capsys, "-n")
    assert code == 0
    assert {res[n]["action"] for n in ("claude", "codex")} == {"planned"}
    assert [len(res[n]["commands"]) for n in ("claude", "codex")] == [2, 3 if source else 2]
    assert stubs.changes("claude") == stubs.changes("codex") == []
    assert list(home.iterdir()) == []


def test_install_hands_the_plugin_to_the_corral_it_runs_from(
    both, capsys, tmp_path, monkeypatch, record
):
    first = run_as(tmp_path, monkeypatch, "first")
    installed(capsys)
    assert json.loads(record.read_text())["keeper"] == [str(first)]
    second = run_as(tmp_path, monkeypatch, "second")
    installed(capsys)
    assert json.loads(record.read_text())["keeper"] == [str(second)]


def test_a_second_corral_waits_for_its_turn(both, capsys, record, folder):
    held = lock(record.with_suffix(".lock"))
    done: list[int] = []
    other = threading.Thread(target=lambda: done.append(cli.main(["plugin", "install"])))
    other.start()
    deadline = time.monotonic() + 10
    while not capsys.readouterr().out and time.monotonic() < deadline:
        time.sleep(0.01)  # it has started
    assert not folder.exists()
    assert both.changes("claude") == []
    held.close()
    other.join(30)
    assert done == [0]
    assert plugin.status_of("claude").current


def test_a_corral_whose_files_are_gone_changes_nothing(both, capsys, monkeypatch, tmp_path, folder):
    installed(capsys)
    before = text(folder), both.changes("codex")
    monkeypatch.setattr(plugin, "SHIPPED", tmp_path / "deleted")
    code, res = install_json(capsys)
    assert (code, res["codex"]["action"]) == (1, "failed")
    assert (text(folder), both.changes("codex")) == before


# --- Antigravity CLI (agy) -------------------------------------------------------


def test_agy_fresh_install_and_json_shape(stubs, capsys, folder):
    stubs.install("agy")
    row = plugin_json(capsys)["agy"]
    assert (row["installed"], row["plugin_installed"], row["source"], row["local"]) == (
        True,
        False,
        None,
        False,
    )
    code, res = install_json(capsys, "agy", "--dry-run")
    assert (code, res["agy"]["action"]) == (0, "planned")
    assert res["agy"]["commands"] == [["agy", "plugin", "install", str(folder)]]
    assert stubs.changes("agy") == []

    code, res = install_json(capsys, "agy")
    assert code == 0
    assert (res["agy"]["action"], res["agy"]["before"], res["agy"]["after"]) == (
        "installed",
        None,
        __version__,
    )
    assert stubs.changes("agy") == [["plugin", "install", str(folder)]]
    row = plugin_json(capsys)["agy"]
    assert (row["plugin_installed"], row["plugin_version"], row["enabled"]) == (
        True,
        __version__,
        True,
    )
    assert (row["source"], row["local"], row["current"]) == (str(folder), True, True)
    assert stubs.reads("agy") == text(plugin.SHIPPED)


@pytest.mark.parametrize("enabled", [True, False], ids=["enabled", "disabled"])
def test_agy_refresh_on_changed_files_at_same_version(
    stubs, capsys, tmp_path, monkeypatch, enabled
):
    mine = own_files(tmp_path, monkeypatch)
    stubs.install("agy")
    assert install_json(capsys, "agy")[0] == 0
    if not enabled:
        stubs.disable("agy")
    (mine / SKILL).write_text("new text")
    (mine / "skills/orchestrator/agents/openai.yaml").unlink()
    row = plugin_json(capsys)["agy"]
    assert (row["current"], row["enabled"], row["local"]) == (False, enabled, True)

    code, res = install_json(capsys, "agy")
    assert code == 0
    assert res["agy"]["action"] == "updated"
    assert ("still disabled" in res["agy"]["note"]) is (not enabled)
    assert stubs.reads("agy") == text(mine)
    assert "skills/orchestrator/agents/openai.yaml" not in stubs.reads("agy")
    row = plugin_json(capsys)["agy"]
    assert (row["current"], row["enabled"]) == (True, enabled)


@pytest.mark.parametrize("enabled", [True, False], ids=["enabled", "disabled"])
@pytest.mark.parametrize("explicit_name", [True, False], ids=["named", "all"])
def test_agy_install_replaces_live_symlink_without_touching_target(
    stubs, capsys, tmp_path, folder, enabled, explicit_name
):
    target = checkout(tmp_path)
    (target / SKILL).write_text("from checkout")
    before_target = text(target)
    stubs.install("agy")
    stubs.agy_dir.parent.mkdir(parents=True, exist_ok=True)
    stubs.agy_dir.symlink_to(target)
    if not enabled:
        stubs.set("agy", plugin={"version": __version__, "enabled": False, "source": None})

    row = plugin_json(capsys)["agy"]
    assert (row["plugin_installed"], row["source"], row["local"], row["current"]) == (
        True,
        str(target),
        True,
        False,
    )
    expected_cmds = [
        ["rm", str(stubs.agy_dir)],
        ["agy", "plugin", "install", str(folder)],
    ]
    args = ("agy",) if explicit_name else ()
    code, res = install_json(capsys, *args, "--dry-run")
    assert (code, res["agy"]["action"], res["agy"]["commands"]) == (0, "planned", expected_cmds)

    code, res = install_json(capsys, *args)
    assert code == 0
    assert res["agy"]["action"] == "updated"
    assert not stubs.agy_dir.is_symlink()
    assert text(target) == before_target  # target untouched
    assert stubs.reads("agy") == text(plugin.SHIPPED)
    row = plugin_json(capsys)["agy"]
    assert (row["current"], row["enabled"], row["source"], row["local"]) == (
        True,
        enabled,
        str(folder),
        True,
    )


@pytest.mark.parametrize("enabled", [True, False], ids=["enabled", "disabled"])
def test_agy_install_replaces_dangling_symlink(stubs, capsys, tmp_path, folder, enabled):
    gone = tmp_path / "gone-checkout"
    stubs.install("agy")
    stubs.agy_dir.parent.mkdir(parents=True, exist_ok=True)
    stubs.agy_dir.symlink_to(gone)
    if not enabled:
        stubs.set("agy", plugin={"version": __version__, "enabled": False, "source": None})

    row = plugin_json(capsys)["agy"]
    assert (row["plugin_installed"], row["source"], row["local"], row["current"]) == (
        False,
        str(gone),
        True,
        False,
    )
    assert cli.main(["plugin"]) == 0
    assert f"dangling symlink to {gone}" in capsys.readouterr().out

    code, res = install_json(capsys, "agy", "--dry-run")
    assert (code, res["agy"]["commands"]) == (
        0,
        [["rm", str(stubs.agy_dir)], ["agy", "plugin", "install", str(folder)]],
    )
    code, res = install_json(capsys, "agy")
    assert (code, res["agy"]["action"]) == (0, "installed")
    assert not stubs.agy_dir.is_symlink()
    row = plugin_json(capsys)["agy"]
    assert (row["current"], row["enabled"]) == (True, enabled)


@pytest.mark.parametrize("kind", ["live", "dangling"])
def test_agy_disabled_symlink_stays_disabled_when_install_fails_first(
    stubs, capsys, tmp_path, kind
):
    target = checkout(tmp_path) if kind == "live" else tmp_path / "gone-checkout"
    before_target = text(target) if kind == "live" else None
    stubs.install("agy")
    stubs.agy_dir.parent.mkdir(parents=True, exist_ok=True)
    stubs.agy_dir.symlink_to(target)
    stubs.set("agy", plugin={"version": __version__, "enabled": False, "source": None})
    stubs.set("agy", fail=["install"])

    code, res = install_json(capsys, "agy")
    assert (code, res["agy"]["action"]) == (1, "failed")
    assert not stubs.agy_dir.is_symlink()

    stubs.set("agy", fail=[])
    code, res = install_json(capsys, "agy")
    assert code == 0
    row = plugin_json(capsys)["agy"]
    assert (row["current"], row["enabled"]) == (True, False)
    if before_target is not None:
        assert text(target) == before_target


@pytest.mark.parametrize(
    ("source", "expected_source"),
    [("third-party-market", "third-party-market"), ("antigravity", None), (None, None)],
    ids=["marketplace", "checkout-copy", "hand-copy"],
)
def test_agy_install_replaces_non_corral_copy_and_marketplace(
    stubs, capsys, folder, source, expected_source
):
    stubs.install("agy", source=source, plugin="0.1.0", enabled=False)
    row = plugin_json(capsys)["agy"]
    assert (row["source"], row["local"], row["current"], row["enabled"]) == (
        expected_source,
        False,
        False,
        False,
    )
    code, res = install_json(capsys, "agy")
    assert code == 0
    assert (res["agy"]["action"], res["agy"]["before"], res["agy"]["after"]) == (
        "updated",
        "0.1.0",
        __version__,
    )
    assert "still disabled" in res["agy"]["note"]
    row = plugin_json(capsys)["agy"]
    assert (row["source"], row["local"], row["current"], row["enabled"]) == (
        str(folder),
        True,
        True,
        False,
    )
    assert stubs.reads("agy") == text(plugin.SHIPPED)
