"""corral command line.

    corral                      the TUI (on a terminal), else help
    corral --fresh [-y] [-n]    start over with one Control Center workspace
    corral up [DIR] ...         build / focus a project workspace
    corral tab SPEC... ...      open agent tab(s)
    corral name-orchestrator    make this session an orchestrator, and name its tab
    corral crew [goal|add|report|wait|finish|end]  an orchestrator's crew: show or
                                update it, or wait for one of its agents
    corral herdr [install|remove|print|sync]  crews in herdr's sidebar: what is
                                connected; connect; disconnect; the layout for
                                herdr's config; report them again
    corral stop TARGET... ...   stop agents
    corral close WS... ...      close whole workspaces
    corral reveal [TARGET]      open a folder in the file manager
    corral ls ...               projects, their workspaces and agents
    corral favorite [--remove] TARGET...   mark or unmark favorite projects
    corral models               the models and their effort levels
    corral tools [install]      the utility tab's programs; install yazi/lazygit
    corral harnesses [upgrade|integrate]  Claude Code, Codex and Antigravity CLI: versions; upgrade
                                them; install herdr's integration for them
    corral plugin [install]     corral's agent plugin in Claude Code, Codex and Antigravity CLI
    corral upgrade              upgrade corral itself, the way it was installed
    corral config path|init|show    the config file: where it is, a new one, the settings
    corral config get KEY | set KEY VALUE   one setting: read it, change it

Every command takes --json: the result goes to stdout as JSON and progress
lines to stderr, for agents and scripts.

Exit codes: 0 ok, 1 some target failed, 2 usage/config error, 3 herdr
unavailable.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import shlex
import shutil
import sys
from collections.abc import Callable
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any, TextIO

from catkit_py import selfupgrade

from corral import (
    __version__,
    config,
    harnesses,
    labels,
    ops,
    plugin,
    projects,
    releases,
    sidebar,
    tools,
)
from corral.config import Config, ConfigError
from corral.crew import CrewError
from corral.herdr import Herdr, HerdrError, Integration
from corral.herdr_config import EditError

EXIT_OK, EXIT_FAILED, EXIT_USAGE, EXIT_HERDR = 0, 1, 2, 3


class Ctx:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.json = bool(getattr(args, "json", False))
        load = getattr(args, "load", config.load)
        self.cfg: Config = load(
            config.config_file(getattr(args, "config", None)),
            root=getattr(args, "root", None),
        )
        self.herdr = Herdr()
        self.argv: list[str] = []  # as typed, for the TUI's restart
        self.asked = False  # corral asked something unprompted: once a command at most

    def report(self, line: str, error: bool = False) -> None:
        # In --json mode stdout is reserved for the result.
        stream = sys.stderr if (error or self.json) else sys.stdout
        print(line, file=stream, flush=True)

    def emit(self, result) -> None:
        if self.json:
            print(json.dumps(_plain(result), indent=2, ensure_ascii=False))

    def need_herdr(self) -> None:
        if not self.herdr.available():
            raise self.herdr.unreachable()


def _plain(obj):
    if is_dataclass(obj):
        return {k: _plain(v) for k, v in asdict(obj).items()}
    if isinstance(obj, list | tuple):
        return [_plain(v) for v in obj]
    if isinstance(obj, dict):
        return {k: _plain(v) for k, v in obj.items()}
    if isinstance(obj, Path):
        return str(obj)
    return obj


# --- commands ---------------------------------------------------------------


def cmd_up(ctx: Ctx) -> int:
    a = ctx.args
    if a.prompt is not None and a.no_agent:
        raise ConfigError("--prompt needs an agent tab to prompt; drop --no-agent")
    ops.check_prompt(a.prompt)  # a usage error even with herdr down
    if a.no_agent and (a.issue or a.pr):
        raise ConfigError("--issue and --pr need an agent tab; drop --no-agent")
    issue, pr = ops.parse_number(a.issue, "--issue"), ops.parse_number(a.pr, "--pr")
    ctx.need_herdr()
    res = ops.up(
        ctx.herdr,
        ctx.cfg,
        Path(a.dir or "."),
        label=a.label,
        agents=a.agent or None,
        no_agent=a.no_agent,
        dry_run=a.dry_run,
        new=a.new,
        focus=not a.no_focus,
        timeout_ms=a.timeout,
        prompt=a.prompt,
        issue=issue,
        pr=pr,
        report=ctx.report,
    )
    ctx.emit(res)
    return EXIT_OK if res.ok else EXIT_FAILED


def cmd_tab(ctx: Ctx) -> int:
    a = ctx.args
    ops.check_prompt(a.prompt)
    issue, pr = ops.parse_number(a.issue, "--issue"), ops.parse_number(a.pr, "--pr")
    ctx.need_herdr()
    res = ops.tab(
        ctx.herdr,
        ctx.cfg,
        a.spec,
        ws=a.workspace,
        cwd=a.cwd,
        new=a.new,
        focus=not a.no_focus,
        timeout_ms=a.timeout,
        prompt=a.prompt,
        issue=issue,
        pr=pr,
        report=ctx.report,
    )
    ctx.emit(res)
    return EXIT_FAILED if any(r.failed for r in res) else EXIT_OK


def cmd_name_orchestrator(ctx: Ctx) -> int:
    if ctx.cfg.orchestrator_tab:  # else there is nothing to do in herdr
        ctx.need_herdr()
    res = ops.name_orchestrator(ctx.herdr, ctx.cfg, report=ctx.report)
    ctx.emit(res)
    return EXIT_FAILED if res.action == "failed" else EXIT_OK


def _crew_lines(c: ops.CrewView) -> list[str]:
    if o := c.orchestrator:
        head = f"{o.label or o.pane} · {o.workspace_label} ({o.pane}, {o.status})"
    else:
        head = "no orchestrator"
    lines = [head + (" · ended" if c.ended else "") + (" · yours" if c.mine else "")]
    if c.goal:
        lines.append(f"  {c.goal}")
    for w in c.workers:
        refs = [f"#{w.issue}" if w.issue else "", f"PR #{w.pr}" if w.pr else ""]
        state = "finished" + ("" if w.open else ", closed") if w.finished else w.status
        parts = [w.label or w.agent, w.workspace_label, *refs, state]
        lines.append(f"  └ {' · '.join(p for p in parts if p)} ({w.pane})")
        if w.question:
            lines.append(f"      needs you: {w.question}")
    return lines


def cmd_crew(ctx: Ctx) -> int:
    ctx.need_herdr()
    try:
        found, error = ops.crews(ctx.herdr, ctx.cfg), ""
    except CrewError as e:
        found, error = [], str(e)
        ctx.report(f"FAILED — {e}", error=True)
    ctx.emit({"crews": found, "error": error})
    if not ctx.json:
        for c in found:
            print("\n".join(_crew_lines(c)))
        if not found and not error:
            print("no crews")
    return EXIT_FAILED if error else EXIT_OK


def _crew_change(ctx: Ctx, change: Callable[..., ops.CrewResult], *args, **kw) -> int:
    ops.need_pane()  # a usage error even with herdr down
    ctx.need_herdr()
    res = change(ctx.herdr, ctx.cfg, *args, **kw, report=ctx.report)
    ctx.emit(res)
    return EXIT_OK if res.ok else EXIT_FAILED


def cmd_crew_goal(ctx: Ctx) -> int:
    return _crew_change(ctx, ops.crew_goal, ctx.args.text)


def cmd_crew_add(ctx: Ctx) -> int:
    return _crew_change(ctx, ops.crew_add, ctx.args.pane)


def cmd_crew_report(ctx: Ctx) -> int:
    a = ctx.args
    return _crew_change(ctx, ops.crew_report, a.pane, issue=a.issue, pr=a.pr, needs_you=a.needs_you)


def cmd_crew_finish(ctx: Ctx) -> int:
    return _crew_change(ctx, ops.crew_finish, ctx.args.pane, close=ctx.args.close)


def cmd_crew_wait(ctx: Ctx) -> int:
    a = ctx.args
    if a.idle is None:
        raise ConfigError(
            "crew wait needs --idle MS, how long the agent may sit without a DONE: or BLOCKED: "
            "line before it counts as stopped: only you know how long this task goes quiet, such "
            "as while it waits on CI"
        )
    if a.idle <= 0 or a.timeout <= 0:
        raise ConfigError("--idle and --timeout take a number of milliseconds above 0")
    if a.idle >= a.timeout:
        raise ConfigError(
            f"--idle {a.idle} is never reached within --timeout {a.timeout}: give it longer"
        )
    ops.need_pane()
    ctx.need_herdr()
    res = ops.crew_wait(
        ctx.herdr, ctx.cfg, a.pane, idle_ms=a.idle, timeout_ms=a.timeout, report=ctx.report
    )
    ctx.emit(res)
    if not ctx.json and (text := res.line or res.tail):
        print(text)
    return EXIT_OK if res.ok else EXIT_FAILED


def cmd_crew_end(ctx: Ctx) -> int:
    return _crew_change(ctx, ops.crew_end)


def cmd_herdr(ctx: Ctx) -> int:
    # No need_herdr: it says what is there, whether or not a server runs.
    res = ops.herdr_status(ctx.herdr)
    ctx.emit(res)
    if ctx.json:
        return EXIT_OK
    print("\n".join(ops.herdr_summary(res)))
    return EXIT_OK


def cmd_herdr_print(ctx: Ctx) -> int:
    parts = sidebar.layout()
    ctx.emit({"parts": [{"name": p.name, "toml": p.toml} for p in parts]})
    if not ctx.json:
        print("# corral's parts of herdr's config: crews in the agents and spaces lists, and")
        print("# their total in the tab bar. If your file has a [ui] table already, don't paste")
        print("# the one below: add its tab_bar_right to yours, or only the entry if you have")
        print("# that list too. herdr ignores a whole file that has two [ui] tables.")
        print("\n".join(p.toml for p in parts), end="")
    return EXIT_OK


def _ask(question: str) -> bool:
    print(f"{question} [y/N] ", end="", file=sys.stderr, flush=True)
    return sys.stdin.readline().strip().lower() in ("y", "yes")


def _answer_unprompted(prompt: str) -> str:
    """The answer, in lower case, to a question the user's command didn't ask
    for. What was typed before it showed can't be meant for it, so that is
    dropped first."""
    selfupgrade.forget_typing()
    print(prompt, end="", file=sys.stderr, flush=True)
    return sys.stdin.readline().strip().lower()


def _yes_or_ask(ctx: Ctx, question: str) -> Callable[[], bool] | None:
    """How a command with --yes gets its yes; None when it can't ask."""
    if ctx.args.yes:
        return lambda: True
    # The change is shown on stdout, so that has to be a terminal too.
    return (lambda: _ask(question)) if _on_terminal() and not ctx.json else None


