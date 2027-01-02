"""ops.save_settings: only the settings edited are written, over the config file
as it is now (DEC-6)."""

from dataclasses import replace
from pathlib import Path

import pytest

from corral import config, ops
from corral.config import (
    Config,
    ConfigError,
    ControlCenter,
    ControlTab,
    HarnessSettings,
    ModelSpec,
    Pane,
)

GEM = ModelSpec("gem", "gemini", "Gemini", ("-m", "{effort}"))
GEM_TOML = """
[[models]]
key = "gem"
tool = "gemini"
display = "Gemini"
args = ["-m", "{effort}"]
"""


@pytest.fixture
def cfg_file(tmp_path, root) -> Path:
    f = tmp_path / "config.toml"
    f.write_text(f'# mine\nroot = "{root}"\nscan_depth = 3\n')
    return f


def test_other_changes_to_the_file_are_kept(cfg_file, root):
    base = config.load_file(cfg_file)
    now = f"""\
# mine, reworded
root = "{root}"
scan_depth = 3
prune_extra = [
    "zeta",  # big
    "alpha",
]
refresh_seconds = 5
default_agents = ["gem/high"]
favorite_commands = ["/review"]
favorites = ["~/x"]

[utility]
top = "htop"

[harnesses.codex]
command = "codex update"

[plugin]
install = false

[[control_center.tabs]]
name = "Monitor"
{GEM_TOML}"""
    cfg_file.write_text(now)
    res = ops.save_settings(base, replace(base, scan_depth=5), cfg_file)
    assert cfg_file.read_text() == now.replace("scan_depth = 3", "scan_depth = 5")
    # What is returned, for the app to use, is what the file says.
    assert config.to_data(res) == config.to_data(config.load_file(cfg_file))
    assert res.path == cfg_file


@pytest.mark.parametrize(
    ("theirs", "change", "want"),
    [
        ("scan_depth = 7", {"scan_depth": 5}, lambda c: c.scan_depth == 5),
        (
            'favorite_commands = ["/theirs"]',
            {"favorite_commands": ("/mine",)},
            lambda c: c.favorite_commands == ("/mine",),
        ),
        (
            GEM_TOML,
            {"custom_models": (replace(GEM, key="own"),)},
            lambda c: [m.key for m in c.custom_models] == ["own"],
        ),
        (
            '[[control_center.tabs]]\nname = "Theirs"',
            {"control_center": ControlCenter((ControlTab("Mine"),))},
            lambda c: [t.name for t in c.control_center.tabs] == ["Mine"],
        ),
    ],
)
def test_the_edited_value_wins_and_a_list_is_one_setting(cfg_file, root, theirs, change, want):
    base = config.load_file(cfg_file)
    cfg_file.write_text(f'root = "{root}"\n{theirs}\n')
    ops.save_settings(base, replace(base, **change), cfg_file)
    assert want(config.load_file(cfg_file))


def test_settings_in_one_table_are_separate(cfg_file, root):
    base = config.load_file(cfg_file)
    cfg_file.write_text(
        f'root = "{root}"\n[utility]\nenabled = false\n'
        '[harnesses.claude]\ncommand = "claude update"\n'
    )
    edited = replace(
        base,
        utility=replace(base.utility, panes=(Pane("main", "htop"),)),
        harnesses=base.harnesses | {"codex": HarnessSettings("codex update")},
    )
    ops.save_settings(base, edited, cfg_file)
    got = config.load_file(cfg_file)
    assert got.utility == config.Utility(False, (Pane("main", "htop"),))
    assert {n: h.command for n, h in got.harnesses.items()} == {
        "claude": "claude update",
        "codex": "codex update",
        "agy": "",
    }


@pytest.mark.parametrize(
    "now",
    [
        b"scan_depth = = 3",
        b"root = '\xff'",  # not UTF-8
        b"scan_depth = 'deep'",
        b"default_agents = [1]",
        b"prune = [[]]",
        b"root = '~nosuchuser/x'",
        b"[[models]]\nkey = 'x'\ntool = 'x'\ndisplay = 'X'\nargs = 1",
        b"root = '/no/such/folder'",
        None,  # deleted
    ],
)
def test_a_file_that_no_longer_loads_is_left_alone(cfg_file, now):
    base = config.load_file(cfg_file)
    if now is None:
        cfg_file.unlink()
    else:
        cfg_file.write_bytes(now)
    with pytest.raises(ConfigError):
        ops.save_settings(base, replace(base, scan_depth=5), cfg_file)
    assert (cfg_file.read_bytes() if cfg_file.exists() else None) == now


def test_an_edit_that_no_longer_fits_the_file_is_not_saved(cfg_file):
    cfg_file.write_text(cfg_file.read_text() + GEM_TOML)
    base = config.load_file(cfg_file)
    now = cfg_file.read_text().replace("scan_depth = 3", 'default_agents = ["gem/high"]')
    cfg_file.write_text(now)
    with pytest.raises(ConfigError, match=r"unknown model 'gem'.*changed since"):
        ops.save_settings(base, replace(base, custom_models=()), cfg_file)
    assert cfg_file.read_text() == now


def test_a_file_that_did_not_exist_is_created_or_merged_into(tmp_path, root):
    f = tmp_path / "new" / "config.toml"
    base = config.load_file(f)
    edited: Config = replace(base, root=root)
    ops.save_settings(base, edited, f)
    assert config.load_file(f).root == root
    f.write_text("scan_depth = 6\n")  # as if written since `base` was loaded
    ops.save_settings(base, edited, f)
    assert (config.load_file(f).root, config.load_file(f).scan_depth) == (root, 6)


def test_control_centers_name_and_tabs_are_separate_settings(tmp_path):
    f = tmp_path / "c.toml"
    f.write_text(f'root = "{tmp_path}"\n')
    base = config.load_file(f)
    tabs = '[[control_center.tabs]]\nname = "Logs"\n'
    f.write_text(f'root = "{tmp_path}"\n[control_center]\nprefix = "★"\n{tabs}')  # meanwhile
    center = replace(base.control_center, name="Base")
    saved = ops.save_settings(base, replace(base, control_center=center), f).control_center
    assert (saved.label, [t.name for t in saved.tabs]) == ("★ Base", ["Logs"])
    assert config.load_file(f).control_center == saved
