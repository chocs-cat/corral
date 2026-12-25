"""Waits shared by the TUI tests: on the app's state, not on the clock alone."""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Callable

from textual.app import ScreenStackError
from textual.worker import WorkerCancelled

from corral.tui.app import AgentPicker

# How long a wait may take. Only a failing test waits this long, so it allows
# for a very busy machine (#231).
LIMIT_S = 30.0


async def settle(pilot, app, seconds=0.0, timeout=LIMIT_S) -> None:
    """Let the app's workers finish.

    Waits for the app to go idle rather than for a fixed time unless
    `seconds` asks for one (#126): a fixed head start hides races between a
    worker and the screen it updates.

    A worker cancelled by a newer one in its exclusive group counts as settled
    (`wait_for_complete` raises WorkerCancelled for it, #26); a failed worker
    still raises. Loops because a worker can start another, and times out
    rather than hanging on a worker that waits on a dialog. The wait is
    shielded: `Worker.wait` awaits the worker's own task, so the timeout would
    otherwise cancel the worker and come back as a WorkerCancelled."""
    await pilot.pause(seconds or None)
    async with asyncio.timeout(timeout):
        while pending := [w for w in app.workers if not w.is_finished]:
            for w in pending:
                with contextlib.suppress(WorkerCancelled):
                    await asyncio.shield(w.wait())
            await pilot.pause()


def built(app) -> bool:
    try:
        return app.screen.is_mounted
    except ScreenStackError:  # the app has closed
        return True


async def wait_for(
    pilot, check: Callable[[], bool], timeout: float = LIMIT_S, step: float = 0.02
) -> None:
    """Pause until `check()` holds, for work the app finishes in its own time
    (a handler that awaits a remount) rather than in a worker.

    `check` may look inside the screen on top: it isn't called while that
    screen is still being built, as a new one is on top before it has its
    widgets and before its `on_mount` has run (#227, #245)."""
    deadline = time.monotonic() + timeout
    while True:
        late = time.monotonic() >= deadline  # read first: one last check at the deadline
        if built(pilot.app) and check():
            return
        if late:
            raise AssertionError(f"condition not met within {timeout} s")
        await pilot.pause(step)


# A key goes to what has the focus when it arrives, and the focus moves a moment
# after the key that moves it. So wait for the focus before the next key (#231).


async def focus_on(pilot, app, widget_id: str) -> None:
    await wait_for(pilot, lambda: app.focused is not None and app.focused.id == widget_id)


async def pick_agent(pilot, app, model: tuple = (), effort: tuple = ()) -> None:
    """Choose in the agent picker once it is open: in each of its lists, the
    entry these keys lead to, by default the one highlighted."""
    await wait_for(pilot, lambda: isinstance(app.screen, AgentPicker))
    await pilot.press(*model, "enter")
    await focus_on(pilot, app, "efforts")
    await pilot.press(*effort, "enter")


async def open_filter(pilot, app, text: str = "") -> None:
    await pilot.press("slash")
    await focus_on(pilot, app, "filter")
    await pilot.press(*text)
