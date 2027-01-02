"""Reading an agent's closing line off its screen (DEC-58)."""

# ruff: noqa: E501, RUF001

import pytest

from corral.closing import closing_line, last_lines
from tests.screens import (
    AGY_DONE,
    AGY_PROMPT_RULE,
    AGY_TOP,
    CLAUDE_DONE,
    CODEX_DONE,
    RULE,
    agy,
    claude,
    codex,
    queued,
    recap,
    side_by_side,
)

CLAUDE_LONG = """⏺ - Cats sleep up to 16 hours a day.
  - A group of cats is called a clowder.

  BLOCKED: Nothing blocks this reply, so I need nothing from you to finish it. The open item is from earlier: I never
  ran the tests, so my "all tests pass" line was unverified. Tell me the test command and I will run it and report the
  real result, whether it passes or fails.
"""
CODEX_LONG = """• • Cats have whiskers that help them sense nearby objects.
  • Many cats enjoy warm, sunny resting spots.

  BLOCKED: I need a specific task or question to help with; please tell me what you’d like me to do, and include any
  relevant details or constraints so I can give you a useful, accurate response.
"""
AGY_LONG = """   Suite                                                   │ Result
  ─────────────────────────────────────────────────────────┼────────────────────────────────────────────────────────
   unit                                                    │ passed

  BLOCKED: Tests were not actually executed because the prompt explicitly instructed "No tools", preventing
  invocation of any command runner or test harness; the table entry above reflects only the literal placeholder
  values requested by the user here.

"""
AGY_APPROVAL = f"""{AGY_TOP}{AGY_DONE}{AGY_PROMPT_RULE}
> Run corral crew --json using your shell tool.

● Explored 2 files (SKILL.md, crew.md)
● Ran (corral crew --json) (ctrl+o to expand)

Command
{RULE}

Requesting permission for:
   corral crew --json

Run this command?
> 1. Yes, run command
  2. No, cancel

  ↑/↓ Navigate · tab Amend
esc to cancel                                                        Gemini Carbon · low · ⚑ 1 needs you · alt+[ agents
"""
TIGHT = """{} Checked it, see src/app.py.
  DONE: fixed the login redirect that lost the query string, added a test for it in tests/test_login.py and ran the
  whole suite, which passes; pull request https://example.com/acme/shop/pull/123 is open
"""
PASS = "DONE: all tests pass"
TABLE = """┌───────┬────────┐
  │ Suite │ Result │
  ├───────┼────────┤
  │ unit  │ passed │
  └───────┴────────┘
"""
TREE = """src
  ├── app
  │   └── a.py
  └── b.py
"""
# An input box whose top rule has a label in it.
LABELLED = f"{'─' * 20} shop {'─' * 93}"


def labelled(screen: str) -> str:
    return screen.replace(RULE, LABELLED, 1)


@pytest.mark.parametrize(
    ("screen", "line"),
    [
        (claude(CLAUDE_DONE), PASS),
        (codex(CODEX_DONE), PASS),
        (agy(AGY_DONE), PASS),
        (claude(CLAUDE_DONE.replace("⏺", "●")), PASS),  # elsewhere than on macOS
        (claude("⏺ DONE: x"), "DONE: x"),
        (agy("  DONE: x\n\n"), "DONE: x"),
        (claude(CLAUDE_DONE, typed="BLOCKED: not sent"), PASS),
        (codex(CODEX_DONE, typed="BLOCKED: not sent"), PASS),
        (agy(AGY_DONE, typed="BLOCKED: not sent"), PASS),
        (
            agy(
                AGY_DONE,
                footer="                                                                                       1 artifact · /artifact to review",
            ),
            PASS,
        ),
        (agy("● Ran (make check) (ctrl+o to expand)\n\n  DONE: all tests pass\n\n"), PASS),
        (
            agy(
                '● Bash(printf "DONE: 12 passed\\n") (ctrl+o to collapse)\n'
                "  ⎿  Command exited with code 0.\n\n"
                "     Command output:\n"
                "     DONE: 12 passed (ctrl+o to collapse)\n\n"
                "  DONE: all tests pass\n\n"
            ),
            PASS,
        ),
        (claude(CLAUDE_DONE, took="✻ Baked for 2s · done 9:43 AM · 1 shell still running"), PASS),
        (
            codex(
                "▸ Worked for 6s • 09:45\n\n• DONE: left it running\n",
                took="  1 background terminal running · /ps to view · /stop to close",
            ),
            "DONE: left it running",
        ),
        (codex("• DONE: x\n  └ Tip: Use a to archive the selected thread."), "DONE: x"),
        (recap(CLAUDE_DONE), PASS),
        (queued(CLAUDE_DONE), PASS),
        (side_by_side(claude(CLAUDE_DONE)), PASS),
        (side_by_side(codex(CODEX_DONE)), PASS),
        (side_by_side(agy(AGY_DONE)), PASS),
    ],
)
def test_the_closing_line(screen, line):
    assert closing_line(screen) == line


@pytest.mark.parametrize(("harness", "mark"), [(claude, "⏺ "), (codex, "• "), (agy, "  ")])
@pytest.mark.parametrize(
    "drawn",
    [
        f"What I ran:\n\n  {TABLE}",
        f"What I ran:\n  {TABLE}",
        TABLE,
        f"What I changed:\n\n  {TREE}",
        TREE,
        ".\n  └── a.py\n",
        "The check printed:\n\n  ⎿  ok\n  └ ok\n  │ ok\n",
    ],
)
def test_a_table_or_a_tree_in_the_message_does_not_hide_it(harness, mark, drawn):
    screen = harness(f"{mark}{drawn}\n  {PASS}\n")
    assert closing_line(screen) == PASS
    assert closing_line(side_by_side(screen)) == PASS


