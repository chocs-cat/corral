"""The upgrades screen (`U` in the project list): the installed and latest
versions of corral (corral.releases), Claude Code, Codex and Antigravity CLI
(corral.harnesses), and upgrading them. The harnesses' commands can be set in
the settings screen's Harnesses tab. When herdr's integration for a harness is
missing or out of date it says so, and installs it on a yes (DEC-55).

After its own upgrade corral restarts (DEC-43): the app exits with what was
upgraded, and the CLI starts that. Its files may be gone by then, as Homebrew
deletes them, so from the installer on nothing may be imported for the first
time, `tempfile` included, and nothing else may be running: a thread could be in
the middle of a change, or import something itself."""

from __future__ import annotations

import asyncio
import contextlib
import shlex
import subprocess
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, cast

from catkit_py import selfupgrade
from catkit_py.selfupgrade import UpgradeResult
from catkit_py.tui import STYLES, KeyHints, status
from rich.text import Text
from textual import on, work
from textual.app import ComposeResult, SuspendNotSupported
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.content import Content
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, Footer, Label, Static

from corral import __version__, config, harnesses, ops, releases
from corral.config import Config
from corral.herdr import HerdrError, Integration
from corral.tui.dialogs import Confirm

if TYPE_CHECKING:
    from corral.tui.app import CorralApp

WAIT_POLL_S = 0.05
STILL_UPGRADING = "corral is still installing or upgrading something -- quit when it is done"
ONE_AT_A_TIME = "corral is still installing or upgrading something -- try again when it is done"


def harness_status(st: harnesses.HarnessStatus, checking: bool = False) -> Text:
    """The installed version, and the latest version out."""
    if not st.installed:
        return Text.assemble(status("warn", "not installed"), (f"  see {st.homepage}", "dim"))
    if checking:
        newest = ("checking for a newer version…", "dim")
    elif st.outdated:
        newest = (f"→ {st.latest} available", STYLES["warn"])
    elif st.outdated is False:
        newest = ("the latest", STYLES["ok"])
    else:
        newest = ("couldn't check for a newer version", "dim")
    return Text.assemble(status("ok", st.version or "unknown version"), " ", newest)


def corral_status(mine: UpgradeResult | None) -> Text:
    """The version of the corral that is running, the installed one when that is
    another, and the latest one its install can get; None while that is looked up."""
    here = __version__
    if mine and mine.before != __version__:
        here += f" running, {mine.before} installed"
    if mine is None:
        newest = ("checking for a newer version…", "dim")
    elif mine.action == "planned":
        newest = (f"→ {mine.latest} available", STYLES["warn"])
    elif releases.older_copy(mine):
        newest = ("this is an older copy: quit and start corral again", STYLES["warn"])
    elif mine.action == "current":
        newest = ("the latest", STYLES["ok"])
    elif mine.action == "unsupported":
        newest = (mine.error, STYLES["warn"])
    else:
        newest = (mine.error, STYLES["error"])
    return Text.assemble(status("ok", here), " ", newest)


