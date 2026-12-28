"""One writer of the config file at a time: two threads that each change it both
keep their change. And the setting picking a theme saves, `tui.theme` (DEC-62)."""

import json
import threading
import tomllib
from dataclasses import replace
from pathlib import Path

import pytest

from corral import config, ops, plugin
from corral.herdr import Herdr
from corral.projects import scan


@pytest.fixture
def conf(root, tmp_path, monkeypatch) -> Path:
    monkeypatch.delenv("CORRAL_ROOT", raising=False)
    f = tmp_path / "config.toml"
    f.write_text(f'# mine\nroot = "{root}"\nfavorites = ["{root}/courses", "{root}/shop"]\n')
    return f


def pick(f: Path) -> None:
    # herdr is asked nothing: its sidebar doesn't show the theme.
    ops.set_setting(Herdr(), "tui.theme", "light", f)


def save_in_settings(f: Path) -> None:
    base = config.load_file(f)
    ops.save_settings(base, replace(base, scan_depth=5), f)


def add_favorite(f: Path) -> None:
    cfg = config.load_file(f)
    assert ops.favorite(cfg, ["shop/api"], path=f).results[0].action == "added"


def move_favorite(f: Path) -> None:
    cfg = config.load_file(f)
    res = ops.move_favorite(cfg, "shop", -1, path=f, tree=scan(cfg))
    assert res.results[0].action == "moved"


OTHERS = {
    "plugin": (plugin.stop_offering, lambda c: not c.plugin_install),
    "herdr": (ops.stop_offering_herdr, lambda c: not c.herdr_offer),
    "settings": (save_in_settings, lambda c: c.scan_depth == 5),
    "favorite": (add_favorite, lambda c: any(e.endswith("/api") for e in c.favorites)),
    "move": (move_favorite, lambda c: c.favorites[0].endswith("/shop")),
}


@pytest.mark.parametrize("pick_first", [True, False], ids=["pick first", "pick second"])
@pytest.mark.parametrize("other", OTHERS)
def test_two_changes_at_once_are_both_kept(conf, monkeypatch, other, pick_first):
    change, kept = OTHERS[other]
    first, second = (pick, change) if pick_first else (change, pick)
    real_lock, real_save = config.WRITING, config.save
    moved_on = threading.Event()  # the second waits for the first, or has finished
    errors: list[BaseException] = []

    class Lock:
        def __enter__(self):
            if not real_lock.acquire(blocking=False):
                moved_on.set()
                real_lock.acquire()

        def __exit__(self, *exc):
            real_lock.release()

    def run_second() -> None:
        try:
            second(conf)
        except BaseException as e:
            errors.append(e)
        finally:
            moved_on.set()

    thread = threading.Thread(target=run_second, daemon=True)

    def save(cfg, path):
        if thread.ident is None:  # the first has read the file: now the second starts
            thread.start()
            assert moved_on.wait(20)
        real_save(cfg, path)

    monkeypatch.setattr(config, "WRITING", Lock())
    monkeypatch.setattr(config, "save", save)
    first(conf)
    thread.join(20)
    assert not thread.is_alive()
    assert errors == []
    cfg = config.load_file(conf)
    assert cfg.tui_theme == "light"
    assert kept(cfg)


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("scan_depth = 2  # deep\n", 'scan_depth = 2  # deep\n\n[tui]\ntheme = "light"\n'),
        ('tui = { theme = "dark" } # kept\n', 'tui = { theme = "light" } # kept\n'),
        ("tui = {} # kept\n", 'tui = {theme = "light"} # kept\n'),
        (
            'tui.theme = "dark" # kept\nscan_depth = 2\n',
            'tui.theme = "light" # kept\nscan_depth = 2\n',
        ),
        ('[tui] # a\n# b\ntheme = "dark" # c\n', '[tui] # a\n# b\ntheme = "light" # c\n'),
    ],
    ids=["absent", "inline", "empty inline", "dotted", "table"],
)
def test_only_the_theme_changes_in_the_file(run, conf, monkeypatch, capsys, before, after):
    monkeypatch.setenv("CORRAL_CONFIG", str(conf))
    top = conf.read_text()
    conf.write_text(top + before)
    assert run("config", "set", "tui.theme", "light") == 0
    assert conf.read_text() == top + after
    assert run("config", "set", "tui.theme", "dark") == 0
    assert config.load_file(conf).tui_theme == "dark"
    capsys.readouterr()
    assert run("config", "show") == 0
    assert json.loads(capsys.readouterr().out)["tui"] == {"theme": "dark"}


@pytest.mark.parametrize(
    "text",
    ["tui = 1", 'tui.theme = "nord"', "tui.theme = 1", "tui.theme = []", 'tui.them = "dark"'],
)
def test_anything_else_in_the_table_is_an_error(tmp_path, text):
    f = tmp_path / "c.toml"
    f.write_text(text)
    with pytest.raises(config.ConfigError, match="tui"):
        config.load_file(f)


def test_the_default_file_mentions_it_without_setting_it():
    assert '# [tui]\n# theme = "light"\n' in config.DEFAULT_TOML
    assert "tui" not in tomllib.loads(config.DEFAULT_TOML)
