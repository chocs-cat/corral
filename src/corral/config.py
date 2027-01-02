"""Configuration: an XDG-located TOML file layered over built-in defaults.

Lookup order for the file: $CORRAL_CONFIG, then $XDG_CONFIG_HOME/corral/
config.toml, then ~/.config/corral/config.toml. The XDG path is used on macOS
too, deliberately -- not ~/Library/Application Support.

Every key is optional; a missing file means all defaults. See DEFAULT_TOML
(written by `corral config init`) for the documented shape. `save` writes a
Config back, keeping the file's comments and layout (the TUI's settings).

Models are built-in or custom. The built-ins come from the agent CLIs
installed here, asked once per process: Claude Code's model aliases (the
packaged ones plus any its `--help` names) with the effort levels its
`--help` lists, the models `codex debug models` lists, and Antigravity's
adjustable Gemini models from `agy models` (cached on disk and kept in use
while `agy` can't answer; a failed query is remembered for an hour). When a
CLI can't say — and, for Antigravity, no list was saved — its packaged list
(CLAUDE_MODELS, CODEX_MODELS, AGY_MODELS) stands in. Custom models are the
file's [[models]]; one with a built-in's key replaces it, and `hide_models`
drops built-ins. Each model has its own effort levels.

[harnesses.<name>] can set the command that upgrades Claude Code (`claude`),
Codex (`codex`) or Antigravity CLI (`agy`); corral.harnesses does the upgrading.

[control_center] `prefix` and `name` label the workspace `corral --fresh` opens
(DEC-61), and [[control_center.tabs]] lists the tabs it gets after its Corral
tab (DEC-31); corral.ops builds them.

`favorites` lists favorite projects as absolute or ~ paths, kept as written
(DEC-32); corral.ops matches them against the scanned projects and changes
the list.

`orchestrator_tab` names the tabs of orchestrator sessions, "" for none
(DEC-36); corral.ops applies it.

`favorite_commands` lists the prompts the TUI offers for a new agent session,
in order (DEC-37); corral.ops turns one into what an agent is sent.

[plugin] `install` is the off switch for offering, installing and updating
corral's agent plugin (DEC-33); corral.plugin does the rest.

[herdr] `offer` is the off switch for offering to connect herdr and for keeping
that connection up to date (DEC-42); corral.ops does the rest.

[upgrade] `check` is the off switch for looking for corral's new releases by
itself (DEC-43); corral.releases has where that is kept.

[tui] `theme` is the one the TUI starts in, saved when another is picked there
(DEC-62).

[crew] `finished` says whether finishing a worker closes its tab (DEC-40), and
`group` whether herdr's agents list keeps crews together, and `pr_toasts`
whether herdr announces a worker's new pull request (DEC-41); corral.ops and
corral.sidebar apply them.
"""

from __future__ import annotations

import contextlib
import difflib
import functools
import json
import math
import os
import re
import shlex
import shutil
import stat
import subprocess
import threading
import time
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path

import tomlkit
from tomlkit.exceptions import TOMLKitError
from tomlkit.items import AoT, Array, Comment, InlineTable, Null, Table, Trivia, Whitespace

from corral import labels

EFFORT = "{effort}"

DEFAULT_PRUNE = frozenset(
    {
        "node_modules",
        "vendor",
        "dist",
        "build",
        "target",
        "venv",
        "env",
        "__pycache__",
        "site-packages",
        "Pods",
        "DerivedData",
        "bower_components",
    }
)

# Effort levels for a custom model of an agent with no built-in models.
FALLBACK_EFFORTS = ["low", "medium", "high"]


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class ModelSpec:
    key: str  # what you type: "sonnet"
    tool: str  # herdr agent kind: "claude", "codex", ...
    display: str  # tab label prefix: "Sonnet"
    args: tuple[str, ...]  # agent args; "{effort}" is substituted
    efforts: tuple[str, ...] = ()  # this model's levels; () = the tool's
    source: str = "custom"  # "claude-code", "codex" or "antigravity-cli", "packaged", "custom"

    @property
    def builtin(self) -> bool:
        return self.source != "custom"

    def args_for(self, effort: str) -> list[str]:
        return [a.replace(EFFORT, effort) for a in self.args]


SOURCE_NAMES = {
    "claude-code": "Claude Code",
    "codex": "Codex",
    "antigravity-cli": "Antigravity CLI",
    "packaged": "packaged",
    "custom": "custom",
}
CLI_TIMEOUT_S = 10
CLAUDE_ALIASES = ("opus", "sonnet", "fable", "haiku")
CLAUDE_EFFORTS = ("low", "medium", "high", "xhigh", "max")
CODEX_EFFORTS = ("low", "medium", "high", "xhigh", "max", "ultra")
AGY_EFFORTS = ("low", "medium", "high", "xhigh")
# Every effort level an agent CLI names, lightest first: how Antigravity's,
# which `agy models` lists in no particular order, are put in order.
EFFORT_ORDER = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra")
_READ_ERRORS = (
    OSError,
    subprocess.SubprocessError,
    ValueError,
    LookupError,
    TypeError,
    AttributeError,
)


def claude_spec(key: str, efforts=CLAUDE_EFFORTS, source: str = "packaged") -> ModelSpec:
    # The alias ("opus") always means Claude Code's latest model of that name.
    args = ("--model", key, "--effort", EFFORT)
    return ModelSpec(key, "claude", key.capitalize(), args, tuple(efforts), source)


def codex_spec(
    key: str, display: str, slug: str, efforts=CODEX_EFFORTS, source: str = "packaged"
) -> ModelSpec:
    args = ("-m", slug, "-c", f"model_reasoning_effort={EFFORT}")
    return ModelSpec(key, "codex", display, args, tuple(efforts), source)


def agy_spec(
    key: str, display: str, model: str, efforts=AGY_EFFORTS, source: str = "packaged"
) -> ModelSpec:
    args = ("--model", model, "--effort", EFFORT)
    return ModelSpec(key, "agy", display, args, tuple(efforts), source)


# Used when Claude Code, Codex or Antigravity CLI can't say which models it offers.
CLAUDE_MODELS = tuple(claude_spec(a) for a in CLAUDE_ALIASES)
CODEX_MODELS = (
    codex_spec("sol", "Sol", "gpt-6.1-sol"),
    codex_spec("astra", "Astra", "gpt-6-astra"),
    codex_spec("luna", "Luna", "gpt-6-luna", CODEX_EFFORTS[:-1]),  # no "ultra"
)
# Used when Antigravity CLI can't say and no list was saved on disk (DEC-21).
AGY_MODELS = (
    agy_spec("neon", "Neon", "gemini-4-neon"),
    agy_spec("carbon", "Carbon", "gemini-4-carbon", AGY_EFFORTS[:-1]),  # no "xhigh"
    agy_spec("helium", "Helium", "gemini-helium"),
    agy_spec("hydrogen", "Hydrogen", "gemini-4-hydrogen"),
)


def _usable(key: str, display: str, taken: set[str]) -> bool:
    return bool(key) and key not in taken and not any(c in key + display for c in " /•")


def _option_help(text: str, option: str) -> str:
    """The help text of one option in a `--help` listing: its line and the
    wrapped lines under it, up to the next option."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if line.lstrip().startswith(option):
            block = [line]
            for more in lines[i + 1 :]:
                if more.lstrip().startswith("-") or not more.strip():
                    break
                block.append(more)
            return " ".join(part.strip() for part in block)
    return ""


def parse_claude_help(text: str) -> tuple[ModelSpec, ...]:
    """Claude models from `claude --help`: the packaged aliases plus any
    other alias its --model help names, each with the levels its --effort
    help lists. Empty when the help doesn't list effort levels."""
    levels = re.search(r"\(([a-z]+(?:, [a-z]+)+)\)", _option_help(text, "--effort"))
    if not levels:
        return ()
    efforts = tuple(levels.group(1).split(", "))
    named = re.findall(r"'([a-z]+)'", _option_help(text, "--model"))
    aliases = list(dict.fromkeys([*CLAUDE_ALIASES, *named]))
    return tuple(claude_spec(a, efforts, "claude-code") for a in aliases)


def _run(*argv: str) -> str | None:
    """A CLI's stdout, or None when it isn't installed or fails."""
    exe = shutil.which(argv[0])
    if not exe:
        return None
    try:
        return subprocess.run(
            [exe, *argv[1:]],
            capture_output=True,
            text=True,
            timeout=CLI_TIMEOUT_S,
            check=True,
            stdin=subprocess.DEVNULL,
        ).stdout
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


@functools.cache
def claude_help() -> str | None:
    """`claude --help`, or None when Claude Code can't say."""
    return _run("claude", "--help")


def claude_models() -> tuple[ModelSpec, ...] | None:
    """The models the installed Claude Code offers, or None when it can't say."""
    text = claude_help()
    return (parse_claude_help(text) or None) if text else None


def parse_codex_catalog(data, taken: set[str] | None = None) -> tuple[ModelSpec, ...]:
    """ModelSpecs for the models a `codex debug models` catalog lists (not
    the hidden ones), in Codex's order. Each family's first model gets the
    short name ("sol", "Sol"); later ones keep their version ("5.6-sol",
    "5.6-Sol"). Keys in `taken` are left alone."""
    entries = data["models"] if isinstance(data, dict) else data
    listed = sorted(
        (m for m in entries if m.get("visibility", "list") == "list"),
        key=lambda m: m.get("priority", 0),
    )
    taken = set(taken or ())
    specs = []
    for m in listed:
        slug = str(m["slug"])
        name = slug.removeprefix("gpt-")
        family = name.rsplit("-", 1)[-1]
        if family.isalpha() and family not in taken:
            key, display = family, family.capitalize()
        else:
            key = name
            display = str(m.get("display_name") or name).removeprefix("GPT-")
        if not _usable(key, display, taken):
            continue
        taken.add(key)
        levels = [str(e["effort"]) for e in m.get("supported_reasoning_levels", [])]
        specs.append(codex_spec(key, display, slug, levels, "codex"))
    return tuple(specs)


@functools.cache
def codex_catalog() -> dict | list | None:
    """The installed Codex's model catalog, or None when it can't say."""
    out = _run("codex", "debug", "models")
    try:
        return json.loads(out) if out else None
    except ValueError:
        return None


def codex_models(taken: set[str] | None = None) -> tuple[ModelSpec, ...] | None:
    """The models the installed Codex offers, or None when it can't say."""
    data = codex_catalog()
    if data is None:
        return None
    try:
        return parse_codex_catalog(data, taken) or None
    except _READ_ERRORS:
        return None


# One line of `agy models`: `gemini-4-neon-high<TAB>Gemini Neon (High)`.
_AGY_LINE = re.compile(
    r"(?P<model>gemini-[a-z0-9.-]+)-(?P<effort>[a-z]+)\s+Gemini\s.*\((?P<label>[A-Za-z]+)\)\s*"
)
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")

# Antigravity's models as `agy models` lists them, one entry per model: its
# name and its effort levels, lightest first. What the disk cache holds.
AgyCatalog = tuple[tuple[str, tuple[str, ...]], ...]
AGY_CACHE_TTL_S = 24 * 60 * 60
AGY_FAIL_TTL_S = 60 * 60
_agy_cache: list[AgyCatalog | None] = []


@dataclass(frozen=True)
class _AgyCache:
    """What `agy-models.json` holds: the last saved model list (if any) and
    when a query last failed (if the last query failed)."""

    catalog: AgyCatalog | None = None
    version: str | None = None
    fetched_at: float | None = None
    failed_at: float | None = None
    failed_version: str | None = None


def _agy_cache_path() -> Path | None:
    """`<XDG state dir>/corral/agy-models.json`, or None when $XDG_STATE_HOME
    names an unknown ~user."""
    base = os.environ.get("XDG_STATE_HOME") or "~/.local/state"
    state = expand_user(base)
    return state.absolute() / "corral" / "agy-models.json" if state is not None else None


