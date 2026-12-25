"""corral's own releases (DEC-43): how the running corral was installed, the
newest version that install can get, and upgrading it.

The install is read from the corral that is running, its environment and its
package's metadata, never from whichever `corral` is on PATH. Homebrew, uv,
pipx and pip installs are upgraded with the tool that made them; any other has
a reason instead. The newest version comes from where that upgrade gets it: the
formula in corral's tap for Homebrew, PyPI for the others.

An installer may delete or replace the files of the process that runs it
(Homebrew removes the old keg, Python and all). So everything `run` needs is
imported up here, and the version afterwards comes from the installed corral,
at a path the upgrade keeps.

corral is used inside projects, cloned ones too, and `python -m` looks for its
module in the current folder first. So everything started here runs in NEUTRAL,
and so do the commands shown to run by hand. `-P` and PYTHONSAFEPATH come on top
and aren't enough alone: Python before 3.11 knows neither, and an installer may
run on one."""

from __future__ import annotations

import contextlib
import http.client
import json
import os
import re
import shlex
import shutil
import site
import subprocess
import sys
import termios
import tomllib
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from importlib import metadata
from pathlib import Path
from typing import IO

import corral
from corral import __version__, config

PACKAGE = "corral-herdr"  # on PyPI and in the tap (DEC-3)
FORMULA = f"chocs-cat/tap/{PACKAGE}"
FORMULA_URL = f"https://raw.githubusercontent.com/chocs-cat/homebrew-tap/HEAD/Formula/{PACKAGE}.rb"
PYPI_URL = f"https://pypi.org/pypi/{PACKAGE}/json"
LATEST_TIMEOUT_S = 5
VERSION_TIMEOUT_S = 60  # the first run after an upgrade compiles everything
NEUTRAL = "/"  # always there, and no project's folder


# --- how it was installed ---------------------------------------------------------


@dataclass(frozen=True)
class Install:
    """How the running corral was installed."""

    via: str | None  # homebrew | uv | pipx | pip; None when corral can't upgrade it
    reason: str = ""  # then: why, and what to do instead
    commands: tuple[tuple[str, ...], ...] = ()  # what upgrades it, in order
    ask: tuple[str, ...] = ()  # prints the installed version, also after an upgrade
    env: Mapping[str, str] = field(default_factory=dict)  # for the commands


def detect() -> Install:
    """How the corral that is running was installed."""
    package = Path(corral.__file__).resolve().parent
    return detect_in(Path(sys.prefix), package, Path(sys.executable))


def detect_in(prefix: Path, package: Path, python: Path) -> Install:
    """How the corral whose files are in `package` was installed, in the
    environment `prefix` that `python` runs."""
    # Homebrew first: it builds from a local path, as a source install does.
    if m := re.match(rf"(.+)/Cellar/{PACKAGE}/[^/]+(/|$)", prefix.resolve().as_posix()):
        brew = _brew(Path(m.group(1)))
        return Install(
            "homebrew",
            commands=((brew, "update"), (brew, "upgrade", FORMULA)),
            ask=(f"{m.group(1)}/opt/{PACKAGE}/bin/corral", "--version"),
        )
    dist, elsewhere = _distribution(package)
    if dist is None:
        where = config.tilde(package.parent)
        return _cannot(f"it runs from source files in {where}, not from an installed package")
    if why := _direct(dist):
        return _cannot(why)
    if elsewhere:
        where = config.tilde(package.parent)
        return _cannot(f"it runs from files in {where}, not from the installed package")

    # The tools' own files before INSTALLER, which says uv for a pipx that uses uv.
    script = (str(prefix / "bin" / "corral"), "--version")
    if (prefix / "uv-receipt.toml").is_file():
        return _uv_tool(prefix, script)
    if (prefix / "pipx_metadata.json").is_file():
        return _pipx(prefix, script)
    installer = (dist.read_text("INSTALLER") or "").strip()
    if installer == "pip":
        user = package.is_relative_to(Path(site.getusersitepackages()).resolve())
        flags = ("--upgrade", "--user") if user else ("--upgrade",)
        return Install(
            "pip",
            # -P: not a `pip` or `corral` folder in the current directory.
            commands=((str(python), "-P", "-m", "pip", "install", *flags, PACKAGE),),
            ask=(str(python), "-P", "-m", "corral", "--version"),
        )
    if installer == "uv":
        in_place = ("uv", "pip", "install", "--python", str(prefix), "--upgrade", PACKAGE)
        return _cannot(
            f"uv put it in {config.tilde(prefix)}, but not as a uv tool: use "
            f"`uvx {PACKAGE}@latest` for a one-off run, or upgrade that environment with "
            f"`{_from_neutral(shlex.join(in_place))}`"
        )
    by = f"{installer} installed it" if installer else "nothing says what installed it"
    return _cannot(f"{by}: upgrade it with what you installed it with")


