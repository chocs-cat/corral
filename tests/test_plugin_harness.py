"""corral's agent plugin in each harness (DEC-33): `corral plugin` reads its
state through the harness's own plugin commands. Run against stub `claude`
and `codex` executables (tests/harness_stub.py), never the real ones."""

import json

import pytest

from corral import __version__, cli, plugin
from tests.harness_stub import make

TAG = f"v{__version__}"
REPO = "chocs-cat/corral"


@pytest.fixture
def stubs(tmp_path, monkeypatch):
    return make(tmp_path, monkeypatch)


def plugin_json(capsys) -> dict:
    assert cli.main(["plugin", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["version"] == __version__
    assert out["ref"] == TAG
    return {h["name"]: h for h in out["harnesses"]}


def test_a_missing_harness_and_a_missing_plugin(stubs, capsys):
    stubs.install("codex")
    rows = plugin_json(capsys)
    assert rows["claude"]["installed"] is False
    assert rows["claude"]["plugin_installed"] is False
    assert rows["codex"]["installed"] is True
    assert rows["codex"]["plugin_installed"] is False
    assert rows["codex"]["source"] is None
    assert not rows["codex"]["current"]


def test_installed_at_corrals_tag_is_current(stubs, capsys):
    stubs.install("claude", source=REPO, ref=TAG, plugin=__version__)
    stubs.install("codex", source=REPO, ref=TAG, plugin=__version__)
    rows = plugin_json(capsys)
    claude, codex = rows["claude"], rows["codex"]
    assert claude["plugin_version"] == __version__
    assert (claude["source"], claude["ref"], claude["pinned"]) == (REPO, TAG, True)
    assert claude["current"]
    # Codex's commands don't report a ref: unknown, and current by version.
    assert (codex["source"], codex["ref"], codex["pinned"]) == (REPO, None, None)
    assert codex["current"]


@pytest.mark.parametrize("ref", [None, "v0.1.0"], ids=["unpinned", "older-tag"])
def test_an_unpinned_or_other_version_is_found_and_not_current(stubs, capsys, ref):
    stubs.install("claude", source=REPO, ref=ref, plugin="0.1.0")
    stubs.install("codex", source=REPO, ref=ref, plugin="0.1.0")
    rows = plugin_json(capsys)
    for row in rows.values():
        assert row["plugin_installed"]
        assert row["plugin_version"] == "0.1.0"
        assert row["source"] == REPO
        assert not row["current"]
    assert rows["claude"]["ref"] == ref
    assert rows["claude"]["pinned"] is False


def test_a_hand_install_at_corrals_version_but_unpinned_is_not_current(stubs):
    stubs.install("claude", source=REPO, plugin=__version__)
    st = plugin.status_of("claude")
    assert st.plugin_installed
    assert st.pinned is False
    assert not st.current


def test_a_failing_listing_is_reported_not_raised(stubs, capsys):
    stubs.install("claude", fail=("list",))
    rows = plugin_json(capsys)
    assert rows["claude"]["installed"]
    assert "exited with status 1" in rows["claude"]["error"]


def test_the_human_listing_says_what_to_run(stubs, capsys):
    stubs.install("claude", source=REPO, ref="v0.1.0", plugin="0.1.0")
    assert cli.main(["plugin"]) == 0
    out = capsys.readouterr().out
    assert "plugin 0.1.0 from chocs-cat/corral at v0.1.0" in out
    assert "codex — Codex\n  not installed" in out
    assert "corral plugin install" in out


# corral plugin install


def install_json(capsys, *args) -> tuple[int, dict]:
    code = cli.main(["plugin", "install", *args, "--json"])
    return code, {r["name"]: r for r in json.loads(capsys.readouterr().out)}


def test_install_adds_the_marketplace_at_corrals_tag(stubs, capsys):
    stubs.install("claude")
    stubs.install("codex")
    code, res = install_json(capsys)
    assert code == 0
    assert stubs.changes("claude") == [
        ["plugin", "marketplace", "add", f"{REPO}#{TAG}", "--scope", "user"],
        ["plugin", "install", "corral@corral", "--scope", "user"],
    ]
    assert stubs.changes("codex") == [
        ["plugin", "marketplace", "add", REPO, "--ref", TAG],
        ["plugin", "add", "corral@corral"],
    ]
    for r in res.values():
        assert (r["action"], r["before"], r["after"]) == ("installed", None, __version__)
    assert plugin.status_of("claude").current


def test_without_a_name_a_missing_harness_is_skipped(stubs, capsys):
    stubs.install("codex")
    code, res = install_json(capsys)
    assert code == 0
    assert res["claude"]["action"] == "skipped"
    assert res["codex"]["action"] == "installed"


def test_a_named_missing_harness_fails(stubs, capsys):
    stubs.install("codex")
    code, res = install_json(capsys, "claude")
    assert code == 1
    assert list(res) == ["claude"]
    assert res["claude"]["action"] == "not-installed"
    assert stubs.calls("codex") == []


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


def test_a_current_plugin_is_left_alone(stubs, capsys):
    stubs.install("claude", source=REPO, ref=TAG, plugin=__version__)
    stubs.install("codex", source=REPO, ref=TAG, plugin=__version__)
    code, res = install_json(capsys)
    assert code == 0
    assert {r["action"] for r in res.values()} == {"current"}
    assert stubs.changes("claude") == []
    assert stubs.changes("codex") == []


@pytest.mark.parametrize("remove_uninstalls", [False, True], ids=["kept", "uninstalled"])
@pytest.mark.parametrize("ref", [None, "v0.1.0"], ids=["unpinned", "older-tag"])
def test_an_unpinned_or_older_install_is_re_pinned(stubs, capsys, ref, remove_uninstalls):
    # Removing the marketplace keeps or uninstalls Claude Code's plugin (#139).
    stubs.install(
        "claude", source=REPO, ref=ref, plugin="0.1.0", remove_uninstalls=remove_uninstalls
    )
    stubs.install("codex", source=REPO, ref=ref, plugin="0.1.0")
    code, res = install_json(capsys)
    assert code == 0
    assert stubs.changes("claude") == [
        ["plugin", "marketplace", "remove", "corral", "--scope", "user"],
        ["plugin", "marketplace", "add", f"{REPO}#{TAG}", "--scope", "user"],
        ["plugin", "install", "corral@corral", "--scope", "user"],
        ["plugin", "update", "corral@corral", "--scope", "user"],
    ]
    assert stubs.changes("codex")[0] == ["plugin", "marketplace", "remove", "corral"]
    for r in res.values():
        assert (r["action"], r["before"], r["after"]) == ("updated", "0.1.0", __version__)
    assert stubs.state("claude")["market"] == {"source": REPO, "ref": TAG}


def test_a_hand_install_at_corrals_version_is_pinned(stubs, capsys):
    stubs.install("claude", source=REPO, plugin=__version__)
    code, res = install_json(capsys, "claude")
    assert code == 0
    assert res["claude"]["action"] == "updated"
    assert stubs.state("claude")["market"]["ref"] == TAG


def test_dry_run_changes_nothing(stubs, capsys):
    stubs.install("claude", source=REPO, ref="v0.1.0", plugin="0.1.0")
    code, res = install_json(capsys, "-n", "claude")
    assert code == 0
    assert res["claude"]["action"] == "planned"
    assert len(res["claude"]["commands"]) == 4
    assert stubs.changes("claude") == []
