"""config.save: writing settings back without losing the file's comments."""

import tomllib
from dataclasses import replace
from pathlib import Path

import pytest

from corral import config
from corral.config import ConfigError, ModelSpec

HAND_WRITTEN = """\
# my corral settings
root = "~/Code"   # where my projects live

[utility]
top = "yazi"      # file manager
bottom_left = ""
bottom_right = "lazygit"

# my models
[[models]]
key = "sonnet"
tool = "claude"
display = "Sonnet"
args = ["--model", "sonnet", "--effort", "{effort}"]

[[models]]
key = "opus"   # the big one
tool = "claude"
display = "Opus"
args = ["--model", "opus", "--effort", "{effort}"]
"""


@pytest.fixture
def cfg_file(tmp_path, monkeypatch) -> Path:
    monkeypatch.delenv("CORRAL_ROOT", raising=False)
    f = tmp_path / "config.toml"
    f.write_text(HAND_WRITTEN)
    return f


def test_saving_unchanged_settings_leaves_the_file_alone(cfg_file):
    config.save(config.load_file(cfg_file), cfg_file)
    assert cfg_file.read_text() == HAND_WRITTEN


def test_edits_keep_comments_and_add_only_what_changed(cfg_file):
    c = config.load_file(cfg_file)
    c.root = Path("~/Work").expanduser()
    c.scan_depth = 2
    c.utility = config.Utility.shorthand(top="nnn")
    config.save(c, cfg_file)
    text = cfg_file.read_text()
    assert 'root = "~/Work"   # where my projects live' in text
    assert 'top = "nnn"      # file manager' in text
    assert "scan_depth = 2" in text
    assert text.index("scan_depth") < text.index("[utility]")  # a top-level key, not in a table
    assert "# my models" in text
    assert "# the big one" in text
    for untouched in ("default_agents", "refresh_seconds", "[efforts]", "prune"):
        assert untouched not in text
    assert config.to_data(config.load_file(cfg_file)) == config.to_data(c)


def test_model_edits_in_place_and_reordering(cfg_file):
    c = config.load_file(cfg_file)
    c.custom_models = (c.custom_models[0], replace(c.custom_models[1], display="Big"))
    config.save(c, cfg_file)
    assert cfg_file.read_text() == HAND_WRITTEN.replace('display = "Opus"', 'display = "Big"')

    gem = ModelSpec("gem", "gemini", "Gemini", ("--x",))
    c.custom_models = (c.custom_models[1], c.custom_models[0], gem)
    config.save(c, cfg_file)
    text = cfg_file.read_text()
    assert text.index('key = "opus"') < text.index('key = "sonnet"') < text.index('key = "gem"')
    assert 'key = "opus"   # the big one' in text
    assert "\n\n\n" not in text  # one blank line between tables
    assert [m.key for m in config.load_file(cfg_file).custom_models] == ["opus", "sonnet", "gem"]


def test_extra_skipped_folders_are_written_as_prune_extra(cfg_file):
    c = config.load_file(cfg_file)
    c.prune = c.prune | {"third_party"}
    config.save(c, cfg_file)
    assert 'prune_extra = ["third_party"]' in cfg_file.read_text()
    c.prune = frozenset({"node_modules"})  # fewer than the built-ins: the full list
    config.save(c, cfg_file)
    text = cfg_file.read_text()
    assert 'prune = ["node_modules"]' in text
    assert "prune_extra" not in text
    assert config.load_file(cfg_file).prune == {"node_modules"}


def test_a_new_file_starts_from_the_documented_template(tmp_path, monkeypatch):
    monkeypatch.delenv("CORRAL_ROOT", raising=False)
    f = tmp_path / "sub" / "config.toml"
    c = config.Config()
    c.scan_depth = 5
    config.save(c, f)
    text = f.read_text()
    assert "# corral configuration" in text
    assert "scan_depth = 5" in text
    assert config.load_file(f).scan_depth == 5


def test_invalid_settings_are_refused_before_writing(cfg_file):
    c = config.load_file(cfg_file)
    c.default_agents = ("ghost/high",)
    with pytest.raises(ConfigError, match="unknown model 'ghost'"):
        config.save(c, cfg_file)
    assert cfg_file.read_text() == HAND_WRITTEN


def test_a_symlinked_config_stays_a_symlink(tmp_path, cfg_file):
    link = tmp_path / "link.toml"
    link.symlink_to(cfg_file)
    c = config.load_file(link)
    c.scan_depth = 4
    config.save(c, link)
    assert link.is_symlink()
    assert config.load_file(cfg_file).scan_depth == 4


