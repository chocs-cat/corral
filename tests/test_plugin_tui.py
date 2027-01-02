"""The TUI's plugin look at start (DEC-33), against FakeHerdr and the stub
harnesses of tests/harness_stub.py. Each test waits on the look reaching a
state, never on a dialog not having appeared yet."""

import math
import shutil
from pathlib import Path

import pytest
from catkit_py.tui import KeysPanel

from corral import __version__, config, plugin
from corral.tui.app import CorralApp, PluginOffer
from corral.tui.settings import SettingsScreen
from tests.harness_stub import make
from tests.tui_helpers import settle, wait_for

REPO = "chocs-cat/corral"


@pytest.fixture
def stubs(tmp_path, monkeypatch):
    return make(tmp_path, monkeypatch)


@pytest.fixture
def notes(monkeypatch) -> list[str]:
    said: list[str] = []

    def notify(self, message, *, title="", **kw):
        said.append(f"{title}: {message}" if title else message)

    monkeypatch.setattr(CorralApp, "notify", notify)
    return said


def app_for(herdr, tmp_path, root, extra: str = "") -> tuple[CorralApp, Path]:
    p = tmp_path / "c.toml"
    p.write_text(f'# mine\nroot = "{root}"\n{extra}')
    return CorralApp(config.load(p), herdr, config_path=p), p


async def asking(pilot, app) -> PluginOffer:
    await wait_for(pilot, lambda: app.plugin_look_state in ("asking", "done"))
    await wait_for(pilot, lambda: isinstance(app.screen, PluginOffer))
    await wait_for(pilot, lambda: app.screen.quiet_since < math.inf)  # shown
    return app.screen


async def done(pilot, app) -> None:
    await wait_for(pilot, lambda: app.plugin_look_state == "done")
    await settle(pilot, app)


@pytest.fixture
def missing(stubs):
    stubs.install("claude")
    stubs.install("codex")
    return stubs


@pytest.mark.parametrize("key", ["i", "y"])
async def test_install_installs_both(herdr, tmp_path, root, missing, notes, key):
    app, _ = app_for(herdr, tmp_path, root)
    async with app.run_test(size=(160, 50)) as pilot:
        offer = await asking(pilot, app)
        assert offer.titles == ["Claude Code", "Codex"]
        await pilot.press(key)
        await done(pilot, app)
        assert not isinstance(app.screen, PluginOffer)
    assert plugin.status_of("claude").current
    assert plugin.status_of("codex").current
    assert f"Installed corral's plugin in Codex ({__version__})" in notes


async def test_a_dialog_opened_as_the_offer_is_goes_on_top(herdr, tmp_path, root, missing):
    app, _ = app_for(herdr, tmp_path, root)
    may_ask = app.may_ask

    async def then_a_key(wanted):
        ok = await may_ask(wanted)
        app.call_next(app.action_keys)  # as if pressed right after the check
        return ok

    app.may_ask = then_a_key
    async with app.run_test(size=(160, 50)) as pilot:
        await wait_for(pilot, lambda: len(app.screen_stack) == 3)
        assert [type(s) for s in app.screen_stack[1:]] == [PluginOffer, KeysPanel]
        app.screen.dismiss(None)
        await asking(pilot, app)
        await pilot.press("n")
        await done(pilot, app)


async def test_not_now_changes_nothing(herdr, tmp_path, root, missing):
    app, p = app_for(herdr, tmp_path, root)
    text = p.read_text()
    async with app.run_test(size=(160, 50)) as pilot:
        await asking(pilot, app)
        await pilot.press("n")
        await done(pilot, app)
    assert missing.changes("claude") == missing.changes("codex") == []
    assert p.read_text() == text


