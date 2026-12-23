"""corral's agent plugin (DEC-14) in each harness (DEC-22): whether it is
installed, at which version and from which marketplace.

Everything is read through the harness's own plugin commands, never its
settings files, whose formats are its own (DEC-33). The plugin is `corral`
from the `corral` marketplace, which is this repo on GitHub; corral wants it
pinned to the tag of its own release (`vX.Y.Z`), so the skills describe the
CLI the user has.

The CLI (`corral plugin`) uses this, and so does the automatic path that
offers the plugin when the TUI starts or a command runs at a terminal
(`decide`, `look_due`)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from corral import __version__
from corral.harnesses import HARNESSES, known

REPO = "chocs-cat/corral"  # the marketplace's GitHub repo
MARKETPLACE = "corral"  # its name, from .claude-plugin/marketplace.json
PLUGIN = "corral"
PLUGIN_ID = f"{PLUGIN}@{MARKETPLACE}"
SHIPPED = Path(__file__).parent / "agent-plugin"  # its files, in the package
LIST_TIMEOUT_S = 30


def tag() -> str:
    """The tag the plugin is pinned to: the running corral's release."""
    return f"v{__version__}"


class PluginError(Exception):
    """A harness's plugin command failed or said something unreadable."""


@dataclass
class PluginStatus:
    name: str  # the harness: "claude"
    title: str  # "Claude Code"
    installed: bool  # the harness is
    plugin_installed: bool
    plugin_version: str | None
    enabled: bool | None  # None when not installed
    source: str | None  # the corral marketplace's source; None when not added
    ref: str | None  # the ref it is pinned to; None when unpinned or unknown
    # Whether it is pinned to corral's tag; None when the harness doesn't say
    # (Codex's plugin commands don't report a marketplace's ref).
    pinned: bool | None
    error: str = ""  # why the plugin state couldn't be read
    local: bool = False  # the corral marketplace is a local path (a checkout)

    @property
    def current(self) -> bool:
        """Installed at corral's version, from this repo, and not known to be
        pinned elsewhere."""
        return (
            self.plugin_installed
            and self.plugin_version == __version__
            and self.source == REPO
            and self.pinned is not False
        )


def _run(argv: list[str], timeout: float = LIST_TIMEOUT_S) -> subprocess.CompletedProcess[str]:
    """Run a harness command without a terminal, from the home directory so
    no project's plugin settings come into it."""
    try:
        return subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            stdin=subprocess.DEVNULL,
            cwd=Path.home(),
        )
    except (OSError, subprocess.SubprocessError) as e:
        raise PluginError(f"{' '.join(argv[:3])}: {e}") from e


def _json(argv: list[str]):
    proc = _run(argv)
    if proc.returncode != 0:
        why = (proc.stderr or proc.stdout).strip().splitlines()[-1:] or [""]
        raise PluginError(f"{' '.join(argv)} exited with status {proc.returncode}: {why[0]}")
    try:
        return json.loads(proc.stdout)
    except ValueError as e:
        raise PluginError(f"{' '.join(argv)} printed no JSON") from e


_GITHUB = re.compile(r"(?:https?://github\.com/|git@github\.com:)([^/]+/[^/]+?)(?:\.git)?/?")


def source_name(value: str | None) -> str | None:
    """A marketplace source as people write it: `owner/repo` for GitHub,
    else the URL or path as given."""
    if not value:
        return None
    m = _GITHUB.fullmatch(value)
    return m.group(1) if m else value


def _claude(exe: str) -> tuple[dict | None, dict | None]:
    """Claude Code's corral marketplace entry and user-scope plugin entry."""
    markets = _json([exe, "plugin", "marketplace", "list", "--json"])
    plugins = _json([exe, "plugin", "list", "--json"])
    if not isinstance(markets, list) or not isinstance(plugins, list):
        raise PluginError("claude plugin list printed something unexpected")
    market = next((m for m in markets if m.get("name") == MARKETPLACE), None)
    plugin = next(
        (p for p in plugins if p.get("id") == PLUGIN_ID and p.get("scope", "user") == "user"),
        None,
    )
    if market is not None:
        raw = market.get("repo") or market.get("url") or market.get("path")
        local = market.get("source") in ("directory", "file")
        ref = market.get("ref") or None
        market = {"source": source_name(raw), "ref": ref, "known": True, "local": local}
    return market, plugin