def test_load_file_ignores_the_root_override(cfg_file, monkeypatch):
    monkeypatch.setenv("CORRAL_ROOT", "/elsewhere")
    assert config.load(cfg_file).root == Path("/elsewhere")
    assert config.load_file(cfg_file).root == Path("~/Code").expanduser()


def test_nested_folders_changes_only_its_line(tmp_path, monkeypatch):
    monkeypatch.delenv("CORRAL_ROOT", raising=False)
    f = tmp_path / "config.toml"
    f.write_text(config.DEFAULT_TOML)
    c = config.load_file(f)
    c.nested_folders = True
    config.save(c, f)
    want = config.DEFAULT_TOML.replace("nested_folders = false", "nested_folders = true")
    assert f.read_text() == want


def test_default_nested_folders_is_not_added_to_a_file_without_it(cfg_file):
    c = config.load_file(cfg_file)
    assert c.nested_folders is False
    config.save(c, cfg_file)
    assert "nested_folders" not in cfg_file.read_text()  # DEC-6


# --- [utility]: the shorthand or the pane list (DEC-27) ----------------------

PANE_LIST = """\
root = "~/Code"

[utility]
# two side by side
[[utility.panes]]
name = "files"   # the file manager
command = "yazi"
focus = false

[[utility.panes]]
# a shell, no command
name = "shell"
split = "files"
direction = "right"
percent = 40
"""


def save_and_reload(c: config.Config, f: Path) -> str:
    config.save(c, f)
    assert config.load_file(f).utility == c.utility
    return f.read_text()


def test_a_pane_list_saved_unchanged_stays_byte_identical(tmp_path, monkeypatch):
    monkeypatch.delenv("CORRAL_ROOT", raising=False)
    f = tmp_path / "c.toml"
    f.write_text(PANE_LIST)
    config.save(config.load_file(f), f)
    assert f.read_text() == PANE_LIST


def test_changing_a_command_keeps_each_form(cfg_file, tmp_path, monkeypatch):
    c = config.load_file(cfg_file)
    c.utility = config.Utility.shorthand(top="nnn")
    text = save_and_reload(c, cfg_file)
    assert text == HAND_WRITTEN.replace('top = "yazi"', 'top = "nnn"')

    f = tmp_path / "c.toml"
    f.write_text(PANE_LIST)
    c = config.load_file(f)
    files, shell = c.utility.panes
    c.utility = replace(c.utility, panes=(replace(files, command="nnn"), shell))
    text = save_and_reload(c, f)
    want = PANE_LIST.replace('command = "yazi"', 'command = "nnn"')
    assert text == want.replace("percent = 40\n", 'percent = 40\ncommand = ""\n')


def test_a_layout_the_shorthand_cant_say_turns_the_file_into_a_list(cfg_file):
    c = config.load_file(cfg_file)
    extra = config.Pane("more", "htop", "top", "right", 30)
    c.utility = replace(c.utility, panes=(*c.utility.panes, extra))
    text = save_and_reload(c, cfg_file)
    assert "[[utility.panes]]" in text
    table = tomllib.loads(text)["utility"]
    assert not set(config.SHORTHAND_KEYS) & set(table)
    assert [p["name"] for p in table["panes"]] == ["top", "bottom_left", "bottom_right", "more"]
    assert "percent = 30\n\n# my models\n[[models]]" in text  # still leads into the models
    assert "# the big one" in text


def test_a_list_that_fits_the_shorthand_stays_a_list(tmp_path, monkeypatch):
    monkeypatch.delenv("CORRAL_ROOT", raising=False)
    f = tmp_path / "c.toml"
    f.write_text(config.DEFAULT_TOML)
    c = config.load_file(f)
    c.utility = config.Utility.shorthand(top="nnn")
    text = save_and_reload(c, f)
    assert text == config.DEFAULT_TOML.replace('command = "yazi"', 'command = "nnn"')


def test_a_file_without_utility_gets_only_what_differs(tmp_path, monkeypatch):
    monkeypatch.delenv("CORRAL_ROOT", raising=False)
    f = tmp_path / "c.toml"
    f.write_text('root = "~/Code"\n')
    c = config.load_file(f)
    c.utility = config.Utility.shorthand(bottom_right="tig")
    assert save_and_reload(c, f) == 'root = "~/Code"\n\n[utility]\nbottom_right = "tig"\n'

    f.write_text('root = "~/Code"\n')
    c.utility = config.Utility(enabled=False, panes=(config.Pane("main"),))
    text = save_and_reload(c, f)
    assert tomllib.loads(text)["utility"] == {
        "enabled": False,
        "panes": [{"name": "main", "command": ""}],
    }