def _agy_version() -> str | None:
    """The installed Antigravity CLI's version (`agy --version`), or None."""
    out = _run("agy", "--version")
    if not out:
        return None
    lines = out.strip().splitlines()
    return lines[0].strip() or None if lines else None


def _parse_float(value: object) -> float | None:
    """A finite float from JSON, or None (rejecting bools, inf/nan, and
    integers too large for a float)."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        num = float(value)
    except OverflowError:
        return None
    return num if math.isfinite(num) else None


def _within_ttl(now: float, ts: float | None, ttl: float) -> bool:
    return ts is not None and 0 <= now - ts < ttl


def _parse_cached_models(raw: object) -> AgyCatalog | None:
    if not isinstance(raw, list) or not raw:
        return None
    catalog: list[tuple[str, tuple[str, ...]]] = []
    for item in raw:
        if not isinstance(item, dict):
            return None
        model = item.get("model")
        efforts = item.get("efforts")
        if (
            not isinstance(model, str)
            or not model
            or not isinstance(efforts, list)
            or len(efforts) < 2
            or not all(isinstance(e, str) and e for e in efforts)
        ):
            return None
        catalog.append((model, tuple(efforts)))
    return tuple(catalog)


def _read_agy_cache(path: Path | None) -> _AgyCache:
    """Read `agy-models.json`. An unreadable or invalid saved list gives
    `catalog=None`; an invalid failure record is ignored."""
    if path is None:
        return _AgyCache()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return _AgyCache()
    if not isinstance(data, dict):
        return _AgyCache()
    version = data.get("version")
    fetched = _parse_float(data.get("fetched_at"))
    catalog = (
        _parse_cached_models(data.get("models"))
        if isinstance(version, str) and version and fetched is not None
        else None
    )
    failed_version = data.get("failed_version")
    failed_at = _parse_float(data.get("failed_at"))
    if not (isinstance(failed_version, str) and failed_version and failed_at is not None):
        failed_version, failed_at = None, None
    return _AgyCache(
        catalog=catalog,
        version=version if catalog is not None else None,
        fetched_at=fetched if catalog is not None else None,
        failed_at=failed_at,
        failed_version=failed_version,
    )


def _write_agy_cache(path: Path | None, cache: _AgyCache) -> None:
    """Write the Antigravity model cache atomically; failures are ignored so a
    read-only state directory never blocks `config.load()`."""
    if path is None:
        return
    payload: dict[str, object] = {}
    if cache.catalog is not None and cache.version is not None and cache.fetched_at is not None:
        payload["version"] = cache.version
        payload["fetched_at"] = cache.fetched_at
        payload["models"] = [{"model": m, "efforts": list(e)} for m, e in cache.catalog]
    if cache.failed_at is not None and cache.failed_version is not None:
        payload["failed_at"] = cache.failed_at
        payload["failed_version"] = cache.failed_version
    with contextlib.suppress(ConfigError, OSError):
        _replace_file(path, json.dumps(payload, indent=2) + "\n")


def _read_agy_catalog(*, refresh: bool = False) -> AgyCatalog | None:
    """The installed Antigravity CLI's models, cached on disk per version for
    24 hours (DEC-21). When `agy` can't answer, the last saved list stays in
    use whatever its age or version, and a failed query is remembered for an
    hour so commands don't each wait for it; `refresh` (`corral models`) always
    asks."""
    path = _agy_cache_path()
    cache = _read_agy_cache(path)
    version = _agy_version()
    if not version:
        return cache.catalog
    now = time.time()
    if not refresh:
        if (
            cache.catalog is not None
            and cache.version == version
            and _within_ttl(now, cache.fetched_at, AGY_CACHE_TTL_S)
        ):
            return cache.catalog
        if cache.failed_version == version and _within_ttl(now, cache.failed_at, AGY_FAIL_TTL_S):
            return cache.catalog
    out = _run("agy", "models")
    fresh = parse_agy_listing(out) if out else ()
    if fresh:
        _write_agy_cache(path, _AgyCache(catalog=fresh, version=version, fetched_at=now))
        return fresh
    latest = _read_agy_cache(path)
    if latest.catalog is not None and (
        latest.catalog,
        latest.version,
        latest.fetched_at,
    ) != (cache.catalog, cache.version, cache.fetched_at):
        return latest.catalog
    _write_agy_cache(path, replace(cache, failed_at=now, failed_version=version))
    return cache.catalog


def clear_agy_models_cache(*, disk: bool = True) -> None:
    """Drop the in-process Antigravity model cache, and (by default) the
    on-disk `agy-models.json` cache (DEC-21)."""
    _agy_cache.clear()
    if disk:
        path = _agy_cache_path()
        if path is not None:
            with contextlib.suppress(OSError):
                path.unlink(missing_ok=True)


def agy_catalog(*, refresh: bool = False) -> AgyCatalog | None:
    """The installed Antigravity CLI's models, cached in memory for the
    process and on disk per `agy` version for 24 hours (DEC-21)."""
    if not refresh and _agy_cache:
        return _agy_cache[0]
    result = _read_agy_catalog(refresh=refresh)
    _agy_cache[:] = [result]
    return result


def refresh_agy_models() -> AgyCatalog | None:
    """Re-query `agy models` and update the disk cache, keeping any saved list
    if `agy` can't answer (DEC-21)."""
    return agy_catalog(refresh=True)


def parse_agy_listing(text: str) -> AgyCatalog:
    """Antigravity's own Gemini models with adjustable effort levels, from
    `agy models`, in its order (DEC-21). Each model's `<model>-<effort>` lines
    become one entry. Orchestrator models (fixed effort), partner models
    (Claude's) and anything else it prints are left out."""
    found: dict[str, set[str]] = {}
    for line in text.splitlines():
        m = _AGY_LINE.fullmatch(_ANSI.sub("", line).strip())
        if m and m["effort"] == m["label"].lower() and m["effort"] in EFFORT_ORDER:
            found.setdefault(m["model"], set()).add(m["effort"])
    return tuple(
        (model, tuple(e for e in EFFORT_ORDER if e in efforts))
        for model, efforts in found.items()
        if len(efforts) > 1
    )


def agy_specs(catalog: AgyCatalog, taken: set[str] | None = None) -> tuple[ModelSpec, ...]:
    """ModelSpecs for an Antigravity catalog. Each family's first model gets
    the short name ("neon", "Neon"); later ones, and one whose short name is
    in `taken`, keep their version ("4-neon", "4-Neon")."""
    taken = set(taken or ())
    specs = []
    for model, efforts in catalog:
        name = model.removeprefix("gemini-")
        family = name.rsplit("-", 1)[-1]
        if family.isalpha() and family not in taken:
            key, display = family, family.capitalize()
        else:
            key = name
            display = f"{name.removesuffix(family)}{family.capitalize()}"
        if not _usable(key, display, taken):
            continue
        taken.add(key)
        specs.append(agy_spec(key, display, model, efforts, "antigravity-cli"))
    return tuple(specs)


def parse_agy_models(text: str, taken: set[str] | None = None) -> tuple[ModelSpec, ...]:
    """ModelSpecs for the models `agy models` lists (DEC-21)."""
    return agy_specs(parse_agy_listing(text), taken)


def agy_models(taken: set[str] | None = None) -> tuple[ModelSpec, ...] | None:
    """The models the installed Antigravity CLI offers, or None when it
    can't say."""
    catalog = agy_catalog()
    return (agy_specs(catalog, taken) or None) if catalog else None


def builtin_models() -> tuple[ModelSpec, ...]:
    """Claude Code's models, then Codex's, then Antigravity CLI's."""
    claude = claude_models() or CLAUDE_MODELS
    codex = codex_models({m.key for m in claude}) or CODEX_MODELS
    agy = agy_models({m.key for m in (*claude, *codex)}) or AGY_MODELS
    return (*claude, *codex, *agy)


PERCENT_MIN, PERCENT_MAX = 10, 90

# The numbers the settings screen and `corral config set` accept, both ends
# included. A file's own aren't held to them.
RANGES: dict[str, tuple[float, float]] = {
    "scan_depth": (0, 10),
    "refresh_seconds": (0.5, 3600),
    "agent_timeout_ms": (1000, 300_000),
    "shell_timeout_ms": (1000, 300_000),
}

# What becomes of the tab of a worker whose result is recorded (DEC-40).
CREW_FINISHED = ("close", "keep")

# What [tui] theme may be, the default first (DEC-62).
THEMES = ("dark", "light")

# The agent CLIs corral can upgrade: Claude Code, Codex and Antigravity CLI (DEC-22).
HARNESS_NAMES = ("claude", "codex", "agy")


@dataclass(frozen=True)
class HarnessSettings:
    """How `corral harnesses upgrade` upgrades one harness. `command`: what
    upgrades it, or "" for the way it was installed (corral.harnesses works
    that out)."""

    command: str = ""


def _default_harnesses() -> dict[str, HarnessSettings]:
    return {name: HarnessSettings() for name in HARNESS_NAMES}


def program(cmd: str) -> str | None:
    """The program a pane command runs: "lazygit" for "lazygit -p .", None
    for a plain shell ("") or a command that can't be parsed."""
    try:
        words = shlex.split(cmd)
    except ValueError:
        return None
    return words[0] if words else None


@dataclass(frozen=True)
class Pane:
    """One pane of the utility tab (DEC-27). The first pane is the tab's own;
    each later one splits an earlier pane (`split`, by name) `right` or
    `down`, taking `percent` of it. `command` "" is a plain shell; a
    `git_only` pane is a plain shell outside a git work tree."""

    name: str
    command: str = ""
    split: str | None = None
    direction: str | None = None
    percent: int | None = None
    focus: bool = False
    git_only: bool = False


# The old [utility] keys, now a shorthand for one pane on top and two below.
SHORTHAND_KEYS = ("top", "bottom_left", "bottom_right", "top_percent", "bottom_left_percent")
DIRECTIONS = ("right", "down")


def _shorthand_panes(
    top: str = "yazi",
    bottom_left: str = "",
    bottom_right: str = "lazygit",
    top_percent: int = 50,
    bottom_left_percent: int = 35,
) -> tuple[Pane, ...]:
    """The shorthand's three panes (DEC-27); a lazygit pane is git-only."""

    def git_only(cmd: str) -> bool:
        return program(cmd) == "lazygit"

    return (
        Pane("top", top, git_only=git_only(top)),
        Pane(
            "bottom_left",
            bottom_left,
            "top",
            "down",
            100 - top_percent,
            focus=True,
            git_only=git_only(bottom_left),
        ),
        Pane(
            "bottom_right",
            bottom_right,
            "bottom_left",
            "right",
            100 - bottom_left_percent,
            git_only=git_only(bottom_right),
        ),
    )


@dataclass(frozen=True)
class Utility:
    """The utility tab: its panes in the order they are built (DEC-27). The
    default is the shorthand's: yazi on top, a shell and lazygit below."""

    enabled: bool = True
    panes: tuple[Pane, ...] = field(default_factory=_shorthand_panes)

    @classmethod
    def shorthand(
        cls,
        enabled: bool = True,
        top: str = "yazi",
        bottom_left: str = "",
        bottom_right: str = "lazygit",
        top_percent: int = 50,
        bottom_left_percent: int = 35,
    ) -> Utility:
        """The layout the old keys describe: one pane on top, two below.
        The sizes are the top pane's share of the tab's height and the
        bottom-left pane's share of the bottom row's width."""
        return cls(
            enabled,
            _shorthand_panes(top, bottom_left, bottom_right, top_percent, bottom_left_percent),
        )

    def as_shorthand(self) -> dict | None:
        """The five shorthand values that give this layout, or None when the
        shorthand can't say it."""
        if [p.name for p in self.panes] != ["top", "bottom_left", "bottom_right"]:
            return None
        top, left, right = self.panes
        if left.percent is None or right.percent is None:
            return None
        values = {
            "top": top.command,
            "bottom_left": left.command,
            "bottom_right": right.command,
            "top_percent": 100 - left.percent,
            "bottom_left_percent": 100 - right.percent,
        }
        return values if Utility.shorthand(self.enabled, **values) == self else None

    def focused(self) -> Pane:
        """The pane that gets the focus (DEC-27): the one with `focus` set,
        else the first plain shell, else the first pane."""
        return (
            next((p for p in self.panes if p.focus), None)
            or next((p for p in self.panes if not p.command), None)
            or self.panes[0]
        )