async def test_dont_ask_again_saves_the_setting_keeping_comments(
    herdr, tmp_path, root, missing, notes
):
    app, p = app_for(herdr, tmp_path, root, "plugin.install = true # mine too\n")
    async with app.run_test(size=(160, 50)) as pilot:
        await asking(pilot, app)
        await pilot.press("d")
        await done(pilot, app)
        assert app.cfg.plugin_install is False
    assert missing.changes("claude") == []
    assert config.load_file(p).plugin_install is False
    assert p.read_text().startswith("# mine\n")
    assert "plugin.install = false # mine too" in p.read_text()
    assert any("won't offer its plugin again" in n for n in notes)


async def test_a_github_install_moves_over_with_a_notification(herdr, tmp_path, root, stubs, notes):
    for name in ("claude", "codex"):
        stubs.install(name, source=REPO, ref="v0.1.0", plugin="0.1.0")
    app, _ = app_for(herdr, tmp_path, root)
    async with app.run_test(size=(160, 50)) as pilot:
        await done(pilot, app)
        assert not isinstance(app.screen, PluginOffer)
    for name, title in (("claude", "Claude Code"), ("codex", "Codex")):
        assert plugin.status_of(name).current
        assert len([n for n in notes if f"{title} came from {REPO}" in n]) == 1


async def test_a_folder_that_cant_be_written_back_is_a_notification(
    herdr, tmp_path, root, missing, notes, monkeypatch
):
    plugin.install_all()
    shutil.rmtree(plugin.folder())
    monkeypatch.setattr(plugin, "SHIPPED", tmp_path / "deleted")
    app, _ = app_for(herdr, tmp_path, root)
    async with app.run_test(size=(160, 50)) as pilot:
        await done(pilot, app)
    assert any(n.startswith("Couldn't look at corral's plugin") for n in notes)


async def test_a_failed_move_is_a_notification(herdr, tmp_path, root, stubs, notes):
    stubs.install("claude", source=REPO, ref="v0.1.0", plugin="0.1.0", fail=("add",))
    app, _ = app_for(herdr, tmp_path, root)
    async with app.run_test(size=(160, 50)) as pilot:
        await done(pilot, app)
    assert any(n.startswith("Couldn't update corral's plugin in Claude Code") for n in notes)


async def test_off_shows_nothing_and_runs_no_harness_command(herdr, tmp_path, root, missing):
    app, _ = app_for(herdr, tmp_path, root, "[plugin]\ninstall = false\n")
    async with app.run_test(size=(160, 50)) as pilot:
        await settle(pilot, app)
        assert app.plugin_look_state == ""  # never started
        assert not isinstance(app.screen, PluginOffer)
    assert missing.calls("claude") == missing.calls("codex") == []
    assert not plugin.folder().exists()


async def test_a_missing_roots_settings_screen_stays_on_top_until_closed(herdr, tmp_path, missing):
    app, _ = app_for(herdr, tmp_path, tmp_path / "gone")
    async with app.run_test(size=(160, 50)) as pilot:
        await wait_for(pilot, lambda: app.plugin_look_state == "waiting")
        assert isinstance(app.screen, SettingsScreen)
        app.screen.dismiss(None)
        offer = await asking(pilot, app)
        assert offer.titles == ["Claude Code", "Codex"]
        await pilot.press("n")
        await done(pilot, app)


async def test_install_offers_all_three_harnesses_including_agy(
    herdr, tmp_path, root, stubs, notes
):
    for name in ("claude", "codex", "agy"):
        stubs.install(name)
    app, _ = app_for(herdr, tmp_path, root)
    async with app.run_test(size=(160, 50)) as pilot:
        offer = await asking(pilot, app)
        assert offer.titles == ["Claude Code", "Codex", "Antigravity CLI"]
        title = str(offer.query_one(".title").render())
        assert title == "Install corral's plugin in Claude Code, Codex and Antigravity CLI?"
        await pilot.press("i")
        await done(pilot, app)
        assert not isinstance(app.screen, PluginOffer)
    for name in ("claude", "codex", "agy"):
        assert plugin.status_of(name).current
    assert f"Installed corral's plugin in Antigravity CLI ({__version__})" in notes