def _codex(exe: str) -> tuple[dict | None, dict | None]:
    """Codex's corral marketplace entry and plugin entry. Codex reports no
    marketplace ref, so whether it is pinned stays unknown."""
    markets = _json([exe, "plugin", "marketplace", "list", "--json"])
    plugins = _json([exe, "plugin", "list", "--json"])
    try:
        market = next((m for m in markets["marketplaces"] if m.get("name") == MARKETPLACE), None)
        plugin = next((p for p in plugins["installed"] if p.get("pluginId") == PLUGIN_ID), None)
    except (KeyError, TypeError) as e:
        raise PluginError("codex plugin list printed something unexpected") from e
    if market is not None:
        src = market.get("marketplaceSource") or {}
        raw = src.get("source") or market.get("root")
        local = src.get("sourceType") == "local"
        market = {"source": source_name(raw), "ref": None, "known": False, "local": local}
    if plugin is not None and plugin.get("installed") is False:
        plugin = None
    return market, plugin


def _which(name: str) -> str | None:
    return shutil.which(name)


def status_of(name: str) -> PluginStatus:
    """The plugin's state in one harness (DEC-22's `claude` or `codex`)."""
    h = known(name)
    if not h:
        raise ValueError(f"unknown harness {name}")
    exe = _which(name)
    st = PluginStatus(name, h.title, bool(exe), False, None, None, None, None, None)
    if not exe:
        return st
    try:
        market, plugin = (_claude if name == "claude" else _codex)(exe)
    except PluginError as e:
        st.error = str(e)
        return st
    if plugin is not None:
        st.plugin_installed = True
        st.plugin_version = str(plugin.get("version") or "") or None
        st.enabled = bool(plugin.get("enabled", True))
    if market is not None:
        st.source, st.ref, st.local = market["source"], market["ref"], market["local"]
        if market["known"]:
            st.pinned = st.source == REPO and st.ref == tag()
    return st


def status() -> list[PluginStatus]:
    return [status_of(h.name) for h in HARNESSES]


INSTALL_TIMEOUT_S = 300  # a clone of the marketplace


@dataclass
class InstallResult:
    name: str
    # installed | updated | current | planned | skipped | not-installed | failed | unknown
    action: str
    commands: list[list[str]] = field(default_factory=list)  # run, or to run
    before: str | None = None  # the plugin version installed before
    after: str | None = None  # and after
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.action in ("installed", "updated", "current", "planned", "skipped")


def steps(st: PluginStatus) -> list[list[str]]:
    """The commands that bring the plugin to corral's version, pinned to its
    tag; none when it is current. A marketplace from elsewhere, or not
    pinned to the tag, is removed and added again: neither harness changes
    an added marketplace's source or ref. Codex keeps the plugin through
    that and `add` updates it. Claude Code uninstalls it or, run from the
    home directory as here, keeps it at its old version, which `install`
    then leaves alone; so a plugin that was there is installed, then updated
    (each does nothing when the other did the work)."""
    if st.current:
        return []
    exe = st.name
    if exe == "claude":
        remove = [exe, "plugin", "marketplace", "remove", MARKETPLACE, "--scope", "user"]
        add = [exe, "plugin", "marketplace", "add", f"{REPO}#{tag()}", "--scope", "user"]
        install = [exe, "plugin", "install", PLUGIN_ID, "--scope", "user"]
    else:
        remove = [exe, "plugin", "marketplace", "remove", MARKETPLACE]
        add = [exe, "plugin", "marketplace", "add", REPO, "--ref", tag()]
        install = [exe, "plugin", "add", PLUGIN_ID]
    if st.source == REPO and st.pinned and not st.plugin_installed:
        return [install]
    todo = [remove, add, install] if st.source else [add, install]
    if exe == "claude" and st.plugin_installed:
        todo.append([exe, "plugin", "update", PLUGIN_ID, "--scope", "user"])
    return todo


def install(name: str, *, named: bool = True, dry_run: bool = False) -> InstallResult:
    """Install corral's plugin into one harness pinned to corral's tag, or
    re-pin and update it; one already current is left alone. A harness that
    isn't installed is skipped, or, when `named`, a failure (DEC-33)."""
    if not known(name):
        choices = ", ".join(h.name for h in HARNESSES)
        return InstallResult(
            name, "unknown", error=f"corral has no plugin for {name} (only {choices})"
        )
    st = status_of(name)
    if not st.installed:
        return InstallResult(
            name, "not-installed" if named else "skipped", error=f"{name} is not installed"
        )
    if st.error:
        return InstallResult(name, "failed", error=st.error)
    before = st.plugin_version
    todo = steps(st)
    if not todo:
        return InstallResult(name, "current", [], before, before)
    if dry_run:
        return InstallResult(name, "planned", todo, before)
    for i, argv in enumerate(todo):
        try:
            proc = _run(argv, INSTALL_TIMEOUT_S)
        except PluginError as e:
            return InstallResult(name, "failed", todo[: i + 1], before, error=str(e))
        if proc.returncode != 0:
            tail = (proc.stderr or proc.stdout).strip().splitlines()[-3:]
            why = f"{' '.join(argv)} exited with status {proc.returncode}"
            after = status_of(name).plugin_version
            return InstallResult(
                name, "failed", todo[: i + 1], before, after, "\n".join([why, *tail])
            )
    now = status_of(name)
    action = "updated" if st.plugin_installed else "installed"
    if not now.current:
        why = now.error or f"the plugin is at {now.plugin_version or 'nothing'}, not {__version__}"
        return InstallResult(name, "failed", todo, before, now.plugin_version, why)
    return InstallResult(name, action, todo, before, now.plugin_version)


