import json
import subprocess

import pytest

from corral import cli, config, harnesses
from corral.config import Config, ConfigError, HarnessSettings
from tests.fake_herdr import FakeHerdr

CLAUDE, CODEX, AGY = harnesses.HARNESSES
ask_agy = config.agy_catalog
AGY_RELEASES = harnesses.AGY_RELEASES
AGY_CASK = "https://formulae.brew.sh/api/cask/antigravity-cli.json"
AGY_FORMULA = "https://formulae.brew.sh/api/formula/antigravity-cli.json"


@pytest.fixture
def machine(monkeypatch):
    """The harnesses "installed": name -> (resolved path, version), and the
    latest versions "online": url -> JSON. An upgrade command installs the
    latest version of the harness it names unless machine.fail."""

    class Machine(dict):
        fail = False
        runs: list[list[str]]
        online: dict[str, object]

    m = Machine()
    m.runs, m.online = [], {}
    monkeypatch.setattr(harnesses.shutil, "which", lambda n: f"/bin/{n}" if n in m else None)
    monkeypatch.setattr(harnesses.os.path, "realpath", lambda p: m[p.rsplit("/", 1)[1]][0])
    monkeypatch.setattr(harnesses, "version", lambda n: m[n][1] if n in m else None)
    monkeypatch.setattr(harnesses, "_fetch_json", lambda url: m.online.get(url))

    def run(argv, **kwargs):
        m.runs.append(argv)
        if m.fail:
            out = "no network\n" if kwargs["stdout"] == subprocess.PIPE else None
            return subprocess.CompletedProcess(argv, 1, stdout=out)
        for name in m:
            if any(name in a for a in argv):
                m[name] = (m[name][0], "9.9.9")
        return subprocess.CompletedProcess(argv, 0, stdout="")

    monkeypatch.setattr(harnesses.subprocess, "run", run)
    return m


CODEX_CASK = "https://formulae.brew.sh/api/cask/codex.json"


@pytest.mark.parametrize(
    ("harness", "target", "kind", "via", "argv"),
    [
        (
            CLAUDE,
            "/opt/homebrew/Caskroom/claude-code@latest/2.1.0/claude",
            "cask",
            "Homebrew cask claude-code@latest",
            ("brew", "upgrade", "--cask", "claude-code@latest"),
        ),
        (
            CODEX,
            "/opt/homebrew/Cellar/codex/0.9/bin/codex",
            "formula",
            "Homebrew formula codex",
            ("brew", "upgrade", "codex"),
        ),
        (
            CODEX,
            "/usr/local/lib/node_modules/@openai/codex/bin/codex.js",
            "npm",
            "npm package @openai/codex",
            ("npm", "install", "-g", "@openai/codex@latest"),
        ),
        (
            CLAUDE,
            "/home/me/.local/share/claude/versions/2.1.0",
            "native",
            "its own installer",
            ("claude", "update"),
        ),
        (
            AGY,
            "/opt/homebrew/Caskroom/antigravity-cli/1.6.4,4620199824064512/.homebrew-command-wrappers/agy",
            "cask",
            "Homebrew cask antigravity-cli",
            ("brew", "upgrade", "--cask", "antigravity-cli"),
        ),
        (
            AGY,
            "/opt/homebrew/Cellar/antigravity-cli/1.6.4/bin/agy",
            "formula",
            "Homebrew formula antigravity-cli",
            ("brew", "upgrade", "antigravity-cli"),
        ),
        (
            AGY,
            "/home/me/.local/bin/agy",
            "native",
            "its own installer",
            ("agy", "update"),
        ),
        (
            AGY,
            "/usr/local/lib/node_modules/antigravity/bin/agy",
            "native",
            "its own installer",
            ("agy", "update"),
        ),
    ],
)
def test_detect(harness, target, kind, via, argv):
    install = harnesses.detect(harness, target)
    assert (install.kind, install.via, install.upgrade) == (kind, via, argv)


