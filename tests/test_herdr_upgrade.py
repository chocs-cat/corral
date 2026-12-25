"""What a newer corral does to its connection to herdr (DEC-42): a layout an
earlier one added or the user placed, the plugin's file, and what a look finds.
The real wrapper with a stub `herdr`, on temporary files."""

import os
import sys
from pathlib import Path

import pytest

from corral import cli, ops, sidebar
from corral import herdr_config as hc
from corral.herdr import Herdr
from tests.conftest import REAL_LOOK
from tests.herdr_stub import StubHerdr, change, newer, tree

MINE = b"# mine\n[ui]\nmouse = true # yes\n"
PARTS = ["agents", "spaces", "tab_bar"]
TITLES = ["agents list", "spaces list", "tab bar"]


@pytest.fixture
def stub(tmp_path, monkeypatch) -> StubHerdr:
    s = StubHerdr(tmp_path)
    monkeypatch.setenv("PATH", f"{s.bin}{os.pathsep}/usr/bin:/bin")
    return s


@pytest.fixture
def conf(tmp_path, monkeypatch) -> Path:
    f = tmp_path / "conf" / "herdr.toml"
    f.parent.mkdir()
    f.write_bytes(MINE)
    monkeypatch.setenv("HERDR_CONFIG_PATH", str(f))
    return f


@pytest.fixture
def settings(tmp_path, monkeypatch) -> Path:
    f = tmp_path / "corral.toml"
    monkeypatch.setenv("CORRAL_CONFIG", str(f))
    return f


@pytest.fixture
def install(stub, conf, settings, capsys):
    return lambda *argv: change(capsys, cli.main, "install", *argv)


@pytest.fixture
def remove(capsys):
    return lambda: change(capsys, cli.main, "remove", "--yes")


@pytest.fixture
def upgrade(monkeypatch):
    """upgrade(*names, printed=True): this corral's layout differs in those parts,
    and it knows the old ones as printed by an earlier release, or doesn't."""

    def _upgrade(*names: str, printed: bool = False) -> None:
        old = {p.name: (p.toml,) for p in sidebar.layout()}
        parts = newer(*names)
        monkeypatch.setattr(sidebar, "layout", lambda: parts)
        if printed:
            monkeypatch.setattr(sidebar, "EARLIER", {n: old[n] for n in names})

    return _upgrade


@pytest.fixture
def look(stub, conf, settings, home, tmp_path):
    """A look, which must leave every file as it was."""

    def _look() -> ops.HerdrLook:
        def files() -> dict:
            said = {f: x for f, x in tree(tmp_path).items() if not f.endswith("/log")}
            return {f: x for f, x in said.items() if not f.startswith(str(stub.bin))}

        before = files()
        found = REAL_LOOK(Herdr(), settings)
        assert files() == before
        return found

    return _look


def actions(out: dict) -> dict[str, str]:
    return {p["name"]: p["action"] for p in out["parts"]}


def states(capsys) -> dict[str, str]:
    capsys.readouterr()
    code, out = change(capsys, lambda argv: cli.main(argv))
    assert code == 0
    return {p["name"]: p["state"] for p in out["parts"]}


# --- an older layout -----------------------------------------------------------------


@pytest.mark.parametrize("names", [["agents"], ["spaces"], ["tab_bar"], PARTS])
def test_install_replaces_what_an_earlier_corral_added(
    install, remove, conf, upgrade, capsys, names
):
    install("--yes")
    old = conf.read_bytes()
    upgrade(*names)
    want = {p: "outdated" if p in names else "current" for p in PARTS}
    assert states(capsys) == want
    code, out = install("--yes")
    assert (code, out["action"], out["plugin"]) == (0, "installed", "current")
    assert actions(out) == {p: "updated" if p in names else "current" for p in PARTS}
    assert Path(out["backup"]).read_bytes() == old
    assert "\n-" in out["diff"]
    assert set(states(capsys).values()) == {"current"}
    assert install()[1]["action"] == "current"
    assert remove()[1]["action"] == "removed"
    assert (conf.read_bytes(), hc.load(conf)) == (MINE, None)