def _herdr_change(
    ctx: Ctx, question: str, change: Callable[..., ops.HerdrChange], *args, **kw
) -> int:
    a = ctx.args
    confirm = _yes_or_ask(ctx, question)
    code = EXIT_FAILED
    try:
        res = change(ctx.herdr, *args, **kw, confirm=confirm, dry_run=a.dry_run, report=ctx.report)
        code = EXIT_OK if res.ok else EXIT_FAILED
    except (CrewError, ConfigError, EditError, HerdrError) as e:
        if isinstance(e, HerdrError) and e.code == "herdr_missing":
            code = EXIT_HERDR
        res = ops.HerdrChange("failed", error=str(e))
        ctx.report(f"FAILED, nothing changed: {e}", error=True)
    ctx.emit(res)
    return code


def cmd_herdr_install(ctx: Ctx) -> int:
    return _herdr_change(
        ctx,
        "Connect corral to herdr this way?",
        ops.herdr_install,
        _config_file(ctx),
        plugin_only=ctx.args.plugin_only,
    )


def cmd_herdr_remove(ctx: Ctx) -> int:
    return _herdr_change(ctx, "Disconnect corral from herdr this way?", ops.herdr_remove)


def cmd_herdr_sync(ctx: Ctx) -> int:
    # herdr names itself to the plugin's hooks, whose PATH may not have it.
    ctx.herdr.binary = os.environ.get("HERDR_BIN_PATH") or ctx.herdr.binary
    code = EXIT_OK
    try:
        res = ops.herdr_sync(ctx.herdr, _config_file(ctx))
    except (CrewError, HerdrError) as e:
        res = ops.SyncResult("failed", error=str(e))
        code = EXIT_HERDR if isinstance(e, HerdrError) else EXIT_FAILED
    ctx.emit(res)
    if res.error:
        ctx.report(f"FAILED — {res.error}", error=True)
    elif res.action == "not-connected":
        ctx.report("corral's herdr plugin isn't linked or enabled; nothing reported to herdr")
    elif res.action == "waiting":
        ctx.report("another sync is about to do this")
    else:
        order = f", list order {res.view}" if res.view else ""
        ctx.report(f"synced; {len(res.changed)} changed{order}")
    return code


def cmd_stop(ctx: Ctx) -> int:
    a = ctx.args
    ctx.need_herdr()
    res = ops.stop(
        ctx.herdr,
        ctx.cfg,
        a.target,
        ws=a.workspace,
        all_=a.all,
        only_mine=a.only_mine,
        dry_run=a.dry_run,
        report=ctx.report,
    )
    ctx.emit(res)
    return EXIT_OK if all(r.ok for r in res) else EXIT_FAILED


def cmd_close(ctx: Ctx) -> int:
    a = ctx.args
    ctx.need_herdr()
    res = ops.close(
        ctx.herdr,
        a.workspace,
        include_self=a.include_self,
        only_mine=a.only_mine,
        dry_run=a.dry_run,
        report=ctx.report,
    )
    ctx.emit(res)
    return EXIT_OK if all(r.ok for r in res) else EXIT_FAILED


def cmd_reveal(ctx: Ctx) -> int:
    a = ctx.args
    # No need_herdr: reveal works without herdr, skipping the workspace lookups (DEC-25).
    res = ops.reveal(ctx.herdr, ctx.cfg, a.target, dry_run=a.dry_run, report=ctx.report)
    ctx.emit(res)
    return EXIT_FAILED if res.action == "failed" else EXIT_OK


def cmd_ls(ctx: Ctx) -> int:
    a = ctx.args
    cfg = ctx.cfg
    tree = projects.scan(cfg)
    try:
        snap = ctx.herdr.snapshot()
        herdr_ok = True
    except HerdrError:
        snap, herdr_ok = None, False

    paired = projects.match_workspaces(tree, snap) if snap else {}
    matched = {w.id for w in paired.values()}
    favorites = set(ops.favorite_projects(cfg, tree))  # DEC-32
    rows: list[dict[str, Any]] = []
    for rel, p in projects.visible(tree, {*paired, *favorites}).nodes.items():
        ws = paired.get(rel)
        if (a.open and not ws) or (a.favorites and rel not in favorites):
            continue
        entry = {
            "project": rel,
            "path": str(p.path),
            "depth": p.depth,
            "is_repo": p.is_repo,
            "branch": p.branch,
            "favorite": rel in favorites,
            "workspace": None,
        }
        if ws and snap:
            entry["workspace"] = {
                "id": ws.id,
                "label": ws.label,
                "status": ws.agent_status,
                "tabs": ws.tab_count,
                "agents": [asdict(t) for t in projects.agent_tabs(snap, ws.id, cfg)],
            }
        rows.append(entry)
    others = (
        [
            {
                "id": w.id,
                "label": w.label,
                "status": w.agent_status,
                "tabs": w.tab_count,
                "agents": [asdict(t) for t in projects.agent_tabs(snap, w.id, cfg)],
            }
            for w in snap.workspaces
            if w.id not in matched
        ]
        if snap
        else []
    )

    if ctx.json:
        print(
            json.dumps(
                {
                    "root": str(cfg.root),
                    "herdr": herdr_ok,
                    "projects": rows,
                    "other_workspaces": others,
                },
                indent=2,
                ensure_ascii=False,
            )
        )
        return EXIT_OK

    if not herdr_ok:
        print("(herdr not reachable -- workspace columns empty)", file=sys.stderr)
    mark = " ★"  # a favorite (DEC-32)
    width = max(
        (
            len("  " * r["depth"] + r["project"].rsplit("/", 1)[-1] + mark * r["favorite"])
            for r in rows
        ),
        default=10,
    )
    for r in rows:
        name = "  " * r["depth"] + r["project"].rsplit("/", 1)[-1] + ("" if r["is_repo"] else "/")
        name += mark * r["favorite"]
        w = r["workspace"]
        ws = f"{w['id']:<5}" if w else "-    "
        agents = "  ".join(
            f"{labels.short(t['label'])}:{t['status']}" for t in (w["agents"] if w else [])
        )
        print(f"{name:<{width + 1}}  {ws}  {r['branch'][:20]:<20}  {agents}".rstrip())
    if others and not (a.open or a.favorites):
        print("\nother workspaces: " + ", ".join(f"{o['id']} '{o['label']}'" for o in others))
    return EXIT_OK


def cmd_favorite(ctx: Ctx) -> int:
    a = ctx.args
    # No need_herdr: favorites are config, not workspaces (DEC-32).
    path = config.config_file(a.config)
    res = ops.favorite(ctx.cfg, a.target, remove=a.remove, path=path, report=ctx.report)
    ctx.emit(res)
    return EXIT_OK if res.ok else EXIT_FAILED