@dataclass(frozen=True)
class Preset:
    """A utility-tab shape the settings screen offers (DEC-28)."""

    key: str
    title: str
    panes: tuple[Pane, ...]


PRESETS = (
    Preset("one", "One pane", (Pane("main"),)),
    Preset("side", "Side by side", (Pane("left"), Pane("right", "", "left", "right", 50))),
    Preset("stacked", "Stacked", (Pane("top"), Pane("bottom", "", "top", "down", 50))),
    Preset(
        "top_two",
        "Top and two below",
        (
            Pane("top"),
            Pane("bottom_left", "", "top", "down", 50, focus=True),
            Pane("bottom_right", "", "bottom_left", "right", 50),
        ),
    ),
    Preset(
        "left_two",
        "Left and two on the right",
        (
            Pane("left"),
            Pane("top_right", "", "left", "right", 50),
            Pane("bottom_right", "", "top_right", "down", 50),
        ),
    ),
    Preset(
        "grid",
        "Grid of four",
        (
            Pane("top_left"),
            Pane("bottom_left", "", "top_left", "down", 50),
            Pane("top_right", "", "top_left", "right", 50),
            Pane("bottom_right", "", "bottom_left", "right", 50),
        ),
    ),
)


def preset_of(panes: tuple[Pane, ...]) -> Preset | None:
    """The preset whose shape this is (DEC-28): the same names in order,
    each splitting the same pane the same way. Commands, sizes, focus and
    git_only don't count."""

    def shape(ps):
        return [(p.name, p.split, p.direction) for p in ps]

    return next((pr for pr in PRESETS if shape(pr.panes) == shape(panes)), None)


def reshape(current: tuple[Pane, ...], target: tuple[Pane, ...]) -> tuple[Pane, ...]:
    """`target`'s shape (names, splits, directions, focus) with each
    position's command, git_only and size taken from `current` (DEC-28).
    Positions past `current` keep `target`'s own; the first pane has no
    size."""
    out = []
    for i, t in enumerate(target):
        if i < len(current):
            c = current[i]
            t = replace(t, command=c.command, git_only=c.git_only)
            if i > 0 and c.percent is not None:
                t = replace(t, percent=c.percent)
        out.append(t)
    return tuple(out)


# Control Center (DEC-26): the workspace `corral --fresh` builds, under the name
# it has unless the settings say otherwise, and its fixed first tab.
CONTROL_CENTER = "Control Center"
CORRAL_TAB = "Corral"


@dataclass(frozen=True)
class ControlTab:
    """One extra tab of Control Center (DEC-31), "" for a key that isn't set.
    It runs `command` or an `agent` ("model[/effort]"), or is a plain shell
    with neither. `folder` is as written, checked only when the tab is built.
    `origin` is where the file has it and what it said when loaded, so `save`
    can tell which entry an edited copy (dataclasses.replace) came from."""

    name: str = ""
    command: str = ""
    agent: str = ""
    folder: str = ""
    origin: tuple[int, ControlTab] | None = field(default=None, compare=False, repr=False)

    def data(self) -> dict[str, str]:
        return {k: getattr(self, k) for k in TAB_KEYS}


TAB_KEYS = ("name", "command", "agent", "folder")
LABEL_KEYS = ("prefix", "name")


@dataclass(frozen=True)
class ControlCenter:
    tabs: tuple[ControlTab, ...] = ()
    prefix: str = "🟪"  # never "" (DEC-61)
    name: str = CONTROL_CENTER  # "" = the prefix alone

    @property
    def label(self) -> str:
        """The workspace's label in herdr."""
        return f"{self.prefix} {self.name}".rstrip()

    def has_label(self, label: str) -> bool:
        """Whether a workspace labelled `label` is Control Center: by its prefix,
        so one opened before its name changed still is (DEC-61), or by the label
        it had before there was a prefix."""
        return label in (self.prefix, CONTROL_CENTER) or label.startswith(f"{self.prefix} ")

    def data(self) -> dict:
        return {
            **{k: getattr(self, k) for k in LABEL_KEYS},
            "tabs": [t.data() for t in self.tabs],
        }


@dataclass
class Config:
    root: Path = field(default_factory=lambda: Path("~/Code").expanduser())
    scan_depth: int = 3
    nested_folders: bool = False  # also list plain nested folders (DEC-24)
    prune: frozenset[str] = DEFAULT_PRUNE
    default_agents: tuple[str, ...] = ("sonnet/medium",)
    orchestrator_tab: str = "💎"  # an orchestrator's tab name, "" = not renamed (DEC-36)
    favorite_commands: tuple[str, ...] = ("/corral:orchestrator",)  # () = none (DEC-37)
    refresh_seconds: float = 3.0
    agent_timeout_ms: int = 60000
    shell_timeout_ms: int = 90000  # for a new pane's shell to be at its prompt (DEC-48)
    utility: Utility = field(default_factory=Utility)
    control_center: ControlCenter = ControlCenter()
    harnesses: dict[str, HarnessSettings] = field(default_factory=_default_harnesses)
    builtin_models: tuple[ModelSpec, ...] = field(default_factory=lambda: builtin_models())
    custom_models: tuple[ModelSpec, ...] = ()  # the file's [[models]]
    hide_models: frozenset[str] = frozenset()  # built-ins not offered
    favorites: tuple[str, ...] = ()  # absolute or ~ paths, as written (DEC-32)
    plugin_install: bool = True  # offer and update corral's plugin (DEC-33)
    herdr_offer: bool = True  # offer to connect herdr, and keep that up to date (DEC-42)
    upgrade_check: bool = True  # look for corral's new releases, and say so (DEC-43)
    tui_theme: str = THEMES[0]  # the TUI's theme: "dark" or "light" (DEC-62)
    crew_finished: str = "close"  # a finished worker's tab: "close" or "keep" (DEC-40)
    crew_group: bool = True  # herdr's agents list keeps crews together (DEC-41)
    crew_pr_toasts: bool = False  # a toast for each new pull request (DEC-41)
    path: Path | None = None  # file it was loaded from, if any

    @property
    def models(self) -> tuple[ModelSpec, ...]:
        """The models offered: the built-ins in order, each replaced by a
        custom model with its key or dropped if hidden, then the other custom
        models."""
        custom = {m.key: m for m in self.custom_models}
        out = []
        for b in self.builtin_models:
            if b.key in custom:
                out.append(custom.pop(b.key))
            elif b.key not in self.hide_models:
                out.append(b)
        return (*out, *custom.values())

    def replaced(self, model: ModelSpec) -> bool:
        """Whether a custom model replaces this built-in."""
        return any(m.key == model.key for m in self.custom_models)

    def model(self, key: str) -> ModelSpec:
        for m in self.models:
            if m.key == key:
                return m
        known = ", ".join(m.key for m in self.models)
        raise ConfigError(f"unknown model '{key}' (known: {known})")

    def model_by_display(self, display: str) -> ModelSpec | None:
        want = display.strip().lower()
        return next((m for m in self.known_models if m.display.lower() == want), None)

    @property
    def known_models(self) -> tuple[ModelSpec, ...]:
        """The models offered plus hidden built-ins: tabs made with a model
        before it was hidden are still agent tabs."""
        hidden = (m for m in self.builtin_models if m.key in self.hide_models)
        return (*self.models, *hidden)

    def efforts_for(self, tool: str) -> list[str]:
        """Effort levels for a model of `tool` that lists none: those of the
        tool's first built-in model."""
        first = next((m for m in self.builtin_models if m.tool == tool and m.efforts), None)
        return list(first.efforts) if first else list(FALLBACK_EFFORTS)

    def efforts_of(self, model: ModelSpec) -> list[str]:
        """The model's own effort levels, else its tool's."""
        return list(model.efforts) or self.efforts_for(model.tool)


def config_path() -> Path:
    if env := os.environ.get("CORRAL_CONFIG"):
        return _expand(env, "$CORRAL_CONFIG")
    base = os.environ.get("XDG_CONFIG_HOME") or "~/.config"
    return _expand(base, "$XDG_CONFIG_HOME") / "corral" / "config.toml"


def config_file(given: str | None = None) -> Path:
    """The config file to use: `given` (--config), else config_path()."""
    return _expand(given, "--config") if given else config_path()


def load_file(path: Path | None = None) -> Config:
    """The config file (if present) over the defaults, and nothing else:
    --root and $CORRAL_ROOT override a session, but never belong in the file."""
    path = path or config_path()
    data = _read(path)
    cfg = from_dict(data or {})
    cfg.path = None if data is None else path
    return cfg


def _read(path: Path) -> dict | None:
    """The file's TOML, None when there is no file."""
    try:
        return tomllib.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise ConfigError(f"{path}: {e}") from e


def load_sidebar(path: Path | None = None, root: str | None = None) -> Config:
    """Only the settings herdr's sidebar depends on, the rest at their
    defaults, without models. herdr runs `corral herdr sync` at every change,
    maybe with a PATH where the agent CLIs aren't: asking them for their models
    would be slow, and a setting that names one could then fail."""
    path = path or config_path()
    data = _read(path) or {}
    cfg = Config(builtin_models=())
    _orchestrator_tab(data, cfg)
    if "control_center" in data:
        cfg.control_center = _control_label(_expect(data, "control_center", dict))
    _crew(data, cfg)
    return cfg


def load(path: Path | None = None, root: str | None = None) -> Config:
    """Load the config file (if present) over the defaults. `root` (from a CLI
    flag) beats $CORRAL_ROOT, which beats the file's `root`."""
    cfg = load_file(path)
    override = root_override(root)
    if override:
        cfg.root = expand_root(override)
    return cfg


def root_override(root: str | None = None) -> str | None:
    """The root that beats the file's for this session, if any."""
    return root or os.environ.get("CORRAL_ROOT") or None


def _expect(data: dict, key: str, kind: type | tuple[type, ...], where: str = ""):
    v = data[key]
    if not isinstance(v, kind):
        raise ConfigError(f"{where}{key}: expected {getattr(kind, '__name__', kind)}")
    return v


def _strings(data: dict, key: str) -> list[str]:
    value = _expect(data, key, list)
    for i, v in enumerate(value):
        if not isinstance(v, str):
            raise ConfigError(f"{key}[{i}]: expected text, got {v!r}")
    return value


def _percent(table: dict, key: str, default: int) -> int:
    if key not in table:
        return default
    v = table[key]
    if isinstance(v, bool) or not isinstance(v, int) or not PERCENT_MIN <= v <= PERCENT_MAX:
        raise ConfigError(f"utility.{key}: expected a whole number, {PERCENT_MIN} to {PERCENT_MAX}")
    return v


def _utility(u: dict) -> Utility:
    """[utility]: the pane list or the shorthand keys, not both (DEC-27)."""
    enabled = bool(u.get("enabled", True))
    shorthand = [k for k in SHORTHAND_KEYS if k in u]
    if "panes" in u and shorthand:
        raise ConfigError(
            f"utility: set panes or the shorthand keys ({', '.join(SHORTHAND_KEYS)}), not both"
        )
    if "panes" in u:
        return Utility(enabled, _panes(u["panes"]))
    kw: dict = {k: str(u[k]) for k in SHORTHAND_KEYS[:3] if k in u}
    kw |= {k: _percent(u, k, 0) for k in SHORTHAND_KEYS[3:] if k in u}
    return Utility.shorthand(enabled, **kw)