def _cannot(reason: str) -> Install:
    return Install(None, reason=reason)


def _brew(prefix: Path) -> str:
    """The Homebrew that has the install: by name, unless PATH has another one's."""
    own, found = prefix / "bin" / "brew", shutil.which("brew")
    if own.is_file() and not (found and Path(found).samefile(own)):
        return str(own)
    return "brew"


def _distribution(package: Path) -> tuple[metadata.Distribution | None, bool]:
    """The metadata of the installed corral, and whether it is elsewhere than
    beside its files, as an editable install's is."""
    for beside in metadata.distributions(name=PACKAGE, path=[str(package.parent)]):
        return beside, False
    for found in metadata.distributions(name=PACKAGE):
        return found, True
    return None, False


def _direct(dist: metadata.Distribution) -> str:
    """Why an install that didn't come from PyPI can't be upgraded; "" for one
    that did. pip and uv note where the others came from (PEP 610)."""
    text = dist.read_text("direct_url.json")
    if text is None:
        return ""
    try:
        data = json.loads(text)
        url = str(data["url"])
        editable = bool(data.get("dir_info", {}).get("editable"))
        git = "vcs_info" in data
    except (ValueError, KeyError, TypeError, AttributeError):
        return "it wasn't installed from PyPI, and its direct_url.json can't be read"
    where = config.tilde(Path(urllib.request.url2pathname(url.removeprefix("file://"))))
    if editable:
        return f"it is an editable install of {where}: update that checkout instead"
    if git:
        return f"it was installed from git ({url}): install it from there again"
    if url.startswith("file://"):
        return f"it was installed from {where}, not from PyPI: install it from there again"
    return f"it was installed from {url}, not from PyPI: install it from there again"


def _uv_tool(prefix: Path, script: tuple[str, ...]) -> Install:
    if prefix.name != PACKAGE:
        return _cannot(f"it was added to another uv tool, {prefix.name}: upgrade that one")
    # This tool, wherever uv would look now; and its command stays where it is,
    # which uv would otherwise move to today's directory for commands.
    env = {"UV_TOOL_DIR": str(prefix.parent)}
    try:
        receipt = tomllib.loads((prefix / "uv-receipt.toml").read_text(encoding="utf-8"))
        commands = {e["name"]: e["install-path"] for e in receipt["tool"]["entrypoints"]}
        env["UV_TOOL_BIN_DIR"] = str(Path(commands["corral"]).parent)
    except (OSError, ValueError, LookupError, TypeError):
        pass  # another uv's receipt: uv decides
    return Install("uv", commands=(("uv", "tool", "upgrade", PACKAGE),), ask=script, env=env)


def _pipx(prefix: Path, script: tuple[str, ...]) -> Install:
    try:
        data = json.loads((prefix / "pipx_metadata.json").read_text(encoding="utf-8"))
        package = data["main_package"]["package"]
    except (OSError, ValueError, LookupError, TypeError):
        return _cannot(f"pipx's record of it, in {config.tilde(prefix)}, can't be read")
    if package != PACKAGE:
        return _cannot(f"it was injected into {package}'s pipx environment: upgrade it there")
    if prefix.parent.name != "venvs":
        keep = _from_neutral(f"pipx install {PACKAGE}")
        return _cannot(f"it is a one-off `pipx run`: use `{keep}` to keep it")
    home = prefix.parent.parent
    # pipx up to 1.8 at least runs `python -m pip`, which this keeps from importing
    # the current folder's files on Python 3.11 and later. pipx may run on an older
    # one, whatever corral runs on: only NEUTRAL covers that.
    safe = {"PYTHONSAFEPATH": "1"}
    # The folder's name, not the package's: `pipx install --suffix` adds to it.
    if home == Path(os.environ.get("PIPX_GLOBAL_HOME") or "/opt/pipx"):
        return Install(
            "pipx",
            commands=(("pipx", "upgrade", "--global", prefix.name),),
            ask=script,
            env={**safe, "PIPX_GLOBAL_HOME": str(home)},
        )
    return Install(
        "pipx",
        commands=(("pipx", "upgrade", prefix.name),),
        ask=script,
        env={**safe, "PIPX_HOME": str(home)},
    )


# --- the newest version -----------------------------------------------------------


class LookupFailed(Exception):
    """The newest version can't be found out; the message says why."""


def latest(install: Install) -> str:
    """The newest version upgrading `install` would get. LookupFailed when that
    can't be found out, which is not the same as having it."""
    if install.via == "homebrew":
        return _from_formula(_fetch(FORMULA_URL))
    return _from_pypi(_fetch(PYPI_URL), sys.version_info[:3])


