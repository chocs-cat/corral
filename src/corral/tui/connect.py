"""Connecting corral to herdr, or disconnecting it, from the TUI (DEC-42):
corral.ops makes the change in a thread, which waits there for the answer to a
dialog that shows it, so what is agreed to is what is done."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from concurrent.futures import Future

from textual.app import App

from corral import ops

Change = Callable[[ops.Confirm, ops.Report], ops.HerdrChange]


async def change_herdr(
    app: App, change: Change, ask: Callable[[list[str]], Awaitable[bool]]
) -> ops.HerdrChange:
    """Run `change`, which asks through `ask` with the lines that say what it
    would do, and notify what came of it, unless nothing did. An app that closes meanwhile has
    answered no: the thread would keep it from exiting."""
    loop = asyncio.get_running_loop()
    asked: asyncio.Future[None] = loop.create_future()
    answer: Future[bool] = Future()
    lines: list[tuple[str, bool]] = []

    def confirm() -> bool:
        try:
            loop.call_soon_threadsafe(lambda: asked.done() or asked.set_result(None))
        except RuntimeError:  # the app is gone
            return False
        return answer.result()

    def run() -> ops.HerdrChange:
        try:
            return change(confirm, lambda line, error=False: lines.append((line, error)))
        except Exception as e:  # shown, whatever it is: the app goes on
            return ops.HerdrChange("failed", error=str(e))

    work = asyncio.ensure_future(asyncio.to_thread(run))
    shown = 0
    try:
        await asyncio.wait({work, asked}, return_when=asyncio.FIRST_COMPLETED)
        if not work.done():
            shown = len(lines)
            answer.set_result(await ask([line for line, _ in lines]))
        res = await work
    finally:
        if not answer.done():
            answer.set_result(False)

    if res.action == "failed":
        app.notify(
            res.error, title="Couldn't change herdr", severity="error", timeout=12, markup=False
        )
    elif res.action in ("installed", "removed"):
        said = "Connected corral to herdr" if res.action == "installed" else "Disconnected herdr"
        if any(p.action == "updated" for p in res.parts):
            said = "Updated corral's layout in herdr's config"
        backup = f"; the old config is in {res.backup}" if res.backup else ""
        app.notify(f"{said}{backup}", timeout=10, markup=False)
        for line, error in lines[shown:]:
            if error:
                app.notify(line, severity="warning", markup=False)
    return res