def _panes(value) -> tuple[Pane, ...]:
    """[[utility.panes]], checked in list order (DEC-27)."""
    if not isinstance(value, list):
        raise ConfigError("utility.panes: expected an array of tables")
    if not value:
        raise ConfigError("utility.panes: expected at least one pane")
    panes: list[Pane] = []
    for i, t in enumerate(value):
        if not isinstance(t, dict):
            raise ConfigError(f"utility.panes[{i}]: expected a table")
        name = t.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ConfigError(f"utility.panes[{i}]: name is required")
        where = f"utility.panes[{i}] '{name}': "
        if any(p.name == name for p in panes):
            raise ConfigError(f"{where}duplicate name")
        for key, kind in (("command", str), ("split", str), ("direction", str)):
            if key in t:
                _expect(t, key, kind, where)
        for key in ("focus", "git_only"):
            if key in t:
                _expect(t, key, bool, where)
        if not panes:
            if any(k in t for k in ("split", "direction", "percent")):
                raise ConfigError(
                    f"{where}the first pane splits nothing; remove split, direction and percent"
                )
        else:
            for key in ("split", "direction", "percent"):
                if key not in t:
                    raise ConfigError(f"{where}{key} is required")
            if not any(p.name == t["split"] for p in panes):
                raise ConfigError(f"{where}split: no earlier pane named '{t['split']}'")
            if t["direction"] not in DIRECTIONS:
                raise ConfigError(f'{where}direction: expected "right" or "down"')
            pct = t["percent"]
            if (
                isinstance(pct, bool)
                or not isinstance(pct, int)
                or not PERCENT_MIN <= pct <= PERCENT_MAX
            ):
                raise ConfigError(
                    f"{where}percent: expected a whole number, {PERCENT_MIN} to {PERCENT_MAX}"
                )
        if t.get("focus") and (first := next((p for p in panes if p.focus), None)):
            raise ConfigError(f"{where}focus is already set on '{first.name}'")
        panes.append(
            Pane(
                name,
                t.get("command", ""),
                t.get("split"),
                t.get("direction"),
                t.get("percent"),
                focus=t.get("focus", False),
                git_only=t.get("git_only", False),
            )
        )
    return tuple(panes)


def _control_tab(t: dict) -> ControlTab:
    """A [[control_center.tabs]] entry's values; blank ones are unset."""
    name, command, agent, folder = (str(t.get(k, "")) for k in TAB_KEYS)
    return ControlTab(name.strip(), command if command.strip() else "", agent.strip(), folder)


def check_control_tab(tab: ControlTab, others: Iterable[ControlTab], cfg: Config) -> None:
    """DEC-31's rules for one tab beside `others`; ConfigError says which one
    it breaks. Both the file and the settings screen's editor are checked
    here."""
    if tab.command and tab.agent:
        raise ConfigError("set command or agent, not both")
    if tab.agent:
        try:
            cfg.model(tab.agent.partition("/")[0])
        except ConfigError as e:
            raise ConfigError(f"agent: {e}") from None
    elif not tab.name:
        raise ConfigError("name is required unless the tab runs an agent")
    if tab.name == CORRAL_TAB:
        raise ConfigError(f"name: '{CORRAL_TAB}' is taken by corral's own tab")
    if tab.name and any(other.name == tab.name for other in others):
        raise ConfigError("name: another tab has it; expected a unique name")
    if tab.folder and not tab.folder.startswith(("/", "~")):
        raise ConfigError("folder: expected an absolute or ~ path")


def _control_label(table: dict) -> ControlCenter:
    """[control_center]'s `prefix` and `name` (DEC-61), without its tabs."""
    where = "control_center."
    out = ControlCenter()
    for key in LABEL_KEYS:
        if key in table:
            value = _expect(table, key, str, where).strip()
            if any(ord(c) < 32 or ord(c) == 127 for c in value):
                raise ConfigError(f"{where}{key}: expected one line of plain text")
            out = replace(out, **{key: value})
    if not out.prefix:
        raise ConfigError(f"{where}prefix: it can't be blank; use a character such as 🟪")
    if len(out.prefix.split()) > 1:
        raise ConfigError(f"{where}prefix: '{out.prefix}' has a space in it")
    # Alone it is the whole label, which must not be a project's (DEC-26).
    if not out.name and (out.prefix == "~" or any(c.isalnum() for c in out.prefix)):
        raise ConfigError(
            f"{where}name: it can be blank only when the prefix is a symbol; '{out.prefix}' "
            "alone could be a project's workspace"
        )
    return out


def _control_center(table: dict, cfg: Config) -> ControlCenter:
    """[control_center]: its label, and [[control_center.tabs]] checked in list
    order (DEC-31). `cfg` already has its models."""
    out = _control_label(table)
    value = table.get("tabs", [])
    if not isinstance(value, list):
        raise ConfigError("control_center.tabs: expected an array of tables")
    tabs: list[ControlTab] = []
    for i, t in enumerate(value):
        where = f"control_center.tabs[{i}]"
        if not isinstance(t, dict):
            raise ConfigError(f"{where}: expected a table")
        for key in TAB_KEYS:
            if key in t:
                _expect(t, key, str, f"{where}.")
        tab = _control_tab(t)
        if tab.name:
            where += f" '{tab.name}'"
        try:
            check_control_tab(tab, tabs, cfg)
        except ConfigError as e:
            raise ConfigError(f"{where}: {e}") from None
        tabs.append(replace(tab, origin=(i, tab)))
    return replace(out, tabs=tuple(tabs))


def from_dict(data: dict) -> Config:
    cfg = Config()
    if "root" in data:
        cfg.root = expand_root(_expect(data, "root", str))
    if "scan_depth" in data:
        cfg.scan_depth = _expect(data, "scan_depth", int)
    if "nested_folders" in data:
        cfg.nested_folders = _expect(data, "nested_folders", bool)
    if "prune" in data:
        cfg.prune = frozenset(_strings(data, "prune"))
    if "prune_extra" in data:
        cfg.prune = cfg.prune | frozenset(_strings(data, "prune_extra"))
    if "default_agents" in data:
        cfg.default_agents = tuple(_strings(data, "default_agents"))
    _orchestrator_tab(data, cfg)
    if "favorite_commands" in data:
        commands = _expect(data, "favorite_commands", list)
        for i, command in enumerate(commands):
            try:
                check_command(command)
            except ConfigError as e:
                raise ConfigError(f"favorite_commands[{i}]: {e}") from None
        cfg.favorite_commands = tuple(commands)
    if "refresh_seconds" in data:
        cfg.refresh_seconds = float(_expect(data, "refresh_seconds", (int, float)))
    if "agent_timeout_ms" in data:
        cfg.agent_timeout_ms = _expect(data, "agent_timeout_ms", int)
    if "shell_timeout_ms" in data:
        cfg.shell_timeout_ms = _expect(data, "shell_timeout_ms", int)

    if "utility" in data:
        cfg.utility = _utility(_expect(data, "utility", dict))

    if "harnesses" in data:
        cfg.harnesses = _default_harnesses()
        for name, h in _expect(data, "harnesses", dict).items():
            where = f"harnesses.{name}"
            if name not in HARNESS_NAMES:
                raise ConfigError(f"{where}: corral upgrades only {', '.join(HARNESS_NAMES)}")
            if not isinstance(h, dict):
                raise ConfigError(f"{where}: expected a table")
            command = _expect(h, "command", str, f"{where}.") if "command" in h else ""
            try:
                shlex.split(command)
            except ValueError as e:
                raise ConfigError(f"{where}.command: {e}") from None
            cfg.harnesses[name] = HarnessSettings(command.strip())

    if "models" in data:
        models = []
        for i, m in enumerate(_expect(data, "models", list)):
            where = f"models[{i}]."
            if not isinstance(m, dict):
                raise ConfigError(f"models[{i}]: expected a table")
            for k in ("key", "tool", "display"):
                if k not in m:
                    raise ConfigError(f"{where}{k} is required")
            args = m.get("args", [])
            if isinstance(args, str):
                args = args.split()
            if not isinstance(args, list):
                raise ConfigError(f"{where}args: expected array")
            levels = m.get("efforts", [])
            if not isinstance(levels, list):
                raise ConfigError(f"{where}efforts: expected array")
            models.append(
                ModelSpec(
                    key=str(m["key"]),
                    tool=str(m["tool"]),
                    display=str(m["display"]),
                    args=tuple(str(a) for a in args),
                    efforts=tuple(str(e) for e in levels),
                )
            )
        keys = [m.key for m in models]
        dupes = sorted({k for k in keys if keys.count(k) > 1})
        if dupes:
            raise ConfigError(f"models: duplicate key(s): {', '.join(dupes)}")
        cfg.custom_models = tuple(models)

    if "hide_models" in data:
        cfg.hide_models = frozenset(str(k) for k in _expect(data, "hide_models", list))
    if not cfg.models:
        raise ConfigError("models: at least one model is required")

    for spec in cfg.default_agents:
        cfg.model(spec.partition("/")[0])  # fail early on a bad default
    if "control_center" in data:
        cfg.control_center = _control_center(_expect(data, "control_center", dict), cfg)
    if "favorites" in data:
        cfg.favorites = _favorites(_expect(data, "favorites", list))
    if "plugin" in data:
        table = _expect(data, "plugin", dict)
        unknown = sorted(set(table) - {"install"})
        if unknown:
            raise ConfigError(f"plugin: unknown key(s): {', '.join(unknown)}")
        if "install" in table:
            cfg.plugin_install = _expect(table, "install", bool, "plugin.")
    if "herdr" in data:
        table = _expect(data, "herdr", dict)
        unknown = sorted(set(table) - {"offer"})
        if unknown:
            raise ConfigError(f"herdr: unknown key(s): {', '.join(unknown)}")
        if "offer" in table:
            cfg.herdr_offer = _expect(table, "offer", bool, "herdr.")
    if "upgrade" in data:
        table = _expect(data, "upgrade", dict)
        unknown = sorted(set(table) - {"check"})
        if unknown:
            raise ConfigError(f"upgrade: unknown key(s): {', '.join(unknown)}")
        if "check" in table:
            cfg.upgrade_check = _expect(table, "check", bool, "upgrade.")
    if "tui" in data:
        table = _expect(data, "tui", dict)
        unknown = sorted(set(table) - {"theme"})
        if unknown:
            raise ConfigError(f"tui: unknown key(s): {', '.join(unknown)}")
        theme = table.get("theme", THEMES[0])
        if theme not in THEMES:
            raise ConfigError(
                f"tui.theme: expected {' or '.join(map(repr, THEMES))}, got {theme!r}"
            )
        cfg.tui_theme = theme
    _crew(data, cfg)
    return cfg


def _orchestrator_tab(data: dict, cfg: Config) -> None:
    if "orchestrator_tab" not in data:
        return
    name = _expect(data, "orchestrator_tab", str).strip()
    if labels.parse(name):  # it would count as that model's tab (DEC-36)
        raise ConfigError(
            f"orchestrator_tab: '{name}' reads as a Model{labels.BULLET}effort tab name; "
            "use another"
        )
    cfg.orchestrator_tab = name


def _crew(data: dict, cfg: Config) -> None:
    if "crew" not in data:
        return
    table = _expect(data, "crew", dict)
    unknown = sorted(set(table) - {"finished", "group", "pr_toasts"})
    if unknown:
        raise ConfigError(f"crew: unknown key(s): {', '.join(unknown)}")
    if table.get("finished", "close") not in CREW_FINISHED:
        raise ConfigError(
            f"crew.finished: expected {' or '.join(map(repr, CREW_FINISHED))}, "
            f"got {table['finished']!r}"
        )
    cfg.crew_finished = table.get("finished", "close")
    if "group" in table:
        cfg.crew_group = _expect(table, "group", bool, "crew.")
    if "pr_toasts" in table:
        cfg.crew_pr_toasts = _expect(table, "pr_toasts", bool, "crew.")


def check_command(command: object) -> None:
    """ConfigError unless `command` can be a favorite command: a line of text
    (DEC-37)."""
    if not isinstance(command, str):
        raise ConfigError(f"expected a command as text, got {command!r}")
    if not command.strip():
        raise ConfigError("the command is empty")
    if any(ord(c) < 32 or ord(c) == 127 for c in command):  # a line break, a tab, an escape
        raise ConfigError("a command is one line of plain text")


