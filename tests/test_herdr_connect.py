"""`corral herdr install` and `remove` (DEC-42): the files and the plugin with
the real wrapper and a stub `herdr`, what herdr shows with FakeHerdr, all on
temporary files."""

import io
import os
import sys
import threading
from pathlib import Path

import pytest

from corral import cli, crew, ops, sidebar
from corral import herdr_config as hc
from corral.herdr import Herdr
from tests.crew_helpers import hire, session
from tests.herdr_stub import StubHerdr, change, tree

MINE = b"# mine\n[ui]\nmouse = true # yes\n"
PARTS = ["agents", "spaces", "tab_bar"]


@pytest.fixture
def stub(tmp_path, monkeypatch) -> StubHerdr:
    s = StubHerdr(tmp_path)
    monkeypatch.setenv("PATH", f"{s.bin}{os.pathsep}/usr/bin:/bin")
    return s


@pytest.fixture
def conf(tmp_path, monkeypatch) -> Path:
    """herdr's config, named explicitly: a temporary file."""
    f = tmp_path / "conf" / "herdr.toml"
    f.parent.mkdir()
    f.write_bytes(MINE)
    f.chmod(0o640)
    monkeypatch.setenv("HERDR_CONFIG_PATH", str(f))
    return f


@pytest.fixture
def install(stub, conf, capsys):
    return lambda *argv: change(capsys, cli.main, "install", *argv)


@pytest.fixture
def everything(conf, home):
    """All that a refused install may not touch: the config, its folder, and
    the scratch home, where corral's plugin and record would go."""
    return lambda: tree(conf.parent, home)


@pytest.fixture
def terminal(monkeypatch):
    """terminal(answer, before) answers the question, after calling `before`."""

    def _terminal(answer: str, before=lambda: None) -> None:
        class Tty(io.StringIO):
            def readline(self, *_) -> str:
                before()
                return answer

        monkeypatch.setattr(cli, "_on_terminal", lambda: True)
        monkeypatch.setattr(sys, "stdin", Tty())

    return _terminal


def test_install_links_the_plugin_and_adds_the_layout(install, stub, conf, home):
    code, out = install("--yes")
    assert (code, out["action"], out["plugin"], out["error"]) == (0, "installed", "linked", "")
    assert out["parts"] == [{"name": n, "action": "added"} for n in PARTS]
    assert conf.read_bytes() == hc.add(MINE, sidebar.layout())[0]
    assert out["config"] == str(conf)
    assert "+[ui.sidebar.agents]\n" in out["diff"]
    assert not [x for x in out["diff"].splitlines()[2:] if x.startswith("-")]
    assert conf.stat().st_mode & 0o777 == 0o640

    backup = Path(out["backup"])
    assert backup.parent == conf.parent
    assert backup.name.startswith("herdr.toml.bak-corral-")
    assert (backup.read_bytes(), backup.stat().st_mode & 0o777) == (MINE, 0o640)
    assert sorted(conf.parent.iterdir()) == sorted([conf, backup])  # the checked copy is gone
    # It was beside the config, with its permissions.
    assert [Path(p).parent for p in stub.said("checked")] == [conf.parent]
    assert stub.said("modes") == ["-rw-r-----"]
    assert stub.root == str(home / ".local/share/corral/herdr-plugin")

    before = tree(conf.parent, home)
    code, out = install()  # nothing to do needs no --yes
    assert (code, out["action"], out["plugin"], out["diff"]) == (0, "current", "current", "")
    assert [p["action"] for p in out["parts"]] == ["current"] * 3
    assert tree(conf.parent, home) == before


def test_it_shows_the_change_and_asks(stub, conf, everything, terminal, capsys):
    before = everything()
    for answer in ("n\n", "\n", ""):
        terminal(answer)
        assert cli.main(["herdr", "install"]) == 1
        said = capsys.readouterr()
        assert "+[ui.sidebar.spaces]" in said.out
        assert "herdr plugin: link" in said.out
        assert "[y/N]" in said.err
        assert (everything(), stub.root) == (before, "")
    terminal("y\n")
    assert cli.main(["herdr", "install"]) == 0
    assert b"[ui.sidebar.spaces]" in conf.read_bytes()