def test_latest_asks_where_the_upgrade_comes_from(machine, monkeypatch, tmp_path):
    def latest(harness, target):
        return harnesses.latest(harness, harnesses.detect(harness, target))

    machine.online.update(
        {
            CODEX_CASK: {"version": "0.162.0,abc"},
            "https://formulae.brew.sh/api/formula/codex.json": {"versions": {"stable": "0.161.0"}},
            "https://registry.npmjs.org/-/package/@openai/codex/dist-tags": {"latest": "0.162.0"},
            "https://registry.npmjs.org/-/package/@anthropic-ai/claude-code/dist-tags": {
                "latest": "2.1.295",
                "stable": "2.1.286",
            },
            AGY_CASK: {"version": "1.6.7,999"},
            AGY_FORMULA: {"versions": {"stable": "1.6.6"}},
            AGY_RELEASES: {"latest": {"cli": {"version": "1.6.8"}}},
        }
    )
    assert latest(CODEX, "/x/Caskroom/codex/1/codex") == "0.162.0"
    assert latest(CODEX, "/x/Cellar/codex/1/bin/codex") == "0.161.0"
    assert latest(CODEX, "/x/node_modules/@openai/codex/bin/codex.js") == "0.162.0"
    assert latest(CODEX, "/x/Caskroom/other-tap-codex/1/codex") is None  # not in the API
    assert (
        latest(
            AGY,
            "/opt/homebrew/Caskroom/antigravity-cli/1.6.4,4620199824064512/.homebrew-command-wrappers/agy",
        )
        == "1.6.7"
    )
    assert latest(AGY, "/opt/homebrew/Cellar/antigravity-cli/1.6.4/bin/agy") == "1.6.6"
    assert latest(AGY, "/home/me/.local/bin/agy") == "1.6.8"

    for damaged in (
        None,
        [],
        {},
        {"latest": None},
        {"latest": "1.6.8"},
        {"latest": {"cli": []}},
        {"latest": {"cli": {}}},
        {"latest": {"cli": {"version": 168}}},
        {"latest": {"cli": {"version": ""}}},
    ):
        machine.online[AGY_RELEASES] = damaged
        assert latest(AGY, "/home/me/.local/bin/agy") is None

    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    assert latest(CLAUDE, "/home/me/.local/share/claude/versions/2") == "2.1.295"
    (tmp_path / "settings.json").write_text('{"autoUpdatesChannel": "stable"}')
    assert latest(CLAUDE, "/home/me/.local/share/claude/versions/2") == "2.1.286"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "~nosuchuser-zz")
    assert latest(CLAUDE, "/home/me/.local/share/claude/versions/2") == "2.1.295"


def test_is_newer():
    assert harnesses.is_newer("2.1.295", "2.1.289")
    assert harnesses.is_newer("0.10.0", "0.9.9")
    assert not harnesses.is_newer("2.1.286", "2.1.289")  # stable channel, behind latest
    assert not harnesses.is_newer("1.0.0", "1.0.0")


def test_status(machine):
    machine["codex"] = ("/x/Caskroom/codex/1.0/codex", "1.0")
    cfg = Config()
    claude, codex, agy = harnesses.status(cfg)
    assert not claude.installed
    assert claude.command is None
    assert not agy.installed
    assert agy.title == "Antigravity CLI"
    assert (codex.version, codex.via, codex.custom) == ("1.0", "Homebrew cask codex", False)
    assert (codex.latest, codex.outdated) == (None, None)  # not checked
    assert harnesses.installed(cfg) == ["codex"]

    machine.online[CODEX_CASK] = {"version": "1.1"}
    codex = harnesses.status(cfg, check_latest=True)[1]
    assert (codex.latest, codex.outdated, codex.upgradable) == ("1.1", True, True)

    cfg.harnesses["codex"] = HarnessSettings("brew upgrade --greedy codex")
    codex = harnesses.status(cfg)[1]
    assert codex.command == ["brew", "upgrade", "--greedy", "codex"]
    assert codex.detected == ["brew", "upgrade", "--cask", "codex"]
    assert codex.custom