def _load_models(path: Path | None = None, root: str | None = None) -> Config:
    """Refresh Antigravity's cached model list before loading config (DEC-21)."""
    config.refresh_agy_models()
    return config.load(path, root=root)


def cmd_models(ctx: Ctx) -> int:
    cfg = ctx.cfg
    if ctx.json:
        print(
            json.dumps(
                {
                    "models": [{**asdict(m), "efforts": cfg.efforts_of(m)} for m in cfg.models],
                    "hidden": [asdict(m) for m in cfg.known_models if m not in cfg.models],
                },
                indent=2,
            )
        )
        return EXIT_OK
    print(f"{'key':<10} {'tool':<8} {'display':<10} {'from':<16} efforts / args")
    for m in cfg.models:
        src = config.SOURCE_NAMES.get(m.source, m.source)
        print(f"{m.key:<10} {m.tool:<8} {m.display:<10} {src:<16} {'|'.join(cfg.efforts_of(m))}")
        print(f"{'':<47} {' '.join(m.args)}")
    if hidden := [m.key for m in cfg.known_models if m not in cfg.models]:
        print(f"\nhidden: {', '.join(hidden)}")
    return EXIT_OK


PANE_NAMES = {"top": "top", "bottom_left": "bottom-left", "bottom_right": "bottom-right"}


def cmd_tools(ctx: Ctx) -> int:
    # An alias or a function of the user's shell isn't a program to install.
    rows = [t for t in tools.status(ctx.cfg) if t.path or t.summary or not tools.ask_shell(t.name)]
    if ctx.json:
        print(json.dumps({"tools": _plain(rows)}, indent=2, ensure_ascii=False))
        return EXIT_OK
    for t in rows:
        print(f"{t.name} — {t.summary}: {t.detail}" if t.summary else t.name)
        facts = [f"installed: {config.tilde(Path(t.path))}" if t.path else "not installed"]
        if t.panes:
            facts.append(
                "runs in the " + ", ".join(PANE_NAMES.get(p, p) for p in t.panes) + " pane"
            )
        elif t.summary:
            facts.append("not used by the utility tab")
        if not t.installed and t.install:
            facts.append(f"install: corral tools install {t.name}  ({shlex.join(t.install)})")
        elif not t.installed and t.homepage:
            facts.append(f"see {t.homepage}")
        print("  " + " · ".join(facts))
    return EXIT_OK


def cmd_tools_install(ctx: Ctx) -> int:
    a = ctx.args
    names = a.name or [t.name for t in tools.missing(ctx.cfg)]
    if not names:
        ctx.report("nothing to install: the utility tab's programs are all installed")
    results = []
    for name in names:
        plan = tools.install(name, dry_run=True)
        if plan.action == "planned" and not a.dry_run:
            ctx.report(f"install {name}: {shlex.join(plan.command or [])}")
            res = tools.install(name, stdout=sys.stderr if ctx.json else None)
        else:
            res = plan
        results.append(res)
        if res.action == "installed":
            ctx.report(f"  installed {name} ({res.path})")
        elif res.action == "have":
            ctx.report(f"  have   {name} ({res.path})")
        elif res.action == "planned":
            ctx.report(f"  would run  {shlex.join(res.command or [])}")
        else:
            ctx.report(f"  FAILED {name} — {res.error}", error=True)
    ctx.emit(results)
    if any(r.action == "unknown" for r in results):
        return EXIT_USAGE
    return EXIT_OK if all(r.ok for r in results) else EXIT_FAILED


def cmd_harnesses(ctx: Ctx) -> int:
    rows = harnesses.status(ctx.cfg, check_latest=True)
    found = ops.integrations(ctx.herdr)
    if ctx.json:
        out = [
            {
                **_plain(h),
                "installed": h.installed,
                "outdated": h.outdated,
                "integration": found[h.name].state if h.name in found else None,
            }
            for h in rows
        ]
        print(json.dumps({"harnesses": out}, indent=2, ensure_ascii=False))
        return EXIT_OK
    wanting = [name for name, i in found.items() if i.state != "current"]
    for h in rows:
        print(f"{h.name} — {h.title}")
        if not h.installed:
            print(f"  not installed · see {h.homepage}")
            continue
        if h.outdated:
            newest = f"{h.latest} available"
        elif h.outdated is False:
            newest = "the latest"
        else:
            newest = "couldn't check for a newer version"
        print(f"  {h.version or 'unknown version'}, {newest}")
        print(f"  {config.tilde(Path(h.path or ''))} · {h.via}")
        how = "your command" if h.custom else "upgrade"
        print(f"  {how}: {shlex.join(h.command or [])}")
        if h.name in wanting:
            print(f"  herdr's integration: {integration_text(found[h.name])}")
    if not wanting:
        return EXIT_OK
    print(
        "\nWithout a current integration, herdr may not resume an agent's conversation after its "
        "server restarts."
    )
    if ctx.asked or not _may_offer(ctx):
        print("`corral harnesses integrate` installs or updates it.")
        return EXIT_OK
    results = ops.install_integrations(
        ctx.herdr,
        wanting,
        confirm=lambda: _answer_unprompted(f"{INTEGRATE_QUESTION} [y/N] ") in ("y", "yes"),
        report=ctx.report,
    )
    return EXIT_FAILED if any(r.action == "failed" for r in results) else EXIT_OK


INTEGRATE_QUESTION = "Have herdr do this?"


def integration_text(found: Integration) -> str:
    return f"outdated ({found.versions})" if found.state == "outdated" else "not installed"


def cmd_harnesses_integrate(ctx: Ctx) -> int:
    a = ctx.args
    results = ops.install_integrations(
        ctx.herdr,
        a.name,
        confirm=_yes_or_ask(ctx, INTEGRATE_QUESTION),
        dry_run=a.dry_run,
        report=ctx.report,
    )
    if not results:
        ctx.report("nothing to do: none of claude, codex or agy is installed")
    ctx.emit(results)
    if any(r.action == "unknown" for r in results):
        return EXIT_USAGE
    return EXIT_OK if all(r.ok for r in results) else EXIT_FAILED


def cmd_harnesses_upgrade(ctx: Ctx) -> int:
    a = ctx.args
    names = a.name or harnesses.installed(ctx.cfg)
    if not names:
        ctx.report("nothing to upgrade: none of claude, codex or agy is installed")
    results = []
    for name in names:
        settings = ctx.cfg.harnesses.get(name)
        plan = harnesses.upgrade(name, settings, dry_run=True)
        if plan.action == "planned" and not a.dry_run:
            ctx.report(f"upgrade {name}: {shlex.join(plan.command or [])}")
            res = harnesses.upgrade(name, settings, stdout=sys.stderr if ctx.json else None)
        else:
            res = plan
        results.append(res)
        if res.action == "upgraded":
            ctx.report(f"  upgraded {name}: {res.before or '?'} → {res.after or '?'}")
        elif res.action == "current":
            ctx.report(f"  current  {name} {res.after or '?'} is the latest")
        elif res.action == "planned":
            to = f" ({res.before or '?'} → {res.latest})" if res.latest else ""
            ctx.report(f"  would run  {shlex.join(res.command or [])}{to}")
        else:
            ctx.report(f"  FAILED {name} — {res.error}", error=True)
    ctx.emit(results)
    if any(r.action == "unknown" for r in results):
        return EXIT_USAGE
    return EXIT_OK if all(r.ok for r in results) else EXIT_FAILED


def _plugin_line(p: plugin.PluginStatus) -> str:
    if not p.installed:
        return "not installed"
    if p.error:
        return f"couldn't read its plugins: {p.error}"
    if not p.plugin_installed:
        if p.is_symlink and p.source:
            where = f" (dangling symlink to {p.source})"
        elif p.source:
            where = f" (marketplace added from {p.source})"
        else:
            where = ""
        return f"plugin not installed{where}"
    line = f"plugin {p.plugin_version or '?'}"
    if p.source:
        line += " from corral's folder" if p.ours else f" from {p.source}"
    if p.enabled is False:
        line += ", disabled"
    return line + (" · current" if p.current else f" · not corral {__version__}'s")


def cmd_plugin(ctx: Ctx) -> int:
    rows = plugin.status()
    if ctx.json:
        out = [p.as_json() for p in rows]
        result = {"version": __version__, "folder": str(plugin.folder()), "harnesses": out}
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return EXIT_OK
    for p in rows:
        print(f"{p.name} — {p.title}")
        print(f"  {_plugin_line(p)}")
    if any(p.ours for p in rows) and plugin.folder_missing():
        print(f"corral's folder, {config.tilde(plugin.folder())}, is missing.")
    if any(p.installed and not p.current for p in rows):
        print("`corral plugin install` installs or updates it.")
    return EXIT_OK