@pytest.mark.parametrize(
    ("argv", "action", "code"),
    [(("--dry-run",), "planned", 0), (("--dry-run", "--yes"), "planned", 0), ((), "needs-yes", 1)],
)
def test_without_a_yes_nothing_changes(install, stub, everything, argv, action, code):
    before = everything()
    got, out = install(*argv)
    assert (got, out["action"]) == (code, action)
    assert out["diff"]
    assert (everything(), stub.root) == (before, "")
    assert cli.main(["herdr", "install", *argv]) == code  # no terminal here
    assert (everything(), stub.root) == (before, "")


@pytest.mark.parametrize(
    ("told", "says"),
    [
        ({"version": "0.9.4"}, "0.9.5 or later"),
        ({"version": "what?"}, "0.9.5 or later"),
        ({"server": "0.9.4"}, "server still running is 0.9.4"),
        ({"server": ""}, "unknown version"),
        ({"list-fails": ""}, "unrecognized"),
        ({"refuse": ""}, "herdr wouldn't accept"),
    ],
)
def test_what_herdr_cant_do_stops_it(install, stub, everything, told, says):
    for name, text in told.items():
        stub.set(name, text)
    before = everything()
    code, out = install("--yes")
    assert (code, out["action"]) == (1, "failed")
    assert says in out["error"]
    assert ".corral-check-" not in out["error"]
    assert (everything(), stub.root) == (before, "")


def test_without_herdr(install, everything, monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path))
    before = everything()
    code, out = install("--yes")
    assert (code, out["action"]) == (3, "failed")
    assert everything() == before


def test_a_problem_that_was_there_is_told_apart(install, conf, everything, stub):
    conf.write_bytes(MINE + b"BAD = 1\n")
    before = everything()
    code, out = install("--yes")
    assert (code, out["action"]) == (1, "failed")
    assert "already finds a problem" in out["error"]
    assert (everything(), stub.root) == (before, "")


@pytest.mark.parametrize("kind", ["broken", "folder", "dangling", "unreadable", "bad record"])
def test_a_config_it_cant_edit_stops_it(install, conf, everything, stub, kind):
    if kind == "broken":
        conf.write_bytes(b"[ui")
    elif kind == "unreadable":
        conf.chmod(0)
        if os.access(conf, os.R_OK):
            pytest.skip("root reads anything")
    elif kind == "bad record":
        file = hc.record_file(conf)
        file.parent.mkdir(parents=True)
        file.write_text("{")
    elif kind == "folder":
        conf.unlink()
        conf.mkdir()
    else:
        conf.unlink()
        conf.symlink_to(conf.parent / "nowhere")
    look = everything if kind != "unreadable" else lambda: sorted(conf.parent.iterdir())
    before = look()
    code, out = install("--yes")
    assert (code, out["action"], bool(out["error"])) == (1, "failed", True)
    assert (look(), stub.root) == (before, "")
    # The plugin alone needs none of it.
    code, out = install("--yes", "--plugin-only")
    assert (code, out["action"], out["config"], out["parts"]) == (0, "installed", "", [])
    assert stub.root


def test_a_customized_part_is_left_alone(install, conf, capsys):
    before = b"[ui.sidebar.agents]\nrow_gap = 0\n[ui.sidebar]\nspaces = {}\n"
    conf.write_bytes(before)
    code, out = install("--yes")
    assert code == 0
    assert [p["action"] for p in out["parts"]] == ["customized", "no-place", "added"]
    assert conf.read_bytes().startswith(before)
    assert cli.main(["herdr", "install"]) == 0
    text = capsys.readouterr().out
    assert text.count("corral herdr print") == 2
    assert "nothing to do" in text


def test_through_a_symlink(install, conf, tmp_path):
    real = tmp_path / "dotfiles" / "herdr.toml"
    real.parent.mkdir()
    conf.rename(real)
    conf.symlink_to(real)
    code, out = install("--yes")
    assert (code, conf.is_symlink(), Path(out["backup"]).parent) == (0, True, conf.parent)
    assert real.read_bytes() == hc.add(MINE, sidebar.layout())[0]
    assert real.stat().st_mode & 0o777 == 0o640
    assert list(real.parent.iterdir()) == [real]
    assert hc.load(real) == hc.load(conf) is not None


