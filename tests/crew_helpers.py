"""Sessions and workers for the tests of an orchestrator's crew (DEC-40)."""

from corral import ops

REPORTS = ("report_pane", "report_workspace", "set_agent_view", "clear_agent_view", "notify")


def session(herdr, root) -> str:
    """An agent's pane in a workspace of its own."""
    _, _, pane = herdr.create_workspace(str(root / "courses"), "courses")
    herdr.agent_start(f"agent-{pane}".replace(":", "-"), "claude", pane, 0, [])
    return pane


def sit_in(monkeypatch, herdr, pane: str) -> None:
    """Run what follows in `pane`, as an agent there does."""
    monkeypatch.setenv("HERDR_PANE_ID", pane)
    monkeypatch.setenv("HERDR_WORKSPACE_ID", herdr.panes[pane]["ws"])


def hire(herdr, cfg, root, project="shop", **kw) -> str:
    """A worker the current session opens in a project; its pane."""
    res = ops.up(herdr, cfg, root / project, agents=["sonnet"], new=True, **kw)
    return res.tabs[-1].pane


def reports(herdr) -> list[tuple]:
    """Every call that showed something in herdr: its sidebar, or a toast."""
    return [c for c in herdr.calls if c[0] in REPORTS]