class Standstill(ModalScreen[None]):
    """On top while corral upgrades itself, so that no key starts anything: what
    it waits for, then that it runs, then what the user should see first."""

    BINDINGS = [
        Binding("escape", "cancel", "Cancel"),
        Binding("enter", "restart", "Restart"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.waiting = True  # and can still be cancelled
        self.cancelled = False
        self.seen = asyncio.Event()

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label("Upgrading corral", classes="title")
            with VerticalScroll(classes="body"):
                yield Static(id="standstill-text", markup=False)
            yield KeyHints(("esc: cancel", "cancel"), classes="dim cancel")
            yield KeyHints(("enter: restart corral", "restart"), classes="restart")

    def on_mount(self) -> None:
        self.query_one(".restart").display = False

    def say(self, text: str) -> None:
        self.query_one("#standstill-text", Static).update(text)

    def cant_quit(self) -> str:
        """Why corral can't quit now, and what to do instead (DEC-46)."""
        if self.waiting:
            return "corral is about to upgrade itself -- press esc to cancel that first"
        if self.query_one(".restart").display:
            return "corral was upgraded -- press enter to restart it"
        return STILL_UPGRADING

    def wait_for(self, doing: list[str]) -> None:
        self.say(
            "It starts when corral is done with this:\n\n" + "\n".join(f"  {d}" for d in doing)
        )

    def start(self) -> None:
        self.waiting = False
        self.query_one(".cancel").display = False
        self.say("The upgrade is running. corral restarts when it is done.")

    async def show_first(self, text: str) -> None:
        """Return when the user has seen `text`."""
        self.say(text)
        self.query_one(".restart").display = True
        await self.seen.wait()

    def action_cancel(self) -> None:
        self.cancelled = self.waiting

    def action_restart(self) -> None:
        if self.query_one(".restart").display:
            self.seen.set()


def title_of(name: str) -> str:
    return next(h.title for h in harnesses.HARNESSES if h.name == name)


def failures(results: list[harnesses.UpgradeResult], mine: UpgradeResult | None) -> str:
    """What failed, with its name, for the user to read; "" when nothing did."""
    lines = [f"{title_of(r.name)} was not upgraded: {r.error}" for r in results if not r.ok]
    if mine and not releases.ok(mine):
        lines.append(f"corral was not upgraded: {mine.error}")
    return "\n".join(lines)


def run_unseen(install: releases.Install, planned: UpgradeResult) -> UpgradeResult:
    """Upgrade corral without a terminal to hand over. When that fails, the last
    lines the installer said go in the error."""
    try:
        said = tempfile.TemporaryFile()  # noqa: SIM115 (closed below)
    except OSError:  # a full disk, say: the upgrade says so itself
        return selfupgrade.run(releases.TOOL, install, planned, output=subprocess.DEVNULL)
    with said:
        done = selfupgrade.run(releases.TOOL, install, planned, output=said)
        if not releases.ok(done):
            said.seek(0)
            tail = said.read().decode("utf-8", "replace").strip().splitlines()[-3:]
            done.error = "\n".join([done.error, *tail])
    return done


class UpgradeScreen(Screen[None]):
    """Check for and install new versions of corral, Claude Code, Codex and Antigravity CLI."""

    BINDINGS = [
        Binding("escape", "close", "Back"),
        Binding("r", "check", "Check again"),
        Binding("a", "upgrade_all", "Upgrade all"),
    ]

    DEFAULT_CSS = """
    UpgradeScreen { layout: vertical; }
    UpgradeScreen #upgrades-body { height: 1fr; padding: 1 2; }
    UpgradeScreen .note { color: $text-muted; height: auto; margin-bottom: 1; }
    UpgradeScreen .note.harnesses { margin-top: 2; margin-bottom: 0; }
    UpgradeScreen .section { margin-top: 1; text-style: bold; }
    UpgradeScreen .row { height: auto; }
    UpgradeScreen .row.hidden { display: none; }
    UpgradeScreen .row > Label.field { width: 12; }
    UpgradeScreen .row > Static { width: 1fr; height: auto; }
    UpgradeScreen .upgrade-row { margin-top: 1; height: auto; }
    UpgradeScreen .upgrade-row > Button { margin-right: 1; }
    UpgradeScreen .upgrade-row > Button.hidden { display: none; }
    UpgradeScreen #upgrade-buttons { height: auto; margin-top: 2; }
    UpgradeScreen #upgrade-buttons > Button { margin-right: 1; }
    """

    def __init__(self, cfg: Config) -> None:
        super().__init__()
        self.cfg = cfg
        self.info: dict[str, harnesses.HarnessStatus] = {}
        self.integrations: dict[str, Integration] = {}  # those to report, from herdr
        self.checked = False  # whether info has the latest versions
        self.install = releases.detect()
        self.mine: UpgradeResult | None = None  # corral's; None: not checked

    @property
    def corral(self) -> CorralApp:
        return cast("CorralApp", self.app)

    def compose(self) -> ComposeResult:
        yield Static("Upgrades", id="upgrades-title", classes="title-bar")
        with VerticalScroll(id="upgrades-body"):
            yield Static(
                "corral is upgraded the way it was installed, then restarts here. Your "
                "agents and workspaces go on: they are herdr's.",
                classes="note",
            )
            yield Static("corral", classes="section")
            with Horizontal(classes="row"):
                yield Label("Version", classes="field")
                yield Static(corral_status(None), id="u-corral-status")
            if self.install.via:
                with Horizontal(classes="row"):
                    yield Label("From", classes="field")
                    where = f"{self.install.via} · {config.tilde(Path(self.install.ask[0]))}"
                    yield Static(Text(where, style="dim"), id="u-corral-from")
                with Horizontal(classes="row"):
                    yield Label("Command", classes="field")
                    lines = [selfupgrade.by_hand(self.install, c) for c in self.install.commands]
                    yield Static(
                        Text("\n".join(lines), style=STYLES["muted"]), id="u-corral-command"
                    )
            with Horizontal(classes="upgrade-row"):
                yield Button("Upgrade corral", id="u-corral-upgrade", classes="hidden")
            yield Static(
                "The agent CLIs corral starts in agent tabs. Each is upgraded the way it "
                "was installed (Homebrew, npm, or its own update command) unless you set "
                "another command in Settings (press , in the project list) → Harnesses. "
                "Agents already running keep their version until restarted.",
                classes="note harnesses",
            )
            for h in harnesses.HARNESSES:
                yield Static(h.title, classes="section")
                with Horizontal(classes="row"):
                    yield Label("Version", classes="field")
                    yield Static("checking…", id=f"u-{h.name}-status")
                with Horizontal(classes="row"):
                    yield Label("From", classes="field")
                    yield Static(id=f"u-{h.name}-from")
                with Horizontal(classes="row"):
                    yield Label("Command", classes="field")
                    yield Static(id=f"u-{h.name}-command")
                with Horizontal(classes="row hidden", id=f"u-{h.name}-herdr"):
                    yield Label("In herdr", classes="field")
                    yield Static(id=f"u-{h.name}-integration")
                with Horizontal(classes="upgrade-row"):
                    yield Button(
                        "Upgrade",
                        id=f"u-{h.name}-upgrade",
                        name=h.name,
                        classes="harness-upgrade hidden",
                    )
                    yield Button(
                        "Install herdr's integration",
                        id=f"u-{h.name}-integrate",
                        name=h.name,
                        classes="harness-integrate hidden",
                    )
            with Horizontal(id="upgrade-buttons"):
                yield Button("Upgrade all", variant="primary", id="upgrade-all")
                yield Button("Check again", id="upgrade-check")
                yield Button("Back", id="upgrade-close")
        yield Footer()

    def on_mount(self) -> None:
        self.action_check()

    # checking

    def action_check(self) -> None:
        self.checked = False
        self.mine = None
        self.check()
        self.check_corral()
        self.check_integrations()

    @work(exclusive=True, group="upgrades-check-corral")
    async def check_corral(self) -> None:
        self.query_one("#u-corral-status", Static).update(corral_status(None))
        self.query_one("#u-corral-upgrade", Button).add_class("hidden")
        await self.plan_corral()

    async def plan_corral(self) -> UpgradeResult:
        """Look for the newest corral, whatever the setting, and show and keep
        what that finds (DEC-43)."""
        mine = await asyncio.to_thread(selfupgrade.plan, releases.TOOL, self.install)
        self.mine = mine
        releases.notices().keep(self.install, mine.latest)
        self.corral.show_release()
        self.query_one("#u-corral-status", Static).update(corral_status(mine))
        button = self.query_one("#u-corral-upgrade", Button)
        button.set_class(mine.action != "planned", "hidden")
        button.label = Content(f"Upgrade corral to {mine.latest}")
        return mine

    @work(exclusive=True, group="upgrades-check-herdr")
    async def check_integrations(self) -> None:
        """Show the integrations that are missing or out of date, if any."""
        found = await asyncio.to_thread(ops.integrations, self.corral.herdr)
        self.integrations = {n: i for n, i in found.items() if i.state != "current"}
        for h in harnesses.HARNESSES:
            i = self.integrations.get(h.name)
            self.query_one(f"#u-{h.name}-herdr").set_class(i is None, "hidden")
            button = self.query_one(f"#u-{h.name}-integrate", Button)
            button.set_class(i is None, "hidden")
            if i is None:
                continue
            outdated = i.state == "outdated"
            state = f"integration outdated ({i.versions})" if outdated else "no integration"
            cant = "may not" if outdated else "can't"
            self.query_one(f"#u-{h.name}-integration", Static).update(
                Text.assemble(
                    status("warn", state),
                    (f"  herdr {cant} resume its conversations after a restart", "dim"),
                )
            )
            button.label = f"{'Update' if outdated else 'Install'} herdr's integration"

    @work(exclusive=True, group="upgrades-check")
    async def check(self) -> None:
        """Each harness's version and install, then the latest version out
        (asking takes a moment, so off the UI thread)."""
        for checking in (True, False):
            for h in harnesses.HARNESSES:
                st = await asyncio.to_thread(
                    harnesses.status_of,
                    h.name,
                    self.cfg.harnesses.get(h.name),
                    check_latest=not checking,
                )
                self.info[h.name] = st
                self.show(st, checking)
        self.checked = True
        for h in harnesses.HARNESSES:
            self.show(self.info[h.name])

    def show(self, st: harnesses.HarnessStatus, checking: bool = False) -> None:
        name = st.name
        self.query_one(f"#u-{name}-status", Static).update(harness_status(st, checking))
        where = f"{st.via} · {config.tilde(Path(st.path))}" if st.path else ""
        self.query_one(f"#u-{name}-from", Static).update(Text(where, style="dim"))
        command = shlex.join(st.command) if st.command else ""
        self.query_one(f"#u-{name}-command", Static).update(
            Text.assemble(
                (command, STYLES["muted"]), ("  (yours, from Settings)" if st.custom else "", "dim")
            )
        )
        button = self.query_one(f"#u-{name}-upgrade", Button)
        button.set_class(not self.checked or not st.upgradable, "hidden")
        button.label = Content(
            f"Upgrade {st.title} to {st.latest}"
            if st.outdated and not st.custom
            else f"Upgrade {st.title}"
        )

    # upgrading

    @on(Button.Pressed, ".harness-upgrade")
    def upgrade_one(self, event: Button.Pressed) -> None:
        self.upgrade([event.button.name or ""])

    @on(Button.Pressed, "#u-corral-upgrade")
    def upgrade_corral(self) -> None:
        self.upgrade([], corral=True)

    @on(Button.Pressed, "#upgrade-all")
    def action_upgrade_all(self) -> None:
        # the first check's first pass, and corral's
        if len(self.info) < len(harnesses.HARNESSES) or self.mine is None:
            self.notify("still checking what is installed -- try again in a moment")
            return
        names = [name for name, st in self.info.items() if st.installed]
        if not names and not self.install.via:
            self.notify(
                "nothing to upgrade: none of Claude Code, Codex or Antigravity CLI is installed, "
                "and corral can't upgrade itself here"
            )
            return
        self.upgrade(names, corral=self.install.via is not None)

    @work(exclusive=True, group="upgrades-run")
    async def upgrade(self, names: list[str], corral: bool = False) -> None:
        """Upgrade the named harnesses, then corral if asked; what is already on
        the latest version is left alone."""
        if self.corral.still_installing():
            return
        plans = [
            await asyncio.to_thread(harnesses.upgrade, n, self.cfg.harnesses.get(n), dry_run=True)
            for n in names
        ]
        planned = [p for p in plans if p.action == "planned"]
        self.report([p for p in plans if p.action != "planned"])
        mine = await self.plan_corral() if corral else None
        if mine and mine.action != "planned":
            self.report_corral(mine)
            mine = None
        if not planned and not mine:
            return
        lines = []
        for p in planned:
            lines.append(f"{title_of(p.name)} {p.before or '?'} → {p.latest or 'the latest'}")
            lines.append(f"    {shlex.join(p.command or [])}")
        titles = [title_of(p.name) for p in planned]
        if mine:
            titles.append("corral")
            running = "" if mine.before == __version__ else f" ({__version__} is running)"
            lines.append(f"corral {mine.before} → {mine.latest}{running}")
            lines += [f"    {selfupgrade.by_hand(self.install, c)}" for c in mine.commands]
        after = "restart as the new version" if mine else "come back here"
        if not await self.app.push_screen_wait(
            Confirm(
                f"Upgrade {', '.join(titles[:-1])}{' and ' if titles[1:] else ''}{titles[-1]}?",
                "corral will run\n\n" + "\n".join(lines) + f"\n\nin this terminal, then {after}.",
            )
        ):
            return
        if self.corral.still_installing():  # it began while this was asked
            return
        # The app's, as the outcome has to be said even if the screen closes.
        self.app.run_worker(self.carry_out([p.name for p in planned], mine), group="upgrades-run")

    async def carry_out(self, to_run: list[str], mine: UpgradeResult | None) -> None:
        """Run the confirmed upgrades and say what came of them."""
        if mine:
            results = await self.upgrade_and_restart(to_run, mine)
        else:
            results, _ = await self.run_upgrades(to_run)
        if results is None:  # cancelled, or restarting
            return
        self.report(results)
        if any(r.action == "upgraded" for r in results):
            # A new version may offer other models.
            # The app's settings may have been saved, so replaced, meanwhile.
            models = await asyncio.to_thread(config.builtin_models)
            self.cfg.builtin_models = self.corral.cfg.builtin_models = models
        if self in self.app.screen_stack:
            self.action_check()

    async def upgrade_and_restart(
        self, names: list[str], mine: UpgradeResult
    ) -> list[harnesses.UpgradeResult] | None:
        """Upgrade the harnesses, then corral, once the app is doing nothing else,
        and exit to restart as the new corral. When that one wasn't upgraded, say
        why and return the harnesses' results; None when there is nothing to say."""
        app, still = self.corral, Standstill()
        exiting = False
        app.stand_still()
        try:
            await app.push_screen(still)
            await app.caught_up()
            while doing := app.unfinished():
                still.wait_for(doing)
                await asyncio.sleep(WAIT_POLL_S)
                if still.cancelled:
                    return None
            still.start()
            results, done = await self.run_upgrades(names, mine, still)
            if done and done.action == "upgraded":
                exiting = True
                app.exit(releases.Upgraded(self.install, done.after))
                return None
        finally:
            if not exiting and app.is_running:
                app.go_on()
                still.dismiss()
        if done:
            self.report_corral(done)
        return results

    async def run_upgrades(
        self,
        names: list[str],
        mine: UpgradeResult | None = None,
        still: Standstill | None = None,
    ) -> tuple[list[harnesses.UpgradeResult], UpgradeResult | None]:
        """Hand the terminal to the upgrades (they may ask for a password or a
        confirmation); where the app can't suspend, run them in the background.
        corral's, planned as `mine`, comes last. What failed is shown before the
        restart takes the screen away.

        Ctrl-C at any of them also keeps corral's own from starting (DEC-43)."""
        done = None
        try:
            with self.app.suspend(), selfupgrade.ctrl_c_noted():
                results = []
                for name in names:
                    print(f"corral: upgrading {title_of(name)}\n", flush=True)
                    results.append(harnesses.upgrade(name, self.cfg.harnesses.get(name)))
                if mine:
                    print(f"corral: upgrading itself to {mine.latest}\n", flush=True)
                    done = selfupgrade.run(releases.TOOL, self.install, mine)
                if errors := failures(results, done):
                    restarts = done is not None and releases.ok(done)
                    what = "restart corral" if restarts else "go back to corral"
                    selfupgrade.forget_typing()
                    with contextlib.suppress(EOFError):
                        input(f"\n{errors}\nPress Enter to {what}. ")
                return results, done
        except SuspendNotSupported:

            def run() -> tuple[list[harnesses.UpgradeResult], UpgradeResult | None]:
                settings = self.cfg.harnesses
                results = [harnesses.upgrade(n, settings.get(n), capture=True) for n in names]
                return results, run_unseen(self.install, mine) if mine else None

            # One call for them all, so that corral can't quit between two.
            results, done = await self.corral.run_installer(run)
            if still and done and releases.ok(done) and (errors := failures(results, done)):
                await still.show_first(errors)
            return results, done

    def report_corral(self, r: UpgradeResult) -> None:
        if r.action == "current":
            latest = f"corral {r.after} is already the latest"
            self.notify(releases.older_copy(r) or latest, markup=False)
        else:
            self.notify(
                r.error,
                title="corral was not upgraded",
                severity="error",
                timeout=10,
                markup=False,
            )

    def report(self, results: list[harnesses.UpgradeResult]) -> None:
        for r in results:
            title = title_of(r.name)
            if r.action == "upgraded":
                self.notify(f"{title} upgraded: {r.before or '?'} → {r.after or '?'}", markup=False)
            elif r.action == "current":
                self.notify(f"{title} {r.after or ''} is already the latest", markup=False)
            else:
                self.notify(
                    r.error,
                    title=f"{title} was not upgraded",
                    severity="error",
                    timeout=10,
                    markup=False,
                )

    # herdr's integrations

    @on(Button.Pressed, ".harness-integrate")
    def integrate_pressed(self, event: Button.Pressed) -> None:
        self.integrate(event.button.name or "")

    @work(exclusive=True, group="upgrades-run")
    async def integrate(self, name: str) -> None:
        """Install or update herdr's integration for a harness, on a yes."""
        found = self.integrations.get(name)
        if found is None or self.corral.still_installing():
            return
        change = ops.integration_change(self.corral.herdr, name, found)
        verb = "Update" if found.state == "outdated" else "Install"
        if not await self.app.push_screen_wait(
            Confirm(
                f"{verb} herdr's integration for {title_of(name)}?",
                f"corral will run\n\n{change}\n\nherdr can then resume its conversations after "
                "a restart. Agents already running need it from their next start.",
            )
        ):
            return
        if self.corral.still_installing():  # it began while this was asked
            return
        # The app's, as the outcome has to be said even if the screen closes.
        self.app.run_worker(self.carry_out_integration(name), group="upgrades-run")

    async def carry_out_integration(self, name: str) -> None:
        herdr, title = self.corral.herdr, title_of(name)

        def run() -> str:
            try:
                (r,) = ops.install_integrations(herdr, [name], confirm=lambda: True)
            except HerdrError as e:
                return e.message
            return r.error

        if error := await self.corral.run_installer(run):
            self.notify(
                error,
                title=f"herdr's integration for {title} was not installed",
                severity="error",
                timeout=10,
                markup=False,
            )
        else:
            self.notify(f"herdr's integration for {title} is installed", markup=False)
        if self in self.app.screen_stack:
            self.check_integrations()

    # leaving

    @on(Button.Pressed, "#upgrade-check")
    def check_pressed(self) -> None:
        self.action_check()

    @on(Button.Pressed, "#upgrade-close")
    def action_close(self) -> None:
        self.dismiss(None)
