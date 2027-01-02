import json
import re
import subprocess
import tomllib
from dataclasses import replace
from pathlib import Path

import pytest

from corral import cli, config, plugin
from corral.config import ConfigError


def test_defaults_without_a_file(tmp_path, monkeypatch):
    monkeypatch.delenv("CORRAL_ROOT", raising=False)
    cfg = config.load(tmp_path / "missing.toml")
    assert cfg.path is None
    assert cfg.root == Path("~/Code").expanduser()
    assert cfg.model("sonnet").args_for("high") == ["--model", "sonnet", "--effort", "high"]


def test_xdg_path(monkeypatch, tmp_path):
    monkeypatch.delenv("CORRAL_CONFIG", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert config.config_path() == tmp_path / "corral" / "config.toml"
    monkeypatch.delenv("XDG_CONFIG_HOME")
    assert config.config_path() == Path("~/.config/corral/config.toml").expanduser()
    monkeypatch.setenv("CORRAL_CONFIG", "/x/y.toml")
    assert config.config_path() == Path("/x/y.toml")


def test_default_toml_round_trips(tmp_path, monkeypatch):
    monkeypatch.delenv("CORRAL_ROOT", raising=False)
    f = tmp_path / "c.toml"
    f.write_text(config.DEFAULT_TOML)
    cfg = config.load(f)
    assert cfg.path == f
    assert cfg.models == config.builtin_models()
    assert cfg.utility == config.Utility()
    assert cfg.nested_folders is False


@pytest.mark.parametrize(
    ("body", "name"),
    [("", "💎"), ('orchestrator_tab = " Boss "\n', "Boss"), ('orchestrator_tab = " "\n', "")],
)
def test_orchestrator_tab(tmp_path, body, name):
    f = tmp_path / "c.toml"
    f.write_text(body)
    assert config.load(f).orchestrator_tab == name


@pytest.mark.parametrize(
    ("body", "commands"),
    [
        ("", ("/corral:orchestrator",)),
        ("favorite_commands = []\n", ()),
        ('favorite_commands = ["/b x", "fix the tests"]\n', ("/b x", "fix the tests")),
    ],
)
def test_favorite_commands(tmp_path, body, commands):
    f = tmp_path / "c.toml"
    f.write_text(body)
    assert config.load(f).favorite_commands == commands


def test_nested_folders(tmp_path):
    f = tmp_path / "c.toml"
    f.write_text("nested_folders = true\n")
    cfg = config.load_file(f)
    assert cfg.nested_folders is True
    assert config.from_dict(config.to_data(cfg)).nested_folders is True
    assert config.Config().nested_folders is False


def test_file_values_and_root_precedence(tmp_path, monkeypatch):
    f = tmp_path / "c.toml"
    f.write_text("""
root = "/from/file"
prune_extra = ["third_party"]
default_agents = ["luna/high"]
[efforts]
gemini = ["low", "high"]  # no longer read
[[models]]
key = "luna"
tool = "codex"
display = "Luna"
args = "-m gpt-5.6-luna -c model_reasoning_effort={effort}"
""")
    monkeypatch.delenv("CORRAL_ROOT", raising=False)
    cfg = config.load(f)
    assert cfg.root == Path("/from/file")
    assert "third_party" in cfg.prune
    assert "node_modules" in cfg.prune
    assert cfg.model("luna").args_for("high")[-1] == "model_reasoning_effort=high"
    assert cfg.efforts_for("gemini") == config.FALLBACK_EFFORTS  # no built-in gemini model
    assert cfg.efforts_for("claude") == list(config.CLAUDE_EFFORTS)
    assert cfg.efforts_of(cfg.model("luna")) == list(config.CODEX_EFFORTS)  # Sol's

    monkeypatch.setenv("CORRAL_ROOT", "/from/env")
    assert config.load(f).root == Path("/from/env")
    assert config.load(f, root="/from/flag").root == Path("/from/flag")


@pytest.mark.parametrize(
    ("body", "msg"),
    [
        ('[[models]]\nkey="a"\ntool="claude"\n', "display is required"),
        (
            '[[models]]\nkey="a"\ntool="c"\ndisplay="A"\n[[models]]\nkey="a"\ntool="c"\ndisplay="B"\n',
            "duplicate",
        ),
        ('default_agents = ["nope/high"]\n', "unknown model 'nope'"),
        ("root = 3\n", "root: expected str"),
        ('nested_folders = "yes"\n', "nested_folders: expected bool"),
        ("root = \n", "Invalid"),
        ("orchestrator_tab = 3\n", "orchestrator_tab: expected str"),
        ('orchestrator_tab = "Opus • high"\n', "orchestrator_tab: .* reads as a Model"),
        ('favorite_commands = "/x"\n', "favorite_commands: expected list"),
        ('[crew]\nfinished = "stop"\n', "crew.finished: expected 'close' or 'keep', got 'stop'"),
        ("[crew]\ngroup = 1\n", r"crew.group"),
        ('[crew]\npr_toasts = "yes"\n', r"crew.pr_toasts"),
        ("[crew]\ngroups = 1\n", r"crew: unknown key\(s\): groups"),
        ('favorite_commands = ["/x", 3]\n', r"favorite_commands\[1\]: expected a command as text"),
        ('favorite_commands = [" "]\n', r"favorite_commands\[0\]: the command is empty"),
        ('favorite_commands = ["a\\nb"]\n', r"favorite_commands\[0\]: .* one line"),
    ],
)
def test_bad_config(tmp_path, body, msg):
    f = tmp_path / "c.toml"
    f.write_text(body)
    with pytest.raises(ConfigError, match=msg):
        config.load(f)


def test_utility_sizes(tmp_path):
    f = tmp_path / "c.toml"
    f.write_text("[utility]\ntop_percent = 40\nbottom_left_percent = 60\n")
    u = config.load_file(f).utility
    # unset keys keep their defaults
    assert u == config.Utility.shorthand(top_percent=40, bottom_left_percent=60)
    assert [p.percent for p in u.panes] == [None, 60, 40]
    for bad in ("5", "95", "true", '"50"', "50.0"):
        f.write_text(f"[utility]\ntop_percent = {bad}\n")
        with pytest.raises(ConfigError, match="top_percent"):
            config.load_file(f)


ask_claude = config.claude_help  # the real ones; conftest stubs them out per test
ask_codex = config.codex_catalog
ask_agy = config.agy_catalog

CODEX_CATALOG = {
    "models": [
        {
            "slug": "gpt-6-luna",
            "display_name": "GPT-6-Luna",
            "visibility": "list",
            "priority": 4,
            "supported_reasoning_levels": [{"effort": "low"}, {"effort": "max"}],
        },
        {
            "slug": "gpt-6.1-sol",
            "display_name": "GPT-6.1-Sol",
            "visibility": "list",
            "priority": 1,
            "supported_reasoning_levels": [{"effort": "low"}, {"effort": "ultra"}],
        },
        {"slug": "gpt-6-sol", "display_name": "GPT-6-Sol", "visibility": "list", "priority": 3},
        {"slug": "gpt-reserve", "display_name": "GPT-Reserve", "visibility": "hide", "priority": 2},
    ]
}

CLAUDE_HELP = """\
Options:
  --effort <level>                      Effort level for the current session
                                        (low, medium, high, max)
  --environment <environment_id>        Create a new cloud session

  --model <model>                       Model for the current session. Provide
                                        an alias for the latest model (e.g.
                                        'fable', 'opus', or 'muse') or a
                                        model's full name.
  -n, --name <name>                     Set a display name
"""


def test_codex_catalog_becomes_models():
    specs = config.parse_codex_catalog(CODEX_CATALOG)
    assert [(m.key, m.display, m.source) for m in specs] == [
        ("sol", "Sol", "codex"),
        ("6-sol", "6-Sol", "codex"),
        ("luna", "Luna", "codex"),
    ]
    assert specs[0].args_for("high") == ["-m", "gpt-6.1-sol", "-c", "model_reasoning_effort=high"]
    assert specs[2].efforts == ("low", "max")
    assert config.parse_codex_catalog(CODEX_CATALOG, {"sol"})[0].key == "6.1-sol"


def test_claude_help_becomes_models():
    specs = config.parse_claude_help(CLAUDE_HELP)
    # the packaged aliases, then any other the help names
    assert [m.key for m in specs] == ["opus", "sonnet", "fable", "haiku", "muse"]
    assert {m.efforts for m in specs} == {("low", "medium", "high", "max")}
    assert specs[-1].display == "Muse"
    assert specs[0].source == "claude-code"
    assert specs[0].args_for("max") == ["--model", "opus", "--effort", "max"]
    assert config.parse_claude_help("Options:\n  --model <model>  'opus'\n") == ()


def test_builtin_models_come_from_the_clis(monkeypatch):
    monkeypatch.setattr(config, "claude_help", lambda: CLAUDE_HELP)
    monkeypatch.setattr(config, "codex_catalog", lambda: CODEX_CATALOG)
    monkeypatch.setattr(config, "agy_catalog", lambda: config.parse_agy_listing(AGY_LISTING))
    cfg = config.Config(default_agents=())
    assert [(m.key, m.source) for m in cfg.models] == [
        ("opus", "claude-code"),
        ("sonnet", "claude-code"),
        ("fable", "claude-code"),
        ("haiku", "claude-code"),
        ("muse", "claude-code"),
        ("sol", "codex"),
        ("6-sol", "codex"),
        ("luna", "codex"),
        ("neon", "antigravity-cli"),
        ("carbon", "antigravity-cli"),
        ("helium", "antigravity-cli"),
        ("hydrogen", "antigravity-cli"),
        ("5-neon", "antigravity-cli"),
    ]
    assert cfg.efforts_of(cfg.model("luna")) == ["low", "max"]
    assert cfg.efforts_for("agy") == ["low", "medium", "high", "xhigh"]


def test_without_the_clis_the_packaged_lists_stand_in():
    cfg = config.Config()
    assert {m.source for m in cfg.models} == {"packaged"}
    assert [m.key for m in cfg.models] == [
        "opus", "sonnet", "fable", "haiku", "sol", "astra", "luna",
        "neon", "carbon", "helium", "hydrogen",
    ]  # fmt: skip
    assert "ultra" not in cfg.model("luna").efforts
    assert cfg.model("carbon").efforts == ("low", "medium", "high")
    assert cfg.model("helium").args_for("xhigh") == [
        "--model", "gemini-helium", "--effort", "xhigh",
    ]  # fmt: skip


# What `agy models` prints: models unsorted by effort, Orchestrator and partner
# models, and the odd line that isn't a model.
AGY_LISTING = """\
\x1b[2KLoading models...
gemini-4-neon-high\tGemini Neon (High)
gemini-4-neon-xhigh\tGemini Neon (XHigh)
gemini-4-neon-medium\tGemini Neon (Medium)
gemini-4-neon-low\tGemini Neon (Low)
gemini-4-carbon-medium\tGemini Carbon (Medium)
gemini-4-carbon-high\tGemini Carbon (High)
gemini-4-carbon-low\tGemini Carbon (Low)
gemini-helium-high\tGemini Helium (High)
gemini-helium-low\tGemini Helium (Low)
gemini-4-hydrogen-xhigh\tGemini Hydrogen (XHigh)
gemini-4-hydrogen-low\tGemini Hydrogen (Low)
gemini-5-neon-max\tGemini Neon 5 (Max)
gemini-5-neon-none\tGemini Neon 5 (None)
gemini-flash-fast\tGemini Flash (Fast)
gemini-flash-slow\tGemini Flash (Slow)
gemini-solo-high\tGemini Solo (High)
gemini-pro-orchestrator-neon\tOrchestrator (Neon)
gemini-pro-orchestrator-carbon\tOrchestrator (Carbon)
gemini-pro-orchestrator\tOrchestrator (Carbon)
claude-opus-5-5-low\tClaude Opus 5.5 (Low)
claude-opus-5-5-high\tClaude Opus 5.5 (High)
"""


def test_agy_models_become_models():
    specs = config.parse_agy_models(AGY_LISTING)
    assert [(m.key, m.display, m.efforts) for m in specs] == [
        ("neon", "Neon", ("low", "medium", "high", "xhigh")),
        ("carbon", "Carbon", ("low", "medium", "high")),
        ("helium", "Helium", ("low", "high")),
        ("hydrogen", "Hydrogen", ("low", "xhigh")),
        ("5-neon", "5-Neon", ("none", "max")),  # a repeat keeps its version
    ]
    assert {(m.tool, m.source) for m in specs} == {("agy", "antigravity-cli")}
    assert specs[0].args_for("high") == ["--model", "gemini-4-neon", "--effort", "high"]
    assert all(config._usable(m.key, m.display, set()) for m in specs)
    # a key Claude Code or Codex already has keeps its version, or is left out
    taken = [m.key for m in config.parse_agy_models(AGY_LISTING, {"neon", "helium"})]
    assert taken == ["4-neon", "carbon", "hydrogen", "5-neon"]
    assert config.parse_agy_models("Failed to start: not signed in\n") == ()


def test_asking_agy_falls_back_quietly(monkeypatch):
    monkeypatch.setattr(config, "agy_catalog", lambda *, refresh=False: None)
    assert config.agy_models() is None
    monkeypatch.setattr(config, "agy_catalog", lambda *, refresh=False: ())
    assert config.agy_models() is None


def _fake_agy(monkeypatch, versions: list[str], listings: list[str | None]):
    """Drive fake `agy --version` and `agy models` calls, recording each argv."""
    calls: list[list[str]] = []
    monkeypatch.setattr(config.shutil, "which", lambda cmd: "/bin/agy" if cmd == "agy" else None)

    def run(argv, **kwargs):
        calls.append(list(argv[1:]))
        if argv[1:] == ["--version"]:
            return subprocess.CompletedProcess(argv, 0, stdout=f"{versions[-1]}\n")
        if argv[1:] == ["models"]:
            out = listings[-1]
            if out is None:
                raise subprocess.CalledProcessError(1, argv, stderr="not signed in")
            return subprocess.CompletedProcess(argv, 0, stdout=out)
        raise AssertionError(f"unexpected command: {argv}")

    monkeypatch.setattr(config.subprocess, "run", run)
    return calls


def test_agy_cache_hit_miss_expiry_and_version_mismatch(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.setattr(config, "agy_catalog", ask_agy)
    clock = [1_700_000_000.0]
    monkeypatch.setattr(config.time, "time", lambda: clock[0])
    versions = ["1.6.4"]
    first = "gemini-4-neon-low\tGemini Neon (Low)\ngemini-4-neon-high\tGemini Neon (High)\n"
    second = "gemini-4-argon-low\tGemini Argon (Low)\ngemini-4-argon-xhigh\tGemini Argon (XHigh)\n"
    listings: list[str | None] = [first]
    calls = _fake_agy(monkeypatch, versions, listings)
    cache_file = tmp_path / "corral" / "agy-models.json"
    try:
        # Miss: queries `agy --version` and `agy models`, writes disk cache.
        config.clear_agy_models_cache(disk=False)
        assert config.agy_catalog() == (("gemini-4-neon", ("low", "high")),)
        assert calls == [["--version"], ["models"]]
        assert cache_file.is_file()

        # Hit within 24h: skips `agy models` even in a fresh process.
        calls.clear()
        clock[0] += config.AGY_CACHE_TTL_S - 60
        listings[-1] = None  # would fail if `agy models` were called
        config.clear_agy_models_cache(disk=False)
        assert config.agy_catalog() == (("gemini-4-neon", ("low", "high")),)
        assert calls == [["--version"]]

        # Expired (>= 24h): re-queries `agy models` and updates disk cache.
        calls.clear()
        clock[0] += 61
        listings[-1] = second
        config.clear_agy_models_cache(disk=False)
        assert config.agy_catalog() == (("gemini-4-argon", ("low", "xhigh")),)
        assert calls == [["--version"], ["models"]]

        # Version mismatch within TTL: re-queries `agy models`.
        calls.clear()
        versions[-1] = "1.7.0"
        listings[-1] = first
        config.clear_agy_models_cache(disk=False)
        assert config.agy_catalog() == (("gemini-4-neon", ("low", "high")),)
        assert calls == [["--version"], ["models"]]
        assert json.loads(cache_file.read_text())["version"] == "1.7.0"

        # clear_agy_models_cache removes the disk cache too.
        config.clear_agy_models_cache()
        assert not cache_file.exists()
    finally:
        config.clear_agy_models_cache(disk=False)


def test_agy_cache_corrupt_fallback_and_bad_state_home(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "agy_catalog", ask_agy)
    listing = "gemini-4-neon-low\tGemini Neon (Low)\ngemini-4-neon-high\tGemini Neon (High)\n"
    try:
        # Missing `agy`: falls back to packaged AGY_MODELS without running anything.
        monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
        monkeypatch.setattr(config.shutil, "which", lambda _: None)
        config.clear_agy_models_cache(disk=False)
        assert config.agy_catalog() is None
        assert any(m.key == "neon" and m.source == "packaged" for m in config.builtin_models())

        # Signed out with no valid cache: falls back to packaged AGY_MODELS.
        _fake_agy(monkeypatch, ["1.6.4"], [None])
        config.clear_agy_models_cache(disk=False)
        assert config.agy_catalog() is None
        assert any(m.key == "neon" and m.source == "packaged" for m in config.builtin_models())

        # Corrupt cache JSON: re-queries `agy models` and overwrites cleanly.
        cache_file = tmp_path / "corral" / "agy-models.json"
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text("{corrupt")
        _fake_agy(monkeypatch, ["1.6.4"], [listing])
        config.clear_agy_models_cache(disk=False)
        assert config.agy_catalog() == (("gemini-4-neon", ("low", "high")),)
        assert json.loads(cache_file.read_text())["version"] == "1.6.4"

        # Unknown ~user in $XDG_STATE_HOME: degrades quietly, never fails config.load().
        monkeypatch.setenv("XDG_STATE_HOME", "~nosuchuser-zz")
        config.clear_agy_models_cache(disk=False)
        cfg = config.load(tmp_path / "missing.toml")
        assert cfg.model("neon").source == "antigravity-cli"

        # Unwritable state dir ($XDG_STATE_HOME is a regular file): degrades quietly.
        blocker = tmp_path / "not-a-dir"
        blocker.write_text("x")
        monkeypatch.setenv("XDG_STATE_HOME", str(blocker))
        config.clear_agy_models_cache(disk=False)
        cfg = config.load(tmp_path / "missing.toml")
        assert cfg.model("neon").source == "antigravity-cli"
    finally:
        config.clear_agy_models_cache(disk=False)


def test_cli_models_refreshes_agy_cache_and_formats_source(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.setattr(config, "agy_catalog", ask_agy)
    first = "gemini-4-neon-low\tGemini Neon (Low)\ngemini-4-neon-high\tGemini Neon (High)\n"
    second = "gemini-4-argon-low\tGemini Argon (Low)\ngemini-4-argon-xhigh\tGemini Argon (XHigh)\n"
    listings: list[str | None] = [first]
    _fake_agy(monkeypatch, ["1.6.4"], listings)
    cfg_file = tmp_path / "config.toml"
    try:
        # Seed a valid cache with neon.
        config.clear_agy_models_cache(disk=False)
        assert config.agy_catalog() == (("gemini-4-neon", ("low", "high")),)

        # `corral models --json` force-refreshes and picks up argon.
        listings[-1] = second
        assert cli.main(["models", "--json", "--config", str(cfg_file)]) == 0
        payload = json.loads(capsys.readouterr().out)
        agy_entries = [m for m in payload["models"] if m["tool"] == "agy"]
        assert [(m["key"], m["source"], m["efforts"]) for m in agy_entries] == [
            ("argon", "antigravity-cli", ["low", "xhigh"])
        ]

        # Plain `corral models` formats "Antigravity CLI" cleanly without colliding.
        assert cli.main(["models", "--config", str(cfg_file)]) == 0
        out = capsys.readouterr().out
        assert "Antigravity CLI  low|xhigh" in out

        # Signed-out refresh keeps the still-valid disk cache.
        listings[-1] = None
        assert cli.main(["models", "--json", "--config", str(cfg_file)]) == 0
        payload = json.loads(capsys.readouterr().out)
        agy_entries = [m for m in payload["models"] if m["tool"] == "agy"]
        assert [(m["key"], m["source"]) for m in agy_entries] == [("argon", "antigravity-cli")]
    finally:
        config.clear_agy_models_cache(disk=False)


def test_agy_saved_list_survives_expiry_version_change_and_missing_cli(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.setattr(config, "agy_catalog", ask_agy)
    clock = [1_700_000_000.0]
    monkeypatch.setattr(config.time, "time", lambda: clock[0])
    versions = ["1.6.4"]
    argon = "gemini-4-argon-low\tGemini Argon (Low)\ngemini-4-argon-high\tGemini Argon (High)\n"
    listings: list[str | None] = [argon]
    _fake_agy(monkeypatch, versions, listings)
    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text('default_agents = ["argon/high"]\n')
    try:
        # Seed the saved list with a model not in AGY_MODELS.
        config.clear_agy_models_cache(disk=False)
        assert config.agy_catalog() == (("gemini-4-argon", ("low", "high")),)

        # Expired (>24h) + failing query: saved list stays in use.
        clock[0] += config.AGY_CACHE_TTL_S + 60
        listings[-1] = None
        config.clear_agy_models_cache(disk=False)
        cfg = config.load(cfg_file)
        assert cfg.model("argon").source == "antigravity-cli"
        assert cli.main(["models", "--json", "--config", str(cfg_file)]) == 0
        assert any(
            m["key"] == "argon" and m["source"] == "antigravity-cli"
            for m in json.loads(capsys.readouterr().out)["models"]
        )

        # Another `agy` version + failing query: saved list still stays in use.
        versions[-1] = "1.7.0"
        config.clear_agy_models_cache(disk=False)
        cfg = config.load(cfg_file)
        assert cfg.model("argon").source == "antigravity-cli"
        assert cli.main(["models", "--json", "--config", str(cfg_file)]) == 0
        assert any(
            m["key"] == "argon" and m["source"] == "antigravity-cli"
            for m in json.loads(capsys.readouterr().out)["models"]
        )

        # `agy` missing: saved list still stays in use.
        monkeypatch.setattr(config.shutil, "which", lambda _: None)
        config.clear_agy_models_cache(disk=False)
        cfg = config.load(cfg_file)
        assert cfg.model("argon").source == "antigravity-cli"
        assert cli.main(["models", "--json", "--config", str(cfg_file)]) == 0
        assert any(
            m["key"] == "argon" and m["source"] == "antigravity-cli"
            for m in json.loads(capsys.readouterr().out)["models"]
        )
    finally:
        config.clear_agy_models_cache(disk=False)


def test_agy_failed_query_backed_off_for_one_hour(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.setattr(config, "agy_catalog", ask_agy)
    clock = [1_700_000_000.0]
    monkeypatch.setattr(config.time, "time", lambda: clock[0])
    versions = ["1.6.4"]
    argon = "gemini-4-argon-low\tGemini Argon (Low)\ngemini-4-argon-high\tGemini Argon (High)\n"
    neon = "gemini-4-neon-low\tGemini Neon (Low)\ngemini-4-neon-high\tGemini Neon (High)\n"
    listings: list[str | None] = [None]
    calls = _fake_agy(monkeypatch, versions, listings)
    cfg_file = tmp_path / "config.toml"
    cache_file = tmp_path / "corral" / "agy-models.json"
    try:
        # 1. Without a saved list: first failure is remembered on disk.
        config.clear_agy_models_cache(disk=False)
        assert config.agy_catalog() is None
        assert calls == [["--version"], ["models"]]

        # Fresh process within an hour skips `agy models`.
        calls.clear()
        clock[0] += config.AGY_FAIL_TTL_S - 60
        config.clear_agy_models_cache(disk=False)
        assert config.agy_catalog() is None
        assert calls == [["--version"]]

        # After an hour it asks again.
        calls.clear()
        clock[0] += 61
        config.clear_agy_models_cache(disk=False)
        assert config.agy_catalog() is None
        assert calls == [["--version"], ["models"]]

        # On a version change within the hour it asks again.
        calls.clear()
        versions[-1] = "1.7.0"
        config.clear_agy_models_cache(disk=False)
        assert config.agy_catalog() is None
        assert calls == [["--version"], ["models"]]

        # `corral models` always asks, and a success clears the failure.
        calls.clear()
        listings[-1] = argon
        assert cli.main(["models", "--json", "--config", str(cfg_file)]) == 0
        capsys.readouterr()
        assert calls == [["--version"], ["models"]]
        saved = json.loads(cache_file.read_text())
        assert "failed_at" not in saved
        assert "failed_version" not in saved
        saved_fetched_at = saved["fetched_at"]

        # 2. With a saved list: expire it, then fail.
        clock[0] += config.AGY_CACHE_TTL_S + 60
        listings[-1] = None
        calls.clear()
        config.clear_agy_models_cache(disk=False)
        assert config.agy_catalog() == (("gemini-4-argon", ("low", "high")),)
        assert calls == [["--version"], ["models"]]
        # Saved list and its age are untouched.
        after_fail = json.loads(cache_file.read_text())
        assert after_fail["version"] == "1.7.0"
        assert after_fail["fetched_at"] == saved_fetched_at
        assert after_fail["models"] == saved["models"]

        # Fresh process within an hour reuses the saved list without calling `agy models`.
        calls.clear()
        clock[0] += config.AGY_FAIL_TTL_S - 60
        config.clear_agy_models_cache(disk=False)
        assert config.agy_catalog() == (("gemini-4-argon", ("low", "high")),)
        assert calls == [["--version"]]

        # After an hour it asks again.
        calls.clear()
        clock[0] += 61
        config.clear_agy_models_cache(disk=False)
        assert config.agy_catalog() == (("gemini-4-argon", ("low", "high")),)
        assert calls == [["--version"], ["models"]]

        # Version change within the hour asks again (and keeps the saved list on failure).
        calls.clear()
        versions[-1] = "1.8.0"
        config.clear_agy_models_cache(disk=False)
        assert config.agy_catalog() == (("gemini-4-argon", ("low", "high")),)
        assert calls == [["--version"], ["models"]]

        # `corral models` asks within the hour and replaces the list on success.
        calls.clear()
        listings[-1] = neon
        assert cli.main(["models", "--json", "--config", str(cfg_file)]) == 0
        payload = json.loads(capsys.readouterr().out)
        assert calls == [["--version"], ["models"]]
        assert [(m["key"], m["source"]) for m in payload["models"] if m["tool"] == "agy"] == [
            ("neon", "antigravity-cli")
        ]
        assert "failed_at" not in json.loads(cache_file.read_text())
    finally:
        config.clear_agy_models_cache(disk=False)


def test_agy_failed_query_keeps_list_saved_meanwhile(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.setattr(config, "agy_catalog", ask_agy)
    clock = [1_700_000_000.0]
    monkeypatch.setattr(config.time, "time", lambda: clock[0])
    cfg_file = tmp_path / "config.toml"
    cache_file = tmp_path / "corral" / "agy-models.json"
    saved_payload: dict[str, object] = {}

    monkeypatch.setattr(config.shutil, "which", lambda cmd: "/bin/agy" if cmd == "agy" else None)

    def fake_run(argv, **kwargs):
        args = argv[1:]
        if args == ["--version"]:
            return subprocess.CompletedProcess(argv, 0, "1.6.4\n", "")
        if args == ["models"]:
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(json.dumps(saved_payload) + "\n", encoding="utf-8")
            raise subprocess.CalledProcessError(1, argv, "", "not signed in")
        raise AssertionError(f"unexpected argv: {argv}")

    monkeypatch.setattr(config.subprocess, "run", fake_run)
    try:
        # 1. Without an older list: a concurrent save during a failing `config.load()` survives.
        saved_payload = {
            "version": "1.6.4",
            "fetched_at": clock[0] + 1.0,
            "models": [{"model": "gemini-4-argon", "efforts": ["low", "high"]}],
        }
        config.clear_agy_models_cache(disk=False)
        cfg = config.load(cfg_file)
        assert cfg.model("argon").source == "antigravity-cli"
        on_disk = json.loads(cache_file.read_text(encoding="utf-8"))
        assert on_disk == saved_payload

        # 2. With an older list: a concurrent save during a failing `corral models` survives.
        clock[0] += config.AGY_CACHE_TTL_S + 60
        saved_payload = {
            "version": "1.6.4",
            "fetched_at": clock[0] + 1.0,
            "models": [{"model": "gemini-4-xenon", "efforts": ["low", "xhigh"]}],
        }
        config.clear_agy_models_cache(disk=False)
        assert cli.main(["models", "--json", "--config", str(cfg_file)]) == 0
        payload = json.loads(capsys.readouterr().out)
        assert [(m["key"], m["source"]) for m in payload["models"] if m["tool"] == "agy"] == [
            ("xenon", "antigravity-cli")
        ]
        on_disk = json.loads(cache_file.read_text(encoding="utf-8"))
        assert on_disk == saved_payload

        # 3. With an older list during `config.load()` too.
        clock[0] += config.AGY_CACHE_TTL_S + 60
        saved_payload = {
            "version": "1.6.4",
            "fetched_at": clock[0] + 1.0,
            "models": [{"model": "gemini-4-krypton", "efforts": ["low", "high"]}],
        }
        config.clear_agy_models_cache(disk=False)
        cfg = config.load(cfg_file)
        assert cfg.model("krypton").source == "antigravity-cli"
        assert json.loads(cache_file.read_text(encoding="utf-8")) == saved_payload
    finally:
        config.clear_agy_models_cache(disk=False)


def test_agy_blank_version_and_overflow_fetched_at_do_not_crash(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.setattr(config, "agy_catalog", ask_agy)
    cfg_file = tmp_path / "missing.toml"
    cache_file = tmp_path / "corral" / "agy-models.json"
    try:
        # `agy --version` prints only a blank line -> falls back cleanly, no IndexError.
        _fake_agy(monkeypatch, [""], [None])
        config.clear_agy_models_cache(disk=False)
        cfg = config.load(cfg_file)
        assert cfg.model("neon").source == "packaged"

        # `fetched_at` too large for float -> treated as no usable saved list, no OverflowError.
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(
            '{"version": "1.6.4", "fetched_at": '
            + "9" * 400
            + ', "models": [{"model": "gemini-4-argon", "efforts": ["low", "high"]}]}'
        )
        _fake_agy(monkeypatch, ["1.6.4"], [None])
        config.clear_agy_models_cache(disk=False)
        cfg = config.load(cfg_file)
        assert cfg.model("neon").source == "packaged"
    finally:
        config.clear_agy_models_cache(disk=False)


def test_asking_claude_falls_back_quietly(monkeypatch):
    monkeypatch.setattr(config.shutil, "which", lambda _: None)
    ask_claude.cache_clear()
    assert ask_claude() is None

    def run(argv, **k):
        assert argv[1:] == ["--help"]
        return subprocess.CompletedProcess(argv, 0, stdout=CLAUDE_HELP)

    monkeypatch.setattr(config.shutil, "which", lambda _: "/bin/claude")
    monkeypatch.setattr(config.subprocess, "run", run)
    ask_claude.cache_clear()
    assert ask_claude() == CLAUDE_HELP
    ask_claude.cache_clear()


def test_asking_codex_falls_back_quietly(monkeypatch):
    monkeypatch.setattr(config.shutil, "which", lambda _: None)
    ask_codex.cache_clear()
    assert ask_codex() is None

    def run(*a, **k):
        return subprocess.CompletedProcess(a, 0, stdout="not json")

    monkeypatch.setattr(config.shutil, "which", lambda _: "/bin/codex")
    monkeypatch.setattr(config.subprocess, "run", run)
    ask_codex.cache_clear()
    assert ask_codex() is None

    def run_ok(*a, **k):
        return subprocess.CompletedProcess(a, 0, stdout=json.dumps(CODEX_CATALOG))

    monkeypatch.setattr(config.subprocess, "run", run_ok)
    ask_codex.cache_clear()
    assert ask_codex() == CODEX_CATALOG
    ask_codex.cache_clear()


def test_custom_models_replace_add_and_hide(tmp_path):
    f = tmp_path / "c.toml"
    f.write_text("""
hide_models = ["fable", "luna"]
[[models]]
key = "gem"
tool = "gemini"
display = "Gemini"
args = ["--x"]
efforts = ["low", "max"]
[[models]]
key = "opus"
tool = "claude"
display = "Big"
args = ["--model", "opus"]
""")
    cfg = config.load_file(f)
    assert [(m.key, m.source) for m in cfg.models] == [
        ("opus", "custom"),  # replaces the built-in, in its place
        ("sonnet", "packaged"),
        ("haiku", "packaged"),
        ("sol", "packaged"),
        ("astra", "packaged"),
        ("neon", "packaged"),
        ("carbon", "packaged"),
        ("helium", "packaged"),
        ("hydrogen", "packaged"),
        ("gem", "custom"),
    ]
    assert cfg.efforts_of(cfg.model("gem")) == ["low", "max"]
    assert cfg.efforts_of(cfg.model("opus")) == list(config.CLAUDE_EFFORTS)  # lists none
    assert cfg.replaced(cfg.builtin_models[0])
    assert cfg.model_by_display("Fable")  # hidden, but its tabs are still agent tabs
    with pytest.raises(ConfigError, match="unknown model 'luna'"):
        cfg.model("luna")
    data = config.to_data(cfg)
    assert data["hide_models"] == ["fable", "luna"]
    assert [m["key"] for m in data["models"]] == ["gem", "opus"]
    assert data["models"][0]["efforts"] == ["low", "max"]
    assert "efforts" not in data


def test_hiding_everything_is_refused(tmp_path):
    f = tmp_path / "c.toml"
    keys = [m.key for m in config.builtin_models()]
    f.write_text(f"default_agents = []\nhide_models = {json.dumps(keys)}\n")
    with pytest.raises(ConfigError, match="at least one model"):
        config.load_file(f)


def test_expand_user(home):
    assert config.expand_user("~/x") == home / "x"
    assert config.expand_user(Path("rel/x")) == Path("rel/x")
    assert config.expand_user("~nosuchuser-zz/x") is None


# --- the utility tab's panes (DEC-27) ----------------------------------------

DEFAULT_PANES = """\
[utility]
[[utility.panes]]
name = "top"
command = "yazi"
focus = false
git_only = false

[[utility.panes]]
name = "bottom_left"
command = ""
split = "top"
direction = "down"
percent = 50
focus = true
git_only = false

[[utility.panes]]
name = "bottom_right"
command = "lazygit"
split = "bottom_left"
direction = "right"
percent = 65
focus = false
git_only = true
"""


def utility_of(text: str) -> config.Utility:
    return config.from_dict(tomllib.loads(text)).utility


def test_shorthand_default_and_list_give_the_same_panes():
    default = config.Utility()
    assert utility_of("") == default
    assert utility_of("[utility]\n") == default
    assert utility_of('[utility]\ntop = "yazi"\n') == default  # partial shorthand
    full = '[utility]\ntop = "yazi"\nbottom_left = ""\nbottom_right = "lazygit"\n'
    assert utility_of(full + "top_percent = 50\nbottom_left_percent = 35\n") == default
    assert utility_of(DEFAULT_PANES) == default
    assert default == config.Utility.shorthand()
    assert [p.name for p in default.panes] == ["top", "bottom_left", "bottom_right"]
    assert default.focused().name == "bottom_left"


def test_shorthand_lazygit_is_git_only_by_its_program():
    def git_only(u):
        return [p.name for p in u.panes if p.git_only]

    assert git_only(config.Utility.shorthand()) == ["bottom_right"]
    assert git_only(config.Utility.shorthand(bottom_right="htop")) == []
    assert git_only(config.Utility.shorthand(bottom_right="lazygit -p .")) == ["bottom_right"]
    assert git_only(config.Utility.shorthand(bottom_right="/opt/bin/lazygit")) == []
    assert git_only(config.Utility.shorthand(top="lazygit")) == ["top", "bottom_right"]


def test_list_defaults_and_ignored_keys():
    u = utility_of(
        '[[utility.panes]]\nname = "main"\ncolour = "red"\n'
        '[[utility.panes]]\nname = "git"\ncommand = "lazygit"\n'
        'split = "main"\ndirection = "right"\npercent = 30\n'
    )
    assert u.panes == (
        config.Pane("main"),
        config.Pane("git", "lazygit", "main", "right", 30),  # only the shorthand sets git_only
    )
    assert u.focused().name == "main"  # the first plain shell
    assert (
        utility_of('[utility]\nenabled = false\n[[utility.panes]]\nname = "a"\n').enabled is False
    )


def test_focus_rule():
    one = config.Pane("a", "x")
    two = config.Pane("b", "y", "a", "down", 50)
    assert config.Utility(panes=(one, two)).focused() == one  # no shell: the first
    assert config.Utility(panes=(one, replace(two, command=""))).focused().name == "b"
    assert config.Utility(panes=(one, replace(two, focus=True))).focused().name == "b"


PANE_A = '[[utility.panes]]\nname = "a"\n'


def later(**keys) -> str:
    """A second pane, splitting "a", with `keys` replacing or (None) dropping
    its fields."""
    fields = {"name": '"b"', "split": '"a"', "direction": '"down"', "percent": "50"}
    fields.update(keys)
    body = "".join(f"{k} = {v}\n" for k, v in fields.items() if v is not None)
    return PANE_A + "[[utility.panes]]\n" + body


@pytest.mark.parametrize(
    ("body", "msg"),
    [
        ('[utility]\npanes = "a"\n', "utility.panes: expected an array of tables"),
        ("[utility]\npanes = []\n", "utility.panes: expected at least one pane"),
        ("[utility]\npanes = [1]\n", r"utility.panes\[0\]: expected a table"),
        ('[[utility.panes]]\ncommand = "x"\n', r"utility.panes\[0\]: name is required"),
        ("[[utility.panes]]\nname = 3\n", r"utility.panes\[0\]: name is required"),
        ('[[utility.panes]]\nname = "  "\n', r"utility.panes\[0\]: name is required"),
        (later(name='"a"'), r"utility.panes\[1\] 'a': duplicate name"),
        (PANE_A + "command = 1\n", r"utility.panes\[0\] 'a': command: expected str"),
        (later(split="1"), r"utility.panes\[1\] 'b': split: expected str"),
        (later(direction="1"), r"utility.panes\[1\] 'b': direction: expected str"),
        (PANE_A + 'focus = "yes"\n', r"utility.panes\[0\] 'a': focus: expected bool"),
        (PANE_A + "git_only = 1\n", r"utility.panes\[0\] 'a': git_only: expected bool"),
        (
            PANE_A + 'direction = "down"\n',
            r"utility.panes\[0\] 'a': the first pane splits nothing; remove split, "
            "direction and percent",
        ),
        (later(split=None), r"utility.panes\[1\] 'b': split is required"),
        (later(direction=None), r"utility.panes\[1\] 'b': direction is required"),
        (later(percent=None), r"utility.panes\[1\] 'b': percent is required"),
        (later(split='"c"'), r"utility.panes\[1\] 'b': split: no earlier pane named 'c'"),
        (later(split='"b"'), r"utility.panes\[1\] 'b': split: no earlier pane named 'b'"),
        (
            later(direction='"up"'),
            r"utility.panes\[1\] 'b': direction: expected \"right\" or \"down\"",
        ),
        *(
            (
                later(percent=bad),
                r"utility.panes\[1\] 'b': percent: expected a whole number, 10 to 90",
            )
            for bad in ("9", "91", "true", '"50"', "50.0")
        ),
        (
            PANE_A + "focus = true\n" + later(focus="true").removeprefix(PANE_A),
            r"utility.panes\[1\] 'b': focus is already set on 'a'",
        ),
        (
            '[utility]\ntop = "x"\n[[utility.panes]]\nname = "a"\n',
            r"utility: set panes or the shorthand keys \(top, bottom_left, bottom_right, "
            r"top_percent, bottom_left_percent\), not both",
        ),
    ],
)
def test_bad_utility_panes(body, msg):
    with pytest.raises(ConfigError, match=f"^{msg}$"):
        utility_of(body)


def test_as_shorthand():
    default = config.Utility()
    values = {
        "top": "yazi",
        "bottom_left": "",
        "bottom_right": "lazygit",
        "top_percent": 50,
        "bottom_left_percent": 35,
    }
    assert default.as_shorthand() == values
    sized = config.Utility.shorthand(enabled=False, top_percent=70, bottom_left_percent=20)
    assert sized.as_shorthand() == {**values, "top_percent": 70, "bottom_left_percent": 20}
    top, left, right = default.panes
    for panes in (
        (top, right, left),  # reordered
        (replace(top, name="files"), replace(left, split="files"), right),  # renamed
        (replace(top, focus=True), replace(left, focus=False), right),  # focus moved
        (top, left, replace(right, git_only=False)),  # git_only off on lazygit
        (top, left, right, config.Pane("more", "", "top", "right", 50)),  # a fourth pane
        (top,),
    ):
        assert config.Utility(panes=panes).as_shorthand() is None


# --- the settings screen's presets (DEC-28) ----------------------------------

PRESET = {p.key: p for p in config.PRESETS}


def test_presets_in_order_with_their_titles():
    assert [(p.key, p.title) for p in config.PRESETS] == [
        ("one", "One pane"),
        ("side", "Side by side"),
        ("stacked", "Stacked"),
        ("top_two", "Top and two below"),
        ("left_two", "Left and two on the right"),
        ("grid", "Grid of four"),
    ]
    for p in config.PRESETS:
        assert all(not q.command and not q.git_only for q in p.panes)
        assert [q.percent for q in p.panes[1:]] == [50] * (len(p.panes) - 1)
    assert [(p.key, q.name) for p in config.PRESETS for q in p.panes if q.focus] == [
        ("top_two", "bottom_left")
    ]


@pytest.mark.parametrize("preset", config.PRESETS, ids=lambda p: p.key)
def test_every_preset_parses_back_and_matches_itself(preset):
    cfg = config.Config(utility=config.Utility(panes=preset.panes))
    assert config.from_dict(config.to_data(cfg)).utility.panes == preset.panes
    assert config.preset_of(preset.panes) is preset


def test_preset_of_matches_the_shape_only():
    assert config.preset_of(config.Utility().panes) is PRESET["top_two"]
    grid = PRESET["grid"].panes
    edited = (
        replace(grid[0], command="yazi", git_only=True),
        replace(grid[1], percent=20, focus=True),
        *grid[2:],
    )
    assert config.preset_of(edited) is PRESET["grid"]
    renamed = (replace(grid[0], name="tl"), *grid[1:])
    assert config.preset_of(renamed) is None
    assert config.preset_of((*grid[:3], replace(grid[3], split="top_right"))) is None
    assert config.preset_of((*grid[:3], replace(grid[3], direction="down"))) is None
    extra = config.Pane("more", "", "top_right", "down", 50)
    assert config.preset_of((*grid, extra)) is None


def test_reshape_keeps_commands_sizes_and_switches_by_position():
    got = config.reshape(config.Utility().panes, PRESET["grid"].panes)
    assert got == (
        config.Pane("top_left", "yazi"),
        config.Pane("bottom_left", "", "top_left", "down", 50),
        config.Pane("top_right", "lazygit", "top_left", "right", 65, git_only=True),
        config.Pane("bottom_right", "", "bottom_left", "right", 50),
    )
    assert not any(p.focus for p in got)

    one = config.reshape(got, PRESET["one"].panes)
    assert one == (config.Pane("main", "yazi"),)

    back = config.reshape(PRESET["side"].panes, PRESET["top_two"].panes)
    assert [p.name for p in back if p.focus] == ["bottom_left"]


# --- [[control_center.tabs]] (DEC-31) ----------------------------------------


def control_tabs(text: str) -> tuple[config.ControlTab, ...]:
    return config.from_dict(tomllib.loads(text)).control_center.tabs


def test_each_kind_of_control_center_tab_loads():
    tabs = control_tabs("""
[[control_center.tabs]]
name = "Logs"
command = "tail -f x"
folder = "~/logs"
color = "red"  # an unknown key is ignored

[[control_center.tabs]]
agent = "opus/high"

[[control_center.tabs]]
agent = "opus/high"
name = "Review"
command = ""

[[control_center.tabs]]
name = "Shell"
folder = "~nosuchuser/x"

[[control_center.tabs]]
agent = "opus/high"
""")
    assert tabs == (
        config.ControlTab("Logs", command="tail -f x", folder="~/logs"),
        config.ControlTab(agent="opus/high"),
        config.ControlTab("Review", agent="opus/high"),
        config.ControlTab("Shell", folder="~nosuchuser/x"),
        config.ControlTab(agent="opus/high"),
    )


def test_a_control_center_agent_can_be_a_custom_model():
    gem = '[[models]]\nkey = "gem"\ntool = "gemini"\ndisplay = "Gemini"\n'
    assert control_tabs('[[control_center.tabs]]\nagent = "gem"\n' + gem)[0].agent == "gem"


@pytest.mark.parametrize("text", ["", "[control_center]\n", "control_center.tabs = []\n"])
def test_no_control_center_tabs(text):
    assert control_tabs(text) == ()


@pytest.mark.parametrize(
    ("tabs", "msg"),
    [
        ('{ command = "x" }', r"tabs\[0\]: name is required"),
        ('{ name = " " }', r"tabs\[0\]: name is required"),
        ('{ name = "a", command = "x", agent = "opus" }', r"\[0\] 'a': set command or agent"),
        ('{ name = "a" }, { name = "a" }', r"\[1\] 'a': name: .* unique"),
        ('{ name = "Corral" }', r"\[0\] 'Corral': name: .*taken"),
        ('{ name = "a", folder = "x/y" }', r"\[0\] 'a': folder: expected an absolute or ~"),
        ('{ agent = "nope/high" }', r"\[0\]: agent: unknown model 'nope'"),
        ('{ name = "a", command = 3 }', r"\[0\]\.command: expected str"),
        ('{ name = "a", folder = true }', r"\[0\]\.folder: expected str"),
        ("1", r"\[0\]: expected a table"),
    ],
)
def test_bad_control_center_tabs(tabs, msg):
    with pytest.raises(ConfigError, match=msg):
        control_tabs(f"control_center.tabs = [{tabs}]")


@pytest.mark.parametrize(
    ("keys", "msg"),
    [
        ('prefix = " "', "prefix: it can't be blank"),
        ('prefix = "a b"', "prefix: .* has a space"),
        ("prefix = 1", "control_center.prefix: expected"),
        ('name = "a\\nb"', "name: expected one line"),
        # A label that could be a project's: `~`, or a folder's name.
        ('prefix = "~"\nname = ""', "name: it can be blank only"),
        ('prefix = "shop"\nname = ""', "name: it can be blank only"),
    ],
)
def test_bad_control_center_labels(keys, msg):
    with pytest.raises(ConfigError, match=msg):
        config.from_dict(tomllib.loads(f"[control_center]\n{keys}"))


def test_bad_control_center_tables():
    with pytest.raises(ConfigError, match=r"tabs: expected an array"):
        control_tabs('control_center.tabs = "x"')
    with pytest.raises(ConfigError, match="control_center: expected"):
        control_tabs("control_center = 1")


# --- the documented examples (#86) -------------------------------------------


def test_the_template_examples_load_when_uncommented():
    text = re.sub(r"^# (?=\[|[a-z_]+ = )", "", config.DEFAULT_TOML, flags=re.M)
    cfg = config.from_dict(tomllib.loads(text))
    assert "third_party" in cfg.prune
    assert cfg.hide_models == {"5.6-sol", "terra"}
    assert cfg.utility == config.Utility()
    assert cfg.control_center.tabs == (
        config.ControlTab("Monitor", command="btop"),
        config.ControlTab(agent="opus/high", folder="~/Code"),
    )
    assert cfg.harnesses["claude"].command == "claude update"
    assert cfg.model("gem").efforts == ("default",)
    assert cfg.favorites == ("~/Code/shop/api", "~/notes")


def test_the_readme_example_loads():
    readme = (Path(__file__).parent.parent / "README.md").read_text(encoding="utf-8")
    example = readme.split("\n## Configure\n")[1].split("```toml\n")[1].split("```")[0]
    cfg = config.from_dict(tomllib.loads(example))
    assert cfg.hide_models == {"5.6-sol"}
    assert cfg.favorites == ("~/Code/shop/api", "~")
    assert cfg.utility == config.Utility()
    assert cfg.control_center.tabs == (
        config.ControlTab("Notes", command="nvim todo.md", folder="~/notes"),
        config.ControlTab(agent="opus/high"),
    )
    assert cfg.model("gem").efforts == ("low", "high")


def test_the_skills_control_center_example_loads():
    skill_dir = plugin.SHIPPED / "skills" / "corral"
    files = [skill_dir / "SKILL.md", *sorted((skill_dir / "references").glob("*.md"))]
    combined = "\n\n".join(p.read_text(encoding="utf-8") for p in files)
    text = combined.split("```toml\n")[1].split("```")[0]
    assert control_tabs(text) == (
        config.ControlTab("Monitor", command="btop"),
        config.ControlTab(agent="opus/high"),
        config.ControlTab("Notes", folder="~/notes"),
    )
