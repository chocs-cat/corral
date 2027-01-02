"""corral's agent plugin (DEC-14) in each harness (DEC-22): whether it is
installed and current, and installing it.

The package carries the plugin's files (`SHIPPED`). corral writes them to one
folder under its XDG data directory, and that folder is the marketplace both
harnesses install from (DEC-33), so the skills always describe the CLI they
came with. Each harness is read and changed through its own plugin commands,
never its settings files, whose formats are its own.

One corral keeps the folder: the last to install from it. That one, and what
no harness tells, are on record in the XDG state directory (`Record`).

The CLI (`corral plugin`) uses this, and so does the automatic path that
offers the plugin when the TUI starts or a command runs at a terminal
(`decide`, `look_due`)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from collections.abc import Generator
from contextlib import contextmanager, suppress
from dataclasses import asdict, dataclass, field
from pathlib import Path

from corral import __version__, config, harnesses
from corral.crew import CrewError, lock, state_home
from corral.sidebar import command_gone, is_this_corral, own_command

HARNESSES = harnesses.HARNESSES


def known(name: str) -> harnesses.Harness | None:
    return next((h for h in HARNESSES if h.name == name), None)


def join_titles(titles: list[str]) -> str:
    """Join harness titles for a question: 'A', 'A and B', or 'A, B and C'."""
    if len(titles) <= 1:
        return "".join(titles)
    return f"{', '.join(titles[:-1])} and {titles[-1]}"


MARKETPLACE = "corral"  # its name, from .claude-plugin/marketplace.json
PLUGIN = "corral"
PLUGIN_ID = f"{PLUGIN}@{MARKETPLACE}"
SHIPPED = Path(__file__).parent / "agent-plugin"  # its files, in the package
MANIFESTS = (".claude-plugin", ".antigravity-plugin")  # written after the skills they list
LIST_TIMEOUT_S = 30
TURN_WAIT_S = 30.0  # another corral's turn has a few harness commands in it


class PluginError(Exception):
    """A harness's plugin command failed or said something unreadable, or
    corral's own files for the plugin can't be read or written."""


# --- corral's folder ----------------------------------------------------------


def folder() -> Path:
    """Where corral keeps the plugin for the harnesses, whether it is there or
    not. ConfigError when $XDG_DATA_HOME names an unknown user."""
    return config.data_dir() / "agent-plugin"


def _files(root: Path) -> dict[str, bytes | None]:
    """The files under `root` by relative path; None for a symlink. Leaves out
    what editors, Finder and Python put in a checkout."""
    found: dict[str, bytes | None] = {}
    for p in root.rglob("*"):
        rel = p.relative_to(root)
        if "__pycache__" in rel.parts or p.name == ".DS_Store" or p.name.endswith((".swp", "~")):
            continue
        if p.is_symlink():
            found[rel.as_posix()] = None
        elif not p.is_dir():
            found[rel.as_posix()] = p.read_bytes()
    return found


def shipped() -> dict[str, bytes]:
    """The plugin's files as this corral has them; an editable install's are
    the checkout's, as they are now."""
    try:
        files = {name: data for name, data in _files(SHIPPED).items() if data is not None}
    except OSError as e:
        raise PluginError(f"can't read the plugin's files in {SHIPPED}: {e}") from e
    if not all(any(name.startswith(m) for name in files) for m in MANIFESTS):
        # As when an upgrade deleted this version while it still runs.
        raise PluginError(f"the plugin's files aren't in {SHIPPED} any more")
    return files


def _digest(files: dict[str, bytes]) -> str:
    h = hashlib.sha256()
    for name in sorted(files):
        for part in (name.encode(), files[name]):
            h.update(len(part).to_bytes(8, "big") + part)
    return h.hexdigest()


def _written() -> dict[str, bytes | None]:
    """The files in corral's folder; none when it isn't there."""
    try:
        return {} if folder().is_symlink() else _files(folder())
    except OSError as e:
        raise PluginError(f"can't read {folder()}: {e}") from e


def folder_missing() -> bool:
    """Whether a harness finds no manifests in corral's folder."""
    base = folder()
    return not all(
        (base / rel).is_file()
        for rel in (
            ".claude-plugin/marketplace.json",
            ".claude-plugin/plugin.json",
            ".antigravity-plugin/plugin.json",
        )
    )