def cmd_plugin_install(ctx: Ctx) -> int:
    a = ctx.args
    for name in a.name or [h.name for h in plugin.HARNESSES]:
        if plugin.known(name):
            ctx.report(f"{name}: corral plugin {__version__}")
    results = plugin.install_all(a.name, dry_run=a.dry_run)
    for r in results:
        if r.action in ("installed", "updated"):
            ctx.report(f"  {r.action} {r.name}: {r.before or 'none'} → {r.after}")
        elif r.action == "current":
            ctx.report(f"  current  {r.name} {r.after} is corral's")
        elif r.action == "planned":
            ctx.report(f"  would bring {plugin.folder()} up to date")
            for argv in r.commands:
                ctx.report(f"  would run  {shlex.join(argv)}")
        elif r.action == "skipped":
            ctx.report(f"  skipped  {r.error}")
        else:
            ctx.report(f"  FAILED {r.name} — {r.error}", error=True)
        if r.note:
            ctx.report(f"  {r.note}")
    ctx.emit(results)
    if any(r.action == "unknown" for r in results):
        return EXIT_USAGE
    return EXIT_OK if all(r.ok for r in results) else EXIT_FAILED


def cmd_upgrade(ctx: Ctx) -> int:
    install = releases.detect()
    res = selfupgrade.plan(releases.TOOL, install)
    releases.notices().keep(install, res.latest)
    if res.action == "planned" and not ctx.args.dry_run:
        ctx.report(f"upgrade corral: {selfupgrade.by_hand(install)}")
        output = sys.stderr if ctx.json else None
        res = selfupgrade.run(releases.TOOL, install, res, output=output)
    if res.action == "upgraded":
        ctx.report(f"  upgraded corral: {res.before} → {res.after}")
    elif res.action == "current":
        latest = f"corral {res.after} is the latest"
        ctx.report(f"  current  {releases.older_copy(res) or latest}")
    elif res.action == "planned":
        for argv in res.commands:
            ctx.report(f"  would run  {selfupgrade.by_hand(install, argv)}")
        ctx.report(f"  corral {res.before} → {res.latest}")
    else:
        ctx.report(f"  FAILED {res.error}", error=True)
    ctx.emit(res)
    return EXIT_OK if releases.ok(res) else EXIT_FAILED


def cmd_config(ctx: Ctx) -> int:
    a = ctx.args
    path = config.config_file(a.config)
    if a.action == "path":
        print(path)
    elif a.action == "init":
        if path.exists() and not a.force:
            print(f"{path} already exists (--force to overwrite)", file=sys.stderr)
            return EXIT_FAILED
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(config.DEFAULT_TOML, encoding="utf-8")
        print(f"wrote {path}")
    else:  # show
        cfg = ctx.cfg
        shown = {
            "file": str(cfg.path) if cfg.path else None,
            "root": str(cfg.root),
            "scan_depth": cfg.scan_depth,
            "nested_folders": cfg.nested_folders,
            "prune": sorted(cfg.prune),
            "default_agents": list(cfg.default_agents),
            "orchestrator_tab": cfg.orchestrator_tab,
            "favorite_commands": list(cfg.favorite_commands),
            "refresh_seconds": cfg.refresh_seconds,
            "agent_timeout_ms": cfg.agent_timeout_ms,
            "shell_timeout_ms": cfg.shell_timeout_ms,
            "utility": asdict(cfg.utility),
            "control_center": cfg.control_center.data(),
            "harnesses": {k: asdict(v) for k, v in cfg.harnesses.items()},
            "models": [asdict(m) for m in cfg.models],
            "hide_models": sorted(cfg.hide_models),
            "favorites": list(cfg.favorites),
            "plugin": {"install": cfg.plugin_install},
            "herdr": {"offer": cfg.herdr_offer},
            "upgrade": {"check": cfg.upgrade_check},
            "tui": {"theme": cfg.tui_theme},
            "crew": config.crew_data(cfg),
        }
        print(json.dumps(shown, indent=2, ensure_ascii=False))
    return EXIT_OK


def _setting_text(value: object) -> str:
    return str(value).lower() if isinstance(value, bool) else str(value)


def _note_override(ctx: Ctx, res: ops.SettingResult) -> None:
    if res.override:
        print(
            f"corral: this run uses {res.override} (--root or $CORRAL_ROOT), "
            "which overrides the file's root",
            file=sys.stderr,
        )


def cmd_config_get(ctx: Ctx) -> int:
    a = ctx.args
    res = ops.get_setting(a.key, _config_file(ctx), config.root_override(a.root))
    if ctx.json:
        ctx.emit(res)
    else:
        print(_setting_text(res.value))
    _note_override(ctx, res)
    return EXIT_OK


def cmd_config_set(ctx: Ctx) -> int:
    a = ctx.args
    override = config.root_override(a.root)
    res = ops.set_setting(ctx.herdr, a.key, a.value, _config_file(ctx), override, report=ctx.report)
    before, now = (_setting_text(v) or '""' for v in (res.before, res.value))
    if res.action == "changed":
        ctx.report(f"{res.key}: {before} → {now}")
    else:
        ctx.report(f"{res.key}: already {now}")
    ctx.emit(res)
    _note_override(ctx, res)
    return EXIT_OK


def cmd_tui(ctx: Ctx) -> int:
    from corral.tui.app import run  # Textual loads only when needed

    override = getattr(ctx.args, "dir", None) or config.root_override(ctx.args.root)
    if override:
        ctx.cfg.root = config.expand_root(override)
        if not ctx.cfg.root.is_dir():
            raise ConfigError(f"root is not a directory: {ctx.cfg.root}")
    # A bad root from the config file opens the TUI's settings instead.
    path = config.config_file(ctx.args.config)
    command = _tui_command(ctx, override)
    # Noted now: it goes by files that an upgrade may move or delete.
    started = sidebar.own_command(sys.argv[0])
    upgraded = run(ctx.cfg, path, override, look=_may_offer(ctx), tui_command=command)
    return EXIT_OK if upgraded is None else _restart(ctx, started, upgraded)


def _restart(ctx: Ctx, started: list[str], upgraded: releases.Upgraded) -> int:
    """Become the corral that has just replaced this one, which `started` runs,
    with the same options, environment and folder (DEC-43). By that same command
    where it leads to the new one: the record of which corral keeps its plugins
    up to date knows it by it (DEC-33, DEC-42). This one's files may be gone, so
    nothing here may import anything."""
    # Ctrl-C while the new corral is asked its version mustn't leave a bare shell.
    with selfupgrade.ctrl_c_noted():
        command = selfupgrade.restart_command(upgraded.install, started, upgraded.version)
    sys.stdout.flush()
    sys.stderr.flush()
    selfupgrade.forget_typing()
    try:
        os.execv(command[0], [*command, *ctx.argv])
    except OSError as e:
        again = shlex.join(["corral", *ctx.argv])
        print(
            f"corral was upgraded, but couldn't restart ({command[0]}: {e.strerror}): "
            f"run `{again}` to start it",
            file=sys.stderr,
        )
    return EXIT_FAILED


def _is_terminal(stream: TextIO | None) -> bool:
    """Python sets a standard stream that was closed (`2>&-`) to None."""
    return stream is not None and stream.isatty()


def _on_terminal() -> bool:
    return _is_terminal(sys.stdin) and _is_terminal(sys.stdout)


def _may_offer(ctx: Ctx) -> bool:
    """Whether this run may offer the agent plugin (DEC-33) or to connect herdr
    (DEC-42), and keep either up to date, by itself: someone at a terminal sees
    what it says, stderr included, and can answer."""
    return _on_terminal() and _is_terminal(sys.stderr) and not ctx.json


PLUGIN_QUESTION = (
    "corral has an agent plugin for {names}: skills that teach agents corral's CLI, "
    "shipped with corral {version}.\nInstall it? [y]es, [n]ot now, [d]on't ask again: "
)


def _config_file(ctx: Ctx) -> Path:
    return config.config_file(ctx.args.config)


def _setting(ctx: Ctx, key: str) -> bool:
    """Whether this run is `corral config set KEY`: the settings were loaded
    before it, so what KEY controls must not go by the old value."""
    return ctx.args.func is cmd_config_set and ctx.args.key == key


def _plugin_look_wanted(ctx: Ctx) -> bool:
    """Whether this run looks at the plugin before its command (DEC-33 "How
    often the CLI looks"): interactive, not --json, not a plugin command or
    the TUI, installing on, and a look due."""
    return (
        _may_offer(ctx)
        # `corral plugin [install]` do it themselves; the TUI looks at every start.
        # `corral herdr` reads too little of the config to know if it may ask, and
        # `corral upgrade` asks nothing: the corral it installs looks next (DEC-43).
        and ctx.args.command not in ("herdr", "upgrade")
        and ctx.args.func not in (cmd_plugin, cmd_plugin_install, cmd_tui)
        and ctx.cfg.plugin_install
        and not _setting(ctx, "plugin.install")
        and plugin.look_due()
    )