def test_without_a_config_it_makes_one(install, monkeypatch, stub, tmp_path):
    new = tmp_path / "xdg" / "herdr" / "config.toml"
    monkeypatch.setenv("HERDR_CONFIG_PATH", str(new))
    assert install("--dry-run")[1]["diff"].startswith("--- /dev/null")
    assert not new.parent.parent.exists()
    stub.set("server", "0.9.5")
    stub.set("reload", "corral_")
    assert install("--yes")[1]["action"] == "failed"
    assert not new.parent.parent.exists()  # put back, folders too
    stub.unset("reload")
    code, out = install("--yes")
    assert (code, out["backup"]) == (0, "")
    assert hc.parse(new.read_bytes())["ui"]["tab_bar_right"]
    record = hc.load(new)
    assert record
    assert record.created


def test_a_plugin_that_doesnt_link_stops_it(install, stub, everything):
    def files() -> dict:
        found = {f: x for f, x in everything().items() if x[-1] is not None}
        return {f: x for f, x in found.items() if not f.endswith(".lock")}

    stub.set("link-fails")
    before = files()
    code, out = install("--yes")
    assert (code, out["action"], out["parts"], out["plugin"]) == (1, "failed", [], "")
    assert "can't link" in out["error"]
    assert files() == before


def test_a_disabled_or_older_plugin_is_linked_again(install, stub, home):
    install("--yes")
    stub.set("enabled", "false")
    assert install("--yes")[1]["plugin"] == "linked"
    file = home / ".local/share/corral/herdr-plugin/herdr-plugin.toml"
    file.write_text(file.read_text() + "# older\n")
    assert install("--yes")[1]["plugin"] == "linked"
    stub.set("root", "/elsewhere")
    assert install("--yes")[1]["plugin"] == "linked"
    assert install()[1]["action"] == "current"


@pytest.mark.parametrize("how", ["edited", "link moved"])
def test_a_config_that_changed_while_asking_isnt_written(
    stub, conf, terminal, capsys, tmp_path, how
):
    other = tmp_path / "other.toml"
    other.write_bytes(MINE)

    def meanwhile() -> None:
        if how == "edited":
            conf.write_bytes(b"mine = 2\n")
        else:
            conf.unlink()
            conf.symlink_to(other)

    terminal("y\n", meanwhile)
    assert cli.main(["herdr", "install"]) == 1
    assert "changed meanwhile" in capsys.readouterr().err
    assert conf.read_bytes() == (b"mine = 2\n" if how == "edited" else MINE)
    assert list(conf.parent.iterdir()) == [conf]
    assert hc.load(conf) is None


@pytest.mark.parametrize("command", ["install", "remove"])
def test_permissions_changed_while_asking_are_kept(install, stub, conf, terminal, capsys, command):
    if command == "remove":
        install("--yes")
    before, root = conf.read_bytes(), stub.root
    files = sorted(conf.parent.iterdir())
    terminal("y\n", lambda: conf.chmod(0o600))
    assert cli.main(["herdr", command]) == 1
    assert "changed meanwhile" in capsys.readouterr().err
    assert (conf.read_bytes(), conf.stat().st_mode & 0o777) == (before, 0o600)
    assert (sorted(conf.parent.iterdir()), stub.root) == (files, root)
    assert cli.main(["herdr", command]) == 0  # as it is now
    assert conf.read_bytes() != before
    assert conf.stat().st_mode & 0o777 == 0o600


def test_permissions_changed_before_it_is_put_back_are_kept(install, stub, conf):
    stub.set("server", "0.9.5")
    stub.set("reload", "corral_")
    stub.set("on-reload", 'chmod 600 "$HERDR_CONFIG_PATH"')
    assert install("--yes")[0] == 1
    assert (conf.read_bytes(), conf.stat().st_mode & 0o777) == (MINE, 0o600)


