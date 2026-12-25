"""herdr's integrations for Claude Code and Codex (DEC-55): what corral says of
them, and that it installs one only on a yes."""

import io
import json
import os
import select

import pytest
from textual.widgets import Button

from corral import cli
from corral.herdr import Herdr, HerdrError, Integration
from corral.tui.app import CorralApp
from corral.tui.dialogs import Confirm
from corral.tui.upgrades import UpgradeScreen
from tests.tui_helpers import settle, wait_for

# As herdr 0.9.5 prints them.
STATUS = """\
pi: not installed (/h/.pi/agent/extensions/herdr-agent-state.ts)
claude: outdated (v9 < v11) (/h/my (old) files/.claude/hooks/herdr-agent-state.sh)
codex: current (v10) (/h/.codex/herdr-agent-state.sh)
cursor: outdated (legacy < v2) (/h/.cursor/herdr-agent-state.sh)
letta (experimental): not installed (/h/.letta/hooks/herdr-agent-session.sh)
"""
MISSING = Integration("missing", "", "/h/.claude/hooks/herdr-agent-state.sh")
OUTDATED = Integration("outdated", "v9 < v10", "/h/.codex/herdr-agent-state.sh")
CURRENT = Integration("current", "v10", "/h/.codex/herdr-agent-state.sh")


@pytest.fixture(autouse=True)
def harness_bin(tmp_path, monkeypatch):
    """A PATH with only a claude and a codex, which nothing here runs."""
    folder = tmp_path / "bin"
    folder.mkdir()
    for name in ("claude", "codex"):
        (folder / name).write_text("#!/bin/sh\nexit 9\n")
        (folder / name).chmod(0o755)
    monkeypatch.setenv("PATH", str(folder))
    return folder


@pytest.fixture
def terminal(monkeypatch):
    """terminal(answer): someone at a terminal, who types that."""

    class Tty(io.StringIO):
        def isatty(self) -> bool:
            return True

    def _terminal(answer: str) -> None:
        monkeypatch.setattr(cli, "_on_terminal", lambda: True)
        monkeypatch.setattr(cli, "_is_terminal", lambda stream: True)
        monkeypatch.setattr(cli, "_plugin_look_wanted", lambda ctx: False)
        monkeypatch.setattr(cli, "_herdr_look_wanted", lambda ctx: False)
        monkeypatch.setattr("sys.stdin", Tty(answer))

    return _terminal


def turn_off(home) -> None:
    f = home / ".config" / "herdr" / "config.toml"
    f.parent.mkdir(parents=True)
    f.write_text("[session]\nresume_agents_on_restore = false\n")


def installs(herdr) -> list[str]:
    return [c[1] for c in herdr.calls if c[0] == "install_integration"]


def test_the_real_wrapper(harness_bin):
    exe = harness_bin / "herdr"
    exe.write_text(
        f"#!/bin/sh\ncase \"$*\" in\n'integration status') printf %s '{STATUS}' ;;\n"
        "'integration install codex') echo done ;;\n"
        "*) echo 'claude directory not found' >&2; exit 1 ;;\nesac\n"
    )
    exe.chmod(0o755)
    found = Herdr().integrations()
    assert found["claude"] == Integration(
        "outdated", "v9 < v11", "/h/my (old) files/.claude/hooks/herdr-agent-state.sh"
    )
    assert (found["codex"].state, found["pi"].state) == ("current", "missing")
    assert (found["cursor"].versions, found["letta"].state) == ("legacy < v2", "missing")
    Herdr().install_integration("codex")
    with pytest.raises(HerdrError, match="claude directory not found"):
        Herdr().install_integration("claude")
    exe.unlink()
    with pytest.raises(HerdrError) as e:
        Herdr().integrations()
    assert e.value.code == "herdr_missing"


def test_json_reports_and_never_asks(run, herdr, terminal, capsys):
    terminal("y\n")
    herdr.integrations_ = {"claude": MISSING, "codex": CURRENT}
    assert run("harnesses", "--json") == 0
    out = capsys.readouterr()
    rows = json.loads(out.out)["harnesses"]
    assert [r["integration"] for r in rows] == ["missing", "current"]
    assert out.err == ""
    assert run("harnesses", "integrate", "--json") == cli.EXIT_FAILED
    rows = json.loads(capsys.readouterr().out)
    assert [r["action"] for r in rows] == ["needs-yes", "current"]
    assert installs(herdr) == []


def test_without_a_terminal_it_only_reports(run, herdr, capsys):
    herdr.integrations_ = {"claude": MISSING, "codex": OUTDATED}
    assert run("harnesses") == 0
    out = capsys.readouterr().out
    assert "herdr's integration: not installed" in out
    assert "herdr's integration: outdated (v9 < v10)" in out
    assert "corral harnesses integrate" in out
    assert run("harnesses", "integrate") == cli.EXIT_FAILED
    assert installs(herdr) == []