def _write_folder() -> bool:
    """Bring the folder to this corral's files; whether that changed anything.
    Only while holding the turn. The folder stays there throughout and each
    file is replaced whole, the manifests after the skills they list and what
    this version dropped last, so a harness never finds it broken. A run that
    stops halfway leaves it different from every corral's files: not current."""
    want, has, target = shipped(), _written(), folder()
    if has == want:
        return False
    try:
        if target.is_symlink():
            target.unlink()  # never write through it, into someone's checkout
        for name in [n for n, data in has.items() if data is None]:
            (target / name).unlink()
        for name in sorted(want, key=lambda n: (n.startswith(MANIFESTS), n)):
            if has.get(name) != want[name]:
                _write(target, name, want[name])
        for name in has.keys() - want.keys():
            old = target / name
            old.unlink(missing_ok=True)
            for parent in old.relative_to(target).parents:
                with suppress(OSError):  # not empty
                    (target / parent).rmdir()
    except OSError as e:
        raise PluginError(f"{target}: can't write corral's agent plugin: {e}") from e
    return True


def _write(target: Path, name: str, data: bytes) -> None:
    dest = target / name
    for parent in dest.relative_to(target).parents:
        if (target / parent).is_file():  # a file where this version has a folder
            (target / parent).unlink()
    if dest.is_dir():
        shutil.rmtree(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f"{dest.name}.{secrets.token_hex(4)}.tmp")
    try:
        tmp.write_bytes(data)
        tmp.replace(dest)
    finally:
        tmp.unlink(missing_ok=True)


# --- the record ---------------------------------------------------------------


@dataclass
class Record:
    """What corral has to remember, in one file for every corral."""

    keeper: list[str] = field(default_factory=list)  # the command that runs it; [] for none
    # The digest of the files a harness that keeps a copy last took, by `_key`:
    # its listing doesn't show that the copy is old.
    taken: dict[str, str] = field(default_factory=dict)
    # Where an update stopped between removing the marketplace and installing
    # from corral's (or, for agy, while an install was in progress or
    # unconfirmed): the harness then lists no plugin or an unrecorded copy.
    unfinished: list[str] = field(default_factory=list)


def _record_file() -> Path:
    try:
        return state_home().absolute() / "corral" / "agent-plugin.json"
    except CrewError as e:
        raise PluginError(str(e)) from e


def _load() -> Record:
    """The record; an unreadable one is as good as none."""
    try:
        data = json.loads(_record_file().read_text(encoding="utf-8"))
        rec = Record(list(data["keeper"]), dict(data["taken"]), list(data["unfinished"]))
    except (OSError, ValueError, LookupError, TypeError):
        return Record()
    return rec if all(isinstance(word, str) for word in rec.keeper) else Record()