def test_reordering_panes_reuses_each_table(tmp_path, monkeypatch):
    monkeypatch.delenv("CORRAL_ROOT", raising=False)
    f = tmp_path / "c.toml"
    f.write_text(PANE_LIST)
    c = config.load_file(f)
    files, shell = c.utility.panes
    c.utility = replace(
        c.utility,
        panes=(
            replace(shell, split=None, direction=None, percent=None),
            replace(files, split="shell", direction="down", percent=60),
        ),
    )
    text = save_and_reload(c, f)
    assert text.index("# a shell, no command") < text.index('name = "files"   # the file manager')
    assert "\n\n\n" not in text
    first = tomllib.loads(text)["utility"]["panes"][0]
    assert first == {"name": "shell", "command": ""}  # split, direction and percent removed


def test_the_template_is_the_default_layout_as_a_list():
    assert config.from_dict(tomllib.loads(config.DEFAULT_TOML)).utility == config.Utility()
    assert "[[utility.panes]]" in config.DEFAULT_TOML
    assert not set(config.SHORTHAND_KEYS) & set(tomllib.loads(config.DEFAULT_TOML)["utility"])


# --- inline tables a save has to restructure (DEC-29, #68) -------------------


def save_text(tmp_path, text: str, change) -> str:
    """Write `text`, load it, apply `change`, save; the result must parse and
    reload to the settings saved."""
    f = tmp_path / "c.toml"
    f.write_text(text)
    c = config.load_file(f)
    change(c)
    config.save(c, f)
    out = f.read_text()
    tomllib.loads(out)
    assert config.to_data(config.load_file(f)) == config.to_data(c)
    return out


INLINE_UTILITY = """\
root = "~/Code"
utility = { top = "yazi" }
scan_depth = 3
# the upgrade command
[harnesses.claude]
command = "claude update"
"""


def add_pane(c: config.Config) -> None:
    extra = config.Pane("more", "htop", "top", "right", 30)
    c.utility = replace(c.utility, panes=(*c.utility.panes, extra))


def test_an_inline_utility_becomes_a_table_when_panes_are_added(tmp_path, monkeypatch):
    monkeypatch.delenv("CORRAL_ROOT", raising=False)
    text = save_text(tmp_path, INLINE_UTILITY, add_pane)
    assert "utility = {" not in text
    assert "\n\n[utility]\n[[utility.panes]]\n" in text
    assert text.count("[[utility.panes]]") == 4
    assert not set(config.SHORTHAND_KEYS) & set(tomllib.loads(text)["utility"])
    assert text.index("scan_depth = 3") < text.index("[utility]")  # still top-level
    assert "# the upgrade command" in text
    assert '[harnesses.claude]\ncommand = "claude update"' in text


INLINE_PANES = (
    'root = "~/Code"\n'
    "\n"
    "[utility]\n"
    'panes = [{ name = "files", command = "yazi" }, '
    '{ name = "shell", split = "files", direction = "right", percent = 40 }]\n'
)


def swap_panes(c: config.Config) -> None:
    files, shell = c.utility.panes
    c.utility = replace(
        c.utility,
        panes=(
            replace(shell, split=None, direction=None, percent=None),
            replace(files, split="shell", direction="down", percent=60),
        ),
    )


def test_inline_panes_become_tables_when_reordered(tmp_path, monkeypatch):
    monkeypatch.delenv("CORRAL_ROOT", raising=False)
    text = save_text(tmp_path, INLINE_PANES, swap_panes)
    assert "panes = [" not in text
    assert text.count("[[utility.panes]]") == 2
    assert text.index('name = "shell"') < text.index('name = "files"')


def test_inline_panes_become_tables_when_a_pane_is_added(tmp_path, monkeypatch):
    monkeypatch.delenv("CORRAL_ROOT", raising=False)

    def add(c: config.Config) -> None:
        extra = config.Pane("log", "tail -f x", "shell", "down", 30)
        c.utility = replace(c.utility, panes=(*c.utility.panes, extra))

    text = save_text(tmp_path, INLINE_PANES, add)
    assert "panes = [" not in text
    assert text.count("[[utility.panes]]") == 3


def test_inline_panes_become_tables_when_a_pane_is_removed(tmp_path, monkeypatch):
    monkeypatch.delenv("CORRAL_ROOT", raising=False)

    def remove(c: config.Config) -> None:
        c.utility = replace(c.utility, panes=c.utility.panes[:1])

    text = save_text(tmp_path, INLINE_PANES, remove)
    assert "panes = [" not in text
    assert text.count("[[utility.panes]]") == 1
    assert "shell" not in text