def is_favorite_entry(entry: str) -> bool:
    """Whether a favorites entry is an absolute or ~ path (DEC-32)."""
    return entry.startswith("~") or Path(entry).is_absolute()


def _favorites(entries: list) -> tuple[str, ...]:
    """The favorites list as written: absolute or ~ paths (DEC-32). An entry
    that matches no project is fine; corral.ops ignores it."""
    for i, e in enumerate(entries):
        if not isinstance(e, str):
            raise ConfigError(f"favorites[{i}]: expected a path as text, got {e!r}")
        if not is_favorite_entry(e):
            raise ConfigError(f"favorites[{i}]: {e!r} is relative; use an absolute or ~ path")
    return tuple(entries)


# --- writing -----------------------------------------------------------------


def tilde(path: Path) -> str:
    """~/Code rather than /Users/me/Code, for paths under home."""
    home = Path.home()
    if path == home:
        return "~"
    try:
        return "~/" + str(path.relative_to(home))
    except ValueError:
        return str(path)


def expand_user(path: str | Path) -> Path | None:
    """path with a leading ~ or ~name expanded, not resolved; None when ~name
    names no user. Callers turn None into their own failure (#50)."""
    try:
        return Path(path).expanduser()
    except RuntimeError:
        return None


def data_dir() -> Path:
    """corral's directory under the XDG data directory. ConfigError when that
    can't be told."""
    base = os.environ.get("XDG_DATA_HOME") or "~/.local/share"
    data = expand_user(base)
    if data is None:
        raise ConfigError(f"$XDG_DATA_HOME: {base}: no such user")
    return data.absolute() / "corral"


def _expand(path: str, what: str) -> Path:
    """expand_user for a setting: an unknown ~user is a ConfigError that names
    `what`."""
    expanded = expand_user(path)
    if expanded is None:
        raise ConfigError(f"{what}: {path}: no such user")
    return expanded


def expand_root(root: str) -> Path:
    """A project root as given (the file's, --root, $CORRAL_ROOT, the settings
    screen's), with ~ expanded; ConfigError for an unknown ~user."""
    return _expand(root, "root")


def crew_data(cfg: Config) -> dict:
    """The [crew] table with every setting."""
    return {
        "finished": cfg.crew_finished,
        "group": cfg.crew_group,
        "pr_toasts": cfg.crew_pr_toasts,
    }


def to_data(cfg: Config) -> dict:
    """cfg as TOML data -- the inverse of from_dict."""
    u = cfg.utility
    data: dict = {
        "root": tilde(cfg.root),
        "scan_depth": cfg.scan_depth,
        "nested_folders": cfg.nested_folders,
        "default_agents": list(cfg.default_agents),
        "orchestrator_tab": cfg.orchestrator_tab,
        "favorite_commands": list(cfg.favorite_commands),
        "refresh_seconds": float(cfg.refresh_seconds),
        "agent_timeout_ms": cfg.agent_timeout_ms,
        "shell_timeout_ms": cfg.shell_timeout_ms,
        "utility": {"enabled": u.enabled, "panes": [_pane_data(p) for p in u.panes]},
        "harnesses": {name: {"command": h.command} for name, h in sorted(cfg.harnesses.items())},
        "models": [_model_data(m) for m in cfg.custom_models],
        "hide_models": sorted(cfg.hide_models),
        "control_center": cfg.control_center.data(),
        "favorites": list(cfg.favorites),
        "plugin": {"install": cfg.plugin_install},
        "herdr": {"offer": cfg.herdr_offer},
        "upgrade": {"check": cfg.upgrade_check},
        "tui": {"theme": cfg.tui_theme},
        "crew": crew_data(cfg),
    }
    if cfg.prune != DEFAULT_PRUNE:
        if cfg.prune > DEFAULT_PRUNE:
            data["prune_extra"] = sorted(cfg.prune - DEFAULT_PRUNE)
        else:
            data["prune"] = sorted(cfg.prune)
    return data


def _pane_data(p: Pane) -> dict:
    data: dict = {"name": p.name, "command": p.command}
    data |= {k: v for k in ("split", "direction", "percent") if (v := getattr(p, k)) is not None}
    return data | {"focus": p.focus, "git_only": p.git_only}


def _model_data(m: ModelSpec) -> dict:
    data = {"key": m.key, "tool": m.tool, "display": m.display, "args": list(m.args)}
    if m.efforts:
        data["efforts"] = list(m.efforts)
    return data


def _plain(item):
    return item.unwrap() if hasattr(item, "unwrap") else item


def _new_table(value: dict, default: dict) -> dict:
    """A table for a file that lacks it, with only the keys that differ from
    the default. Its sub-tables ([harnesses.claude]) likewise, left out when
    none do."""
    out = {}
    for k, v in value.items():
        if k in default and v == default[k]:
            continue
        if isinstance(v, dict):
            v = {kk: vv for kk, vv in v.items() if vv != default.get(k, {}).get(kk)}
            if not v:
                continue
        out[k] = v
    return out


def _lines(text: str) -> list[str]:
    """The lines of a TOML text, with their endings. Not str.splitlines: it
    also splits at characters a comment may contain, such as U+2028."""
    return re.findall(r"[^\n]*\n|[^\n]+", text)


def _text(text: str) -> Comment | Whitespace:
    """Comments and blank lines as one item of a table's body."""
    if not text.strip():
        return Whitespace(text)
    return Comment(Trivia(comment=text.removesuffix("\n"), trail="\n"))


def _add_text(body: list, text: str) -> None:
    """Add comments and blank lines to the end of a body, an item a line."""
    body.extend((None, _text(line)) for line in _lines(text))


def _end_of(body: list) -> list:
    """The body the text of `body` ends in: its last table's, if it has one."""
    while True:
        last = next((item for _, item in reversed(body) if not isinstance(item, Null)), None)
        if isinstance(last, AoT) and last.body:
            last = last.body[-1]
        if not isinstance(last, Table):
            return body
        body = last.value.body


def _cut_trailing(body: list) -> tuple[str, str]:
    """Remove the comments and blank lines after a table's last key. Returns
    the table's own, up to the first blank line, and the rest, which leads
    into whatever follows the table; with no blank line, all of it does."""
    lines: list[str] = []
    while body and body[-1][0] is None:
        lines[:0] = _lines(body.pop()[1].as_string())
    blank = next((n for n, line in enumerate(lines) if not line.strip()), 0)
    return "".join(lines[:blank]), "".join(lines[blank:])


def _cut_end(doc, body: list) -> tuple[str, str]:
    """_cut_trailing, except that a comment right under the file's last key
    leads into nothing, so it is the table's own."""
    at_end = _end_of(doc.body) is body
    own, rest = _cut_trailing(body)
    if at_end and rest.strip() and not rest.startswith("\n"):
        return rest, ""
    return own, rest


def _split_above(text: str) -> tuple[str, str]:
    """Split the text before a header: what stands on its own, and the
    comment directly above the header."""
    lines = _lines(text)
    n = len(lines)
    while n and lines[n - 1].lstrip().startswith("#"):
        n -= 1
    return "".join(lines[:n]), "".join(lines[n:])


def _add_key(table, key: str, value) -> None:
    """Add a key right after the last one of `table` (or of the document),
    before the comments and blank lines that lead into what follows it;
    tomlkit would put it after them."""
    container = table.value if isinstance(table, Table) else table
    body = getattr(container, "body", None)
    if body is None or isinstance(table, InlineTable):
        table[key] = value
        return
    tables = (
        n
        for n, (k, item) in enumerate(body)
        if isinstance(item, Table | AoT) and not (k is not None and k.is_dotted())
    )
    end = at = next(tables, len(body))
    while at and body[at - 1][0] is None:
        at -= 1
    if at == 0 and (container is not table or end < len(body)):
        # No key before it: only the next header's own comment leads away.
        at = end
        while at and isinstance(body[at - 1][1], Comment | Null):
            at -= 1
    if at == end or (at == 0 and end == len(body)):
        table[key] = value
        return
    item = tomlkit.item(value)
    if at == 0 and container is table:
        item.trivia.trail = "\n\n"  # not a part of the first table's comment
    try:
        container._insert_at(at, key, item)
    except (AttributeError, LookupError, TypeError, ValueError, TOMLKitError) as e:
        # A private method, which any tomlkit release may change.
        raise ConfigError(f"not saved, this tomlkit version can't add {key!r}: {e}") from e
    if container is not table:
        dict.__setitem__(table, key, item)


def _put_table(table, value: dict, default: dict, optional: tuple[str, ...] = ()) -> None:
    """Update a table's keys. Of those missing from `value`, only the
    `optional` ones are removed: any other isn't corral's (DEC-6)."""
    for k in optional:
        if k not in value and table.get(k):
            del table[k]
    for k, v in value.items():
        if isinstance(v, dict) and isinstance(table.get(k), dict):
            _put_table(table[k], v, default.get(k, {}))
        elif isinstance(v, dict):
            if new := _new_table({k: v}, default):
                table[k] = new[k]
        elif k in table:
            if _plain(table[k]) != v:
                table[k] = v
        elif k not in default or v != default[k]:
            _add_key(table, k, v)


def _adds_table(table, value: dict, default: dict) -> bool:
    """Whether _put_table(table, value, default) would add a sub-table."""
    return any(
        isinstance(v, dict) and not isinstance(table.get(k), dict) and _new_table({k: v}, default)
        for k, v in value.items()
    )


def _standard(table):
    """A standard table holding an inline table's keys and values (DEC-29);
    any other table as it is."""
    if not isinstance(table, InlineTable):
        return table
    out = tomlkit.table(is_super_table=False)  # keep its [header] with no keys of its own
    for k, v in table.items():
        out[k] = _plain(v)  # an inline item's formatting doesn't fit a table's lines
    return out


def _dotted(doc, key: str) -> bool:
    """Whether the file writes the top-level table `key` as dotted keys
    (`utility.top = …`) among its bare keys (DEC-30)."""
    return any(k is not None and k.key == key and k.is_dotted() for k, _ in doc.body)


def _undotted(value: dict):
    """A standard table holding a dotted table's values, keyed from its
    header (`claude.command = …` under [harnesses]) (DEC-30)."""
    out = tomlkit.table(is_super_table=False)

    def put(v: dict, path: tuple[str, ...]) -> None:
        for k, x in v.items():
            if isinstance(x, dict):
                put(x, (*path, k))
            else:
                out[tomlkit.key([*path, k]) if path else k] = x

    put(value, ())
    return out


def _drop_dotted(doc, key: str) -> None:
    """Remove the dotted lines of `doc[key]`. A blank line left next to
    another (or at the file's start) by a removed line goes too."""
    body = doc.body
    mine = {n for n, (k, _) in enumerate(body) if k is not None and k.key == key}
    after_blank, removed = True, False
    for n, (_, item) in enumerate(body):
        if n in mine:
            removed = True
        elif isinstance(item, Whitespace) and after_blank and removed:
            body[n] = (None, Null())
        elif not isinstance(item, Null):
            after_blank, removed = isinstance(item, Whitespace), False
    del doc[key]


def _to_header(doc, key: str):
    """Replace the inline or dotted table `doc[key]` with a standard one
    under its own [header] (DEC-29, DEC-30), one blank line before it.
    tomlkit moves an inline table after the file's bare keys, and the blank
    lines that followed it go with it; a dotted one is added after them, its
    lines removed. Blank lines left before the header fold into one."""
    body = doc.body
    if _dotted(doc, key):
        table = _undotted(_plain(doc[key]))
        _drop_dotted(doc, key)
        doc[key] = table
    else:
        old = next(n for n, (k, _) in enumerate(body) if k is not None and k.key == key)
        n = old + 1
        while n < len(body) and isinstance(body[n][1], (Whitespace, Null)):
            body[n] = (None, Null())
            n += 1
        table = doc[key] = _standard(doc[key])
    i = next(n for n, (k, _) in enumerate(body) if k is not None and k.key == key)
    start = i
    while start > 0 and isinstance(body[start - 1][1], (Whitespace, Null)):
        start -= 1
    blanks = [n for n in range(start, i) if isinstance(body[n][1], Whitespace)]
    for n in blanks[1:]:
        body[n] = (None, Null())
    if blanks:
        body[blanks[0]] = (None, Whitespace("\n"))
    table.trivia.indent = "\n" if start > 0 and not blanks else ""
    return table