def test_a_file_corral_made_still_goes_with_remove(install, remove, conf, upgrade):
    conf.unlink()
    install("--yes")
    upgrade(*PARTS)
    assert install("--yes")[1]["action"] == "installed"
    remove()
    assert not conf.exists()


def test_an_edited_part_stays_and_the_others_are_updated(install, conf, upgrade, capsys):
    install("--yes")
    conf.write_bytes(conf.read_bytes().replace(b'"branch", ', b""))
    upgrade(*PARTS)
    code, out = install("--yes")
    assert (code, actions(out)) == (
        0, {"agents": "updated", "spaces": "customized", "tab_bar": "updated"},
    )  # fmt: skip
    assert b'  ["git_status"],' in conf.read_bytes()


def test_a_part_reworded_since_is_left_alone(install, conf, upgrade, capsys):
    install("--yes")
    conf.write_bytes(conf.read_bytes().replace(b"row_gap = 1", b"row_gap  = 1", 1))
    upgrade("agents")
    before = conf.read_bytes()
    code, out = install("--yes")
    assert (code, out["action"], actions(out)["agents"]) == (0, "current", "outdated")
    assert conf.read_bytes() == before
    assert cli.main(["herdr", "install"]) == 0
    text = capsys.readouterr().out
    assert "agents list: left alone" in text
    assert "corral herdr print" in text


def test_a_layout_placed_by_hand_is_left_alone(install, conf, upgrade, capsys, monkeypatch):
    earlier = {p.name: (p.toml,) for p in sidebar.layout()}
    conf.write_bytes(hc.add(MINE, sidebar.layout())[0])
    install("--yes")
    upgrade(*PARTS)
    assert set(states(capsys).values()) == {"customized"}
    monkeypatch.setattr(sidebar, "EARLIER", earlier)  # an earlier release printed it
    before = conf.read_bytes()
    assert set(states(capsys).values()) == {"outdated"}
    code, out = install("--yes")
    assert (code, out["action"], set(actions(out).values())) == (0, "current", {"outdated"})
    assert conf.read_bytes() == before


@pytest.mark.parametrize("told", [{"refuse": ""}, {"reload": "corral_", "server": "0.9.5"}])
def test_a_failure_leaves_the_old_text_and_its_record(install, remove, stub, conf, upgrade, told):
    install("--yes")
    before, record = tree(conf.parent), hc.load(conf)
    assert record
    upgrade(*PARTS)
    for name, text in told.items():
        stub.set(name, text)
    code, out = install("--yes")
    assert (code, out["action"]) == (1, "failed")
    assert (tree(conf.parent), hc.load(conf)) == (before, record)
    for name in told:
        stub.unset(name)
    remove()
    assert conf.read_bytes() == MINE


@pytest.mark.parametrize("step", ["back_up", "replace", "save"])
def test_a_write_that_fails_leaves_them_too(install, conf, upgrade, monkeypatch, step):
    install("--yes")
    before, record = tree(conf.parent), hc.load(conf)
    upgrade(*PARTS)

    def fail(*_) -> None:
        raise hc.EditError("disk full")

    monkeypatch.setattr(hc, step, fail)
    code, out = install("--yes")
    assert (code, out["action"]) == (1, "failed")
    assert "disk full" in out["error"]
    assert (tree(conf.parent), hc.load(conf)) == (before, record)


def test_two_at_once_update_it_once(install, remove, stub, conf, settings, upgrade):
    install("--yes")
    upgrade(*PARTS)

    def other_first() -> bool:
        res = ops.herdr_install(Herdr(), settings, confirm=lambda: True, update=True)
        return res.action == "installed"

    res = ops.herdr_install(Herdr(), settings, confirm=other_first, update=True)
    assert (res.action, res.error) == ("current", "")
    remove()
    assert (conf.read_bytes(), hc.load(conf)) == (MINE, None)