def test_an_inline_utility_with_inline_panes_becomes_tables(tmp_path, monkeypatch):
    monkeypatch.delenv("CORRAL_ROOT", raising=False)
    text = INLINE_PANES.replace("\n[utility]\npanes = [", "utility = { panes = [").replace(
        "40 }]\n", "40 }] }\n"
    )
    assert "utility = { panes = [{" in text
    text = save_text(tmp_path, text, swap_panes)
    assert "utility = {" not in text
    assert "panes = [" not in text
    assert 'root = "~/Code"\n\n[utility]\n' in text
    assert text.count("[[utility.panes]]") == 2


INLINE_MODELS = (
    'root = "~/Code"\n'
    'models = [{ key = "gem", tool = "gemini", display = "Gemini", args = ["--x"] }, '
    '{ key = "big", tool = "claude", display = "Big", args = [] }]\n'
)


@pytest.mark.parametrize(
    ("change", "keys"),
    [
        (
            lambda ms: (*ms, ModelSpec("mini", "codex", "Mini", ("-m", "mini"))),
            ["gem", "big", "mini"],
        ),
        (lambda ms: ms[:1], ["gem"]),
        (lambda ms: ms[::-1], ["big", "gem"]),
    ],
    ids=["added", "removed", "reordered"],
)
def test_inline_models_become_tables(tmp_path, monkeypatch, change, keys):
    monkeypatch.delenv("CORRAL_ROOT", raising=False)

    def edit(c: config.Config) -> None:
        c.custom_models = change(c.custom_models)

    text = save_text(tmp_path, INLINE_MODELS, edit)
    assert "models = [" not in text
    assert text.count("[[models]]") == len(keys)
    assert [m["key"] for m in tomllib.loads(text)["models"]] == keys
    assert "\n\n[[models]]" in text  # one blank line before each
    assert "\n\n\n" not in text
    assert text.startswith('root = "~/Code"\n')


def test_value_only_edits_keep_inline_tables_inline(tmp_path, monkeypatch):
    monkeypatch.delenv("CORRAL_ROOT", raising=False)

    def command(c: config.Config) -> None:
        files, shell = c.utility.panes
        c.utility = replace(c.utility, panes=(replace(files, command="nnn"), shell))

    text = save_text(tmp_path, INLINE_PANES, command)
    assert "panes = [{" in text
    assert "[[" not in text
    assert 'command = "nnn"' in text

    def display(c: config.Config) -> None:
        gem, big = c.custom_models
        c.custom_models = (replace(gem, display="Gem"), big)

    text = save_text(tmp_path, INLINE_MODELS, display)
    assert "models = [{" in text
    assert "[[" not in text
    assert 'display = "Gem"' in text

    def top(c: config.Config) -> None:
        c.utility = config.Utility.shorthand(top="htop")

    text = save_text(tmp_path, INLINE_UTILITY, top)
    assert text == INLINE_UTILITY.replace('{ top = "yazi" }', '{ top = "htop" }')


# --- dotted keys a save has to restructure (DEC-30, #72) ---------------------

DOTTED_TOP = 'root = "~/Code"\nutility.top = "yazi"\nscan_depth = 2\n'


def to_grid(c: config.Config) -> None:
    grid = next(p for p in config.PRESETS if p.key == "grid")
    c.utility = replace(c.utility, panes=config.reshape(c.utility.panes, grid.panes))


def test_a_dotted_utility_becomes_a_table_when_switched_to_a_list(tmp_path, monkeypatch):
    monkeypatch.delenv("CORRAL_ROOT", raising=False)
    text = save_text(tmp_path, DOTTED_TOP, to_grid)
    assert "\n\n[utility]\n[[utility.panes]]\n" in text
    assert "utility." not in text.replace("[utility.panes]", "")
    assert text.index("scan_depth = 2") < text.index("[utility]")  # still top-level
    assert tomllib.loads(text)["scan_depth"] == 2
    assert text.count("[[utility.panes]]") == 4


def test_adjacent_dotted_lines_at_the_end_become_a_table(tmp_path, monkeypatch):
    monkeypatch.delenv("CORRAL_ROOT", raising=False)
    text = 'root = "~/Code"\nscan_depth = 2\nutility.top = "yazi"\nutility.bottom_left = "htop"\n'
    text = save_text(tmp_path, text, add_pane)
    assert text.startswith('root = "~/Code"\nscan_depth = 2\n\n[utility]\n[[utility.panes]]\n')
    assert "utility." not in text.replace("[utility.panes]", "")
    assert [p["command"] for p in tomllib.loads(text)["utility"]["panes"]][:2] == ["yazi", "htop"]


