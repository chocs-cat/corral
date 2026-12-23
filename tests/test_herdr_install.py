"""`corral herdr install` (DEC-42): the real wrapper and a stub `herdr`, on
temporary files."""

import io
import os
import sys
from pathlib import Path

import pytest

from corral import cli, sidebar
from corral import herdr_config as hc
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
        return {f: x for f, x in everything().items() if x[-1] is not None}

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