def _same_ids(old, items: list[dict], id_key: str) -> bool:
    tables = list(old) if isinstance(old, list) else []
    return [str(t.get(id_key)) for t in tables] == [m[id_key] for m in items]


@dataclass(frozen=True)
class _ListForm:
    """An array of tables `save` writes: where it is, the key naming an
    entry, the values left out of an entry that lacks them, and the keys an
    entry can go without."""

    path: tuple[str, ...]
    id_key: str
    default: dict
    optional: tuple[str, ...]


MODEL_LIST = _ListForm(("models",), "key", {"args": []}, ("efforts",))
PANE_LIST = _ListForm(
    ("utility", "panes"),
    "name",
    {"command": "", "focus": False, "git_only": False},
    ("split", "direction", "percent"),
)


# Follows "models" in the headers of each later run of [[models]] while `save`
# edits a file where other tables split the list: tomlkit would merge the runs.
RUN_MARK = "-corral-run-"
# A header, with its first key when that is "models". What may look like one,
# a string or a comment, is matched first, to skip it.
HEADER = re.compile(
    r"""\"{3}(?:\\.|[^\\])*?\"{3}|'{3}.*?'{3}|"(?:\\.|[^"\\\n])*"|'[^'\n]*'|\#[^\n]*"""
    r"""|^(?P<open>[ \t]*\[\[?[ \t]*)"""
    r"""(?:(?P<key>models|"models"|'models')(?=[ \t]*(?P<end>[.\]])))?""",
    re.DOTALL | re.MULTILINE,
)


def _parse(text: str):
    """The document for a TOML text. When other tables split [[models]], each
    later run is an array of its own, named with RUN_MARK, so that it stays in
    its place; _dumps takes the marks out."""
    doc = tomlkit.parse(text)
    if RUN_MARK in text or tomlkit.dumps(doc) == text:
        return doc
    run, inside = 0, False

    def mark(m: re.Match) -> str:
        nonlocal run, inside
        if m["open"] is None:
            return m[0]
        was_inside, inside = inside, m["key"] is not None
        if not inside:
            return m[0]
        # A [models.x] apart from its entry starts no run: tomlkit moves it.
        run += m["end"] == "]" and not was_inside
        return m[0] if run <= 1 else m[0].replace("models", f"models{RUN_MARK}{run}")

    marked = HEADER.sub(mark, text)
    split = tomlkit.parse(marked)
    return split if tomlkit.dumps(split) == marked else doc


def _dumps(doc) -> str:
    return re.sub(rf"{RUN_MARK}\d+", "", tomlkit.dumps(doc))


def _is_list(k, key: str) -> bool:
    """Whether a body's key `k` is the array of tables `key`, or a run of it."""
    return k is not None and k.key.partition(RUN_MARK)[0] == key


@dataclass
class _Entry:
    """One of the file's entries, its comments cut from it: those above its
    header, its own after its last key, and paragraphs further down that
    belong to no entry."""

    table: Table
    above: str = ""
    own: str = ""
    between: str = ""


def _match_entries(tables: list, items: list[dict], form: _ListForm) -> list[int | None]:
    """For each item, the index of the file's entry with its id, else of one
    that differs only in its id (it was renamed)."""
    out: list[int | None] = [None] * len(items)
    free = dict(enumerate(tables))

    def same_id(t, m: dict) -> bool:
        return str(t.get(form.id_key)) == m[form.id_key]

    def renamed(t, m: dict) -> bool:
        keys = (set(m) | set(form.optional)) - {form.id_key}
        return all(_plain(t.get(k, form.default.get(k))) == m.get(k) for k in keys)

    for same in (same_id, renamed):
        for n, m in enumerate(items):
            if (
                out[n] is None
                and (i := next((i for i in free if same(free[i], m)), None)) is not None
            ):
                out[n] = i
                del free[i]
    return out


def _build_entries(
    old: list[_Entry], items: list[dict], form: _ListForm
) -> tuple[list[Table], str]:
    """The tables for `items`, one blank line apart, each reused one with its
    comments. A removed entry takes its own comments with it; paragraphs that
    belong to no entry stay above the next one kept, or are returned."""
    match = _match_entries([e.table for e in old], items, form)
    loose = ""
    for i, e in enumerate(old):
        if i in match:
            if loose:
                e.above, loose = f"{loose}\n{e.above}", ""
        elif e.between:
            loose = "\n".join(filter(None, (loose, e.between)))
    out = []
    for n, (m, i) in enumerate(zip(items, match, strict=True)):
        e = _Entry(tomlkit.table()) if i is None else old[i]
        t = e.table
        _put_table(t, m, form.default, form.optional)
        end = "" if t.value.as_string().endswith("\n") else "\n"
        if tail := end + e.own + ("\n" + e.between if e.between else ""):
            _add_text(_end_of(t.value.body), tail)
        # Last: tomlkit takes spaces in it for the indent of keys added later.
        t.trivia.indent = ("\n" if n else "") + e.above + t.trivia.indent.lstrip("\n")
        out.append(t)
    return out, loose


def _comment_above(doc, outer: int, owner, n: int) -> list[tuple[list, int]]:
    """Where the comment lines directly above an array of tables are: it is
    item `n` of `owner`, which is the document or its item `outer`."""

    def before(body: list, n: int) -> tuple[list, int] | None:
        while n and isinstance(body[n - 1][1], Null):
            n -= 1
        if n and isinstance(body[n - 1][1], Table | AoT):
            body = _end_of(body[:n])
            n = len(body)
        return (body, n) if n else None

    spot = before(owner.body if owner is doc else owner.value.body, n)
    if spot is None and owner is not doc and owner.is_super_table():
        spot = before(doc.body, outer)
    if spot is None:
        return []
    body, n = spot
    out = []
    while n and isinstance(body[n - 1][1], Comment | Null):
        n -= 1
        out.insert(0, (body, n))
    return out


def _put_tables(doc, items: list[dict], form: _ListForm) -> None:
    """Update an array of tables ([[models]], [[utility.panes]]): in place
    while the ids and their order are unchanged; otherwise rebuild it in the
    new order, reusing each surviving table and its comments, inside it and
    above it. A comment above the first entry may be about the whole list: it
    is the entry's own when another entry has one above it too. What follows
    the list leads into the next section, and stays where it is. A rebuilt
    inline array of inline tables becomes standard tables (DEC-29)."""
    *parents, key = form.path
    parent = doc[parents[0]] if parents else doc
    old = parent.get(key)
    if isinstance(old, AoT) and not parents:
        old = [t for k, run in doc.body if _is_list(k, key) for t in run.body]
    if _same_ids(old, items, form.id_key):
        for t, m in zip(list(old), items, strict=True):
            _put_table(t, m, form.default, form.optional)
        return

    # The list can be split by other tables: then [[utility.panes]], and
    # utility, are in the document more than once, and so is [[models]], its
    # later runs under marked names (_parse).
    owners = (
        [(n, item) for n, (k, item) in enumerate(doc.body) if k is not None and k.key == parents[0]]
        if parents
        else [(0, doc)]
    )
    spots = [
        (outer, owner, n, k, item)
        for outer, owner in owners
        if owner is doc or isinstance(owner, Table)
        for n, (k, item) in enumerate(owner.body if owner is doc else owner.value.body)
        if _is_list(k, key) and isinstance(item, AoT) and item.body
    ]
    if not spots:
        entries = []
        if isinstance(old, Array):
            above, beside = _array_comments(old)
            for t, over, by in zip(list(old), above, beside, strict=False):
                lines = [*over, *([by] if by else [])]
                entries.append(_Entry(_standard(t), "".join(f"{line}\n" for line in lines)))
            if entries:
                entries[-1].between = "".join(f"{line}\n" for line in above[-1])
        tables, loose = _build_entries(entries, items, form)
        if not tables:
            del parent[key]
            return
        if loose:
            _add_text(_end_of(tables[-1].value.body), "\n" + loose)
        parent[key] = AoT(tables, parsed=True)
        return

    entries, follows, heads = [], [], []
    for outer, owner, n, _, aot in spots:
        head = _comment_above(doc, outer, owner, n)
        heads.append(head)
        above = "".join(body[i][1].as_string() for body, i in head)
        follow = ""
        for t in aot.body:
            last = t is aot.body[-1]
            end = _end_of(t.value.body)
            own, rest = _cut_end(doc, end) if last else _cut_trailing(end)
            between, below = ("", "") if last else _split_above(rest)
            entries.append(
                _Entry(t, above, own, between.strip("\n") + "\n" if between.strip() else "")
            )
            above, follow = below, rest
        follows.append(follow)
    if not any(e.above for e in entries[1:]):
        entries[0].above, heads[0] = "", []
        about_list = _comment_above(doc, *spots[0][:3])
    else:
        about_list = []
    for body, i in (at for head in heads for at in head):
        body[i] = (None, Null())

    tables, loose = _build_entries(entries, items, form)
    if about_list and tables and tables[0].trivia.indent.lstrip(" \t"):
        tables[0].trivia.indent = "\n" + tables[0].trivia.indent
    for at, ((_, owner, n, k, aot), follow) in enumerate(zip(spots, follows, strict=True)):
        if at == 0 and tables:
            aot[:] = tables
            end = _end_of(tables[-1].value.body)
            _add_text(end, "\n" + loose if loose else "")
            at_end = not follow and _end_of(doc.body) is end
            if isinstance(end[-1][1], Comment) and not at_end and not follow.startswith("\n"):
                follow = "\n" + follow  # that comment isn't about what follows
            _add_text(end, follow)
            continue
        if at == 0 and loose:
            follow = loose + ("" if follow.startswith("\n") else "\n") + follow
        del owner[k]
        body = owner.body if owner is doc else owner.value.body
        prev = next((i for _, i in reversed(body[:n]) if not isinstance(i, Null)), None)
        if prev is None or isinstance(prev, Whitespace):
            follow = follow.lstrip("\n")  # the blank line before the list is there
        if owner is doc:
            doc.body[n] = (None, _text(follow))
        else:  # in a table with no other keys, a Comment would bring its header back
            owner.value.body[n] = (None, Whitespace(follow))


def _put_utility(doc, u: Utility) -> None:
    """Write [utility] in the file's form (DEC-27): the shorthand keys while
    the file uses them (or has no [utility]) and the layout fits them;
    otherwise [[utility.panes]], with the shorthand keys removed. Panes the
    file already says, however it words them, are left alone."""
    table = doc.get("utility")
    has_table = isinstance(table, dict)
    shorthand = u.as_shorthand()
    if shorthand is not None and not (has_table and "panes" in table):
        value = {"enabled": u.enabled, **shorthand}
        default = {"enabled": True, **(Utility().as_shorthand() or {})}
        if has_table:
            _put_table(table, value, default)
        else:
            doc["utility"] = {k: v for k, v in value.items() if v != default[k]}
        return
    if not has_table:
        table = doc["utility"] = tomlkit.table()
    panes = [_pane_data(p) for p in u.panes]
    rebuilt = not ("panes" in table and _same_ids(table["panes"], panes, "name"))
    if rebuilt and (isinstance(table, InlineTable) or _dotted(doc, "utility")):
        # An inline table can't hold [[utility.panes]] (DEC-29); after dotted
        # keys it would take the bare keys that follow them (DEC-30).
        table = _to_header(doc, "utility")
    for k in SHORTHAND_KEYS:
        if k in table:
            del table[k]
    _put_table(table, {"enabled": u.enabled}, {"enabled": True})
    try:
        same = _panes(_plain(table["panes"])) == u.panes if "panes" in table else False
    except ConfigError:
        same = False
    if same:
        return
    if "panes" in table:
        _put_tables(doc, panes, PANE_LIST)
        return
    # Blank lines and comments at the table's end lead into what follows it:
    # keep them after the panes when the panes are new here.
    body = table.value.body
    trailing = []
    while body and body[-1][0] is None:
        trailing.insert(0, body.pop())
    _put_tables(doc, panes, PANE_LIST)
    table["panes"][-1].value.body.extend(trailing)