def test_dotted_lines_split_by_a_bare_key_become_one_table(tmp_path, monkeypatch):
    monkeypatch.delenv("CORRAL_ROOT", raising=False)
    text = 'root = "~/Code"\nutility.top = "yazi"\nscan_depth = 2\nutility.enabled = true\n'
    text = save_text(tmp_path, text, add_pane)
    assert text.startswith('root = "~/Code"\nscan_depth = 2\n\n[utility]\nenabled = true\n')
    assert "utility." not in text.replace("[utility.panes]", "")
    assert tomllib.loads(text)["utility"]["enabled"] is True


DOTTED_PANES = (
    'root = "~/Code"\n'
    'utility.panes = [{ name = "files", command = "yazi" }, '
    '{ name = "shell", split = "files", direction = "right", percent = 40 }]\n'
    "scan_depth = 2\n"
)


def test_dotted_panes_become_tables_when_rebuilt(tmp_path, monkeypatch):
    monkeypatch.delenv("CORRAL_ROOT", raising=False)

    def add(c: config.Config) -> None:
        extra = config.Pane("log", "tail -f x", "shell", "down", 30)
        c.utility = replace(c.utility, panes=(*c.utility.panes, extra))

    text = save_text(tmp_path, DOTTED_PANES, add)
    assert text.startswith('root = "~/Code"\nscan_depth = 2\n\n[utility]\n[[utility.panes]]\n')
    assert "panes = [" not in text
    assert text.count("[[utility.panes]]") == 3


def test_a_comment_above_dotted_keys_stays_where_it_was(tmp_path, monkeypatch):
    monkeypatch.delenv("CORRAL_ROOT", raising=False)
    text = (
        'root = "~/Code"\n'
        "# my utility tab\n"
        'utility.top = "yazi"  # file manager\n'
        "scan_depth = 2\n"
        "\n"
        "# the upgrade command\n"
        "[harnesses.claude]\n"
        'command = "claude update"\n'
    )
    text = save_text(tmp_path, text, add_pane)
    assert text.startswith('root = "~/Code"\n# my utility tab\nscan_depth = 2\n\n')
    assert '# the upgrade command\n[harnesses.claude]\ncommand = "claude update"\n' in text
    assert "\n\n[utility]\n[[utility.panes]]\n" in text
    assert "\n\n\n" not in text


@pytest.mark.parametrize(
    ("text", "change"),
    [
        (DOTTED_TOP, lambda c: setattr(c, "utility", config.Utility.shorthand(top="htop"))),
        (
            DOTTED_TOP,
            lambda c: setattr(c, "utility", config.Utility.shorthand(bottom_left="btop")),
        ),
        (DOTTED_TOP, lambda c: setattr(c, "utility", replace(c.utility, enabled=False))),
        (
            DOTTED_PANES + "utility.enabled = true\n",
            lambda c: setattr(
                c,
                "utility",
                replace(
                    c.utility,
                    panes=(replace(c.utility.panes[0], command="nnn"), c.utility.panes[1]),
                ),
            ),
        ),
    ],
    ids=["changed-top", "added-bottom-left", "disabled", "pane-value"],
)
def test_saves_that_add_no_table_keep_dotted_keys(tmp_path, monkeypatch, text, change):
    monkeypatch.delenv("CORRAL_ROOT", raising=False)
    out = save_text(tmp_path, text, change)
    assert "utility." in out
    assert "[utility" not in out
    assert out.startswith('root = "~/Code"\n')


@pytest.mark.parametrize(
    ("text", "head"),
    [
        (
            'root = "~/Code"\nutility.top = "yazi"\n# between\nutility.bottom_left = "x"\n'
            "scan_depth = 2\n",
            'root = "~/Code"\n# between\nscan_depth = 2\n\n[utility]\n',
        ),
        (
            'utility.top = "yazi"\n\nroot = "~/Code"\nscan_depth = 2\n',
            'root = "~/Code"\nscan_depth = 2\n\n[utility]\n',
        ),
        (
            'root = "~/Code"\n\nutility.top = "yazi"\nutility.bottom_left = "x"\n'
            "\nscan_depth = 2\n",
            'root = "~/Code"\n\nscan_depth = 2\n\n[utility]\n',
        ),
    ],
    ids=["comment-between", "file-start", "own-paragraph"],
)
def test_removed_dotted_lines_leave_no_extra_blank_lines(tmp_path, monkeypatch, text, head):
    monkeypatch.delenv("CORRAL_ROOT", raising=False)
    out = save_text(tmp_path, text, add_pane)
    assert out.startswith(head + "[[utility.panes]]\n")
    assert "\n\n\n" not in out