def _plugin_look(ctx: Ctx) -> bool:
    """DEC-33's automatic path on the CLI: update a stale plugin and move one
    from GitHub without asking, offer a missing one once, and say in one line
    what failed. It never changes the command's exit code. Returns whether it
    asked."""
    say = sys.stderr
    try:
        decisions = plugin.decide()
    except Exception:
        plugin.record_look()  # it tries again at the next look, not at once
        raise
    if not decisions:  # another corral's to look at, when it is due there
        return False
    plugin.record_look()
    for d in decisions:
        if d.action == plugin.UNREADABLE:
            print(f"corral: couldn't read {d.title}'s plugins: {d.status.error}", file=say)
        elif d.action in (plugin.REFRESH, plugin.MOVE):
            r = plugin.refresh(d)
            if r is None:
                continue  # done meanwhile
            if r.ok and d.action == plugin.MOVE and d.status.source:
                print(
                    f"corral: its plugin in {d.title} came from {d.status.source}; it now "
                    f"comes with corral ({r.after})",
                    file=say,
                )
            elif r.ok:
                print(f"corral: updated its plugin in {d.title} to {r.after}", file=say)
            else:
                why = r.error.splitlines()[0] if r.error else r.action
                print(f"corral: couldn't update its plugin in {d.title}: {why}", file=say)
    offered = [d for d in decisions if d.action == plugin.OFFER]
    if not offered:
        return False
    names = plugin.join_titles([d.title for d in offered])
    answer = _answer_unprompted(PLUGIN_QUESTION.format(names=names, version=__version__))
    if answer in ("y", "yes"):
        for d, r in zip(offered, plugin.install_offered(offered), strict=True):
            title = d.title
            if r.ok:
                print(f"corral: installed its plugin in {title} ({r.after})", file=say)
            else:
                why = r.error.splitlines()[0] if r.error else r.action
                print(f"corral: couldn't install its plugin in {title}: {why}", file=say)
    elif answer in ("d", "don't", "dont", "never"):
        path = _config_file(ctx)
        try:
            plugin.stop_offering(path)
        except ConfigError as e:
            print(f"corral: couldn't save the setting: {e}", file=say)
        else:
            print(
                f"corral: won't offer it again ([plugin] install = false in {config.tilde(path)})",
                file=say,
            )
    return True


HERDR_OFFER = (
    "corral can show orchestrators' crews in herdr's sidebar and tab bar. To connect it, "
    "corral would do this:"
)
HERDR_UPDATE = (
    "This corral has a new layout for the crews in herdr's sidebar and tab bar. To update "
    "herdr's config, corral would do this:"
)


def _herdr_look_wanted(ctx: Ctx) -> bool:
    """Whether this run looks at the connection to herdr before its command
    (DEC-42), as `_plugin_look_wanted` does for the plugin."""
    return (
        _may_offer(ctx)
        and ctx.args.command not in ("herdr", "plugin", "upgrade")
        and ctx.args.func is not cmd_tui
        and ctx.cfg.herdr_offer
        and not _setting(ctx, "herdr.offer")
        and plugin.look_due(what="herdr")
    )


def _herdr_look(ctx: Ctx) -> None:
    """DEC-42's offer on the CLI, and what corral keeps up to date by itself.
    What fails is one line, and the command's exit code stays its own."""

    def say(line: object) -> None:
        print(f"corral: {' '.join(str(line).split())}", file=sys.stderr)

    path = _config_file(ctx)
    look = ops.herdr_look(ctx.herdr, path)
    plugin.record_look(what="herdr")
    if look.error:
        say(f"couldn't look at its connection to herdr: {look.error}")
    if look.refresh:
        try:
            if ops.herdr_refresh(ctx.herdr, path):
                say(f"updated its herdr plugin to {__version__}")
        except (HerdrError, EditError, ConfigError, OSError) as e:
            say(f"couldn't update its herdr plugin: {e}")
    if look.offer or look.update:
        _herdr_ask(ctx, path, look.update, say)
    elif look.outdated:
        say(ops.outdated_note(look))


def _herdr_ask(ctx: Ctx, path: Path, update: bool, say: Callable[[object], None]) -> None:
    shown: list[str] = []
    answer: str | None = None
    ctx.asked = True

    def report(line: str, error: bool = False) -> None:
        if answer is None:
            shown.append(line)
        elif answer in ("y", "yes"):
            say(line)

    def confirm() -> bool:
        nonlocal answer
        lines = [HERDR_UPDATE if update else HERDR_OFFER, "", *shown, ""]
        print("\n".join(lines), file=sys.stderr)
        question = "Update it?" if update else "Connect it?"
        answer = _answer_unprompted(f"{question} [y]es, [n]ot now, [d]on't ask again: ")
        return answer in ("y", "yes")

    try:
        ops.herdr_install(
            ctx.herdr, path, confirm=confirm, offered=True, update=update, report=report
        )
    except (HerdrError, EditError, ConfigError, CrewError) as e:
        say(f"couldn't {'update the layout in' if update else 'connect to'} herdr: {e}")
    if answer in ("d", "don't", "dont", "never"):
        try:
            ops.stop_offering_herdr(path)
        except ConfigError as e:
            say(f"couldn't save the setting: {e}")
        else:
            say(f"won't ask again ([herdr] offer = false in {config.tilde(path)})")


def _release_note_wanted(ctx: Ctx) -> bool:
    """Whether this run may say that a newer corral is out, and look for one
    (DEC-43): interactive as DEC-33 defines it, and the setting on."""
    return (
        _may_offer(ctx)
        # `corral upgrade` looks itself; `corral herdr` doesn't read the setting;
        # the TUI has a notice of its own.
        and ctx.args.command not in ("herdr", "upgrade")
        and ctx.args.func is not cmd_tui
        and ctx.cfg.upgrade_check
        and not _setting(ctx, "upgrade.check")
    )


def _release_note(ctx: Ctx) -> None:
    """After a command: one line a day when an earlier look found a newer corral,
    and the day's look, which the command doesn't wait for."""
    install, notices = releases.detect(), releases.notices()
    if (found := notices.news(install)) and notices.may_say(install):
        print(
            f"corral: {found} is out (this is {__version__}): `corral upgrade` installs it",
            file=sys.stderr,
        )
    notices.look_if_due(install)


def _tui_command(ctx: Ctx, root: str | None = None) -> str:
    """The command the Corral tab runs (DEC-26): corral from PATH, else this
    interpreter, with --root (or `root`, `corral tui DIR`'s) and --config when
    this run chose them, since a
    pane the server starts doesn't inherit this environment. Paths are
    absolute: the pane starts in ~, not here."""
    a = ctx.args
    argv = ["corral"] if shutil.which("corral") else [sys.executable, "-P", "-m", "corral"]
    if root or config.root_override(a.root):
        argv += ["--root", str(ctx.cfg.root.absolute())]
    if a.config or os.environ.get("CORRAL_CONFIG"):
        path = config.config_file(a.config)
        argv += ["--config", str(path.absolute())]
    return shlex.join(argv)


def _confirm(ctx: Ctx) -> Callable[[list[str]], bool]:
    """Ask before closing working or blocked agents (DEC-26 step 3). --yes
    skips the question; with --json, or no terminal on stdin, it can't be
    asked, so the answer is no."""

    def confirm(running: list[str]) -> bool:
        names = ", ".join(running)
        if ctx.args.fresh_yes:
            return True
        if ctx.json or not sys.stdin.isatty():
            ctx.report(
                f"{names} working or blocked; rerun with --yes to close them anyway", error=True
            )
            return False
        print(
            f"{names} working or blocked. Close every workspace anyway? [y/N] ",
            end="",
            file=sys.stderr,
            flush=True,
        )
        return sys.stdin.readline().strip().lower() in ("y", "yes")

    return confirm


def cmd_fresh(ctx: Ctx) -> int:
    # No need_herdr: ops.fresh starts the server when it isn't running.
    res = ops.fresh(
        ctx.herdr,
        ctx.cfg,
        confirm=_confirm(ctx),
        tui_command=_tui_command(ctx),
        dry_run=ctx.args.fresh_dry_run,
        report=ctx.report,
    )
    ctx.emit(res)
    if res.action in ("cancelled", "failed"):
        return EXIT_FAILED
    if res.action == "reset" and not ctx.json and _on_terminal():
        # DEC-26 step 6: become herdr, which shows Control Center focused.
        ctx.report("attaching to herdr")
        sys.stdout.flush()
        sys.stderr.flush()
        try:
            os.execvp(ctx.herdr.binary, [ctx.herdr.binary])
        except OSError as e:
            ctx.report(f"FAILED to attach: {e}", error=True)
            return EXIT_FAILED
    # Reached only without attaching: a failed configured tab counts then (DEC-31).
    return EXIT_FAILED if any(t.action == "failed" for t in res.tabs) else EXIT_OK