def test_a_failed_offer_changes_nothing_after_the_yes(stub, conf, settings, home):
    """herdr checks the result only then."""
    stub.set("refuse")
    before = tree(conf.parent)
    asked = []

    def yes() -> bool:
        asked.append(stub.said("checked"))
        return True

    res = ops.herdr_install(Herdr(), settings, confirm=yes, offered=True)
    assert (res.action, asked) == ("failed", [[]])
    assert "herdr wouldn't accept" in res.error
    assert (tree(conf.parent), stub.root, hc.load(conf)) == (before, "", None)
    assert not (home / ".local/share").exists()


# --- a look, and the plugin's file ------------------------------------------------------


def manifest(home: Path) -> Path:
    return home / ".local/share/corral/herdr-plugin/herdr-plugin.toml"


NOTHING = ops.HerdrLook()


def test_a_look_offers_only_without_the_plugin(stub, look, install):
    assert look() == ops.HerdrLook(offer=True)
    install("--yes")
    assert look() == NOTHING
    stub.set("enabled", "false")
    assert look() == NOTHING
    stub.set("enabled", "true")
    stub.set("root", "/elsewhere")
    assert look() == NOTHING


def test_a_look_finds_nothing_without_a_herdr_for_it(stub, look, monkeypatch, tmp_path):
    stub.set("version", "0.9.4")
    assert look() == NOTHING
    stub.set("version", "0.9.5")
    stub.set("server", "0.9.4")
    assert look() == NOTHING
    stub.unset("server")
    monkeypatch.setenv("PATH", str(tmp_path))
    assert look() == NOTHING


def test_what_a_look_cant_read_is_an_error(stub, look, install, conf):
    stub.set("list-fails")
    assert "unrecognized" in look().error
    stub.unset("list-fails")
    install("--yes")
    conf.write_bytes(b"[ui")
    assert str(conf) in look().error


def test_a_look_asks_about_corrals_layout_and_tells_of_the_users(
    look, install, conf, upgrade, monkeypatch
):
    install("--yes")
    conf.write_bytes(conf.read_bytes().replace(b"row_gap = 1", b"row_gap  = 1", 1))
    upgrade("agents", "spaces")
    assert look() == ops.HerdrLook(update=True, outdated=["agents list"])
    conf.write_bytes(MINE)
    assert look() == NOTHING  # the user took all of it out


def test_a_part_the_user_took_out_isnt_put_back_by_an_update(
    look, install, conf, settings, upgrade
):
    install("--yes")
    whole = hc.load(conf)
    assert whole
    # Take the spaces list out as its user would.
    text = whole.parts[1].text.encode()
    assert text in conf.read_bytes()
    conf.write_bytes(conf.read_bytes().replace(text, b""))
    assert look() == NOTHING
    upgrade("agents")
    assert look() == ops.HerdrLook(update=True)
    res = ops.herdr_install(Herdr(), settings, confirm=lambda: True, update=True)
    assert {p.name: p.action for p in res.parts} == {"agents": "updated", "tab_bar": "current"}
    assert b"sidebar.spaces" not in conf.read_bytes()
    assert look() == NOTHING
    assert actions(install("--yes")[1])["spaces"] == "added"  # asked for by name


def test_a_part_that_is_new_in_this_corral_is_asked_about(look, install, conf, monkeypatch):
    whole = sidebar.layout()
    monkeypatch.setattr(sidebar, "layout", lambda: whole[:2])
    install("--yes")
    monkeypatch.setattr(sidebar, "layout", lambda: whole)
    assert look() == ops.HerdrLook(update=True)
    conf.write_bytes(MINE + b'tab_bar_right = [{ type = "zoom" }]\n')
    assert look() == NOTHING