def install_all(names: list[str] | None = None, *, dry_run: bool = False) -> list[InstallResult]:
    """`install` for the harnesses named, else for both, skipping a missing one."""
    if names:
        return [install(n, dry_run=dry_run) for n in names]
    return [install(h.name, named=False, dry_run=dry_run) for h in HARNESSES]


# --- the automatic path (DEC-33 "What the automatic path does") -------------

OFFER = "offer"  # the plugin is missing: ask
REPIN = "re-pin"  # installed but not current: re-pin and update, unasked
LOCAL = "local"  # the marketplace is a local path: leave it alone
CURRENT = "current"  # nothing to do
MISSING = "missing"  # the harness isn't installed
UNREADABLE = "unreadable"  # its plugin state couldn't be read: say so


@dataclass
class Decision:
    status: PluginStatus
    action: str  # one of the constants above

    @property
    def name(self) -> str:
        return self.status.name

    @property
    def title(self) -> str:
        return self.status.title


def decide_one(st: PluginStatus) -> Decision:
    """What the automatic path does with one harness, by DEC-33's table. A
    local-path marketplace wins over a missing plugin: only `corral plugin
    install` replaces a contributor's checkout."""
    if not st.installed:
        return Decision(st, MISSING)
    if st.error:
        return Decision(st, UNREADABLE)
    if st.local:
        return Decision(st, LOCAL)
    if not st.plugin_installed:
        return Decision(st, OFFER)
    return Decision(st, CURRENT if st.current else REPIN)


def decide() -> list[Decision]:
    """The automatic path's decision for each harness. The caller checks the
    config's off switch first: with it off nothing is looked at."""
    return [decide_one(st) for st in status()]


def repin(d: Decision) -> InstallResult:
    """Re-pin and update a stale plugin (a REPIN decision). Never reached
    for a local-path marketplace, which `install` would replace."""
    if d.action != REPIN:
        raise ValueError(f"{d.name}: nothing to re-pin ({d.action})")
    return install(d.name)


# How often an interactive CLI command looks (DEC-33 "How often the CLI
# looks"): a cache under the XDG state directory with the last look's time
# and corral version. It holds no choice; deleting it only makes the next
# command look.
LOOK_EVERY_S = 24 * 3600


def state_dir() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or "~/.local/state"
    return Path(base).expanduser() / "corral"


def look_file(what: str = "plugin") -> Path:
    """The cache of the last look at the agent plugin, or at "herdr" (DEC-42)."""
    return state_dir() / f"{what}-look.json"


def look_due(now: float | None = None, what: str = "plugin") -> bool:
    """Whether an interactive CLI command should look: never yet, over 24 h
    ago, or by another version of corral. An unreadable cache means yes."""
    now = time.time() if now is None else now
    try:
        last = json.loads(look_file(what).read_text(encoding="utf-8"))
        at, version = float(last["time"]), last["version"]
    except (OSError, ValueError, KeyError, TypeError):
        return True
    return version != __version__ or not 0 <= now - at < LOOK_EVERY_S


def record_look(now: float | None = None, what: str = "plugin") -> None:
    """Note a look. Best effort: a cache that can't be written only means
    the next command looks again."""
    now = time.time() if now is None else now
    path = look_file(what)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"time": now, "version": __version__}), encoding="utf-8")
    except OSError:
        pass


def install_offered(offered: list[Decision]) -> list[InstallResult]:
    """Install the plugin where the user said yes to the offer."""
    return [install(d.name) for d in offered]


def stop_offering(path: Path) -> None:
    """ "Don't ask again": save installing as off in the config file at
    `path` (DEC-33), from the file as it is now, so a session's --root
    doesn't land in it. Raises ConfigError when it can't be saved."""
    from corral import config  # config imports nothing of this module's

    cfg = config.load_file(path)
    cfg.plugin_install = False
    config.save(cfg, path)