# Above the list the first time `save` adds one to a file.
TABS_COMMENT = """\
# Control Center's tabs after Corral, opened by `corral --fresh`. Keys: name,
# command or agent ("model/effort"), folder (absolute or ~; default: home).
"""
# Stands for the list while it is rebuilt: TOML text can't hold a NUL.
TABS_MARK = "\0control_center.tabs\0"
# Likewise for the comment above the list's first entry, when it is that entry's.
FIRST_MARK = "\0above the first\0"


def _match_tabs(old: list[ControlTab], new: tuple[ControlTab, ...]) -> list[int | None]:
    """For each new tab, the index of the file's entry it came from: where it
    was loaded from, while that entry still says the same, else an entry
    with the same values, else one with the same name (or unnamed agent)."""
    out: list[int | None] = [None] * len(new)
    free = dict(enumerate(old))

    def same_place(tab: ControlTab, i: int) -> bool:
        return tab.origin is not None and tab.origin[0] == i and tab.origin[1] == old[i]

    def same_name(tab: ControlTab, i: int) -> bool:
        return (tab.name, tab.name or tab.agent) == (old[i].name, old[i].name or old[i].agent)

    for same in (same_place, lambda tab, i: tab == old[i], same_name):
        for n, tab in enumerate(new):
            if out[n] is None and (i := next((i for i in free if same(tab, i)), None)) is not None:
                out[n] = i
                del free[i]
    return out


def _put_tab(table, tab: ControlTab) -> None:
    """Update one entry's keys, leaving out the unset ones; keys that aren't
    corral's stay."""
    now = _control_tab({k: _plain(table[k]) for k in TAB_KEYS if k in table})
    for k, v in tab.data().items():
        if v == getattr(now, k):
            continue
        if v:
            table[k] = v
        else:
            del table[k]


def _tab_lines(tab: ControlTab) -> list[str]:
    return [f"{k} = {tomlkit.item(v).as_string()}" for k, v in tab.data().items() if v]


def _rebuild_tables(
    tables: list, tabs: tuple[ControlTab, ...], match: list[int | None], ends: dict[int, str]
) -> str:
    """The [[control_center.tabs]] text for `tabs`, one blank line apart,
    each reused entry with its comments, inside it and above it. A comment
    above the first entry may be about the whole list: it is the entry's own,
    and FIRST_MARK stands for it, when another entry has one above it too.
    `ends` has the comments of each run's last entry (by id), already cut
    from it."""
    own, above = [], [""]
    for t in tables:
        inside, after = (ends[id(t)], "") if id(t) in ends else _cut_trailing(t.value.body)
        own.append(inside)
        above.append(after.strip("\n") + "\n" if after.strip() else "")
    if any(above):
        above[0] = FIRST_MARK
    entries = []
    for tab, i in zip(tabs, match, strict=True):
        if i is None:
            entries.append("\n".join(["[[control_center.tabs]]", *_tab_lines(tab), ""]))
            continue
        t = tables[i]
        _put_tab(t, tab)
        head = f"{above[i]}[[control_center.tabs]]{t.trivia.comment_ws}{t.trivia.comment}\n"
        body = t.value.as_string().rstrip("\n") + "\n"
        entries.append(head + body + (own[i].rstrip("\n") + "\n" if own[i] else ""))
    if any(above) and 0 not in match:
        entries.insert(0, FIRST_MARK)  # its entry is gone, and it goes too
    return "\n".join(entries)


def _array_comments(array) -> tuple[list[list[str]], list[str]]:
    """The comments in an array: the lines above each entry, then those above
    the "]"; and the one after each entry on its line, or ""."""
    text = array.as_string()
    items = list(array)
    above: list[list[str]] = [[]]  # comment lines above each entry, then above the "]"
    beside: list[str] = []  # the comment after each entry on its line
    pos, end, entry_end = 1, len(text) - 1, 0
    while pos < end:
        if text[pos] == "#":
            stop = text.index("\n", pos)
            comment = text[pos:stop].rstrip()
            on_entry_line = beside and not above[-1] and "\n" not in text[entry_end:pos]
            if on_entry_line:
                beside[-1] = comment
            else:
                above[-1].append(comment)
            pos = stop
        elif text[pos] in " \t\r\n,":
            pos += 1
        else:
            pos += len(items[len(beside)].as_string())
            entry_end = pos
            beside.append("")
            above.append([])
    return above, beside


def _rebuild_array(array, tabs: tuple[ControlTab, ...], match: list[int | None]) -> str:
    """The same for a `tabs = [{…}, …]` array, which stays one: on one line
    if it was and has no comments, else an entry per line."""
    text = array.as_string()
    items = list(array)
    above, beside = _array_comments(array)
    rows = []
    for tab, i in zip(tabs, match, strict=True):
        if i is None:
            rows.append(([], "{ " + ", ".join(_tab_lines(tab)) + " }", ""))
        else:
            _put_tab(items[i], tab)
            rows.append((above[i], items[i].as_string().strip(), beside[i]))
    if "\n" not in text:
        return "[" + ", ".join(entry for _, entry, _ in rows) + "]"
    lines = []
    for comments, entry, comment in rows:
        lines += [*comments, f"{entry}," + (f"  {comment}" if comment else "")]
    return "\n    ".join(["[", *lines, *above[-1]]) + "\n]"


def _put_control_center(doc, data: dict, tabs: tuple[ControlTab, ...]) -> str | None:
    """Write the Control Center tabs in the file's form (DEC-31): tables or
    an array, edited in place while the entries and their order stay, else
    rebuilt around the comments of the entries that remain. `data` is what
    the file says. Returns None, or the text that replaces TABS_MARK in the
    dumped document (at its end when the mark isn't there)."""
    section = data.get("control_center")
    raw = section.get("tabs") if isinstance(section, dict) else None
    raw = raw if isinstance(raw, list) and all(isinstance(t, dict) for t in raw) else []
    old = [_control_tab(t) for t in raw]
    if old == list(tabs):
        return None
    match = _match_tabs(old, tabs)
    in_place = match == list(range(len(old)))

    # [[control_center.tabs]] can be split by other tables: then it, and
    # control_center, are in the document more than once.
    owners = [
        (n, item)
        for n, (k, item) in enumerate(doc.body)
        if k is not None and k.key == "control_center"
    ]
    spots = [
        (n, owner, m, item)
        for n, owner in owners
        if isinstance(owner, Table | InlineTable)
        for m, (k, item) in enumerate(owner.value.body)
        if k is not None and k.key == "tabs"
    ]
    tables = [t for *_, item in spots if isinstance(item, AoT) for t in item.body]

    if tables and in_place:
        for t, tab in zip(tables, tabs, strict=True):
            own, rest = _cut_trailing(t.value.body)
            _put_tab(t, tab)
            t.value.body.append((None, Whitespace(own + rest)))
        return None

    if tables:
        # What follows each run of entries leads into the next section, so it
        # stays where it is; at the file's end, it is the last entry's own.
        ends: dict[int, str] = {}
        follows: list[str] = []
        for n, _, _, aot in spots:
            last = aot.body[-1]  # ty: ignore[missing-attribute]
            own, rest = _cut_trailing(last.value.body)
            if rest and not own and n == len(doc.body) - 1 and rest.strip() and rest[0] != "\n":
                own, rest = rest, ""
            ends[id(last)] = own
            follows.append(rest)
        text = _rebuild_tables(tables, tabs, match, ends)
        for at, ((n, owner, m, _), rest) in enumerate(zip(spots, follows, strict=True)):
            mark = Whitespace(("" if at else TABS_MARK) + rest)
            above = owner.value.body[:m]
            if not tabs and all(isinstance(i, Whitespace | Null) for _, i in above):
                doc.body[n] = (None, mark)  # and an empty [control_center] goes too
            else:
                owner.value.body[m] = (None, mark)
        return text

    if not tabs:  # an array, emptied
        n, owner, m, _ = spots[0]
        del owner["tabs"]
        if not any(k is not None for k, _ in owner.value.body):
            rest = "" if isinstance(owner, InlineTable) else owner.value.as_string()
            doc.body[n] = (None, Whitespace(rest.lstrip("\n")))
        return None

    if spots:
        _, owner, _, array = spots[0]
        if in_place and isinstance(array, Array):
            for t, tab in zip(list(array), tabs, strict=True):
                _put_tab(t, tab)
            return None
        array = array if isinstance(array, Array) and old else tomlkit.array()
        owner["tabs"] = tomlkit.value(_rebuild_array(array, tabs, match))
        return None
    if owners and isinstance(owners[0][1], InlineTable):
        owners[0][1]["tabs"] = tomlkit.value(_rebuild_array(tomlkit.array(), tabs, match))
        return None
    return _rebuild_tables([], tabs, match, {})


def _place_tabs(text: str, tabs: str) -> str:
    """The dumped document with the rebuilt tabs where TABS_MARK is, else at
    the end under a comment naming their keys."""
    before, mark, after = text.partition(TABS_MARK)
    if not mark:
        before = before.rstrip("\n") + "\n\n" if before.strip() else ""
        return before + ("" if TABS_COMMENT in before else TABS_COMMENT) + tabs
    if FIRST_MARK in tabs:
        lines = _lines(before)
        n = len(lines)
        while n and lines[n - 1].lstrip().startswith("#"):
            n -= 1
        comment = "".join(lines[n:])
        about_list = TABS_COMMENT if comment.startswith(TABS_COMMENT) else ""
        before = "".join(lines[:n]) + about_list
        gone = tabs.startswith(FIRST_MARK) and not tabs.startswith(FIRST_MARK + "[[")
        tabs = (
            tabs.removeprefix(FIRST_MARK).lstrip("\n")
            if gone
            else tabs.replace(FIRST_MARK, comment.removeprefix(about_list))
        )
    if not tabs:
        before = before.removesuffix(TABS_COMMENT)
        if not before or before.endswith("\n\n"):
            after = after.lstrip("\n")
        return before + after
    if tabs.startswith("#") and before and not before.endswith("\n\n"):
        before += "\n"  # a comment above an entry, not more of what is above the list
    if after.strip() and not after.startswith("\n"):
        after = "\n" + after
    return before + tabs + after


# Held by whatever reads the config file and writes it back with a change, from
# the read to the write and no longer: the TUI saves from several threads, and
# without it one save would undo another made in between.
WRITING = threading.Lock()


