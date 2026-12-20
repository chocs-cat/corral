"""corral's agent plugin (DEC-14) in each harness (DEC-22): whether it is
installed, at which version and from which marketplace.

Everything is read through the harness's own plugin commands, never its
settings files, whose formats are its own (DEC-33). The plugin is `corral`
from the `corral` marketplace, which is this repo on GitHub; corral wants it
pinned to the tag of its own release (`vX.Y.Z`), so the skills describe the
CLI the user has.

The CLI (`corral plugin`) uses this, and the TUI's install offer will."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from corral import __version__
from corral.harnesses import HARNESSES, known

REPO = "chocs-cat/corral"  # the marketplace's GitHub repo
MARKETPLACE = "corral"  # its name, from .claude-plugin/marketplace.json
PLUGIN = "corral"
PLUGIN_ID = f"{PLUGIN}@{MARKETPLACE}"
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
        market = {"source": source_name(raw), "ref": market.get("ref") or None, "known": True}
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
        raw = (market.get("marketplaceSource") or {}).get("source") or market.get("root")
        market = {"source": source_name(raw), "ref": None, "known": False}
    if plugin is not None and plugin.get("installed") is False:
        plugin = None
    return market, plugin


def status_of(name: str) -> PluginStatus:
    """The plugin's state in one harness (DEC-22's `claude` or `codex`)."""
    h = known(name)
    if not h:
        raise ValueError(f"unknown harness {name}")
    exe = shutil.which(name)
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
        st.source, st.ref = market["source"], market["ref"]
        if market["known"]:
            st.pinned = st.source == REPO and st.ref == tag()
    return st


def status() -> list[PluginStatus]:
    return [status_of(h.name) for h in HARNESSES]