@pytest.mark.parametrize("second", ["install", "remove"])
def test_two_at_once_take_turns(remove, stub, conf, tmp_path, monkeypatch, second):
    """The second starts when the first has put its parts on record but not yet
    in the config, and goes on until it has to wait, or is done."""
    settings = tmp_path / "corral.toml"
    results: dict[str, ops.HerdrChange] = {}
    stopped = threading.Event()
    real_lock, real_replace = crew.fcntl.flock, hc.replace

    def run_second() -> None:
        try:
            if second == "install":
                res = ops.herdr_install(Herdr(), settings, confirm=lambda: True)
            else:
                res = ops.herdr_remove(Herdr(), confirm=lambda: True)
            results["second"] = res
        finally:
            stopped.set()

    other = threading.Thread(target=run_second)

    def flock(*args) -> None:
        try:
            real_lock(*args)
        except BlockingIOError:
            stopped.set()
            raise

    def replace(*args) -> None:
        monkeypatch.setattr(hc, "replace", real_replace)
        assert hc.load(conf)
        other.start()
        assert stopped.wait(20)
        real_replace(*args)

    monkeypatch.setattr(crew.fcntl, "flock", flock)
    monkeypatch.setattr(hc, "replace", replace)
    first = ops.herdr_install(Herdr(), settings, confirm=lambda: True)
    other.join(20)
    assert first.action == "installed"
    assert results["second"].action == {"install": "current", "remove": "failed"}[second]
    record = hc.load(conf)
    assert record
    assert [p.name for p in record.parts] == PARTS
    assert conf.read_bytes() == hc.add(MINE, sidebar.layout())[0]
    assert stub.root
    assert remove("--yes")[1]["action"] == "removed"
    assert (conf.read_bytes(), hc.load(conf), stub.root) == (MINE, None, "")


def test_a_turn_that_doesnt_come_changes_nothing(install, stub, conf, monkeypatch):
    monkeypatch.setattr(hc, "TURN_WAIT_S", 0)
    before = tree(conf.parent)
    with hc.turn():
        code, out = install("--yes")
    assert (code, out["action"]) == (1, "failed")
    assert "another corral" in out["error"]
    assert (tree(conf.parent), stub.root) == (before, "")


def test_a_config_herdr_doesnt_take_is_put_back(install, stub, conf):
    stub.set("server", "0.9.5")
    stub.set("reload", "corral_")
    before = tree(conf.parent)
    code, out = install("--yes")
    assert (code, out["action"], out["parts"], out["backup"]) == (1, "failed", [], "")
    assert "not that" in out["error"]
    assert "plugin is linked" in out["error"]
    assert tree(conf.parent) == before
    assert hc.load(conf) is None
    assert stub.said().count("server reload-config") == 2  # and herdr has the old one again

    # Changed again by then: it stays, on record, and the old one is named.
    stub.set("on-reload", 'echo "# hi" >>"$HERDR_CONFIG_PATH"')
    code, out = install("--yes")
    assert (code, conf.read_bytes().endswith(b"# hi\n")) == (1, True)
    [backup] = [f for f in conf.parent.iterdir() if f != conf]
    assert str(backup) in out["error"]
    assert backup.read_bytes() == MINE
    assert hc.load(conf)


def test_a_failed_first_sync_is_only_reported(stub, conf, capsys):
    stub.set("server", "0.9.5")  # with no socket to talk to
    assert cli.main(["herdr", "install", "--yes"]) == 0
    assert "couldn't show the crews in herdr yet" in capsys.readouterr().err


def test_backups_never_replace_a_file(install, conf, monkeypatch):
    monkeypatch.setattr(hc.time, "strftime", lambda _: "now")
    backups = []
    for text in (b"a = 1\n", b"a = 2\n"):
        conf.write_bytes(text)
        backups.append(Path(install("--yes")[1]["backup"]))
    assert [b.read_bytes() for b in backups] == [b"a = 1\n", b"a = 2\n"]


# --- remove ----------------------------------------------------------------------


@pytest.fixture
def remove(capsys):
    return lambda *argv: change(capsys, cli.main, "remove", *argv)


def actions(out: dict) -> list[str]:
    assert [p["name"] for p in out["parts"]] == PARTS
    return [p["action"] for p in out["parts"]]