def test_it_offers_at_a_terminal(run, herdr, terminal, capsys):
    herdr.integrations_ = {"claude": MISSING, "codex": CURRENT}
    terminal("\n")
    assert run("harnesses") == 0
    assert "herdr integration install claude" in capsys.readouterr().out
    assert installs(herdr) == []
    terminal("y\n")
    assert run("harnesses") == 0
    assert installs(herdr) == ["claude"]


@pytest.mark.parametrize(("early", "late", "installed"), [("y", "", []), ("n", "y", ["claude"])])
def test_only_an_answer_typed_after_the_question_counts(
    run, herdr, terminal, monkeypatch, early, late, installed
):
    herdr.integrations_ = {"claude": MISSING, "codex": CURRENT}
    terminal("")
    keyboard, tty = os.openpty()

    class Screen(io.StringIO):
        def write(self, text: str) -> int:
            if cli.INTEGRATE_QUESTION in text:
                os.write(keyboard, f"{late}\n".encode())
            return super().write(text)

    try:
        with os.fdopen(tty, encoding="utf-8") as stdin:
            monkeypatch.setattr("sys.stdin", stdin)
            monkeypatch.setattr("sys.stderr", Screen())
            os.write(keyboard, f"{early}\n".encode())
            assert select.select([stdin], [], [], 10)[0]  # it has reached the terminal
            assert run("harnesses") == 0
    finally:
        os.close(keyboard)
    assert installs(herdr) == installed


def test_one_question_a_command(run, herdr, terminal, monkeypatch, capsys):
    herdr.integrations_ = {"claude": MISSING}
    terminal("y\n")
    monkeypatch.setattr(cli, "_plugin_look_wanted", lambda ctx: True)
    monkeypatch.setattr(cli, "_plugin_look", lambda ctx: True)  # it asked
    assert run("harnesses") == 0
    assert "corral harnesses integrate" in capsys.readouterr().out
    assert installs(herdr) == []


@pytest.mark.parametrize("config", ["off", "unreadable"])
def test_quiet_when_herdr_doesnt_resume_agents(run, herdr, home, terminal, capsys, config):
    turn_off(home)
    if config == "unreadable":
        (home / ".config" / "herdr" / "config.toml").write_text("[session\n")
    herdr.integrations_ = {"claude": MISSING, "codex": OUTDATED}
    terminal("y\n")
    assert run("harnesses") == 0
    assert "integration" not in capsys.readouterr().out
    assert run("harnesses", "--json") == 0
    rows = json.loads(capsys.readouterr().out)["harnesses"]
    assert [r["integration"] for r in rows] == [None, None]
    assert installs(herdr) == []


def test_the_command(run, herdr, harness_bin, capsys):
    herdr.integrations_ = {"claude": MISSING, "codex": OUTDATED}

    def integrate(*argv) -> tuple[int, list[str]]:
        code = run("harnesses", "integrate", "--json", *argv)
        return code, [r["action"] for r in json.loads(capsys.readouterr().out)]

    assert integrate("-n") == (0, ["planned", "planned"])
    assert integrate("gemini", "--yes") == (cli.EXIT_USAGE, ["unknown"])
    assert installs(herdr) == []
    assert integrate("codex", "--yes") == (0, ["installed"])
    herdr.integration_error = "claude directory not found"
    assert integrate("--yes") == (cli.EXIT_FAILED, ["failed", "current"])
    assert installs(herdr) == ["codex", "claude"]
    (harness_bin / "claude").unlink()
    assert integrate("claude", "--yes") == (cli.EXIT_FAILED, ["not-installed"])


async def test_the_upgrades_screen(herdr, cfg, tmp_path):
    herdr.integrations_ = {"claude": MISSING, "codex": CURRENT}
    app = CorralApp(cfg, herdr=herdr, config_path=tmp_path / "config.toml")
    async with app.run_test(size=(160, 60)) as pilot:
        await settle(pilot, app)
        await pilot.press("U")
        await settle(pilot, app)
        u = app.screen
        assert isinstance(u, UpgradeScreen)
        assert "no integration" in str(u.query_one("#u-claude-integration").render())
        assert u.query_one("#u-codex-integrate").has_class("hidden")
        button = u.query_one("#u-claude-integrate", Button)

        button.press()
        await wait_for(pilot, lambda: isinstance(app.screen, Confirm))
        assert "herdr integration install claude" in app.screen.body
        await pilot.press("n")
        await settle(pilot, app)
        assert installs(herdr) == []

        button.press()
        await wait_for(pilot, lambda: isinstance(app.screen, Confirm))
        await pilot.press("y")
        await wait_for(pilot, lambda: button.has_class("hidden"))
        assert installs(herdr) == ["claude"]


async def test_the_upgrades_screen_is_quiet(herdr, cfg, tmp_path, home):
    turn_off(home)
    herdr.integrations_ = {"claude": MISSING}
    app = CorralApp(cfg, herdr=herdr, config_path=tmp_path / "config.toml")
    async with app.run_test(size=(160, 60)) as pilot:
        await settle(pilot, app)
        await pilot.press("U")
        await settle(pilot, app)
        assert app.screen.query_one("#u-claude-herdr").has_class("hidden")
        assert app.screen.query_one("#u-claude-integrate").has_class("hidden")
