"""The line an agent ended its last message with: `DONE:` or `BLOCKED:`, as
the orchestrator skill's rules ask of it (DEC-34, DEC-58).

It is read off the agent's screen, as `herdr agent read` prints it, so all of
it is a guess about how Claude Code and Codex draw things. The mistake to avoid
is taking something else for the closing line: a wait that misses one ends as
`idle`, with the text to judge by, while a wrong one reports work as done. So
whatever isn't recognised below the last message means there is no closing line.

Both draw, from the top: each prompt and message, its first line behind a mark
in the first column and the rest indented by two; a few lines of their own; and
the input box, between two rules, whose text nobody has sent.
"""

from __future__ import annotations

import re
import unicodedata

_CLOSING = re.compile(r"(?:DONE|BLOCKED):(?: |$)")
_RULE = re.compile(r"─{8,}")
_BOX_TEXT = re.compile(r"[❯›](?:\s|$)")  # noqa: RUF001
# What a message starts with: Claude Code's mark on macOS and elsewhere, Codex's.
_MESSAGE = re.compile(r"[⏺●•] ")
# Claude Code's own lines below a message: how long the turn took, the recap of
# the session, a queued message.
_OWN_BLOCK = re.compile(r"✻ |※ |⇄ ")
# Codex's, which it indents like the message's text.
_OWN_LINE = re.compile(
    r"  (?:Worked for [\dhms ]+(?: • .*)?|\d+ background terminals? running(?: · .*)?)$"
)
_TIP = re.compile(r"  └ Tip: ")
# What a tool printed, below the row or rows that name the call: Claude Code's
# mark, and Codex's, which also draws the rest of a long command behind a `│`.
_CLAUDE_OUTPUT = re.compile(r"  ⎿")
_CODEX_OUTPUT = re.compile(r"  [└│] ")
_DRAWN = re.compile(r"[─-╿]")  # a table or a tree, the message's own

# How far short of the full width a line that was wrapped may still fall:
# the margin both leave on the right, and a character or two measured wrong.
_SLACK = 6
_SIDE_ROWS = 3  # how many rows make a `│` a column's edge, not a table's


def _cells(text: str) -> int:
    """How many columns `text` takes in a terminal."""
    return sum(
        0 if unicodedata.combining(c) else 2 if unicodedata.east_asian_width(c) in "WF" else 1
        for c in text
    )


def _above_box(lines: list[str]) -> tuple[list[str], int] | None:
    """The lines above the input box, and the width it was drawn in; None
    without a box, as at a dialog."""
    for i in range(len(lines) - 2, -1, -1):
        if _RULE.match(lines[i]) and _BOX_TEXT.match(lines[i + 1]):
            if any(_RULE.match(x) for x in lines[i + 2 :]):
                # All of the row: a rule can have a label in it.
                return lines[:i], _cells(lines[i])
            return None
    return None


def _without_side_column(lines: list[str], width: int) -> tuple[list[str], int]:
    """`lines` cut where a column to the right of the messages starts: at the
    first `│` the last rows, down to the input box, all have in one place."""
    shared: set[int] = set()
    rows = 0
    for x in reversed(lines):
        edges = {i for i, c in enumerate(x) if c == "│" and i > 1}
        both = shared & edges if rows else edges
        if not both:
            break
        shared, rows = both, rows + 1
    if rows < _SIDE_ROWS:
        return lines, width
    edge = min(shared)
    cut = [x[:edge].rstrip() for x in lines[len(lines) - rows :]]
    return lines[: len(lines) - rows] + cut, min(width, edge)


def _last_message(lines: list[str]) -> list[str]:
    """The text of the message that ends `lines`, without its mark; [] when
    something else does, such as a prompt or a tool's output."""
    end = len(lines)
    for i in range(len(lines) - 1, -1, -1):
        if not lines[i] or lines[i].startswith("  "):
            continue
        if _OWN_BLOCK.match(lines[i]):
            end = i
            continue
        block = lines[i:end]
        if not _MESSAGE.match(block[0]):
            return []
        block = _without_footer(block)
        if _is_tool_call(block):
            return []
        return ["  " + block[0][2:], *block[1:]]
    return []


def _is_tool_call(block: list[str]) -> bool:
    """Whether `block` is a tool's call and output, not a message. Only where
    the output starts tells: a message can hold the same marks further down,
    or start with a table."""
    head = block[1 : block.index("") if "" in block else len(block)]
    if any(_CLAUDE_OUTPUT.match(x) for x in head):
        return True
    return bool(head and _CODEX_OUTPUT.match(head[0]) and not _DRAWN.match(block[0][2:]))


def _without_footer(block: list[str]) -> list[str]:
    """A message without what Codex adds below its text."""
    end = len(block)
    while end > 1 and (not block[end - 1] or _OWN_LINE.match(block[end - 1])):
        end -= 1
    tip = next((i for i in range(1, end) if _TIP.match(block[i])), end)
    return block[: tip if "" not in block[tip:end] else end]


def _wrapped(line: str, following: str, width: int) -> bool:
    """Whether `following` can be the rest of `line`, wrapped: its first word
    had no room left there."""
    word = following.split(maxsplit=1)[0]
    return _cells(line) + 1 + _cells(word) > width - _SLACK


def closing_line(screen: str) -> str:
    """The closing line that ends the agent's last message on `screen`, on one
    line; "" for none, or when it isn't clear."""
    found = _above_box([x.rstrip() for x in screen.splitlines()])
    if found is None:
        return ""
    lines, width = _without_side_column(*found)
    text = _last_message(lines)
    # Its last paragraph, and the last row there that reads like a closing line.
    start = next((i + 1 for i in range(len(text) - 1, -1, -1) if not text[i]), 0)
    last = text[start:]
    at = next((i for i in range(len(last) - 1, -1, -1) if _CLOSING.match(last[i][2:])), None)
    if at is None or any(x.startswith("   ") for x in last[at:]):
        return ""
    # Words that a wrapped sentence happened to put first on a row.
    if at and _wrapped(last[at - 1], last[at], width):
        return ""
    # More text after it, on a row of its own.
    if not all(_wrapped(a, b, width) for a, b in zip(last[at:], last[at + 1 :], strict=False)):
        return ""
    return " ".join(x.strip() for x in last[at:])


def last_lines(screen: str, count: int = 20) -> str:
    """The end of what the agent's screen shows above its input box, or of all
    of it when there is no box, without runs of blank lines."""
    lines = [x.rstrip() for x in screen.splitlines()]
    found = _above_box(lines)
    kept: list[str] = []
    for x in _without_side_column(*found)[0] if found else lines:
        if x or (kept and kept[-1]):
            kept.append(x)
    while kept and not kept[-1]:
        kept.pop()
    return "\n".join(kept[-count:]).strip("\n")
