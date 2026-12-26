"""corral's own releases (DEC-43), for catkit-py, which finds out how corral was
installed, looks for new versions and upgrades it: what corral is called, where
it keeps what a look found, and what counts as success.

An upgrade may delete the files of the corral that runs it, catkit-py's too. So
whatever is used from then on is imported before, by the modules that use it."""

from __future__ import annotations

from dataclasses import dataclass

from catkit_py import selfupgrade
from catkit_py.notice import Notices
from catkit_py.selfupgrade import Install, Tool, UpgradeResult

from corral import __version__
from corral.crew import CrewError, state_home

TOOL = Tool(
    command="corral",
    package="corral-herdr",  # DEC-3
    formula="chocs-cat/tap/corral-herdr",
    module="corral",
    version=__version__,
)
KEG = TOOL.formula.rsplit("/", 1)[-1]  # the folder in Homebrew's Cellar


@dataclass(frozen=True)
class Upgraded:
    """What starting the new corral takes, once an upgrade has replaced this one."""

    install: Install
    version: str | None  # the one installed now


def detect() -> Install:
    """How the corral that is running was installed."""
    return selfupgrade.detect(TOOL)


def notices() -> Notices:
    """The news of corral's releases, kept in its state folder. Without a usable
    one, there is never any."""
    try:
        # A relative $XDG_STATE_HOME is relative to the user's folder, where the
        # process that looks doesn't run.
        state = state_home().absolute() / "corral"
    except (CrewError, OSError):
        state = None
    return Notices(TOOL, state)


def ok(result: UpgradeResult) -> bool:
    """Whether an upgrade, or a dry run, came to what was asked."""
    return result.action in ("upgraded", "current", "planned")


def older_copy(result: UpgradeResult) -> str:
    """What to say instead of "the latest" when nothing newer is out than the
    installed corral, but this is another one, as when it was upgraded under a TUI
    left open (DEC-43); "" when this is the installed one, or one can be got."""
    if result.action != "current" or result.before == __version__:
        return ""
    return f"this is an older copy of corral, {__version__}: {result.before} is installed"