@pytest.mark.parametrize("server", [True, False])
def test_it_takes_out_what_install_added(install, remove, stub, conf, home, server):
    install("--yes")
    if server:
        stub.set("server", "0.9.4")  # an older herdr doesn't stop it
        stub.set("version", "0.9.4")
    old = conf.read_bytes()
    code, out = remove("--yes")
    assert (code, out["action"], out["plugin"], out["error"]) == (0, "removed", "removed", "")
    assert actions(out) == ["removed"] * 3
    assert (conf.read_bytes(), conf.stat().st_mode & 0o777) == (MINE, 0o640)
    assert Path(out["backup"]).read_bytes() == old
    assert "-[ui.sidebar.agents]\n" in out["diff"]
    assert (stub.root, hc.load(conf)) == ("", None)
    assert not (home / ".local/share/corral/herdr-plugin").exists()

    before = tree(conf.parent, home)
    code, out = remove()  # nothing left: no --yes needed
    assert (code, out["action"], out["plugin"], actions(out)) == (
        0, "current", "missing", ["missing"] * 3,
    )  # fmt: skip
    assert tree(conf.parent, home) == before


def test_a_file_corral_created_goes_unless_something_else_is_in_it(install, remove, conf):
    for since in (b"", b"onboarding = false\n"):
        conf.unlink(missing_ok=True)
        install("--yes")
        conf.write_bytes(since + conf.read_bytes())
        code, out = remove("--yes")
        assert (code, out["action"]) == (0, "removed")
        assert (conf.read_bytes() if conf.exists() else b"") == since
        assert conf.exists() is bool(since)


def test_remove_follows_a_symlink(install, remove, conf, tmp_path):
    real = tmp_path / "real.toml"
    conf.rename(real)
    conf.symlink_to(real)
    install("--yes")
    assert remove("--yes")[0] == 0
    assert (conf.is_symlink(), real.read_bytes()) == (True, MINE)


def test_an_edited_part_and_the_users_own_stay(install, remove, conf, capsys):
    install("--yes")
    text = conf.read_bytes().replace(b"interval_seconds = 5", b"interval_seconds = 9")
    conf.write_bytes(text)
    code, out = remove("--yes")
    assert (code, actions(out)) == (0, ["removed", "removed", "edited"])
    assert hc.parse(conf.read_bytes())["ui"].keys() == {"mouse", "tab_bar_right"}
    assert actions(remove("--yes")[1]) == ["missing", "missing", "edited"]  # still known

    # Put there by hand, exactly as printed: no record, so it isn't corral's.
    conf.write_bytes(MINE)
    remove("--yes")
    conf.write_bytes(hc.add(MINE, sidebar.layout())[0])
    before = conf.read_bytes()
    code, out = remove("--yes")
    assert (code, out["action"], actions(out)) == (0, "current", ["not-corrals"] * 3)
    assert conf.read_bytes() == before
    assert cli.main(["herdr", "remove"]) == 0
    assert "agents list: left alone" in capsys.readouterr().out


def test_a_record_for_another_file_takes_nothing_out(install, remove, conf, tmp_path, monkeypatch):
    install("--yes")
    other = tmp_path / "other.toml"
    other.write_bytes(conf.read_bytes())
    monkeypatch.setenv("HERDR_CONFIG_PATH", str(other))
    code, out = remove("--yes")
    assert (code, actions(out), out["backup"]) == (0, ["not-corrals"] * 3, "")
    assert out["plugin"] == "removed"
    assert other.read_bytes() == conf.read_bytes()
    assert hc.load(conf)


def test_remove_without_a_yes_changes_nothing(install, remove, stub, everything, terminal):
    install("--yes")
    before, root = everything(), stub.root
    assert remove("--dry-run")[0] == 0
    code, out = remove()
    assert (code, out["action"], actions(out)) == (1, "needs-yes", ["removed"] * 3)
    terminal("n\n")
    assert cli.main(["herdr", "remove"]) == 1
    assert (everything(), stub.root) == (before, root)


@pytest.mark.parametrize("kind", ["broken", "bad record", "refused", "changed", "not taken"])
def test_a_config_it_cant_edit_stops_it_before_anything(
    install, remove, conf, stub, everything, terminal, kind
):
    install("--yes")
    if kind == "broken":
        conf.write_bytes(b"[ui")
    elif kind == "bad record":
        hc.record_file(conf).write_text("{")
    elif kind == "refused":
        conf.write_bytes(conf.read_bytes() + b"[x]\nBAD = 1\n")
    elif kind == "not taken":
        stub.set("server", "0.9.4")
        stub.set("reload", "mouse")
    before, root = everything(), stub.root
    if kind == "changed":
        now = conf.read_bytes() + b"# more\n"
        terminal("y\n", lambda: conf.write_bytes(now))
        assert cli.main(["herdr", "remove"]) == 1
        assert conf.read_bytes() == now
        assert hc.load(conf)
    else:
        code, out = remove("--yes")
        assert (code, out["action"], out["parts"], bool(out["error"])) == (1, "failed", [], True)
        assert everything() == before
    assert stub.root == root