DOTTED_HARNESS = 'root = "~/Code"\nharnesses.claude.command = "claude --y"\nscan_depth = 2\n'


def test_a_dotted_harnesses_becomes_a_table_when_a_harness_is_added(tmp_path, monkeypatch):
    monkeypatch.delenv("CORRAL_ROOT", raising=False)

    def codex(c: config.Config) -> None:
        c.harnesses["codex"] = config.HarnessSettings("codex --up")

    text = save_text(tmp_path, DOTTED_HARNESS, codex)
    assert text.startswith('root = "~/Code"\nscan_depth = 2\n\n[harnesses]\n')
    assert '[harnesses]\nclaude.command = "claude --y"\n\n[harnesses.codex]\n' in text
    assert "harnesses." not in text.replace("[harnesses.codex]", "")
    assert tomllib.loads(text)["scan_depth"] == 2


def test_a_changed_dotted_harness_command_stays_dotted(tmp_path, monkeypatch):
    monkeypatch.delenv("CORRAL_ROOT", raising=False)

    def claude(c: config.Config) -> None:
        c.harnesses["claude"] = config.HarnessSettings("claude upgrade")

    text = save_text(tmp_path, DOTTED_HARNESS, claude)
    assert text == DOTTED_HARNESS.replace("claude --y", "claude upgrade")


# --- [[control_center.tabs]] (DEC-31) ----------------------------------------

Tab = config.ControlTab
AGENT = '{ agent = "opus/high" }'

CONTROL_FORMS = {
    "tables": """\
root = "~/Code"

# for logs
[[control_center.tabs]]  # first
name = "Logs"   # its label
command = "tail -f x"

# for reviews
[[control_center.tabs]]
agent = "opus/high"
color = "red"

# for writing
[[control_center.tabs]]
agent = "opus/high"
# the writer

# the upgrade command
[harnesses.claude]
command = "claude update"
""",
    "array": f"""\
[control_center]
tabs = [
    # for logs
    {{ name = "Logs", command = "tail -f x" }},
    # for reviews
    {AGENT},  # not {AGENT}
    # for writing
    {AGENT},  # the writer
]

# the upgrade command
[harnesses.claude]
command = "claude update"
""",
    "inline": f"""\
control_center = {{ tabs = [{{ name = "Logs", command = "tail -f x" }}, {AGENT}, {AGENT}] }}
# the upgrade command
harnesses.claude.command = "claude update"
scan_depth = 2
""",
    "dotted": f"""\
control_center.tabs = [{{ name = "Logs", command = "tail -f x" }}, {AGENT}, {AGENT}]
# the upgrade command
harnesses.claude.command = "claude update"
scan_depth = 2
""",
    "split": """\
[[control_center.tabs]]
name = "Logs"
command = "tail -f x"

# the upgrade command
[harnesses.claude]
command = "claude update"

[[control_center.tabs]]
agent = "opus/high"

[[control_center.tabs]]
agent = "opus/high"
""",
}

TAB_CHANGES = {
    "added": lambda t: (*t, Tab("New", command='say "hi"', folder="~/x")),
    "added-unnamed": lambda t: (Tab(agent="opus/high"), *t),
    "changed": lambda t: (replace(t[0], command="", agent="sonnet"), t[1], t[2]),
    "folder-set": lambda t: (t[0], t[1], replace(t[2], folder="/srv")),
    "reordered": lambda t: t[::-1],
    "reordered-and-changed": lambda t: (replace(t[2], folder="/srv"), t[0], t[1]),
    "removed": lambda t: (t[0], t[2]),
    "emptied": lambda t: (),
}


def with_tabs(change):
    def edit(c: config.Config) -> None:
        c.control_center = config.ControlCenter(change(c.control_center.tabs))

    return edit


@pytest.mark.parametrize("change", TAB_CHANGES.values(), ids=TAB_CHANGES)
@pytest.mark.parametrize("text", CONTROL_FORMS.values(), ids=CONTROL_FORMS)
def test_control_center_changes_reload_from_every_form(tmp_path, text, change):
    out = save_text(tmp_path, text, with_tabs(change))
    assert "# the upgrade command\n" in out
    assert ("control_center" in out) == (change is not TAB_CHANGES["emptied"])