def test_upgrade_outcomes(machine):
    assert harnesses.upgrade("gemini").action == "unknown"
    assert harnesses.upgrade("claude").action == "not-installed"
    machine["codex"] = ("/x/Caskroom/codex/1.0/codex", "1.0")
    plan = harnesses.upgrade("codex", dry_run=True)
    assert (plan.action, plan.before, plan.latest) == ("planned", "1.0", None)  # offline
    machine.online[CODEX_CASK] = {"version": "9.9.9"}
    plan = harnesses.upgrade("codex", dry_run=True)
    assert (plan.action, plan.latest) == ("planned", "9.9.9")
    assert machine.runs == []

    machine.fail = True
    res = harnesses.upgrade("codex", capture=True)
    assert res.action == "failed"
    assert "exited with status 1" in res.error
    assert "no network" in res.error

    machine.fail = False
    res = harnesses.upgrade("codex", HarnessSettings("brew upgrade --greedy codex"))
    assert (res.action, res.before, res.after) == ("upgraded", "1.0", "9.9.9")
    assert machine.runs[-1] == ["brew", "upgrade", "--greedy", "codex"]

    runs = len(machine.runs)
    res = harnesses.upgrade("codex")  # on the latest: nothing to run
    assert (res.action, res.after, res.latest) == ("current", "9.9.9", "9.9.9")
    assert len(machine.runs) == runs
    res = harnesses.upgrade("codex", HarnessSettings("my-upgrader"))  # yours: always runs
    assert res.action == "current"
    assert machine.runs[-1] == ["my-upgrader"]


def test_config_harnesses():
    cfg = config.from_dict(
        {"harnesses": {"codex": {"command": " codex update "}, "agy": {"command": " agy update "}}}
    )
    assert cfg.harnesses == {
        "claude": HarnessSettings(),
        "codex": HarnessSettings("codex update"),
        "agy": HarnessSettings("agy update"),
    }
    for bad, msg in [
        ({"gemini": {}}, "only claude, codex, agy"),
        ({"claude": "x"}, "expected a table"),
        ({"claude": {"command": 1}}, "command: expected str"),
        ({"claude": {"command": "'open"}}, "command: No closing quotation"),
    ]:
        with pytest.raises(ConfigError, match=msg):
            config.from_dict({"harnesses": bad})