def test_a_plugin_that_doesnt_go_is_said_and_tried_again(install, remove, conf, stub):
    install("--yes")
    stub.set("server", "0.9.4")
    stub.set("unlink-fails")
    code, out = remove("--yes")
    assert (code, out["action"], actions(out)) == (1, "failed", ["removed"] * 3)
    assert "herdr's config is done" in out["error"]
    assert conf.read_bytes() == MINE
    stub.unset("unlink-fails")
    code, out = remove("--yes")
    assert (code, out["action"], stub.root) == (0, "removed", "")


def test_a_plugin_linked_from_elsewhere_and_other_files_stay(install, remove, stub, home):
    install("--yes")
    stub.set("root", "/elsewhere")
    code, out = remove("--yes")
    assert (code, out["plugin"], stub.root) == (0, "not-corrals", "/elsewhere")
    install("--yes")
    folder = home / ".local/share/corral/herdr-plugin"
    (folder / "mine.txt").write_text("hi")
    remove("--yes")
    assert [f.name for f in folder.iterdir()] == ["mine.txt"]


# --- what herdr shows, with FakeHerdr --------------------------------------------------


@pytest.fixture
def shown(conf, herdr, cfg, root, boss, run, sync):
    """A connected herdr showing a crew, and an agent named by someone else."""
    assert run("herdr", "install", "--yes") == 0
    hire(herdr, cfg, root, issue=149)
    other = session(herdr, root)
    sync()
    herdr.report_pane(other, "someone", "Theirs", {"mood": "good"})
    herdr.report_workspace(herdr.panes[other]["ws"], "someone", {"theirs": "1"})
    assert herdr.view
    assert corrals(herdr)
    return other


def corrals(herdr) -> list[str]:
    where = [*herdr.panes.values(), *herdr.ws.values()]
    return [k for w in where for k in w["tokens"] if k.startswith(sidebar.PREFIX)]


def test_it_clears_what_corral_showed_and_nothing_else(herdr, shown, run, sync):
    crews = crew.load(herdr.socket_path)
    herdr.calls.clear()
    assert run("herdr", "remove", "--yes") == 0
    assert herdr.calls[0][0] == "drop_plugin"  # first, or a hook reports them again
    assert (corrals(herdr), herdr.view, herdr.linked) == ([], {}, {})
    names = {p: v["name"] for p, v in herdr.panes.items() if v["name"]}
    assert names == {shown: "Theirs"}
    assert herdr.panes[shown]["tokens"] == {"mood": "good"}
    assert herdr.ws[herdr.panes[shown]["ws"]]["tokens"] == {"theirs": "1"}
    assert crew.load(herdr.socket_path) == crews  # the records stay
    sync()
    assert corrals(herdr) == []


def test_values_left_by_a_plugin_unlinked_by_hand_are_cleared(herdr, shown, run):
    herdr.drop_plugin(sidebar.PLUGIN_ID)
    run("herdr", "remove", "--yes")
    assert corrals(herdr) == []
    herdr.linked[sidebar.PLUGIN_ID] = True  # from elsewhere: it is still connected
    herdr.roots.clear()
    run("herdr", "sync")
    assert corrals(herdr)
    run("herdr", "remove", "--yes")
    assert corrals(herdr)


def test_a_sync_that_waited_out_a_remove_reports_nothing(herdr, shown, run, monkeypatch, tmp_path):
    """One that found the plugin linked, then had to wait for its turn."""
    real = crew.showing

    def after_remove(socket: str, *, must: bool = False):
        if not must:
            monkeypatch.setattr(crew, "showing", real)
            run("herdr", "remove", "--yes")
        return real(socket, must=must)

    monkeypatch.setattr(crew, "showing", after_remove)
    assert ops.herdr_sync(herdr, tmp_path / "none.toml").action == "not-connected"
    assert corrals(herdr) == []