@pytest.mark.parametrize("text", CONTROL_FORMS.values(), ids=CONTROL_FORMS)
def test_saving_other_settings_keeps_the_control_center_tabs(tmp_path, text):
    assert save_text(tmp_path, text, lambda c: None) == text

    def others(c: config.Config) -> None:
        to_grid(c)
        c.scan_depth = 5
        c.hide_models = frozenset({"sol"})
        c.harnesses["codex"] = config.HarnessSettings("codex --up")

    save_text(tmp_path, text, others)


@pytest.mark.parametrize("form", ["tables", "array"])
def test_control_center_tabs_keep_their_own_comments(tmp_path, form):
    text = save_text(tmp_path, CONTROL_FORMS[form], with_tabs(lambda t: (t[2], t[0], t[1])))
    notes = ["# for writing", "# the writer", "# for logs", "# for reviews", "# the upgrade"]
    assert sorted(notes, key=text.index) == notes
    assert "\n\n\n" not in text

    # Of two tabs with the same spec, the one removed takes its comments.
    text = save_text(tmp_path, CONTROL_FORMS[form], with_tabs(lambda t: (t[0], t[2])))
    assert "# for reviews" not in text
    assert all(n in text for n in ("# for logs", "# for writing", "# the writer", "# the upgrade"))


def test_changing_a_control_center_tab_changes_only_its_lines(tmp_path):
    text = CONTROL_FORMS["tables"]
    out = save_text(tmp_path, text, with_tabs(lambda t: (t[0], replace(t[1], folder="/srv"), t[2])))
    assert out == text.replace('color = "red"\n', 'color = "red"\nfolder = "/srv"\n')


def test_saving_twice_from_one_config_matches_the_file_as_it_is_now(tmp_path):
    f = tmp_path / "c.toml"
    f.write_text(CONTROL_FORMS["tables"])
    c = config.load_file(f)
    logs, review, _ = c.control_center.tabs
    c.control_center = config.ControlCenter((review, logs))
    config.save(c, f)
    c.control_center = config.ControlCenter((logs, replace(review, folder="/srv")))
    config.save(c, f)
    text = f.read_text()
    assert text.index("# for logs") < text.index('"Logs"') < text.index("# for reviews")
    assert config.load_file(f).control_center == c.control_center


@pytest.mark.parametrize("text", [HAND_WRITTEN, 'root = "~/Code"', "", config.DEFAULT_TOML])
def test_the_first_control_center_tabs_come_under_one_comment(tmp_path, text):
    f = tmp_path / "c.toml"
    f.write_text(text)
    new = Tab("New", command="x")
    for tabs in ((new,), (Tab(agent="opus"), new), (), (new,)):
        c = config.load_file(f)
        c.control_center = config.ControlCenter(tabs)
        config.save(c, f)
        assert config.load_file(f).control_center.tabs == tabs
        assert f.read_text().count(config.TABS_COMMENT) == (1 if tabs else 0)
    assert f.read_text().startswith(text)
    assert f.read_text().endswith(
        config.TABS_COMMENT + '[[control_center.tabs]]\nname = "New"\ncommand = "x"\n'
    )


def test_a_tab_whose_model_is_hidden_is_refused_before_writing(tmp_path):
    f = tmp_path / "c.toml"
    f.write_text(CONTROL_FORMS["tables"])
    c = config.load_file(f)
    c.hide_models = frozenset({"opus"})
    with pytest.raises(ConfigError, match=r"control_center\.tabs\[1\]: agent: unknown model"):
        config.save(c, f)
    assert f.read_text() == CONTROL_FORMS["tables"]


# --- favorites (DEC-32) --------------------------------------------------------

FAVORITE_FORMS = {
    "standard": """\
# mine
root = "~/Code"
favorites = ["~/Code/shop/api", "/srv/notes"]  # top first

[utility]
top = "nnn"
""",
    "inline": """\
root = "~/Code"
favorites = ["~/Code/shop/api", "/srv/notes"]
utility = { top = "nnn" }
""",
    "dotted": """\
root = "~/Code"
favorites = ["~/Code/shop/api", "/srv/notes"]
utility.top = "nnn"
""",
    "tables-last": """\
favorites = ["~/Code/shop/api", "/srv/notes"]

[[control_center.tabs]]
name = "Logs"
command = "tail -f x"
""",
}
FAVORITE_CHANGES = {
    "added": ("~/Code/shop/api", "/srv/notes", "~"),
    "removed": ("/srv/notes",),
    "reordered": ("/srv/notes", "~/Code/shop/api"),
    "emptied": (),
}


