"""corral's offer to connect herdr (DEC-42), in the CLI and the TUI: what each
answer does, and that nothing changes without a yes. FakeHerdr, and temporary
files."""

import asyncio
import io
import math
import sys
from pathlib import Path

import pytest
from textual.events import Key
from textual.widgets import Button, Switch

from corral import config, herdr_config, ops, plugin, sidebar
from corral.herdr import HerdrError
from corral.tui import dialogs
from corral.tui.app import Confirm, CorralApp, HerdrOffer, PluginOffer
from corral.tui.keys import KeysPanel
from corral.tui.settings import SettingsScreen
from tests.harness_stub import make
from tests.herdr_stub import newer, tree
from tests.tui_helpers import settle, wait_for

pytestmark = pytest.mark.usefixtures("herdr_look")

MINE = b"# mine\n[ui]\nmouse = true # yes\n"
SETTINGS = "# mine\nroot = {root!r}\n[plugin]\ninstall = false # by hand\n"


@pytest.fixture
def conf(tmp_path, monkeypatch) -> Path:
    f = tmp_path / "conf" / "herdr.toml"
    f.parent.mkdir()
    f.write_bytes(MINE)
    monkeypatch.setenv("HERDR_CONFIG_PATH", str(f))
    return f


@pytest.fixture
def settings(tmp_path, root) -> Path:
    f = tmp_path / "corral.toml"
    f.write_text(SETTINGS.format(root=str(root)))
    return f


@pytest.fixture
def changed(conf, settings, home, herdr):
    """Everything a yes changes; its first call gives it as it was."""

    def _changed() -> tuple:
        data, record = home / ".local/share", herdr_config.load(conf)
        return tree(conf.parent), settings.read_text(), tree(data), record, dict(herdr.linked)

    return _changed


class Stream(io.StringIO):
    def __init__(self, text: str = "", tty: bool = True, before=lambda: None) -> None:
        super().__init__(text)
        self.tty, self.before, self.reads = tty, before, 0

    def isatty(self) -> bool:
        return self.tty

    def readline(self, *_) -> str:
        self.reads += 1
        self.before()
        return super().readline()


@pytest.fixture
def term(run, monkeypatch, settings, conf):
    """term(*argv, answer=…): a command at a terminal; its exit code, how many
    questions it asked, and what it said on stderr. `piped` names a stream that
    isn't a terminal, `closed` one that isn't there."""

    def _term(*argv: str, answer: str = "", piped: str = "", closed: str = "", before=lambda: None):
        streams = {
            "stdin": Stream(answer, piped != "stdin", before),
            "stdout": Stream(tty=piped != "stdout"),
            "stderr": Stream(tty=piped != "stderr"),
        }
        with monkeypatch.context() as m:
            for name, stream in streams.items():
                m.setattr(sys, name, None if name == closed else stream)
            code = run(*(argv or ("config", "path")), "--config", str(settings))
        assert str(settings) in streams["stdout"].getvalue() or argv or closed == "stdout"
        return code, streams["stdin"].reads, streams["stderr"].getvalue()

    return _term


def looked() -> bool:
    return plugin.look_file("herdr").exists()


# --- the setting ------------------------------------------------------------------


@pytest.mark.parametrize("text", ["", "[herdr]\noffer = true # kept\n", "herdr.offer = true\n"])
def test_the_setting_saves_and_reloads(tmp_path, text):
    p = tmp_path / "c.toml"
    p.write_text(f"# mine\n{text}")
    assert config.load_file(p).herdr_offer is True
    ops.stop_offering_herdr(p)
    assert config.load_file(p).herdr_offer is False
    assert config.load_file(p).plugin_install is True
    assert p.read_text().startswith("# mine\n")
    assert ("# kept" in p.read_text()) is ("# kept" in text)


@pytest.mark.parametrize("text", ["herdr = 1", "herdr.offer = 1", "herdr.offers = true"])
def test_a_bad_setting_is_a_config_error(tmp_path, text):
    p = tmp_path / "c.toml"
    p.write_text(text)
    with pytest.raises(config.ConfigError, match="herdr"):
        config.load_file(p)


# --- nothing without a yes ------------------------------------------------------------


ANSWERS = {"end of input": "", "empty line": "\n", "n": "n\n", "yep": "yep\n"}
STREAMS = ["stdin", "stdout", "stderr"]
UNASKED = ["--json", *STREAMS, *(f"closed {name}" for name in STREAMS)]
IN_TUI = ["tui: n", "tui: escape", "tui: closed", "tui: quit"]