def _fetch(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": f"corral/{__version__}"})
    host = url.split("/")[2]
    try:
        with urllib.request.urlopen(request, timeout=LATEST_TIMEOUT_S) as response:
            return response.read().decode()
    except urllib.error.HTTPError as e:
        raise LookupFailed(f"{host} answered {e.code}") from e
    except (OSError, http.client.HTTPException) as e:
        raise LookupFailed(f"couldn't reach {host}") from e
    except ValueError as e:
        raise LookupFailed(f"{host} gave an answer corral can't read") from e


def _from_formula(text: str) -> str:
    """The formula has no version line: its sdist's name has it."""
    m = re.search(r'^\s*url "[^"]*/corral_herdr-([^/"]+)\.tar\.gz"', text, re.MULTILINE)
    if not m or not is_final(m.group(1)):
        raise LookupFailed("the formula in corral's Homebrew tap names no version corral can read")
    return m.group(1)


def _from_pypi(text: str, python: tuple[int, ...]) -> str:
    """The newest release pip, pipx and uv would install on `python`."""
    try:
        releases = json.loads(text)["releases"]
        usable = [
            version
            for version, files in releases.items()
            if is_final(version)
            and any(
                not f.get("yanked") and _python_ok(f.get("requires_python"), python) for f in files
            )
        ]
    except (ValueError, LookupError, TypeError, AttributeError) as e:
        raise LookupFailed("PyPI gave an answer corral can't read") from e
    if not usable:
        raise LookupFailed("PyPI lists no release for this Python")
    return max(usable, key=_order)


def is_final(version: str) -> bool:
    """Whether it is the version of a release, and not of a pre-release."""
    return re.fullmatch(r"\d+(\.\d+)*(\.post\d+)?", version) is not None


def _order(version: str) -> tuple[tuple[int, ...], int]:
    """Sorts versions: a pre-release before its release, a post-release after."""
    m = re.match(r"(\d+(?:\.\d+)*)(?:\.post(\d+))?(.*)", version)
    if not m:
        return (), 0
    release = _trim(tuple(int(n) for n in m.group(1).split(".")))
    if m.group(3) and not m.group(3).startswith("+"):
        return release, -2
    return release, int(m.group(2)) if m.group(2) else -1


def _trim(release: tuple[int, ...]) -> tuple[int, ...]:
    """1.0 and 1.0.0 are one version."""
    while release and release[-1] == 0:
        release = release[:-1]
    return release


def is_newer(candidate: str, installed: str) -> bool:
    """Whether version `candidate` is newer than `installed`."""
    return _order(candidate) > _order(installed)


def _python_ok(requires: object, python: tuple[int, ...]) -> bool:
    """Whether `python` meets a Requires-Python. One corral can't read isn't
    met: offering a version the upgrade then can't get would be worse."""
    if requires is None or requires == "":
        return True
    if not isinstance(requires, str):
        return False
    clauses = [c.strip() for c in requires.split(",")]
    return all(_clause_ok(c, python) for c in clauses if c)


def _clause_ok(clause: str, python: tuple[int, ...]) -> bool:
    m = re.fullmatch(r"(~=|==|!=|<=|>=|<|>)\s*(\d+(?:\.\d+)*)(\.\*)?", clause)
    if not m or (m.group(3) and m.group(1) not in ("==", "!=")):
        return False
    op, wanted = m.group(1), tuple(int(n) for n in m.group(2).split("."))
    if op == "~=" and len(wanted) < 2:
        return False
    size = max(len(wanted), len(python))

    def pad(v: tuple[int, ...]) -> tuple[int, ...]:
        return v + (0,) * (size - len(v))

    have, want = pad(python), pad(wanted)
    same = have[: len(wanted)] == wanted if m.group(3) else have == want
    return {
        "~=": have >= want and have[: len(wanted) - 1] == wanted[:-1],
        "==": same,
        "!=": not same,
        "<=": have <= want,
        ">=": have >= want,
        "<": have < want,
        ">": have > want,
    }[op]


# --- upgrading --------------------------------------------------------------------


@dataclass
class UpgradeResult:
    """`corral upgrade --json` prints these fields as they are."""

    action: str  # upgraded | current | planned | failed | unsupported
    commands: list[list[str]] = field(default_factory=list)  # run, or to run
    before: str | None = None  # the version that was running
    after: str | None = None  # the one installed now
    latest: str | None = None  # the newest one this install can get, when known
    via: str | None = None  # homebrew | uv | pipx | pip
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.action in ("upgraded", "current", "planned")


def by_hand(install: Install, *commands: Sequence[str]) -> str:
    """`commands`, or all of `install`'s, as one line for a shell, which does
    what `run` does: in NEUTRAL, and with the variables corral sets, without
    which it could upgrade another install."""
    env = [f"{k}={shlex.quote(v)}" for k, v in install.env.items()]
    lines = (" ".join([*env, shlex.join(argv)]) for argv in commands or install.commands)
    return _from_neutral(" && ".join(lines))


def _from_neutral(line: str) -> str:
    """A subshell, so that the user's own shell stays where it is. fish has none,
    so it gets another shell to run (DEC-47)."""
    line = f"cd {NEUTRAL} && {line}"
    if Path(os.environ.get("SHELL", "")).name != "fish":
        return f"({line})"
    # Quoted for fish, where a backslash escapes in single quotes too.
    quoted = line.replace("\\", "\\\\").replace("'", "\\'")
    return f"sh -c '{quoted}'"


def plan(install: Install) -> UpgradeResult:
    """What upgrading `install` would do; runs nothing. "planned" when there is
    a newer version to get."""
    before = __version__
    if install.via is None:
        why = f"corral can't upgrade this install: {install.reason}"
        return UpgradeResult("unsupported", before=before, after=before, error=why)
    commands = [list(argv) for argv in install.commands]
    result = UpgradeResult("failed", commands, before, before, via=install.via)
    try:
        result.latest = latest(install)
    except LookupFailed as e:
        result.error = (
            f"couldn't find out corral's newest version: {e}. To upgrade anyway: {by_hand(install)}"
        )
        return result
    if not is_newer(result.latest, before):
        result.action, result.commands = "current", []
        return result
    if not shutil.which(commands[0][0]):
        result.error = f"{commands[0][0]} isn't on PATH, and corral was installed with it"
        return result
    result.action, result.after = "planned", None
    return result


def run(
    install: Install,
    planned: UpgradeResult,
    *,
    stdout: IO[str] | None = None,
    capture: bool = False,
) -> UpgradeResult:
    """Do what `plan` planned for `install`. The commands run in NEUTRAL, never in
    the user's folder, whose files they could import. They have the foreground
    and the terminal's stdin, so sudo and confirmation prompts work; `stdout`
    redirects their output (the CLI sends it to stderr in --json mode), and
    `capture` collects it instead, for a caller with no terminal to hand over.

    It is "upgraded" only when the installed corral then says a newer version:
    an installer can succeed having done nothing, as uv does for a pinned
    install (DEC-43)."""
    result = UpgradeResult("failed", planned.commands, planned.before, None, planned.latest)
    result.via = install.via
    env = {**os.environ, "PWD": NEUTRAL, **install.env}
    for argv in planned.commands:
        try:
            proc = subprocess.run(
                argv,
                stdout=subprocess.PIPE if capture else stdout,
                stderr=subprocess.STDOUT if capture else None,
                text=True,
                errors="replace",
                env=env,
                cwd=NEUTRAL,
                check=False,
            )
        except OSError as e:
            result.error = f"couldn't run {shlex.join(argv)}: {e.strerror or e}"
        else:
            if proc.returncode != 0:
                tail = (proc.stdout or "").strip().splitlines()[-3:] if capture else []
                why = f"{shlex.join(argv)} exited with status {proc.returncode}"
                result.error = "\n".join([why, *tail])
        if result.error:
            break
    result.after = _installed_version(install.ask)
    if result.error:
        return result
    before = result.before or ""
    finished = f"{shlex.join(planned.commands[-1])} finished, but"
    if result.after is None:
        result.error = f"{finished} the installed corral doesn't say its version"
    elif not is_newer(result.after, before):
        result.error = (
            f"{finished} corral is still {result.after}, not {result.latest}: "
            "the install may be pinned to a version"
        )
    else:
        result.action = "upgraded"
    return result


def forget_typing() -> None:
    """Drop what was typed while an installer or a lookup ran: a key meant for
    it, or for nothing, would answer the next question or act in the restarted
    TUI."""
    with contextlib.suppress(OSError, ValueError, AttributeError, termios.error):
        termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)


def restart_command(install: Install, argv0: str) -> list[str]:
    """What starts the installed corral, once it has replaced this one, which was
    started as `argv0`. By that same path where it leads there: the record of
    which corral keeps its plugins up to date knows it by it (DEC-33, DEC-42)."""
    installed, started = list(install.ask[:-1]), Path(argv0)
    try:
        # pip writes the command again where it was; its `ask` is the interpreter.
        same = install.via == "pip" or started.samefile(installed[0])
        if started.name == "corral" and same and os.access(started, os.X_OK):
            return [str(started.absolute())]
    except OSError:
        pass  # that path is gone
    return installed


def _installed_version(ask: tuple[str, ...]) -> str | None:
    """The version of the corral that is installed now, or None when it can't say."""
    try:
        out = subprocess.run(
            ask,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=VERSION_TIMEOUT_S,
            cwd=NEUTRAL,
            check=True,
            stdin=subprocess.DEVNULL,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"\d+\.\d+\S*", out)
    return m.group(0) if m else None