@pytest.mark.parametrize("new", FAVORITE_CHANGES.values(), ids=FAVORITE_CHANGES)
@pytest.mark.parametrize("text", FAVORITE_FORMS.values(), ids=FAVORITE_FORMS)
def test_favorites_changes_reload_from_every_form(tmp_path, text, new):
    f = tmp_path / "c.toml"
    f.write_text(text)
    c = config.load_file(f)
    c.favorites = new
    config.save(c, f)
    out = f.read_text()
    again = config.load_file(f)
    assert again.favorites == new
    assert config.to_data(again) == config.to_data(c)
    other = [line for line in text.splitlines() if not line.startswith("favorites")]
    assert [line for line in out.splitlines() if not line.startswith("favorites")] == other


@pytest.mark.parametrize("text", FAVORITE_FORMS.values(), ids=FAVORITE_FORMS)
def test_favorites_saved_unchanged_stay_byte_identical(tmp_path, text):
    f = tmp_path / "c.toml"
    f.write_text(text.replace('"/srv/notes"]', '"/srv/notes", "~/Code/shop/api"]'))  # a repeat
    before = f.read_text()
    config.save(config.load_file(f), f)
    assert f.read_text() == before


@pytest.mark.parametrize("text", [HAND_WRITTEN, 'root = "~/Code"\n', ""])
def test_a_first_favorite_is_a_top_level_key(tmp_path, text):
    f = tmp_path / "c.toml"
    f.write_text(text)
    c = config.load_file(f)
    config.save(c, f)
    assert f.read_text() == text  # no favorites: saves as before
    c.favorites = ("~/Code/shop/api",)
    config.save(c, f)
    out = f.read_text()
    assert 'favorites = ["~/Code/shop/api"]' in out
    assert config.load_file(f).favorites == ("~/Code/shop/api",)
    if "[" in text:
        assert out.index("favorites") < out.index("[utility]")
    assert out.replace('favorites = ["~/Code/shop/api"]\n', "") == text


@pytest.mark.parametrize("name", ["Boss", ""])
def test_the_orchestrator_tab_is_written_once_changed(cfg_file, name):
    before = cfg_file.read_text()
    c = config.load_file(cfg_file)
    config.save(c, cfg_file)
    assert cfg_file.read_text() == before  # the default isn't added
    c.orchestrator_tab = name
    config.save(c, cfg_file)
    assert config.load_file(cfg_file).orchestrator_tab == name
    assert cfg_file.read_text().replace(f'orchestrator_tab = "{name}"\n', "") == before


@pytest.mark.parametrize("new", [("/b", "/corral:orchestrator"), ()], ids=["reordered", "emptied"])
@pytest.mark.parametrize("text", FAVORITE_FORMS.values(), ids=FAVORITE_FORMS)
def test_favorite_commands_are_written_once_changed(tmp_path, text, new):
    f = tmp_path / "c.toml"
    f.write_text(text)
    c = config.load_file(f)
    config.save(c, f)
    assert f.read_text() == text  # the default isn't added
    for commands in (new, ("/only",)):  # a new key, then one the file has
        c.favorite_commands = commands
        config.save(c, f)
        assert config.to_data(config.load_file(f)) == config.to_data(c)
    lines = f.read_text().splitlines()
    assert [ln for ln in lines if not ln.startswith("favorite_commands")] == text.splitlines()


@pytest.mark.parametrize(
    "crew",
    [
        "",
        '[crew]\nfinished = "close"  # mine\n',
        'crew = { finished = "close" }\n',
        'crew.finished = "close"\nscan_depth = 4\n',
    ],
    ids=["absent", "table", "inline", "dotted"],
)
def test_the_crew_setting_is_written_once_changed(tmp_path, crew):
    f = tmp_path / "c.toml"
    text = '# mine\nroot = "~/Code"\n' + crew
    f.write_text(text)
    c = config.load_file(f)
    config.save(c, f)
    assert f.read_text() == text  # the default isn't added
    for value in ("keep", "close"):
        c.crew_finished = value
        config.save(c, f)
        assert "group" not in f.read_text()
        assert config.to_data(config.load_file(f)) == config.to_data(c)
    if crew:
        assert f.read_text() == text
    for value in (False, True):
        c.crew_group = value
        config.save(c, f)
        assert "pr_toasts" not in f.read_text()
        assert config.to_data(config.load_file(f)) == config.to_data(c)
    for value in (True, False):
        c.crew_pr_toasts = value
        config.save(c, f)
        assert config.load_file(f).crew_pr_toasts is value
        assert config.to_data(config.load_file(f)) == config.to_data(c)