def unasked(how: str) -> tuple[list[str], dict[str, str]]:
    """The arguments and the streams of a run that can't be asked."""
    if how.startswith("closed "):
        return [], {"closed": how.split()[1]}
    return ["--json"] if how == "--json" else [], {"piped": how} if how in STREAMS else {}


@pytest.mark.parametrize("how", [*UNASKED, *ANSWERS, *IN_TUI])
async def test_nothing_changes_without_a_yes(term, changed, herdr, settings, how):
    before = changed()
    if how.startswith("tui"):
        app = CorralApp(config.load(settings), herdr, config_path=settings)
        async with app.run_test(size=(160, 50)) as pilot:
            await asking(pilot, app)
            await wait_for(pilot, lambda: app.scanned)
            await pilot.pause()  # the keys bar is laid out
            if how == "tui: quit":
                app.exit()
            elif how != "tui: closed":
                await pilot.press(how.split()[1])
                await done(pilot, app)
        assert changed() == before
        return
    args, streams = unasked(how)
    argv = ("config", "path", *args) if args else ()
    code, asked, said = term(*argv, answer=ANSWERS.get(how, "y\n"), **streams)
    assert (code, asked, "herdr" in said) == (0, how in ANSWERS, how in ANSWERS)
    assert looked() is (how in ANSWERS)
    assert changed() == before
    assert not [c for c in herdr.calls if "report" in c[0]]


# --- the CLI -----------------------------------------------------------------------------


def test_yes_connects_and_says_where_the_backup_is(term, conf, herdr, settings):
    code, asked, said = term(answer="y\n")
    assert (code, asked) == (0, 1)
    assert "herdr plugin: link" in said
    assert "+[ui.sidebar.agents]" in said
    assert herdr.linked == {sidebar.PLUGIN_ID: True}
    assert conf.read_bytes() == herdr_config.add(MINE, sidebar.layout())[0]
    [backup] = [f for f in conf.parent.iterdir() if f != conf]
    assert str(backup) in said.split("n't ask again: ")[1]
    assert term(answer="y\n")[1] == 0


@pytest.mark.parametrize(("early", "late", "connected"), [("y", "", False), ("n", "y", True)])
def test_only_an_answer_typed_after_the_question_counts(
    run, typing, settings, conf, herdr, early, late, connected
):
    typing(early, "Connect it?", late)
    assert run("config", "path", "--config", str(settings)) == 0
    assert bool(herdr.linked) is connected
    assert (conf.read_bytes() != MINE) is connected


def test_not_now_asks_again_at_the_next_look(term):
    assert term(answer="n\n")[1] == 1
    assert term(answer="n\n")[1] == 0
    plugin.look_file("herdr").unlink()
    assert term(answer="n\n")[1] == 1


def test_dont_ask_again_is_saved_and_stops_every_look(
    term, changed, settings, conf, herdr, monkeypatch
):
    before = changed()
    assert term(answer="d\n")[:2] == (0, 1)
    after = changed()
    assert (after[0], after[2:]) == (before[0], before[2:])
    text = settings.read_text()
    assert text.startswith("# mine\n")
    assert "install = false # by hand" in text
    assert config.load_file(settings).herdr_offer is False
    plugin.look_file("herdr").unlink()
    monkeypatch.setattr(ops, "herdr_look", lambda *_: pytest.fail("it looked"))
    assert term(answer="y\n")[1] == 0
    assert not looked()


@pytest.mark.parametrize("argv", [("herdr",), ("herdr", "print"), ("plugin",)])
def test_the_commands_about_it_never_look(term, argv):
    assert term(*argv, answer="y\n")[1] == 0
    assert not looked()


def test_only_one_question_a_command(term, settings, tmp_path, monkeypatch, herdr):
    settings.write_text(settings.read_text().replace("install = false", "install = true"))
    stubs = make(tmp_path, monkeypatch)
    stubs.install("claude")
    code, asked, said = term(answer="n\ny\n")
    assert (code, asked) == (0, 1)
    assert "agent plugin" in said
    assert (looked(), herdr.linked) == (False, {})
    assert term(answer="y\n")[1] == 1  # herdr's turn: the plugin was looked at today
    assert herdr.linked


