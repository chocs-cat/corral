"""The TUI's notice of a newer corral (DEC-43). The install is a layout of
tests/install_layouts.py, and what a look found is written by the test."""

from __future__ import annotations

import subprocess
import sys
import time

import pytest
from catkit_py import notice

from corral import __version__, config, releases
from corral.tui.app import CorralApp
from corral.tui.keys import KeysBar
from tests.install_layouts import NEW
from tests.tui_helpers import settle, wait_for


@pytest.fixture
def notes(monkeypatch) -> list[str]:
    said: list[str] = []
    monkeypatch.setattr(CorralApp, "notify", lambda self, message, **kw: said.append(message))
    return said


@pytest.fixture
def make_app(herdr, tmp_path, root):
    def _make(extra: str = "", **kw) -> CorralApp:
        p = tmp_path / "c.toml"
        p.write_text(f'root = "{root}"\n[plugin]\ninstall = false\n{extra}')
        return CorralApp(config.load(p), herdr, config_path=p, **kw)

    return _make


def marked(app) -> bool:
    title = app.format_title(app.title, app.sub_title).plain
    in_bar = any(k.action == "upgrades" for k in app.query_one(KeysBar).query("FooterKey"))
    return NEW in title and in_bar


async def test_a_kept_result_is_shown_at_start(make_app, uv, looks, notes):
    releases.notices().keep(uv.detect(), NEW)
    app = make_app()
    async with app.run_test(size=(160, 40)) as pilot:
        await settle(pilot, app)
        await wait_for(pilot, lambda: marked(app))
        app.look_for_release()
        assert [n for n in notes if NEW in n and __version__ in n] == [notes[0]]
    assert looks == []  # the day's look was made


async def test_a_day_passes_while_it_is_open(make_app, uv, looks, notes, monkeypatch):
    now = [1_000_000.0]
    monkeypatch.setattr(time, "time", lambda: now[0])
    app = make_app()
    async with app.run_test(size=(160, 40)) as pilot:
        await settle(pilot, app)
        app.look_for_release()
        assert len(looks) == 1
        assert not marked(app)
        now[0] += 24 * 3600 + 1
        app.look_for_release()
        assert len(looks) == 2
        releases.notices().keep(uv.detect(), NEW)  # as that look does
        app.look_for_release()
        await wait_for(pilot, lambda: marked(app))
        assert sum(NEW in n for n in notes) == 1


async def test_the_list_doesnt_wait_for_a_look(make_app, uv, machine, monkeypatch):
    machine.script(machine.top / "python", "exec sleep 60")
    monkeypatch.setattr(sys, "executable", str(machine.top / "python"))
    monkeypatch.setattr(notice, "subprocess", subprocess)
    app = make_app()
    async with app.run_test(size=(160, 40)) as pilot:
        await settle(pilot, app)
        look = app.release_look
        try:
            assert app.query_one("#projects").row_count > 0
            assert look.poll() is None
        finally:
            look.kill()
        look.wait(10)
        app.look_for_release()
        assert app.release_look is None  # and none starts again the same day


@pytest.mark.parametrize("how", ["off", "no look"])
async def test_silence(make_app, uv, looks, notes, monkeypatch, how):
    releases.notices().keep(uv.detect(), NEW)
    tomorrow = time.time() + 24 * 3600 + 1
    monkeypatch.setattr(time, "time", lambda: tomorrow)
    app = make_app("[upgrade]\ncheck = false\n") if how == "off" else make_app(look=False)
    async with app.run_test(size=(160, 40)) as pilot:
        await settle(pilot, app)
        app.look_for_release()
        await settle(pilot, app)
        assert not marked(app)
    assert not any(NEW in n for n in notes)
    assert looks == []


async def test_turning_it_off_takes_the_mark_away(make_app, uv, tmp_path):
    releases.notices().keep(uv.detect(), NEW)
    app = make_app()
    async with app.run_test(size=(160, 40)) as pilot:
        await settle(pilot, app)
        assert NEW in app.title
        off = config.load_file(tmp_path / "c.toml")
        off.upgrade_check = False
        app.apply_settings(off)
        await settle(pilot, app)
        await wait_for(pilot, lambda: not marked(app))
        assert app.title == f"corral {__version__}"
