"""An orchestrator's long goal, handed over in a file (DEC-50).

An agent CLI takes a long or multi-line text for a paste and doesn't run a
command inside it, so the orchestrator command is sent on one short line that
says where the goal is. The files are in corral's XDG state directory, readable
only by the user. The orchestrator skill deletes its own at the end of its run;
`store` clears out the ones left behind.
"""

from __future__ import annotations

import os
import tempfile
import time
from contextlib import suppress
from pathlib import Path

from corral.crew import CrewError, state_home

# Claude Code collapses a paste of more than 800 characters or three lines
# (https://code.claude.com/docs/en/terminal-config#paste-large-content).
MAX_LINE = 500
KEEP_S = 30 * 24 * 3600  # longer than any run; then a file was left behind
WORDS = ("unattended", "keep", "close")  # what the skill takes before a goal
POINTER = "Read the goal from this file: "  # the orchestrator skill looks for it


class GoalError(Exception):
    """The goal can't be written to a file."""


def fits(line: str) -> bool:
    """Whether an agent CLI takes `line` as typed: short, with no line break."""
    return len(line) <= MAX_LINE and line.splitlines() in ([], [line])


def pointer(goal: str, path: Path) -> str:
    """What follows the orchestrator command in place of `goal`: the words it
    starts with, each at most once, then where the rest is. The file has them
    too: only the skill can tell `close` from the start of "close old issues"."""
    words: list[str] = []
    for word in goal.split():
        if word not in WORDS or word in words:
            break
        words.append(word)
    return " ".join([*words, f"{POINTER}{path}"])


def store(goal: str) -> Path:
    """Write `goal` to a new file only the user can read, and delete those
    older than KEEP_S."""
    try:
        folder = state_home().absolute() / "corral" / "goals"
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        _clear_old(folder)
        # mkstemp: a name of its own, and mode 0600 from the start.
        fd, name = tempfile.mkstemp(prefix=time.strftime("%Y-%m-%d-"), suffix=".md", dir=folder)
        # Bytes in an argument that aren't UTF-8 are written as they came.
        with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape") as f:
            f.write(goal + "\n")
    except (OSError, ValueError, CrewError) as e:
        raise GoalError(f"can't write the goal to a file: {e}") from e
    return Path(name)


def _clear_old(folder: Path) -> None:
    oldest = time.time() - KEEP_S
    for path in folder.glob("*.md"):
        with suppress(OSError):  # one that can't go now is tried again next time
            if path.lstat().st_mtime < oldest:
                path.unlink()