def test_a_file_changed_while_it_asks_isnt_written(term, conf, herdr, changed):
    def meanwhile() -> None:
        conf.write_bytes(b"mine = 2\n")

    code, _, said = term(answer="y\n", before=meanwhile)
    assert (code, herdr.linked, conf.read_bytes()) == (0, {}, b"mine = 2\n")
    assert "changed meanwhile" in said
    assert len(said.split("n't ask again: ")[1].splitlines()) == 1


def test_a_failure_is_one_line_and_the_command_runs_on(term, conf, herdr, monkeypatch):
    monkeypatch.setattr(herdr, "check_config", lambda path: "line 1\nline 2")
    code, _, said = term(answer="y\n")
    assert (code, herdr.linked, conf.read_bytes()) == (0, {}, MINE)
    [line] = said.split("n't ask again: ")[1].splitlines()
    assert line.startswith("corral: ")
    assert "line 2" in line
    plugin.look_file("herdr").unlink()
    herdr.plugins_fail = True
    code, asked, said = term(answer="y\n")
    assert (code, asked, len(said.splitlines())) == (0, 0, 1)
    plugin.look_file("herdr").unlink()
    herdr.plugins_fail = False
    conf.write_bytes(b"[ui")
    code, asked, said = term(answer="y\n")
    assert (code, asked, len(said.splitlines())) == (0, 0, 1)


@pytest.fixture
def upgraded(term, herdr, monkeypatch, home):
    """Connected by an earlier corral, with an older plugin file and layout."""
    term(answer="y\n")
    file = home / ".local/share/corral/herdr-plugin/herdr-plugin.toml"
    file.write_text(file.read_text().replace("tab.renamed", "tab.other"))
    parts = newer("agents")
    monkeypatch.setattr(sidebar, "layout", lambda: parts)
    plugin.look_file("herdr").unlink()
    return file


def layout_states(conf: Path) -> list[str]:
    return [p.state(herdr_config.parse(conf.read_bytes())) for p in sidebar.layout()]


def test_an_upgrade_refreshes_the_plugin_and_asks_about_the_layout(term, upgraded, conf):
    before = conf.read_bytes()
    code, asked, said = term(answer="n\n")
    assert (code, asked) == (0, 1)
    assert "tab.other" not in upgraded.read_text()
    assert "updated its herdr plugin" in said
    assert "Update it?" in said
    assert "-row_gap = 1" in said
    assert conf.read_bytes() == before
    plugin.look_file("herdr").unlink()
    code, asked, said = term(answer="y\n")
    assert (code, asked, "updated its" in said) == (0, 1, False)
    assert layout_states(conf) == ["current"] * 3


def test_a_yes_typed_before_the_update_question_doesnt_count(run, typing, settings, upgraded, conf):
    before = conf.read_bytes()
    typing("y", "Update it?", "")
    assert run("config", "path", "--config", str(settings)) == 0
    assert conf.read_bytes() == before


def test_an_older_layout_placed_by_hand_is_named(term, upgraded, conf, monkeypatch):
    herdr_config.save(conf, None)
    monkeypatch.setattr(
        sidebar, "EARLIER", {"agents": (newer()[0].toml.replace("row_gap = 2", "row_gap = 1"),)}
    )
    code, asked, said = term(answer="y\n")
    assert (code, asked) == (0, 0)
    assert "agents list" in said.splitlines()[-1]
    assert "corral herdr print" in said.splitlines()[-1]


# --- the TUI ------------------------------------------------------------------------------


@pytest.fixture
def notes(monkeypatch) -> list[str]:
    said: list[str] = []

    def notify(self, message, *, title="", **kw):
        said.append(f"{title}: {message}" if title else message)

    monkeypatch.setattr(CorralApp, "notify", notify)
    return said


async def asking(pilot, app) -> HerdrOffer:
    await wait_for(pilot, lambda: isinstance(app.screen, HerdrOffer))
    await wait_for(pilot, lambda: app.screen.quiet_since < math.inf)  # shown
    return app.screen


async def done(pilot, app) -> None:
    await wait_for(pilot, lambda: app.herdr_look_state == "done")
    await settle(pilot, app)


@pytest.fixture
def tui(herdr, settings, conf):
    return CorralApp(config.load(settings), herdr, config_path=settings)