def _save(rec: Record) -> None:
    path = _record_file()
    tmp = path.with_suffix(".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(asdict(rec), indent=1), encoding="utf-8")
        tmp.replace(path)
    except OSError as e:
        raise PluginError(f"{path}: can't write what corral installed: {e}") from e


def _key(name: str) -> str:
    """A harness in the record. Codex has a separate setup in each CODEX_HOME."""
    home = os.environ.get("CODEX_HOME") if name == "codex" else None
    return f"{name} {home}" if home else name


@contextmanager
def _turn() -> Generator[None]:
    """One corral at a time changes the folder, the record and the harnesses'
    plugin. What was read before it may have changed: read it again inside."""
    try:
        held = lock(_record_file().with_suffix(".lock"), TURN_WAIT_S, "corral's agent plugin")
    except CrewError as e:
        raise PluginError(str(e)) from e
    with held:
        yield


def _take_over() -> bool:
    """Make this corral the keeper and the folder its own; whether the folder
    changed. Only while holding the turn."""
    shipped()  # before anything changes: this corral may have no files to give
    rec, me = _load(), own_command(sys.argv[0])
    if rec.keeper != me:
        rec.keeper = me
        _save(rec)
    return _write_folder()


# --- the plugin in a harness ----------------------------------------------------


@dataclass
class PluginStatus:
    name: str  # the harness: "claude"
    title: str  # "Claude Code"
    installed: bool  # the harness is
    plugin_installed: bool = False
    # The version the harness reads: for Claude Code, the folder's.
    plugin_version: str | None = None
    enabled: bool | None = None  # None when not installed
    source: str | None = None  # the corral marketplace's source; None when not added
    local: bool = False  # that is a local path: corral's folder, or a checkout
    current: bool = False  # from corral's folder, with this corral's files in both
    error: str = ""  # why the plugin state couldn't be read
    # Not in `corral plugin --json`:
    ours: bool = False  # from corral's folder (or, for agy, corral's own copy)
    in_place: bool = False  # the harness reads the folder instead of a copy
    registered: str | None = None  # the version the harness has noted at its last update
    broken: bool = False  # the error is that it can't load its corral marketplace
    is_symlink: bool = False  # agy: installed path is a symlink (live or dangling)
    link_path: Path | None = None  # agy: symlink path to unlink when replacing

    def as_json(self) -> dict:
        hidden = ("ours", "in_place", "registered", "broken", "is_symlink", "link_path")
        return {k: v for k, v in asdict(self).items() if k not in hidden}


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
        lines = (proc.stderr or proc.stdout).strip().splitlines() or [""]
        # Codex names each marketplace it can't load on a line of its own.
        why = next((ln for ln in lines if f"`{MARKETPLACE}`" in ln), lines[-1])
        raise PluginError(f"{' '.join(argv)} exited with status {proc.returncode}: {why}")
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


def _same_path(a: str | Path, b: str | Path) -> bool:
    return os.path.realpath(a) == os.path.realpath(b)


def _claude(exe: str, st: PluginStatus) -> None:
    """Fill in the corral marketplace and the user-scope plugin of Claude Code."""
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
        st.source = source_name(market.get("repo") or market.get("url") or market.get("path"))
        st.local = market.get("source") in ("directory", "file")
    if plugin is not None:
        _found(st, plugin)
        reads = plugin.get("readFromFolder")
        if reads:
            st.in_place = _same_path(reads, folder())
            st.plugin_version = str(plugin.get("folderVersion") or "") or st.registered


def _codex(exe: str, st: PluginStatus) -> None:
    """Fill in the corral marketplace and the plugin of Codex. It is asked for
    corral's marketplace alone: listing them all can download catalogs for
    minutes (#134). Without that marketplace it lists no plugin, either way."""
    markets = _json([exe, "plugin", "marketplace", "list", "--json"])
    plugins = _json([exe, "plugin", "list", "--marketplace", MARKETPLACE, "--json"])
    try:
        market = next((m for m in markets["marketplaces"] if m.get("name") == MARKETPLACE), None)
        plugin = next((p for p in plugins["installed"] if p.get("pluginId") == PLUGIN_ID), None)
    except (KeyError, TypeError) as e:
        raise PluginError("codex plugin list printed something unexpected") from e
    if market is not None:
        src = market.get("marketplaceSource") or {}
        st.source = source_name(src.get("source") or market.get("root"))
        st.local = src.get("sourceType") == "local"
    if plugin is not None and plugin.get("installed") is not False:
        _found(st, plugin)


def _agy_plugin_dir() -> Path:
    return Path.home() / ".gemini" / "config" / "plugins" / PLUGIN


def _link_target(path: Path) -> str:
    raw = path.readlink()
    return str(raw) if raw.is_absolute() else os.path.normpath(str(path.parent / raw))


def _agy(exe: str, st: PluginStatus) -> None:
    """Fill in the plugin of Antigravity CLI (DEC-33). `agy` has no local
    marketplace: `agy plugin install <folder>` copies the files verbatim and
    lists `source: "antigravity"`. Ownership is determined from the copy's
    files and `Record.taken` (or `Record.unfinished` while an install is in
    progress)."""
    plugins = _json([exe, "plugin", "list", "--json"])
    if not isinstance(plugins, list):
        raise PluginError("agy plugin list printed something unexpected")
    plugin = next((p for p in plugins if isinstance(p, dict) and p.get("name") == PLUGIN), None)
    if plugin is None:
        candidate = _agy_plugin_dir()
        if candidate.is_symlink():
            # A dangling (or unlisted) symlink: not "missing", and install refuses it.
            st.is_symlink = True
            st.link_path = candidate
            st.source = _link_target(candidate)
            st.local = True
        return
    _found(st, plugin)
    path_str = plugin.get("path")
    installed_path = Path(path_str) if isinstance(path_str, str) and path_str else _agy_plugin_dir()
    if installed_path.is_symlink():
        st.is_symlink = True
        st.link_path = installed_path
        st.source = _link_target(installed_path)
        st.local = True
        return
    raw_source = plugin.get("source")
    if isinstance(raw_source, str) and raw_source and raw_source != "antigravity":
        st.source = source_name(raw_source)
        st.local = False
        return
    rec = _load()
    key = _key(st.name)
    if key in rec.unfinished:
        st.ours = True
        st.source = str(folder())
        st.local = True
        return
    try:
        copy_files = _files(installed_path)
    except OSError as e:
        raise PluginError(f"can't read {installed_path}: {e}") from e
    if all(data is not None for data in copy_files.values()):
        clean = {k: v for k, v in copy_files.items() if v is not None}
        recorded = rec.taken.get(key)
        if recorded is not None and _digest(clean) == recorded:
            st.ours = True
            st.source = str(folder())
            st.local = True


def _found(st: PluginStatus, plugin: dict) -> None:
    st.plugin_installed = True
    st.plugin_version = st.registered = str(plugin.get("version") or "") or None
    st.enabled = bool(plugin.get("enabled", True))


def _which(name: str) -> str | None:
    return shutil.which(name)


def status_of(name: str) -> PluginStatus:
    """The plugin's state in one harness (DEC-22's `claude`, `codex` or `agy`)."""
    h = known(name)
    if not h:
        raise ValueError(f"unknown harness {name}")
    exe = _which(name)
    st = PluginStatus(name, h.title, bool(exe))
    if not exe:
        return st
    try:
        if name == "agy":
            _agy(exe, st)
        else:
            (_claude if name == "claude" else _codex)(exe, st)
            st.ours = st.local and st.source is not None and _same_path(st.source, folder())
        st.current = _is_current(st)
    except PluginError as e:
        st = PluginStatus(name, h.title, True, error=str(e))
        if _names_missing_folder(st.error):
            st.error += "; `corral plugin install` writes corral's folder again"
        elif name == "codex" and f"- `{MARKETPLACE}` at " in st.error:
            st.broken = True
            st.error += "; `corral plugin install codex` replaces that marketplace"
    return st


def _is_current(st: PluginStatus) -> bool:
    if not (st.ours and st.plugin_installed and st.registered == __version__):
        return False
    rec = _load()
    key = _key(st.name)
    if key in rec.unfinished:
        return False
    want = shipped()
    has_them = st.in_place or rec.taken.get(key) == _digest(want)
    return has_them and _written() == want


def _names_missing_folder(error: str) -> bool:
    """Whether a harness failed for want of corral's folder: Codex then lists
    nothing at all, and says which marketplace it can't load."""
    paths = {str(folder()), os.path.realpath(folder())}
    return folder_missing() and any(p in error for p in paths)


def status() -> list[PluginStatus]:
    return [status_of(h.name) for h in HARNESSES]


# --- installing it ------------------------------------------------------------


INSTALL_TIMEOUT_S = 300


@dataclass
class InstallResult:
    name: str
    # installed | updated | current | planned | skipped | not-installed | failed | unknown
    action: str
    commands: list[list[str]] = field(default_factory=list)  # run, or to run
    before: str | None = None  # the plugin version installed before
    after: str | None = None  # and after
    error: str = ""
    note: str = ""  # what else the user should know: whether the plugin is on

    @property
    def ok(self) -> bool:
        return self.action in ("installed", "updated", "current", "planned", "skipped")


def steps(st: PluginStatus) -> list[list[str]]:
    """The commands that make a harness take the plugin from corral's folder,
    once that has this corral's files.

    Claude Code re-points a marketplace it has when it is added from
    elsewhere. Removing it first would lose that the plugin was disabled
    (#142), and so would `install`, for one that is there: `update` keeps it.
    Codex refuses to re-point one, and keeps the plugin while its marketplace
    is removed. Its `add` takes the files again, even at the same version, and
    turns the plugin on: it has no command that doesn't.
    Antigravity CLI installs a local folder directly and replaces an existing
    copy while keeping a disabled state, but refuses to replace a symlink.
    Removing the symlink itself (instead of `agy plugin uninstall`, which
    forgets disabled state) lets `install` succeed and keeps a disabled plugin
    disabled (DEC-33)."""
    exe, where = st.name, str(folder())
    if exe == "claude":
        user = ["--scope", "user"]
        todo = [] if st.ours else [[exe, "plugin", "marketplace", "add", where, *user]]
        if not st.plugin_installed:
            todo.append([exe, "plugin", "install", PLUGIN_ID, *user])
        elif todo or st.registered != __version__ or not st.in_place:
            todo.append([exe, "plugin", "update", PLUGIN_ID, *user])
        return todo
    if exe == "agy":
        todo = [["rm", str(st.link_path or _agy_plugin_dir())]] if st.is_symlink else []
        return [*todo, [exe, "plugin", "install", where]]
    todo = []
    if not st.ours:
        if st.source:
            todo.append([exe, "plugin", "marketplace", "remove", MARKETPLACE])
        todo.append([exe, "plugin", "marketplace", "add", where])
    return [*todo, [exe, "plugin", "add", PLUGIN_ID]]


def install(name: str, *, named: bool = True, dry_run: bool = False) -> InstallResult:
    """Install corral's plugin into one harness from corral's folder, or bring
    it up to date, and make this corral the one that keeps it so. A harness
    that isn't installed is skipped, or, when `named`, a failure (DEC-33)."""
    if not known(name):
        choices = ", ".join(h.name for h in HARNESSES)
        return InstallResult(
            name, "unknown", error=f"corral has no plugin for {name} (only {choices})"
        )
    if not _which(name):
        return InstallResult(
            name, "not-installed" if named else "skipped", error=f"{name} is not installed"
        )
    try:
        if dry_run:
            return _planned(name)
        with _turn():
            # The folder comes first: without it Codex can't be read.
            wrote = _take_over()
            return _bring(_replacing(status_of(name)), wrote)
    except PluginError as e:
        return InstallResult(name, "failed", error=str(e))


def _replacing(st: PluginStatus) -> PluginStatus:
    """The state to install over where Codex can't load its corral marketplace,
    such as a checkout that is gone: one to replace, like any other that isn't
    corral's folder. Only for `corral plugin install`: the automatic path
    leaves it alone (DEC-33). Codex doesn't say whether it has the plugin."""
    if st.broken:
        st.error, st.source = "", "a marketplace Codex can't load"
    return st


def _planned(name: str) -> InstallResult:
    st = _replacing(status_of(name))
    if st.current:
        return InstallResult(name, "current", [], st.registered, st.plugin_version)
    if st.error:
        if not _names_missing_folder(st.error):
            return InstallResult(name, "failed", error=st.error)
        st.ours = True  # and Codex has to take the plugin from it again
    return InstallResult(name, "planned", steps(st), st.registered)


def _agy_snapshot(path: Path | None = None) -> tuple[str, object]:
    """A snapshot of the agy plugin path, to tell if a failed step changed it."""
    p = path or _agy_plugin_dir()
    if p.is_symlink():
        return ("symlink", _link_target(p))
    if not p.exists():
        return ("missing", None)
    if p.is_dir():
        try:
            return ("dir", _files(p))
        except OSError:
            return ("unreadable", None)
    return ("other", None)


def _unlink(path: Path) -> str:
    """Remove a symlink directly without touching its target."""
    try:
        if path.is_symlink():
            path.unlink()
        return ""
    except OSError as e:
        return f"rm {path}: {e}"


def _bring(st: PluginStatus, wrote: bool) -> InstallResult:
    """Make a harness take the plugin from corral's folder, which `_take_over`
    just gave this corral's files; `wrote` when that changed it. Only while
    holding the turn."""
    name, before = st.name, st.registered
    if st.error:
        return InstallResult(name, "failed", error=st.error)
    if st.current:
        # Claude Code had the old files until the folder changed.
        action = "updated" if wrote and st.in_place else "current"
        return InstallResult(name, action, [], before, st.plugin_version, note=_note(st, st))
    todo, key, rec = steps(st), _key(name), _load()
    old_taken = rec.taken.get(key)
    was_unfinished = key in rec.unfinished
    agy_before = _agy_snapshot(st.link_path) if name == "agy" else None
    # For agy, `taken[key]` is the only sign of ownership on a confirmed copy,
    # and `unfinished` marks an install in progress so an interrupted or
    # unconfirmed run is retried at the next look (DEC-33).
    if name == "agy":
        if not was_unfinished:
            rec.unfinished.append(key)
            _save(rec)
    else:
        rec.taken.pop(key, None)
        replaces = any("remove" in argv for argv in todo)
        if replaces and (st.plugin_installed or st.broken) and not was_unfinished:
            rec.unfinished.append(key)
        _save(rec)
    for i, argv in enumerate(todo):
        why = _unlink(Path(argv[1])) if argv[:1] == ["rm"] else _failure(argv)
        if why:
            if name == "agy":
                if (
                    not was_unfinished
                    and _agy_snapshot(st.link_path) == agy_before
                    and key in rec.unfinished
                ):
                    rec.unfinished.remove(key)
                    _save(rec)
            elif "remove" in argv and not was_unfinished and key in rec.unfinished:
                # nothing was taken away
                rec.unfinished.remove(key)
                _save(rec)
            after = status_of(name).plugin_version
            return InstallResult(name, "failed", todo[: i + 1], before, after, why)
    rec.taken[key] = _digest(shipped())
    if key in rec.unfinished:
        rec.unfinished.remove(key)
    _save(rec)
    now = status_of(name)
    if not now.current:
        if name == "agy":
            if old_taken is not None:
                rec.taken[key] = old_taken
            else:
                rec.taken.pop(key, None)
            if key not in rec.unfinished:
                rec.unfinished.append(key)
        else:
            rec.taken.pop(key, None)
        _save(rec)
        why = now.error or (
            f"{st.title} didn't take corral's plugin: it is at {now.plugin_version or 'nothing'}, "
            f"from {now.source or 'nowhere'}"
        )
        return InstallResult(name, "failed", todo, before, now.plugin_version, why)
    action = "updated" if st.plugin_installed else "installed"
    return InstallResult(name, action, todo, before, now.plugin_version, note=_note(st, now))


def _failure(argv: list[str]) -> str:
    """Run a step; "" when it worked, else why not."""
    try:
        proc = _run(argv, INSTALL_TIMEOUT_S)
    except PluginError as e:
        return str(e)
    if proc.returncode == 0:
        return ""
    tail = (proc.stderr or proc.stdout).strip().splitlines()[-3:]
    return "\n".join([f"{' '.join(argv)} exited with status {proc.returncode}", *tail])


def _note(before: PluginStatus, now: PluginStatus) -> str:
    if now.enabled is False:
        return f"it is still disabled in {now.title}"
    if before.enabled is False:
        return f"it was disabled in {now.title}, which turns it on to update it"
    return ""


def install_all(names: list[str] | None = None, *, dry_run: bool = False) -> list[InstallResult]:
    """`install` for the harnesses named, else for both, skipping a missing one."""
    if names:
        return [install(n, dry_run=dry_run) for n in names]
    return [install(h.name, named=False, dry_run=dry_run) for h in HARNESSES]


# --- the automatic path (DEC-33 "What the automatic path does") -------------

OFFER = "offer"  # the plugin is missing: ask
REFRESH = "refresh"  # from corral's folder but not current: update it, unasked
MOVE = "move"  # from GitHub, or an update that stopped halfway: the same
LOCAL = "local"  # the marketplace is another local path: leave it alone
DISABLED = "disabled"  # and updating it would turn it on: leave it alone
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
    """What the automatic path does with one harness, by DEC-33's list. A
    local-path marketplace (or, for agy, a symlink, marketplace install or
    copy corral doesn't own) wins over offering or refreshing: only
    `corral plugin install` replaces it."""
    if not st.installed:
        return Decision(st, MISSING)
    if st.error:
        return Decision(st, UNREADABLE)
    if st.local and not st.ours:
        return Decision(st, LOCAL)
    if not st.plugin_installed:
        halfway = not st.source and _key(st.name) in _load().unfinished
        return Decision(st, MOVE if halfway else OFFER)
    if st.name == "agy" and not st.ours:
        return Decision(st, LOCAL)
    if st.name == "codex" and st.enabled is False:
        return Decision(st, DISABLED)
    if st.current:
        return Decision(st, CURRENT)
    return Decision(st, REFRESH if st.ours else MOVE)


def _kept_by_another() -> bool:
    """Whether another corral keeps the plugin up to date, and is still there:
    then this one leaves it alone, unless told to install it."""
    keeper = _load().keeper
    return bool(keeper) and not is_this_corral(keeper) and not command_gone(keeper)


def decide() -> list[Decision]:
    """The automatic path's decision for each harness; none, without a look at
    them, when another corral keeps the plugin. The caller checks the config's
    off switch first: with it off nothing is looked at. Raises PluginError or
    ConfigError when a missing folder can't be written back."""
    if _kept_by_another():
        return []
    # Codex can't be read without the folder. Only where corral has installed
    # the plugin before: nobody else gets a folder without having said yes.
    if _load().keeper and folder_missing() and any(_which(h.name) for h in HARNESSES):
        with _turn():
            if _kept_by_another():
                return []
            _take_over()
    return [decide_one(st) for st in status()]


def _act(name: str, wanted: tuple[str, ...]) -> InstallResult | None:
    """Install into one harness what `decide` found to do, if it is still one
    of `wanted`: another corral, or the user, may have acted since. None when
    it isn't."""
    try:
        with _turn():
            if _kept_by_another():
                return None
            st = status_of(name)
            if decide_one(st).action not in wanted:
                return None
            wrote = _take_over()
            return _bring(status_of(name) if wrote else st, wrote)
    except PluginError as e:
        return InstallResult(name, "failed", error=str(e))


def refresh(d: Decision) -> InstallResult | None:
    """Update a stale plugin, or move one from GitHub to corral's folder (a
    REFRESH or MOVE decision); None when there is nothing left to do."""
    if d.action not in (REFRESH, MOVE):
        raise ValueError(f"{d.name}: nothing to update ({d.action})")
    return _act(d.name, (REFRESH, MOVE))


def install_offered(offered: list[Decision]) -> list[InstallResult]:
    """Install the plugin where the user said yes to the offer."""
    return [_act(d.name, (OFFER,)) or _meanwhile(d.name) for d in offered]


def _meanwhile(name: str) -> InstallResult:
    """The result where the offer no longer fits when it is answered."""
    st = status_of(name)
    if st.current:
        return InstallResult(name, "current", [], st.registered, st.plugin_version)
    why = "its setup changed while corral asked; `corral plugin` shows it"
    return InstallResult(name, "failed", error=why)


# How often an interactive CLI command looks (DEC-33 "How often the CLI
# looks"): a cache under the XDG state directory with the last look's time
# and corral version. It holds no choice; deleting it only makes the next
# command look.
LOOK_EVERY_S = 24 * 3600


def look_file(what: str = "plugin") -> Path:
    """The cache of the last look at the agent plugin, or at "herdr" (DEC-42).
    CrewError when $XDG_STATE_HOME names an unknown user."""
    return state_home() / "corral" / f"{what}-look.json"


def look_due(now: float | None = None, what: str = "plugin") -> bool:
    """Whether an interactive CLI command should look: never yet, over 24 h
    ago, or by another version of corral. An unreadable cache means yes."""
    now = time.time() if now is None else now
    try:
        last = json.loads(look_file(what).read_text(encoding="utf-8"))
        at, version = float(last["time"]), last["version"]
    except (CrewError, OSError, ValueError, KeyError, TypeError):
        return True
    return version != __version__ or not 0 <= now - at < LOOK_EVERY_S


def record_look(now: float | None = None, what: str = "plugin") -> None:
    """Note a look. Best effort: a cache that can't be written only means
    the next command looks again."""
    now = time.time() if now is None else now
    try:
        path = look_file(what)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"time": now, "version": __version__}), encoding="utf-8")
    except (CrewError, OSError):
        pass


def stop_offering(path: Path) -> None:
    """ "Don't ask again": save installing as off in the config file at
    `path` (DEC-33), from the file as it is now, so a session's --root
    doesn't land in it. Raises ConfigError when it can't be saved."""
    with config.WRITING:
        cfg = config.load_file(path)
        cfg.plugin_install = False
        config.save(cfg, path)