def test_save_writes_only_what_differs(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text('# mine\nroot = "~/Code"\n')
    cfg = config.load_file(path)
    config.save(cfg, path)
    assert "harnesses" not in path.read_text()

    cfg.harnesses["codex"] = HarnessSettings("npm i -g @openai/codex")
    config.save(cfg, path)
    text = path.read_text()
    assert text.startswith("# mine\n")
    assert '[harnesses.codex]\ncommand = "npm i -g @openai/codex"\n' in text
    assert "claude" not in text

    path.write_text(text.replace("[harnesses.codex]\n", "[harnesses.codex]\n# keep me\n"))
    cfg = config.load_file(path)
    cfg.harnesses["codex"] = HarnessSettings("codex update")
    config.save(cfg, path)
    assert "# keep me\n" in path.read_text()
    assert config.load_file(path).harnesses["codex"].command == "codex update"

    cfg.harnesses["agy"] = HarnessSettings("brew upgrade --cask antigravity-cli")
    config.save(cfg, path)
    assert config.load_file(path).harnesses["agy"].command == "brew upgrade --cask antigravity-cli"


def test_cli(machine, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(cli, "Herdr", FakeHerdr)
    monkeypatch.setenv("CORRAL_CONFIG", str(tmp_path / "none.toml"))
    machine["codex"] = ("/x/Caskroom/codex/1.0/codex", "1.0")
    machine.online[CODEX_CASK] = {"version": "1.1"}
    assert cli.main(["harnesses", "--json"]) == cli.EXIT_OK
    rows = json.loads(capsys.readouterr().out)["harnesses"]
    assert [(r["name"], r["installed"]) for r in rows] == [
        ("claude", False),
        ("codex", True),
        ("agy", False),
    ]
    assert (rows[1]["version"], rows[1]["latest"], rows[1]["outdated"]) == ("1.0", "1.1", True)
    assert cli.main(["harnesses"]) == cli.EXIT_OK
    assert "1.0, 1.1 available" in capsys.readouterr().out

    assert cli.main(["harnesses", "upgrade", "--json", "-n"]) == cli.EXIT_OK
    out = capsys.readouterr()
    assert [(r["name"], r["action"]) for r in json.loads(out.out)] == [("codex", "planned")]
    assert "(1.0 → 1.1)" in out.err
    assert cli.main(["harnesses", "upgrade", "--json"]) == cli.EXIT_OK
    assert json.loads(capsys.readouterr().out)[0]["after"] == "9.9.9"
    assert cli.main(["harnesses", "upgrade", "claude"]) == cli.EXIT_FAILED
    assert cli.main(["harnesses", "upgrade", "gemini"]) == cli.EXIT_USAGE


def test_agy_upgrade_refreshes_models_and_keeps_saved_on_failure(tmp_path, monkeypatch, capfd):
    monkeypatch.setattr(cli, "Herdr", FakeHerdr)
    monkeypatch.setenv("CORRAL_CONFIG", str(tmp_path / "none.toml"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(config, "agy_catalog", ask_agy)

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    state = tmp_path / "agy-state"
    state.mkdir()
    (state / "version").write_text("1.6.4\n", encoding="utf-8")
    (state / "models").write_text(
        "gemini-4-argon-low\tGemini Argon (Low)\ngemini-4-argon-high\tGemini Argon (High)\n",
        encoding="utf-8",
    )
    (state / "models_rc").write_text("0\n", encoding="utf-8")
    (state / "models_calls").write_text("", encoding="utf-8")

    agy_bin = bin_dir / "agy"
    agy_bin.write_text(
        f"""#!/bin/sh
case "$1" in
  --version) cat "{state}/version" ;;
  update)
    printf '%s\\n' "1.7.0" > "{state}/version"
    printf 'gemini-4-xenon-low\\tGemini Xenon (Low)\\n' > "{state}/models"
    printf 'gemini-4-xenon-high\\tGemini Xenon (High)\\n' >> "{state}/models"
    ;;
  models)
    cat "{state}/version" >> "{state}/models_calls"
    rc=$(cat "{state}/models_rc")
    if [ "$rc" != "0" ]; then exit "$rc"; fi
    cat "{state}/models"
    ;;
esac
""",
        encoding="utf-8",
    )
    agy_bin.chmod(0o755)
    codex_bin = bin_dir / "codex"
    codex_bin.write_text(
        f"""#!/bin/sh
case "$1" in
  --version) cat "{state}/codex_version" ;;
  update) printf '%s\\n' "2.0.0" > "{state}/codex_version" ;;
esac
""",
        encoding="utf-8",
    )
    codex_bin.chmod(0o755)
    (state / "codex_version").write_text("1.0.0\n", encoding="utf-8")

    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")
    monkeypatch.setattr(
        harnesses,
        "version",
        lambda n: (
            subprocess.run(
                [str(bin_dir / n), "--version"], capture_output=True, text=True
            ).stdout.strip()
            if (bin_dir / n).exists()
            else None
        ),
    )
    monkeypatch.setattr(
        harnesses,
        "_fetch_json",
        lambda url: (
            {"latest": {"cli": {"version": "1.7.0"}}}
            if url == AGY_RELEASES
            else {"latest": "2.0.0"}
        ),
    )
    try:
        # 1. Upgrade agy: refreshes models on disk with the new listing.
        config.clear_agy_models_cache(disk=False)
        assert cli.main(["harnesses", "upgrade", "agy", "--json"]) == cli.EXIT_OK
        res = json.loads(capfd.readouterr().out)
        assert (res[0]["name"], res[0]["action"], res[0]["before"], res[0]["after"]) == (
            "agy",
            "upgraded",
            "1.6.4",
            "1.7.0",
        )
        assert (state / "models_calls").read_text().splitlines()[-1] == "1.7.0"
        assert config.agy_catalog() == (("gemini-4-xenon", ("low", "high")),)

        # 2. Upgrade codex: does not ask agy for models.
        (state / "models_calls").write_text("", encoding="utf-8")
        assert cli.main(["harnesses", "upgrade", "codex", "--json"]) == cli.EXIT_OK
        capfd.readouterr()
        assert (state / "models_calls").read_text() == ""

        # 3. Upgrade agy again when `agy models` fails: saved list survives on disk and in use.
        (state / "version").write_text("1.6.4\n", encoding="utf-8")
        (state / "models_rc").write_text("1\n", encoding="utf-8")
        assert cli.main(["harnesses", "upgrade", "agy", "--json"]) == cli.EXIT_OK
        capfd.readouterr()
        assert (state / "models_calls").read_text().splitlines() == ["1.7.0"]
        config.clear_agy_models_cache(disk=False)
        assert config.agy_catalog() == (("gemini-4-xenon", ("low", "high")),)
    finally:
        config.clear_agy_models_cache(disk=False)