def save(cfg: Config, path: Path) -> None:
    """Write cfg to path, keeping the file's comments and layout.

    A setting the file already says, however it words it, is left alone
    (DEC-6). Any other is written if the file has its key or its value differs
    from the default. A new file starts from DEFAULT_TOML. Invalid settings
    raise ConfigError before anything is written; a symlinked file is written
    through the link."""
    data = to_data(cfg)
    from_dict(data)  # validate
    try:
        # Not read_text: it would hide the file's line endings.
        raw = path.read_bytes().decode("utf-8") if path.is_file() else DEFAULT_TOML
        text = raw.replace("\r\n", "\n")
        doc = _parse(text)
        in_file = tomllib.loads(text)
    except (OSError, UnicodeDecodeError, TOMLKitError, tomllib.TOMLDecodeError) as e:
        raise ConfigError(f"{path}: {e}") from e
    try:
        now = to_data(from_dict(in_file))
    except ConfigError:  # a file that doesn't load: write every setting
        now = {}
    defaults = to_data(Config())
    prune_keys = ("prune", "prune_extra")  # one setting, in two forms
    if not now or any(now.get(k) != data.get(k) for k in prune_keys):
        for key in prune_keys:
            if key in doc and key not in data:
                del doc[key]
    for key, value in data.items():
        if key in now and now[key] == value:
            continue
        if key not in doc and value == defaults.get(key):
            continue
        if key == "models":
            _put_tables(doc, value, MODEL_LIST)
        elif key == "hide_models" and not value:
            del doc[key]
        elif key == "utility":
            _put_utility(doc, cfg.utility)
        elif key == "control_center":
            continue  # below: it leaves TABS_MARK in doc, and works on the text
        elif isinstance(value, dict) and isinstance(doc.get(key), dict):
            default = defaults.get(key, {})
            rest = ""
            if _adds_table(doc[key], value, default):
                if _dotted(doc, key):
                    # [harnesses.<name>] after dotted keys would take the bare
                    # keys that follow them (DEC-30).
                    _to_header(doc, key)
                elif isinstance(doc[key], Table):
                    # What leads into the next section stays above it.
                    end = _end_of(doc[key].value.body)
                    own, rest = _cut_end(doc, end)
                    _add_text(end, own)
            _put_table(doc[key], value, default)
            if rest:
                _add_text(_end_of(doc[key].value.body), rest)
        elif isinstance(value, dict):
            doc[key] = _new_table(value, defaults.get(key, {}))
        elif key not in doc:
            _add_key(doc, key, value)
        elif _plain(doc[key]) != value:
            doc[key] = value
    new_tabs = _put_control_center(doc, in_file, cfg.control_center.tabs)
    text = _dumps(doc)
    if new_tabs is not None:
        text = _place_tabs(text, new_tabs)
    try:
        text = _put_control_label(text, cfg.control_center)
        written = to_data(from_dict(tomllib.loads(text)))
    except (tomllib.TOMLDecodeError, ConfigError) as e:
        raise ConfigError(f"{path}: not saved, the result wouldn't load: {e}") from e
    if written != to_data(from_dict(data)):
        raise ConfigError(f"{path}: not saved, the result wouldn't say the same settings")
    _replace_file(path, _with_endings(text, raw))


def _put_control_label(text: str, center: ControlCenter) -> str:
    """The dumped document with Control Center's prefix and name (DEC-61): in
    [control_center] in the file's form, or under a header of its own, above
    the list of tabs if the file has one."""
    data = tomllib.loads(text).get("control_center", {})
    if not isinstance(data, dict):
        return text  # `save` refuses it
    default = ControlCenter()
    new = {
        k: want
        for k in LABEL_KEYS
        if (want := getattr(center, k)) != str(data.get(k, getattr(default, k))).strip()
    }
    if not new:
        return text
    doc = _parse(text)
    owners = [
        (n, k, item)
        for n, (k, item) in enumerate(doc.body)
        if k is not None and k.key == "control_center"
    ]
    # [control_center] itself, not one implied by [[control_center.tabs]].
    own = [
        item
        for _, k, item in owners
        if isinstance(item, InlineTable)
        or (isinstance(item, Table) and (k.is_dotted() or not item.is_super_table()))
    ]
    for key in list(new):
        if (table := next((t for t in own if key in t), None)) is not None:
            table[key] = new.pop(key)
    if own:
        for key, value in new.items():
            _add_key(own[0], key, value)
        return _dumps(doc)
    lines = [f"{k} = {tomlkit.item(v).as_string()}\n" for k, v in new.items()]
    table = "".join(["[control_center]\n", *lines])
    if not owners:
        above = text.rstrip("\n")
        return f"{above}\n\n{table}" if above else table
    mark = f"{TABS_MARK}\n"  # a whole line, or tomlkit adds a blank one after it
    doc.body.insert(owners[0][0], (None, Whitespace(mark)))
    before, _, after = _dumps(doc).partition(mark)
    before, comment = _split_above(before)
    if before.strip() and not before.endswith("\n\n"):
        before += "\n"
    return f"{before}{table}\n{comment}{after}"


def _with_endings(text: str, old: str) -> str:
    """`text` with the line endings of `old`, the file it was made from: each
    line kept has its own, and a new one has the most common."""
    if "\r\n" not in old:
        return text
    before, after = _lines(old), _lines(text)
    crlf = sum(line.endswith("\r\n") for line in before) * 2 >= len(before)
    out = [line.replace("\n", "\r\n") if crlf else line for line in after]
    same = difflib.SequenceMatcher(
        None, [line.replace("\r\n", "\n") for line in before], after, autojunk=False
    )
    for i, j, size in same.get_matching_blocks():
        out[j : j + size] = before[i : i + size]
    return "".join(out)


def _replace_file(path: Path, text: str) -> None:
    """Write text to path, through a symlink, in one step; a file already
    there keeps its permissions."""
    target = path.resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".corral-tmp")
    try:
        mode = stat.S_IMODE(target.stat().st_mode) if target.exists() else None
        tmp.unlink(missing_ok=True)  # one left by a crash has its own mode
        # Never more readable than the file, even while it is written.
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666 if mode is None else 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(text.encode("utf-8"))
        if mode is not None:
            tmp.chmod(mode)
        tmp.replace(target)
    except OSError as e:
        tmp.unlink(missing_ok=True)
        raise ConfigError(f"{path}: {e}") from e


DEFAULT_TOML = """\
# corral configuration -- every key is optional.
# Location: $CORRAL_CONFIG, else $XDG_CONFIG_HOME/corral/config.toml,
# else ~/.config/corral/config.toml.

# Directory whose subdirectories are your projects. Overridden by --root or
# $CORRAL_ROOT.
root = "~/Code"

# How many levels below a top-level project to look for nested git repos (and,
# with nested_folders, plain folders).
scan_depth = 3

# Also list the folders nested below a top-level folder that aren't git
# repos (up to scan_depth levels; folders inside a repo stay hidden).
nested_folders = false

# Directory names never descended into. `prune` replaces the built-in list;
# `prune_extra` adds to it. Hidden directories are always skipped.
# prune_extra = ["third_party"]

# Agent tabs a new workspace gets, as "model/effort" specs.
default_agents = ["sonnet/medium"]

# The tab name of a session running the orchestrator skill
# (/corral:orchestrator in Claude Code and Antigravity CLI, or
# $corral:orchestrator in Codex), in place of
# "Model•effort". "" leaves those tabs' names alone.
orchestrator_tab = "💎"

# Commands the TUI offers to send a new agent session as its first prompt,
# in this order (`a`'s last step, or `c`). Write slash commands as you would
# type them; the orchestrator's works for a Claude Code, Codex or Antigravity CLI agent.
# An empty list offers none.
favorite_commands = ["/corral:orchestrator"]

# Built-in models come from the agent CLIs installed here, each with its own
# effort levels: Claude Code's aliases (opus, sonnet, fable, haiku and any
# other its --help names), the models `codex debug models` lists, and
# Antigravity CLI's adjustable Gemini models from `agy models` (cached on
# disk per `agy` version for 24 hours and kept in use while `agy` can't
# answer; `corral models` refreshes it), or corral's packaged list when one
# can't say and nothing was saved. `corral models` lists them.
# Hide the ones you don't want:
# hide_models = ["5.6-sol", "terra"]

# How often the TUI polls herdr.
refresh_seconds = 3.0

# How long to wait for a new agent to start, and then to be ready for its
# first prompt. Overridden by --timeout.
agent_timeout_ms = 60000

# How long a new tab's shell gets to reach its prompt before its agent can
# start. Raise it if your shell starts slowly.
shell_timeout_ms = 90000

# Favorite projects, in the order they are shown: absolute or ~ paths of
# folders corral lists (a project, a nested one, a parent folder or ~).
# `corral ls` marks them; `corral favorite DIR` adds one and
# `corral favorite --remove DIR` removes it. The TUI lists them first:
# `f` adds or removes one there, and `K` / `J` reorder them.
# favorites = ["~/Code/shop/api", "~/notes"]

# The utility tab, the first tab of every workspace: its panes, in the order
# they are built. The first pane is the tab's own; each later one splits an
# earlier pane (`split`, by name) "right" or "down", and `percent` (10-90) is
# its share of the pane it splits. `command` is what a pane runs: "" or none
# is a plain shell, and so is a program that isn't installed; `corral tools`
# shows what's missing and `corral tools install` installs yazi (a terminal
# file manager) and lazygit (a terminal UI for git). A `git_only` pane is a
# plain shell when the project isn't in a git repo. `focus = true` (on one
# pane at most) picks the pane that starts focused; without it, the first
# plain shell does, else the first pane.
#
# The older keys top, bottom_left, bottom_right, top_percent and
# bottom_left_percent still work instead of panes (not together with them):
# they describe this layout, a pane on top and two below.
[utility]
enabled = true

[[utility.panes]]
name = "top"
command = "yazi"

[[utility.panes]]
name = "bottom_left"
command = ""
split = "top"
direction = "down"
percent = 50
focus = true

[[utility.panes]]
name = "bottom_right"
command = "lazygit"
split = "bottom_left"
direction = "right"
percent = 65
git_only = true

# Control Center, the workspace `corral --fresh` opens. Its label is `prefix`, a
# space and `name`. `prefix` can't be blank; with name = "" it is the whole label.
# [control_center]
# prefix = "🟪"
# name = "Control Center"
#
# The tabs it gets after its Corral tab, in this order. Each runs a shell
# `command` or an `agent` (a "model/effort" spec), or is a plain shell with neither. `name` is the
# tab's label, required unless it runs an agent. `folder` is where it starts,
# an absolute or ~ path; without it, your home directory. Changes to the label
# and the tabs apply at the next `corral --fresh`.
#
# [[control_center.tabs]]
# name = "Monitor"
# command = "btop"
#
# [[control_center.tabs]]
# agent = "opus/high"
# folder = "~/Code"

# Upgrading the agent CLIs: `corral harnesses upgrade`, or the settings
# screen's Harnesses tab. corral upgrades Claude Code, Codex and Antigravity
# CLI the way each was installed (Homebrew, npm, or its own `update` command);
# `command` replaces the upgrade command corral works out.
# [harnesses.claude]
# command = "claude update"

# corral's agent plugin for Claude Code, Codex and Antigravity CLI (`corral plugin`). When the
# TUI starts, or a command runs at a terminal, corral offers to install it
# into each that lacks it, and keeps an installed one up to date with corral.
# `install = false` turns that off (the TUI's "don't ask again" sets it);
# `corral plugin install` still works.
# [plugin]
# install = false

# Orchestrators' crews in herdr's sidebar and tab bar (`corral herdr`). When the
# TUI starts, or a command runs at a terminal, corral offers to connect herdr,
# and after an upgrade it brings an existing connection up to date.
# `offer = false` turns both off (the "don't ask again" answer sets it);
# `corral herdr install` still works.
# [herdr]
# offer = false

# corral's own releases (`corral upgrade`). Once a day the TUI, or a command run
# at a terminal, looks in the background for a newer corral, and says so.
# `check = false` turns that off; `corral upgrade` still works.
# [upgrade]
# check = false

# The TUI's theme, "dark" or "light". Picking one there (ctrl+p, Theme) saves
# it here.
# [tui]
# theme = "light"

# An orchestrator's crew, the agents it opens (`corral crew`): whether
# recording a worker's result with `corral crew finish` closes its tab
# ("close") or leaves it open ("keep"). `--keep` and `--close` override it.
# With corral connected to herdr, its agents list shows each orchestrator with
# its agents under it; `group = false` keeps herdr's own order instead.
# `pr_toasts = true` has herdr announce each new pull request an agent reports.
# [crew]
# finished = "keep"
# group = false
# pr_toasts = true

# Custom models, added to the built-ins; one with a built-in's key replaces
# it. `tool` is the herdr agent kind (claude, codex, gemini, opencode, ...).
# `key` is what you type (`corral tab gem/high`), `display` prefixes the tab
# label ("Gemini•high"), and `args` go to the agent binary with {effort}
# substituted. `efforts` are the levels offered, lowest first; without it, a
# model gets those of its agent's first built-in model.
#
# [[models]]
# key = "gem"
# tool = "gemini"
# display = "Gemini"
# args = ["--model", "gemini-3-pro"]
# efforts = ["default"]
"""