# --- parser -----------------------------------------------------------------


def _number_options(p: argparse.ArgumentParser, help_: str) -> None:
    p.add_argument("--issue", metavar="N", help=f"the issue {help_}")
    p.add_argument("--pr", metavar="N", help=f"the pull request {help_}")


def _common_options(*, top: bool) -> argparse.ArgumentParser:
    """--root/--config/--json, accepted before or after the subcommand.

    The subcommand's copies default to SUPPRESS: otherwise their defaults
    would overwrite a value given before the subcommand (`corral --root X ls`)."""
    d: dict[str, Any] = {} if top else {"default": argparse.SUPPRESS}
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--root", metavar="DIR", help="project root (default: config `root`)", **d)
    common.add_argument("--config", metavar="FILE", help="config file (default: XDG location)", **d)
    common.add_argument(
        "--json",
        action="store_true",
        help="print the result as JSON on stdout; progress goes to stderr",
        **d,
    )
    return common


def build_parser() -> argparse.ArgumentParser:
    common = _common_options(top=False)
    p = argparse.ArgumentParser(
        prog="corral",
        parents=[_common_options(top=True)],
        description="Round up your projects into herdr workspaces. With no command on a "
        "terminal, opens the TUI; `--fresh` starts herdr over.",
    )
    p.add_argument("--version", action="version", version=f"corral {__version__}")
    # Own dests: a subcommand's `dry_run` default would overwrite a shared one.
    p.add_argument(
        "--fresh",
        action="store_true",
        help="start over: start herdr if needed, open a Control Center workspace running "
        "corral and the tabs the config lists, close every other workspace, attach",
    )
    p.add_argument(
        "-y",
        "--yes",
        dest="fresh_yes",
        action="store_true",
        help="--fresh: don't ask, even when agents are working or blocked",
    )
    p.add_argument(
        "-n",
        "--dry-run",
        dest="fresh_dry_run",
        action="store_true",
        help="--fresh: report what would happen, change nothing",
    )
    sub = p.add_subparsers(dest="command", metavar="COMMAND")

    up = sub.add_parser(
        "up",
        parents=[common],
        help="build or focus a project workspace",
        description="Build a project workspace (utility tab + agent tabs), or "
        "focus it if it exists. The label defaults to the path "
        "relative to the root (shop/api), through a symlink in the root too, else "
        "the basename. An agent that "
        "doesn't start, or a utility pane's command that doesn't launch, exits "
        "1; the workspace stays open.",
    )
    up.add_argument("dir", nargs="?", help="project directory (default: current)")
    up.add_argument("--label", help="workspace label")
    up.add_argument(
        "--agent",
        action="append",
        metavar="SPEC",
        help='agent tab "model[/effort]", repeatable (default: config default_agents)',
    )
    up.add_argument("--no-agent", action="store_true", help="utility tab only")
    up.add_argument("-n", "--dry-run", action="store_true", help="report the plan only")
    up.add_argument(
        "--new", action="store_true", help="build another workspace even if the label is taken"
    )
    up.add_argument("--no-focus", action="store_true", help="leave focus where it is")
    up.add_argument(
        "--timeout",
        type=int,
        metavar="MS",
        help="how long an agent gets to start, and then to be ready for --prompt "
        "(default: config agent_timeout_ms)",
    )
    up.add_argument(
        "--prompt",
        metavar="TEXT",
        help="give each agent tab this command opens TEXT as its first prompt, once the "
        "agent is ready; a tab only focused gets nothing (an agent blocked at the "
        "trust prompt or not ready in time is not prompted, exit 1); text starting "
        "with '-' goes as --prompt=TEXT. The text is sent as written, a /command "
        "too, and one starting with '!' runs as a shell command; prompted means "
        "delivered, not started",
    )
    _number_options(up, "each agent opened works on, for this orchestrator's crew (corral crew)")
    up.set_defaults(func=cmd_up)

    tab = sub.add_parser(
        "tab",
        parents=[common],
        help="open agent tab(s)",
        description='Open agent tabs named "<Model>•<effort>". If the '
        "workspace already has that model/effort, focus it; "
        '--new adds another, suffixed "-2", "-3", ... A new tab whose --prompt '
        "starts the orchestrator skill gets the config's `orchestrator_tab` name instead.",
    )
    tab.add_argument("spec", nargs="+", help='"model[/effort]" (effort defaults to medium)')
    tab.add_argument("-w", "--workspace", help="workspace id (default: $HERDR_WORKSPACE_ID)")
    tab.add_argument("--cwd", help="agent directory (default: the workspace's)")
    tab.add_argument("--new", action="store_true", help="add another even if one exists")
    tab.add_argument("--no-focus", action="store_true", help="don't focus the new tab")
    tab.add_argument(
        "--timeout",
        type=int,
        metavar="MS",
        help="how long an agent gets to start, and then to be ready for --prompt "
        "(default: config agent_timeout_ms)",
    )
    tab.add_argument(
        "--prompt",
        metavar="TEXT",
        help="give each agent tab this command opens TEXT as its first prompt, once the "
        "agent is ready; a tab only focused gets nothing (an agent blocked at the "
        "trust prompt or not ready in time is not prompted, exit 1); text starting "
        "with '-' goes as --prompt=TEXT. The text is sent as written, a /command "
        "too, and one starting with '!' runs as a shell command; prompted means "
        "delivered, not started",
    )
    _number_options(tab, "each agent opened works on, for this orchestrator's crew (corral crew)")
    tab.set_defaults(func=cmd_tab)

    no = sub.add_parser(
        "name-orchestrator",
        parents=[common],
        help="make this session an orchestrator, and name its tab",
        description="Rename the herdr tab this command runs in to the config's "
        "`orchestrator_tab`, and make its session the head of a crew: corral then "
        "records the agents it opens. The orchestrator skill runs it when it starts. "
        "It takes no target and never renames another tab. When `orchestrator_tab` is "
        "empty the tab keeps its name.",
    )
    no.set_defaults(func=cmd_name_orchestrator)

    cw = sub.add_parser(
        "crew",
        parents=[common],
        help="an orchestrator's crew: show it, or update it from inside",
        description="An orchestrator and the agents it opened with `up` and `tab` are a "
        "crew. Bare, `corral crew` lists this herdr session's crews: each run's goal, and "
        "each worker's issue, pull request, open question, and whether its result is "
        "recorded. The subcommands run in the orchestrator's own pane and change only its "
        "crew; a worker may `report` on itself.",
    )
    cw.set_defaults(func=cmd_crew)
    cw_sub = cw.add_subparsers(dest="crew_command", metavar="COMMAND")
    cg = cw_sub.add_parser("goal", parents=[common], help="set the run's goal")
    cg.add_argument("text", help="the goal, on one line; '' clears it")
    cg.set_defaults(func=cmd_crew_goal)
    ca = cw_sub.add_parser(
        "add",
        parents=[common],
        help="add an agent opened before this session headed a crew",
        description="Record an agent this session opened before it headed a crew. corral "
        "didn't see it opened, so it never closes its tab.",
    )
    ca.add_argument("pane", help="the agent's pane id; it must be in no crew")
    ca.set_defaults(func=cmd_crew_add)
    cr = cw_sub.add_parser(
        "report",
        parents=[common],
        help="say what a worker is on, or that it needs the user",
        description="Record a worker's issue, pull request or question for the user. '' "
        "clears a value. A question also clears once its worker works again.",
    )
    cr.add_argument("pane", nargs="?", help="the worker's pane id (default: this pane)")
    _number_options(cr, "it works on")
    cr.add_argument("--needs-you", metavar="TEXT", help="the question the user has to answer")
    cr.set_defaults(func=cmd_crew_report)
    ct = cw_sub.add_parser(
        "wait",
        parents=[common],
        help="wait until a worker stops, and say why",
        description="Wait for a worker, and return the first of: done or blocked (its last "
        "message ended with a DONE: or BLOCKED: line, given back once for each turn), dialog "
        "(it waits at one), idle (it stayed settled for --idle without a new such line), gone "
        "(its pane or agent is), timeout. Each exits 0. It changes nothing else about the worker.",
    )
    ct.add_argument("pane", help="the worker's pane id")
    ct.add_argument(
        "--idle",
        type=int,
        metavar="MS",
        help="required: how long it may stay settled without a closing line; longer than the "
        "task's quiet stretches, such as waiting on CI",
    )
    ct.add_argument(
        "--timeout",
        type=int,
        metavar="MS",
        default=ops.WAIT_TIMEOUT_MS,
        help="how long to wait in all (default: %(default)s)",
    )
    ct.set_defaults(func=cmd_crew_wait)
    cf = cw_sub.add_parser(
        "finish",
        parents=[common],
        help="record a worker's result, and close its tab",
        description="Say a worker's result is recorded, and close its tab unless the "
        'config\'s [crew] finished is "keep". Refused while the worker is working, blocked, '
        "waiting on the user, or heading a crew with unfinished workers. An agent put in "
        "the crew with `add` is never closed, nor one corral can't recognise after a herdr "
        "restart.",
    )
    cf.add_argument("pane", help="the worker's pane id")
    tab_stays = cf.add_mutually_exclusive_group()
    tab_stays.add_argument(
        "--keep", dest="close", action="store_false", default=None, help="leave its tab open"
    )
    tab_stays.add_argument(
        "--close", dest="close", action="store_true", default=None, help="close its tab"
    )
    cf.set_defaults(func=cmd_crew_finish)
    ce = cw_sub.add_parser(
        "end",
        parents=[common],
        help="say the run is over",
        description="Say the run is over. Workers whose tabs are still open stay listed "
        "until they close; opening another agent resumes the run.",
    )
    ce.set_defaults(func=cmd_crew_end)

    hd = sub.add_parser(
        "herdr",
        parents=[common],
        help="crews in herdr's sidebar and tab bar",
        description="Show orchestrators' crews in herdr's sidebar and tab bar (herdr 0.9.5 or "
        "later). Nothing is reported to herdr unless corral's herdr plugin is linked and enabled. "
        "Bare, `corral herdr` says whether it is, and which parts of corral's layout herdr's "
        "config has. It changes nothing and needs no running herdr. corral offers to connect "
        "herdr when the TUI starts or a command runs at a terminal; `[herdr] offer = false` in "
        "the config turns that off.",
    )
    hd.set_defaults(func=cmd_herdr, load=config.load_sidebar)
    hd_sub = hd.add_subparsers(dest="herdr_command", metavar="COMMAND")
    changes = argparse.ArgumentParser(add_help=False)
    changes.add_argument("-n", "--dry-run", action="store_true", help="show the change only")
    changes.add_argument("-y", "--yes", action="store_true", help="don't ask")
    hi = hd_sub.add_parser(
        "install",
        parents=[common, changes],
        help="link the plugin and add the layout to herdr's config",
        description="Connect corral to herdr: link corral's own herdr plugin, and add to herdr's "
        "config the parts of the layout it is missing (the agents list, the spaces list, the tab "
        "bar's total), and replace the ones an earlier corral added. It shows the exact change and "
        "asks first; without a terminal, or with --json, it needs --yes. It changes no text of "
        "yours, and leaves a part you have customized alone. "
        "herdr checks the result before it is written, the old file is kept beside it as "
        "config.toml.bak-corral-<time>, and herdr then reads its config again. "
        "`corral herdr remove` undoes it.",
    )
    hi.add_argument(
        "--plugin-only",
        action="store_true",
        help="leave herdr's config alone, for a layout you put there yourself",
    )
    hi.set_defaults(func=cmd_herdr_install, load=config.load_sidebar)
    hr = hd_sub.add_parser(
        "remove",
        parents=[common, changes],
        help="take out what install added",
        description="Disconnect corral from herdr: take corral's text out of herdr's config, by "
        "its record of what `corral herdr install` added, then take out its herdr plugin and "
        "clear what it showed in herdr's lists. It shows the exact change, asks, has herdr check "
        "the result and keeps the old file, as install does. A part you have edited since, or "
        "put there yourself, is left alone and named. The crew records stay.",
    )
    hr.set_defaults(func=cmd_herdr_remove, load=config.load_sidebar)
    pr = hd_sub.add_parser(
        "print",
        parents=[common],
        help="the layout to put in herdr's config",
        description="Print the parts of herdr's config.toml that show crews: the agents and "
        "spaces lists, for herdr's default sidebar width of 26 columns, and the tab bar's "
        "total. `corral herdr install` adds them for you; to do it yourself, put them in place "
        "of any [ui.sidebar.agents] and "
        "[ui.sidebar.spaces] you have. If the file has a [ui] table already, don't paste the "
        "printed one: add its tab_bar_right there, or only the entry if you have that list too. "
        "herdr ignores a whole file that has two [ui] tables. Then "
        "run `herdr server reload-config`. "
        "It changes nothing and holds no path, and needs neither the plugin nor a running "
        "herdr.",
    )
    pr.set_defaults(func=cmd_herdr_print, load=config.load_sidebar)
    sy = hd_sub.add_parser(
        "sync",
        parents=[common],
        help="report the crews to herdr again",
        description="Bring what herdr's agents and spaces lists show to what the crew records say, "
        "reporting only what differs. corral's herdr plugin runs it when an agent's state "
        "changes and after a herdr restart, and the commands that change a crew do the same. "
        "Without the plugin it says so and changes nothing.",
    )
    sy.set_defaults(func=cmd_herdr_sync, load=config.load_sidebar)

    st = sub.add_parser(
        "stop",
        parents=[common],
        help="stop agents (closes their panes)",
        description="Stop agents by closing the pane hosting each. A target is "
        'a live agent name, a pane id, or a tab label ("Opus•high"); a label several '
        "agent tabs share is refused.",
    )
    st.add_argument("target", nargs="*")
    st.add_argument(
        "-w", "--workspace", help="workspace for labels and --all (default: $HERDR_WORKSPACE_ID)"
    )
    st.add_argument(
        "--all",
        action="store_true",
        help="every running <Model>•<effort> tab in the workspace (not an orchestrator's)",
    )
    st.add_argument(
        "--only-mine",
        action="store_true",
        help="refuse an agent this orchestrator's crew records don't show it opened",
    )
    st.add_argument("-n", "--dry-run", action="store_true", help="report only")
    st.set_defaults(func=cmd_stop)

    cl = sub.add_parser(
        "close",
        parents=[common],
        help="close whole workspaces",
        description="Close workspaces with every tab, pane and agent in them. "
        "Irreversible -- try --dry-run first.",
    )
    cl.add_argument("workspace", nargs="+", help="workspace id or exact label")
    cl.add_argument(
        "--include-self", action="store_true", help="allow closing the workspace this runs in"
    )
    cl.add_argument(
        "--only-mine",
        action="store_true",
        help="refuse a workspace this orchestrator's crew records don't show it created, or "
        "that holds a pane or agent they don't show it opened",
    )
    cl.add_argument("-n", "--dry-run", action="store_true", help="report only")
    cl.set_defaults(func=cmd_close)

    rv = sub.add_parser(
        "reveal",
        parents=[common],
        help="open a folder in the file manager",
        description="Open a folder in the file manager (Finder on macOS, xdg-open in a "
        "Linux desktop session). TARGET is a workspace id, a project label as `ls` "
        "lists it, the label of a workspace that belongs to no project, or a directory, "
        "tried in that order. Default: the workspace you're in, else the current "
        "directory. Works without herdr running.",
    )
    rv.add_argument("target", nargs="?")
    rv.add_argument(
        "-n", "--dry-run", action="store_true", help="print the folder and command only"
    )
    rv.set_defaults(func=cmd_reveal)

    ls = sub.add_parser(
        "ls",
        parents=[common],
        help="projects, workspaces and agents",
        description="List the projects under the root, in order, with their workspaces "
        "and agents; favorites are marked ★. Works without herdr running.",
    )
    ls.add_argument("--open", action="store_true", help="only projects with a workspace")
    ls.add_argument("--favorites", action="store_true", help="only favorite projects")
    ls.set_defaults(func=cmd_ls)

    fv = sub.add_parser(
        "favorite",
        parents=[common],
        help="mark or unmark favorite projects",
        description="Add projects to the config's `favorites` list, last, or with --remove "
        "take them off it. TARGET is a project label as `ls` lists it, else a directory "
        "(~ expanded, relative to the current directory); --remove also takes the path of "
        "an entry that matches no project. Only `favorites` in the config file changes. "
        "Works without herdr running.",
    )
    fv.add_argument("target", nargs="+")
    fv.add_argument("--remove", action="store_true", help="unmark them instead")
    fv.set_defaults(func=cmd_favorite)

    md = sub.add_parser("models", parents=[common], help="list the models and their effort levels")
    md.set_defaults(func=cmd_models, load=_load_models)

    tl = sub.add_parser(
        "tools",
        parents=[common],
        help="the utility tab's programs: what they do, whether they're installed",
        description="List the programs the utility tab runs -- yazi (a terminal file "
        "manager) and lazygit (a terminal UI for git) by default -- with what each does "
        "and whether it's installed. `corral tools install` installs the missing ones.",
    )
    tl.set_defaults(func=cmd_tools)
    tl_sub = tl.add_subparsers(dest="tools_command", metavar="COMMAND")
    ti = tl_sub.add_parser(
        "install",
        parents=[common],
        help="install yazi and/or lazygit",
        description="Install tools with the first package manager found (Homebrew, "
        "pacman, or go for lazygit). With no names, installs the ones the utility tab "
        "runs that are missing.",
    )
    ti.add_argument("name", nargs="*", help="yazi, lazygit (default: the missing ones)")
    ti.add_argument("-n", "--dry-run", action="store_true", help="print the commands only")
    ti.set_defaults(func=cmd_tools_install)

    hs = sub.add_parser(
        "harnesses",
        parents=[common],
        help="Claude Code, Codex and Antigravity CLI: installed versions, and upgrading them",
        description="List the agent CLIs corral starts -- Claude Code (claude), Codex "
        "(codex) and Antigravity CLI (agy) -- with their versions, how each was installed "
        "and the command that upgrades it, and the latest version out (from Homebrew's "
        "API, the npm registry, or Antigravity's release feed). `corral harnesses upgrade` "
        "upgrades them. It also says when herdr's integration for one is missing or out of "
        "date, without which herdr can't resume its conversations after a restart, and at "
        "a terminal offers to install it. Not when herdr's config has "
        "`resume_agents_on_restore = false`.",
    )
    hs.set_defaults(func=cmd_harnesses)
    hs_sub = hs.add_subparsers(dest="harnesses_command", metavar="COMMAND")
    hu = hs_sub.add_parser(
        "upgrade",
        parents=[common],
        help="upgrade claude, codex and/or agy",
        description="Upgrade each harness the way it was installed (Homebrew, npm, or "
        "its own `update` command), or with the config's [harnesses.<name>] command. "
        "With no names, upgrades every installed one. One already on the latest "
        "version is left alone.",
    )
    hu.add_argument("name", nargs="*", help="claude, codex, agy (default: the installed ones)")
    hu.add_argument("-n", "--dry-run", action="store_true", help="print the commands only")
    hu.set_defaults(func=cmd_harnesses_upgrade)
    hg = hs_sub.add_parser(
        "integrate",
        parents=[common, changes],
        help="install herdr's integration for claude, codex and/or agy",
        description="Install or update herdr's integration for each harness, with `herdr "
        "integration install`: a hook that reports the agent's session to herdr, which can then "
        "resume its conversation after a restart. It changes the harness's settings, so it shows "
        "what it does and asks first; without a terminal, or with --json, it needs --yes. One "
        "that is up to date is left alone. It works whatever herdr's resume_agents_on_restore.",
    )
    hg.add_argument("name", nargs="*", help="claude, codex, agy (default: the installed ones)")
    hg.set_defaults(func=cmd_harnesses_integrate)

    pg = sub.add_parser(
        "plugin",
        parents=[common],
        help="corral's agent plugin in Claude Code, Codex and Antigravity CLI",
        description="Show, for Claude Code (claude), Codex (codex) and Antigravity CLI (agy), "
        "whether corral's agent plugin is installed, at which version, and where it comes from. "
        "corral ships the plugin and installs it from a folder of its own, so the skills "
        "describe the commands you have. This changes nothing. When the TUI starts, or a "
        "command runs at a terminal (at most daily), corral offers it where it is "
        "missing and updates a stale one; `[plugin] install = false` in the config "
        "turns that off.",
    )
    pg.set_defaults(func=cmd_plugin)
    pg_sub = pg.add_subparsers(dest="plugin_command", metavar="COMMAND")
    pi = pg_sub.add_parser(
        "install",
        parents=[common],
        help="install or update corral's plugin in claude, codex and/or agy",
        description="Install corral's plugin at user level through each harness's own "
        "plugin commands, from the files this corral ships; nothing is downloaded. A corral "
        "marketplace or Antigravity CLI install from elsewhere (a local checkout, symlink, or "
        "marketplace Codex can't load) is replaced, and the plugin updated. "
        "Claude Code and Antigravity CLI keep a disabled plugin disabled; Codex turns it on. "
        "One that already has this corral's files is left alone. With no names, does all "
        "installed harnesses, skipping any not installed. It works whatever the config's "
        "[plugin] install.",
    )
    pi.add_argument("name", nargs="*", help="claude, codex, agy (default: the installed ones)")
    pi.add_argument("-n", "--dry-run", action="store_true", help="print the commands only")
    pi.set_defaults(func=cmd_plugin_install)

    ug = sub.add_parser(
        "upgrade",
        parents=[common],
        help="upgrade corral itself",
        description="Upgrade corral to its newest release the way it was installed: with "
        "Homebrew (which refreshes its taps first), uv, pipx or pip. It asks nothing, and does "
        "nothing when no newer version is out. It exits 1 when the upgrade fails or leaves the "
        "old version in place, as for an install pinned to a version, and for an install it "
        "can't upgrade, such as an editable one, saying why. It doesn't read the config. "
        "Once a day, corral looks for a newer release by itself after a command at a terminal, "
        "and says so in one line; `[upgrade] check = false` in the config turns that off.",
    )
    ug.add_argument("-n", "--dry-run", action="store_true", help="print the commands only")
    # A setting this corral can't read must not keep it from being upgraded.
    ug.set_defaults(func=cmd_upgrade, load=lambda path, root=None: Config(builtin_models=()))

    cf = sub.add_parser("config", parents=[common], help="the config file and its settings")
    # `corral config --force init` works too; init's own default must not undo it.
    cf.add_argument("--force", action="store_true", help=argparse.SUPPRESS)
    cf_sub = cf.add_subparsers(dest="action", metavar="COMMAND", required=True)
    cf_sub.add_parser("path", parents=[common], help="print where the config file is")
    ci = cf_sub.add_parser("init", parents=[common], help="write a commented starter file")
    ci.add_argument(
        "--force",
        action="store_true",
        default=argparse.SUPPRESS,
        help="overwrite an existing file",
    )
    cf_sub.add_parser("show", parents=[common], help="print the settings in effect, as JSON")
    cf.set_defaults(func=cmd_config)
    keys = f"KEY is one of: {', '.join(ops.SETTINGS)}."
    cg = cf_sub.add_parser(
        "get",
        parents=[common],
        help="print one setting",
        description="Print one setting from the config file, or its default. " + keys + " "
        "`corral config show` prints every setting, the lists included.",
    )
    cg.add_argument("key", metavar="KEY")
    cg.set_defaults(func=cmd_config_get)
    cs = cf_sub.add_parser(
        "set",
        parents=[common],
        help="change one setting",
        description="Change one setting in the config file, checked as the TUI's settings "
        "screen checks it; comments and layout stay. " + keys + " A switch is true or false, "
        "and the _ms ones are in milliseconds. The lists (favorites, models, panes, tabs, ...) "
        "are changed in the settings screen or the file.",
    )
    cs.add_argument("key", metavar="KEY")
    cs.add_argument("value", metavar="VALUE", help='the new value; "" empties a text setting')
    cs.set_defaults(func=cmd_config_set)

    tui = sub.add_parser("tui", parents=[common], help="open the TUI")
    tui.add_argument("dir", nargs="?", help="root to browse (default: config root)")
    tui.set_defaults(func=cmd_tui)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.fresh and args.command:
        parser.error("--fresh takes no command")
    if (args.fresh_yes or args.fresh_dry_run) and not args.fresh:
        parser.error("--yes and --dry-run before a command go with --fresh")
    if args.fresh:
        args.func = cmd_fresh
    elif not args.command:
        if _on_terminal():
            args.func = cmd_tui
        else:
            parser.print_help()
            return EXIT_OK
    try:
        ctx = Ctx(args)
        ctx.argv = sys.argv[1:] if argv is None else argv
        if _plugin_look_wanted(ctx):
            try:
                ctx.asked = _plugin_look(ctx)
            except Exception as e:  # the command runs on whatever happens here
                ctx.asked = True  # it may have been asked
                print(f"corral: couldn't look at its plugin: {e}", file=sys.stderr)
        # One question at most: herdr's then waits for the next command.
        if not ctx.asked and _herdr_look_wanted(ctx):
            try:
                _herdr_look(ctx)
            except Exception as e:
                print(f"corral: couldn't look at its connection to herdr: {e}", file=sys.stderr)
        code = args.func(ctx)
        if _release_note_wanted(ctx):
            with contextlib.suppress(Exception):  # the exit code stays the command's own
                _release_note(ctx)
        return code
    except ConfigError as e:
        print(f"corral: {e}", file=sys.stderr)
        return EXIT_USAGE
    except HerdrError as e:
        print(f"corral: {e}", file=sys.stderr)
        return EXIT_HERDR if e.code in ("herdr_unavailable", "herdr_missing") else EXIT_FAILED
    except KeyboardInterrupt:
        return 130