def test_a_layout_placed_by_hand_is_told_about(look, install, conf, upgrade):
    install("--yes", "--plugin-only")
    assert look() == NOTHING  # nothing is placed yet, which is the user's choice
    conf.write_bytes(hc.add(MINE, sidebar.layout())[0])
    upgrade(*PARTS, printed=True)
    assert look() == ops.HerdrLook(outdated=TITLES)


def test_an_older_plugin_file_is_refreshed_without_a_word_to_herdr(
    look, install, stub, home, settings
):
    install("--yes")
    file, now = manifest(home), manifest(home).read_text()
    file.write_text(now.replace("tab.renamed", "tab.other"))
    assert look() == ops.HerdrLook(refresh=True)
    before = len(stub.said())
    assert ops.herdr_refresh(Herdr(), settings)
    assert file.read_text() == now
    assert set(stub.said()[before:]) == {"plugin list --json"}
    assert look() == NOTHING
    assert not ops.herdr_refresh(Herdr(), settings)
    file.unlink()
    assert look() == ops.HerdrLook(refresh=True)


@pytest.mark.parametrize("which", ["corral", "config", "state"])
def test_another_corrals_plugin_is_left_alone(
    look, install, stub, conf, home, settings, tmp_path, monkeypatch, upgrade, which
):
    other = tmp_path / "bin" / "corral"
    other.parent.mkdir()
    other.write_text("")
    install("--yes")
    file = manifest(home)
    text = file.read_text()
    runs = sidebar.read_manifest(text)
    assert runs
    was = {
        "corral": runs.corral,
        "config": [runs.config_file],
        "state": [f"XDG_STATE_HOME={runs.state_home}"],
    }[which]
    now = {
        "corral": [str(other)],
        "config": [str(tmp_path / "their.toml")],
        "state": [f"XDG_STATE_HOME={tmp_path}/theirs"],
    }[which]
    quoted = [", ".join(f'"{x}"' for x in xs) for xs in (was, now)]
    theirs = text.replace(quoted[0], quoted[1])
    assert theirs != text
    file.write_text(theirs)
    upgrade("agents")
    assert look() == NOTHING
    assert not ops.herdr_refresh(Herdr(), settings)
    assert file.read_text() == theirs
    if which == "corral":  # until that one is gone
        other.unlink()
        assert look() == ops.HerdrLook(refresh=True, update=True)


def test_a_plugin_file_with_the_interpreter_is_brought_up_to_date(
    look, install, home, settings, tmp_path, monkeypatch
):
    """As corral up to 0.20.0 wrote it when started as `python -m corral`,
    which could run a `corral` folder where herdr was started."""
    install("--yes")
    file, now = manifest(home), manifest(home).read_text()
    runs = sidebar.read_manifest(now)
    assert runs
    file.write_text(
        sidebar.manifest([sys.executable, "-m", "corral"], Path(runs.state_home), settings)
    )
    assert look() == ops.HerdrLook(refresh=True)
    assert ops.herdr_refresh(Herdr(), settings)
    assert file.read_text() == now


def test_another_name_of_the_same_command_is_current(look, install, tmp_path, monkeypatch):
    """Or two names in use would keep rewriting the file."""
    exe, link = tmp_path / "tool" / "corral", tmp_path / "on-path" / "corral"
    for path in (exe, link):
        path.parent.mkdir()
    exe.write_text("")
    link.symlink_to(exe)
    monkeypatch.setattr(sys, "argv", [str(link)])
    install("--yes")
    monkeypatch.setattr(sys, "argv", [str(exe)])
    assert look() == NOTHING


def test_a_plugin_file_that_says_something_else_is_left_alone(look, install, home):
    install("--yes")
    manifest(home).write_text('id = "chocs-cat.corral"\n')
    assert look() == NOTHING


def test_a_disabled_plugin_stays_disabled(install, stub, home, settings):
    install("--yes")
    manifest(home).write_text(manifest(home).read_text() + "# old\n")
    stub.set("enabled", "false")
    assert not ops.herdr_refresh(Herdr(), settings)
    assert stub.said("enabled") == ["false"]