async def test_a_dialog_opened_as_the_offer_is_goes_on_top(tui, changed):
    before = changed()
    may_ask = tui.may_ask

    async def then_a_key(wanted):
        ok = await may_ask(wanted)
        if tui.herdr_look_state == "waiting" and next(checks):
            tui.call_next(tui.action_keys)  # as if pressed right after the check
        return ok

    checks = iter([False, True])  # it checks before preparing the change, then to ask
    tui.may_ask = then_a_key
    async with tui.run_test(size=(160, 50)) as pilot:
        await wait_for(pilot, lambda: len(tui.screen_stack) == 3)
        assert [type(s) for s in tui.screen_stack[1:]] == [HerdrOffer, KeysPanel]
        tui.screen.dismiss(None)
        await asking(pilot, tui)
        await pilot.press("n")
        await done(pilot, tui)
    assert changed() == before


@pytest.mark.parametrize("key", ["i", "y"])
async def test_the_tui_connects_on_a_yes(tui, conf, herdr, notes, key):
    async with tui.run_test(size=(160, 50)) as pilot:
        offer = await asking(pilot, tui)
        assert any("link" in line for line in offer.change)
        assert "+[ui.sidebar.spaces]" in offer.change
        assert list(conf.parent.iterdir()) == [conf]
        await pilot.press(key)
        await done(pilot, tui)
    assert conf.read_bytes() == herdr_config.add(MINE, sidebar.layout())[0]
    assert herdr.linked
    [backup] = [f for f in conf.parent.iterdir() if f != conf]
    assert any(str(backup) in n for n in notes)


async def test_the_tuis_dont_ask_again_is_saved(tui, conf, settings, changed, notes):
    before = changed()
    async with tui.run_test(size=(160, 50)) as pilot:
        await asking(pilot, tui)
        await pilot.press("d")
        await done(pilot, tui)
        assert tui.cfg.herdr_offer is False
    assert config.load_file(settings).herdr_offer is False
    assert "# by hand" in settings.read_text()
    assert changed()[2:] == before[2:]
    assert any("won't ask about herdr again" in n for n in notes)


async def test_the_tui_doesnt_look_with_the_offer_off(herdr, settings, conf, monkeypatch):
    ops.stop_offering_herdr(settings)
    monkeypatch.setattr(ops, "herdr_look", lambda *_: pytest.fail("it looked"))
    app = CorralApp(config.load(settings), herdr, config_path=settings)
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(pilot, app)
        assert app.herdr_look_state == ""


async def test_the_tui_says_what_changed_or_failed(tui, conf, herdr, notes):
    async with tui.run_test(size=(160, 50)) as pilot:
        await asking(pilot, tui)
        conf.write_bytes(b"mine = 2\n")
        await pilot.press("i")
        await done(pilot, tui)
    assert (conf.read_bytes(), herdr.linked) == (b"mine = 2\n", {})
    assert any("changed meanwhile" in n for n in notes)


async def test_the_tui_asks_one_question_a_start(herdr, settings, conf, tmp_path, monkeypatch):
    settings.write_text(settings.read_text().replace("install = false", "install = true"))
    make(tmp_path, monkeypatch).install("claude")
    app = CorralApp(config.load(settings), herdr, config_path=settings)
    async with app.run_test(size=(160, 50)) as pilot:
        await wait_for(pilot, lambda: isinstance(app.screen, PluginOffer))
        await pilot.press("n")
        await wait_for(pilot, lambda: app.plugin_look_state == "done")
        await settle(pilot, app)
        assert app.herdr_look_state == ""
        assert len(app.screen_stack) == 1


@pytest.mark.parametrize("which", ["herdr", "plugin"])
async def test_no_offer_opens_while_the_filter_is_typed_in(
    herdr, settings, conf, tmp_path, monkeypatch, which
):
    if which == "plugin":
        settings.write_text(settings.read_text().replace("install = false", "install = true"))
        make(tmp_path, monkeypatch).install("claude")
    app = CorralApp(config.load(settings), herdr, config_path=settings)
    state = f"{which}_look_state"
    held = app.may_ask

    async def filter_first(wanted) -> bool:
        app.action_filter()
        while not app.typing():
            await asyncio.sleep(0)
        return await held(wanted)

    monkeypatch.setattr(app, "may_ask", filter_first)
    async with app.run_test(size=(160, 50)) as pilot:
        await wait_for(pilot, lambda: getattr(app, state) == "waiting" and app.typing())
        await pilot.press("i", "y")
        assert len(app.screen_stack) == 1
        assert app.filter_text == "iy"
        assert getattr(app, state) == "waiting"
        monkeypatch.setattr(app, "may_ask", held)
        await pilot.press("escape")
        await wait_for(pilot, lambda: isinstance(app.screen, HerdrOffer | PluginOffer))
        await pilot.press("n")
        await wait_for(pilot, lambda: getattr(app, state) == "done")
    assert not herdr.linked


