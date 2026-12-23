"""Noticing corral's new releases (DEC-43): one look a day for each install,
shared by the TUI and the command line, and what it found.

Nothing waits for a look. The corral that finds one due notes the time and
starts it in a process of its own, detached from the terminal and from the
user's folder; whoever reads the kept version next, the TUI's timer or the next
command, shows it. A look that fails keeps what an earlier one found, and still
counts as the day's.

It is all kept under the XDG state directory, in a folder for each install: what
one can get (the tap's formula) says nothing about another (PyPI). It holds no
choice, and a file that is missing, damaged or can't be written only means that
nothing is said."""

from __future__ import annotations

import hashlib
import os
import secrets
import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path

from corral import __version__, selfupgrade
from corral.crew import CrewError, lock, state_home
from corral.selfupgrade import NEUTRAL, Install

EVERY_S = 24 * 3600
GIVE_UP_S = 60  # a look that hangs ends then


def _folder(install: Install) -> Path:
    """Where `install`'s files are. Its command names it: an upgrade keeps that
    path. CrewError when there is no state directory."""
    name = hashlib.sha256(f"{install.via} {shlex.join(install.ask)}".encode()).hexdigest()[:16]
    return state_home().absolute() / "corral" / "releases" / name


def _read(install: Install, name: str) -> str:
    try:
        return (_folder(install) / name).read_text(encoding="utf-8").strip()
    except (CrewError, OSError, ValueError):
        return ""


def _write(install: Install, name: str, text: str) -> bool:
    """Replace a file whole; whether that worked."""
    try:
        path = _folder(install) / name
        tmp = path.with_name(f"{name}.{secrets.token_hex(4)}.tmp")
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            tmp.write_text(f"{text}\n", encoding="utf-8")
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)
    except (CrewError, OSError):
        return False
    return True


# --- once a day -------------------------------------------------------------------

LOOKED, SAID = "looked", "said"  # when corral last looked, and last said it


def _due(install: Install, what: str) -> bool:
    try:
        last = float(_read(install, what))
    except ValueError:
        return True
    return not 0 <= time.time() - last < EVERY_S


def _claim(install: Install, what: str) -> bool:
    """Take the day's turn at `what`; False when it is taken, or can't be noted:
    it would then come back at every command. Never waits for another corral."""
    if not _due(install, what):
        return False
    try:
        with lock(_folder(install) / "lock", 0, "what it found"):
            return _due(install, what) and _write(install, what, str(time.time()))
    except (CrewError, OSError):
        return False


def may_say(install: Install) -> bool:
    """Whether the command line may say it now; then it has had its turn."""
    return _claim(install, SAID)


# --- what was found ---------------------------------------------------------------


def news(install: Install) -> str | None:
    """The newer release an earlier look found for `install`, if there is one."""
    found = _read(install, "latest")
    if install.via is None or len(found) > 50 or not selfupgrade.is_final(found):
        return None  # the length: Python won't read a number of any size
    return found if selfupgrade.is_newer(found, __version__) else None


def keep(install: Install, latest: str | None) -> None:
    """Keep what `corral upgrade` or the upgrades screen found, which is as good
    as the day's look; None, when they couldn't tell, changes nothing."""
    if install.via is not None and latest and _write(install, "latest", latest):
        _write(install, LOOKED, str(time.time()))


# --- the look ---------------------------------------------------------------------


def look_if_due(install: Install) -> subprocess.Popen[bytes] | None:
    """Start the day's look, if there is one to make, without waiting for it."""
    if install.via is None or not _claim(install, LOOKED):
        return None
    return start_look()


def start_look() -> subprocess.Popen[bytes] | None:
    """Run `main` in a process of its own. It outlives this one, says nothing,
    and imports nothing from the user's folder."""
    env = {**os.environ, "PWD": NEUTRAL}
    if env.get("XDG_STATE_HOME"):  # a relative one is relative to the user's folder
        env["XDG_STATE_HOME"] = str(state_home().absolute())
    try:
        return subprocess.Popen(
            [sys.executable, "-P", "-c", "from corral import notice; notice.main()"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            cwd=NEUTRAL,
            env=env,
            start_new_session=True,
        )
    except (OSError, ValueError):
        return None


def main() -> None:
    """The process `start_look` starts: the alarm ends it, whatever hangs."""
    signal.alarm(GIVE_UP_S)
    look()


def look() -> None:
    """Look for a newer release, for the install this runs from, and keep it."""
    install = selfupgrade.detect()
    if install.via is None:
        return
    try:
        found = selfupgrade.latest(install)
    except selfupgrade.LookupFailed:
        return
    _write(install, "latest", found)