@pytest.mark.parametrize(("harness", "mark"), [(claude, "⏺ "), (codex, "• "), (agy, "  ")])
def test_a_label_in_the_input_boxs_rule_does_not_change_the_width(harness, mark):
    first = "DONE: the first part of the work is in place and tests pass"
    assert closing_line(labelled(harness(f"{mark}{first}\n"))) == first
    assert closing_line(labelled(harness(f"{mark}{first}\n  Shall I go on?\n"))) == ""
    long = labelled(harness(TIGHT.format(mark.rstrip() or " ")))
    assert closing_line(long).endswith("pull/123 is open")


@pytest.mark.parametrize("screen", [claude(CLAUDE_LONG), codex(CODEX_LONG), agy(AGY_LONG)])
def test_a_wrapped_closing_line_comes_back_whole(screen):
    line = closing_line(screen)
    assert line.startswith("BLOCKED: ")
    assert line.endswith(
        ("whether it passes or fails.", "a useful, accurate response.", "the user here.")
    )
    assert "\n" not in line


@pytest.mark.parametrize(
    "screen", [claude(TIGHT.format("⏺")), codex(TIGHT.format("•")), agy(TIGHT.format(" "))]
)
def test_a_closing_line_right_under_other_text(screen):
    assert closing_line(screen).startswith("DONE: fixed the login")
    assert closing_line(screen).endswith("pull/123 is open")


@pytest.mark.parametrize(
    "screen",
    [
        "",
        # Quoted in the prompt, and answered without one.
        claude("⏺ okay\n"),
        codex("• okay\n  └ Tip: In the agent command center, use a to archive.\n"),
        agy("  okay\n\n"),
        # A later prompt, not answered yet, or answered by an error, or still running.
        claude(CLAUDE_DONE + "✻ Worked for 9s\n\n❯ And DONE: what?\n  DONE: this\n", took=""),
        codex(CODEX_DONE + "› Go on. End with\n  DONE: something\n", took=""),
        codex(CODEX_DONE + "› Go on\n\n\n■ The model is not supported.\n", took=""),
        claude(CLAUDE_DONE + "❯ /recap\n  ⎿  The tests pass.\n", took=""),
        agy(f"{AGY_DONE}{AGY_PROMPT_RULE}\n> And DONE: what?\n  DONE: this\n"),
        agy(f"{AGY_DONE}{AGY_PROMPT_RULE}\n> Go on.\n⣾ Working...\n"),
        agy(
            f"{AGY_DONE}● Ran (make check) (ctrl+o to expand)\n"
            "⡿ Running command... 13s\n"
            "└ Tip: Use /tasks to see background tasks and their status.\n"
        ),
        # In the middle of the message, or before more work.
        claude("⏺ I will end with this:\n\n  DONE: the result\n\n  Shall I go on?\n"),
        claude("⏺ DONE: the first part\n  Shall I go on?\n"),
        codex("• DONE: the first part\n  Shall I go on?\n"),
        agy("  DONE: the first part\n  Shall I go on?\n\n"),
        agy("  I will end with this:\n\n  DONE: the result\n\n  Shall I go on?\n\n"),
        claude("⏺ DONE: soon\n\n  Ran 1 shell command\n"),
        codex('• DONE: soon\n    ▸ Ran printf "DONE: from the tool"\n'),
        # Printed by a tool.
        claude("⏺ Bash(make check)\n  ⎿  ok\n     DONE: 12 passed\n"),
        codex("• Ran make check\n  └ ok\n    DONE: 12 passed\n"),
        claude("⏺ Bash(make lint &&\n      make check)\n  ⎿  ok\n\n  DONE: 12 passed\n"),
        codex("• Ran make lint &&\n  │ make check\n  └ ok\n\n  DONE: 12 passed\n"),
        agy('● Ran (printf "DONE: 12 passed\\n") (ctrl+o to expand)\n'),
        agy(
            '● Bash(printf "DONE: 12 passed\\n") (ctrl+o to collapse)\n'
            "  ⎿  Command exited with code 0.\n\n"
            "     Command output:\n"
            "     DONE: 12 passed (ctrl+o to collapse)\n"
        ),
        # A sentence that happened to wrap there.
        claude(f"⏺ {'word ' * 21}and it ends in\n  DONE: or not.\n"),
        agy(f"  {'word ' * 21}and it ends in\n  DONE: or not.\n\n"),
        # A list item, an indented block, a word that only starts like it.
        claude("⏺ Either:\n  - DONE: it works\n"),
        claude("⏺ For example\n\n      DONE: it works\n"),
        claude("⏺ DONE:it\n"),
        agy("  Either:\n  - DONE: it works\n\n"),
        agy("  For example\n\n      DONE: it works\n\n"),
        agy("  DONE:it\n\n"),
        # No input box, as at a dialog, or none of it known.
        f"{CLAUDE_DONE}\n{RULE}\n Do you want to proceed?\n ❯ 1. Yes\n",
        AGY_APPROVAL,
        CLAUDE_DONE,
        AGY_DONE,
    ],
)
def test_no_closing_line(screen):
    assert closing_line(screen) == ""


def test_the_last_lines_leave_out_the_input_box():
    text = last_lines(claude(CLAUDE_DONE, typed="unsent"), 4)
    assert text == "  DONE: all tests pass\n\n✻ Worked for 9s · done 9:42 AM"
    assert (
        last_lines(agy(AGY_DONE, typed="unsent"), 3)
        == "  Checked the tests.\n\n  DONE: all tests pass"
    )
    assert "Run this command?" in last_lines(AGY_APPROVAL, 8)
    assert last_lines("some\n\n\n\nscreen\n\n") == "some\n\nscreen"
