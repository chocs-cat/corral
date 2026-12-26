"""What `herdr agent read --source recent-unwrapped` prints of Claude Code
2.1.358 and Codex 0.180.0, recorded from agents started for it and shortened;
only `recap`, `queued` and `side_by_side` are put together by hand."""

# ruff: noqa: E501, RUF001

RULE = "─" * 119

CLAUDE_TOP = """
 ▐▛███▛█   Claude Code v2.1.358
▝▜██████▀  Haiku 5.5 with medium effort
 ▝▝   ▝▝   /home/me/code/shop


❯ Reply with exactly these two paragraphs, no tools: "Checked the tests." and then, as the last line, "DONE: all tests
  pass".

"""

CODEX_TOP = """
  >_ OpenAI Codex (v0.180.0)
     /home/me/code/shop


› Reply with exactly these two paragraphs, no tools: "Checked the tests." and then, as the last line, "DONE: all tests
  pass".


"""

CLAUDE_DONE = """⏺ Checked the tests.

  DONE: all tests pass

"""

CODEX_DONE = """• Checked the tests.

  DONE: all tests pass

"""


def claude(text: str, *, took: str = "✻ Worked for 9s · done 9:42 AM", typed: str = "") -> str:
    """A settled Claude Code whose last turn, or what follows it, is `text`."""
    box = f"{RULE}\n❯ {typed}\n{RULE}\n   Haiku 5.5  medium  12% /home/me/code/shop\n"
    return f"{CLAUDE_TOP}{text}\n{took}\n\n\n\n{box}  ⏵⏵ auto mode on (shift+tab to cycle)\n"


def codex(text: str, *, took: str = "  Worked for 13s • 09:42", typed: str = "") -> str:
    """Codex, likewise."""
    box = f"{RULE}\n› {typed or 'Ask Codex to do anything'}\n{RULE}\n"
    status = "  GPT-6 Luna low · /home/me/code/shop · Ready · Context 2% used\n  ? for shortcuts\n"
    return f"{CODEX_TOP}{text}\n{took}\n\n\n\n{box}{status}"


def recap(text: str) -> str:
    return claude(
        text,
        took="✻ Worked for 18s · done 7:54 AM\n\n※ recap: The tests pass and nothing waits on you; "
        "the next step is\n  the release.",
    )


def queued(text: str) -> str:
    return claude(text, took="✻ Worked for 18s · done 7:54 AM\n\n⇄ queued: a message from w1:p2")


def side_by_side(screen: str, width: int = 119) -> str:
    """`screen` with a column of something else to its right."""
    rows = screen.splitlines()
    return "\n".join(f"{x:<{width}} │ DONE: {i} files" for i, x in enumerate(rows)) + "\n"