@pytest.fixture
def corral_tui(term, herdr, monkeypatch):
    """corral_tui(*args, …): `corral tui` as `term` runs a command, its app
    headless; returns the looks it made and the screens open once it started."""

    def _tui(*args: str, **streams):
        seen: list = []

        async def headless(app) -> None:
            app.herdr = herdr
            async with app.run_test(size=(160, 50)) as pilot:
                await wait_for(pilot, lambda: app.scanned)
                if app.look:
                    await wait_for(pilot, lambda: len(app.screen_stack) > 1)
                seen.extend([app.plugin_look_state, app.herdr_look_state, len(app.screen_stack)])

        monkeypatch.setattr(CorralApp, "run", lambda app: asyncio.run(headless(app)))
        code, asked, _ = term("tui", *args, **streams)
        assert (code, asked) == (0, 0)
        return seen

    return _tui


@pytest.mark.parametrize("due", ["offer", "refresh"])
@pytest.mark.parametrize("how", UNASKED)
def test_the_tui_command_doesnt_look_when_it_cant_ask(
    corral_tui, changed, settings, tmp_path, monkeypatch, request, how, due
):
    if due == "refresh":
        request.getfixturevalue("upgraded")
    settings.write_text(settings.read_text().replace("install = false", "install = true"))
    stubs = make(tmp_path, monkeypatch)
    stubs.install("claude")
    before = changed()
    args, streams = unasked(how)
    assert corral_tui(*args, **streams) == ["", "", 1]
    assert (changed(), stubs.calls("claude")) == (before, [])


def test_the_tui_command_asks_at_a_terminal(corral_tui):
    assert corral_tui() == ["", "asking", 2]


@pytest.mark.parametrize("which", ["herdr", "plugin"])
@pytest.mark.parametrize("last", ["i", "y", "d"])
async def test_keys_typed_as_an_offer_opens_dont_answer_it(
    tui, herdr, changed, settings, tmp_path, monkeypatch, which, last
):
    monkeypatch.setattr(dialogs, "OFFER_PAUSE", 1.0)
    stubs = make(tmp_path, monkeypatch)
    stubs.install("claude")
    tui.cfg.plugin_install = which == "plugin"
    before = changed()

    async with tui.run_test(size=(160, 50)) as pilot:
        await wait_for(pilot, lambda: isinstance(tui.screen, HerdrOffer | PluginOffer))
        offer = tui.screen
        await wait_for(pilot, lambda: offer.quiet_since < math.inf)
        shown = offer.quiet_since

        async def typed(key: str, at: float) -> None:
            """A key typed `at` seconds after the question was shown."""
            event = Key(key, None)
            event.time = shown + at
            tui.post_message(event)
            await pilot.pause()

        # The last three are each a second after the start, not after a key.
        keys = [("i", -0.1), ("slash", 0.1), ("a", 0.2), ("p", 0.4), ("i", 0.6)]
        for key, at in [*keys, ("d", 1.5), ("y", 2.4), (last, 3.3)]:
            await typed(key, at)
            assert tui.screen is offer
            assert offer.quiet_since == shown + max(at, 0)
        assert (changed(), stubs.changes("claude")) == (before, [])
        await typed(last, 4.4)
        await wait_for(pilot, lambda: getattr(tui, f"{which}_look_state") == "done")
        await settle(pilot, tui)
    saved = config.load_file(settings)
    if last == "d":
        assert not (saved.herdr_offer if which == "herdr" else saved.plugin_install)
    else:
        assert herdr.linked if which == "herdr" else plugin.status_of("claude").current


async def test_the_tui_updates_a_connection(tui, upgraded, conf, notes):
    async with tui.run_test(size=(160, 50)) as pilot:
        offer = await asking(pilot, tui)
        assert offer.update_only
        assert "-row_gap = 1" in offer.change
        await pilot.press("i")
        await done(pilot, tui)
    assert "tab.other" not in upgraded.read_text()
    assert layout_states(conf) == ["current"] * 3
    assert any(n.startswith("Updated corral's herdr plugin") for n in notes)
    assert any(n.startswith("Updated corral's layout") for n in notes)


# --- the settings screen -------------------------------------------------------------------


@pytest.fixture
def quiet(tui, settings) -> CorralApp:
    """The TUI with the offer off, so only the settings screen asks."""
    tui.cfg.herdr_offer = False
    ops.stop_offering_herdr(settings)
    return tui


async def open_settings(pilot, app) -> SettingsScreen:
    await pilot.press("comma")
    await wait_for(pilot, lambda: isinstance(app.screen, SettingsScreen))
    screen = app.screen
    await wait_for(pilot, lambda: "checking" not in status(screen))
    return screen


def status(screen) -> str:
    return str(screen.query_one("#herdr-status").render())


async def press(pilot, app, screen, name: str) -> Confirm:
    screen.query_one(f"#herdr-{name}", Button).press()
    await wait_for(pilot, lambda: isinstance(app.screen, Confirm))
    return app.screen


async def test_settings_connect_and_disconnect(quiet, conf, herdr, notes, changed):
    async with quiet.run_test(size=(160, 60)) as pilot:
        s = await open_settings(pilot, quiet)
        assert "Not connected" in status(s)
        before = changed()
        asked = await press(pilot, quiet, s, "install")
        assert "+[ui.sidebar.agents]" in asked.body
        await pilot.press("n")
        await settle(pilot, quiet)
        assert (changed(), quiet.screen) == (before, s)

        await press(pilot, quiet, s, "install")
        await pilot.press("y")
        await wait_for(pilot, lambda: "Connected." in status(s))
        assert herdr.linked
        assert any(n.startswith("Connected") and ".bak-corral-" in n for n in notes)
        s.query_one("#herdr-install", Button).press()
        await wait_for(pilot, lambda: "Nothing to change in herdr" in notes)

        await settle(pilot, quiet)
        asked = await press(pilot, quiet, s, "remove")
        assert "-[ui.sidebar.agents]" in asked.body
        await pilot.press("y")
        await wait_for(pilot, lambda: "Not connected" in status(s))
    assert (conf.read_bytes(), herdr.linked) == (MINE, {})


async def test_settings_say_an_older_layout_and_update_it(upgraded, quiet, conf):
    async with quiet.run_test(size=(160, 60)) as pilot:
        s = await open_settings(pilot, quiet)
        assert "outdated" in status(s)
        await press(pilot, quiet, s, "install")
        await pilot.press("y")
        await wait_for(pilot, lambda: "outdated" not in status(s))
    assert layout_states(conf) == ["current"] * 3


async def test_settings_show_a_failure(quiet, conf, herdr, notes, monkeypatch):
    monkeypatch.setattr(herdr, "check_config", lambda path: "[no] thanks")
    async with quiet.run_test(size=(160, 60)) as pilot:
        s = await open_settings(pilot, quiet)
        s.query_one("#herdr-install", Button).press()
        await wait_for(pilot, lambda: any("[no] thanks" in n for n in notes))
        await settle(pilot, quiet)
        assert quiet.screen is s
        assert not s.query_one("#herdr-install", Button).disabled
    assert (conf.read_bytes(), herdr.linked) == (MINE, {})


async def test_settings_without_herdr(quiet, herdr, monkeypatch):
    def missing() -> str:
        raise HerdrError("herdr_missing", "herdr is not on PATH")

    monkeypatch.setattr(herdr, "version", missing)
    async with quiet.run_test(size=(160, 60)) as pilot:
        s = await open_settings(pilot, quiet)
        assert "herdr is not on PATH" in status(s)
        assert s.query_one("#herdr-install", Button).disabled
        assert s.query_one("#herdr-remove", Button).disabled


async def test_the_offers_switch_saves_alone(quiet, settings, herdr):
    async with quiet.run_test(size=(160, 60)) as pilot:
        s = await open_settings(pilot, quiet)
        s.query_one("#herdr-offer", Switch).value = True
        await pilot.press("ctrl+s")
        await settle(pilot, quiet)
        assert quiet.cfg.herdr_offer is True
    assert config.load_file(settings).herdr_offer is True
    assert "install = false # by hand" in settings.read_text()
    assert not herdr.linked
