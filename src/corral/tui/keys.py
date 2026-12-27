"""What the main screen's keys bar and its `?` panel, both catkit-py's, show of
corral's keys. The keys are `CorralApp.BINDINGS`: a key's label in the bar is its
binding's description, and its line in the panel is the binding's tooltip."""

from __future__ import annotations

from textual.binding import Binding

# Always at the right end of the bar. `CorralApp.bar_keys` has the rest.
RIGHT = ("keys", "settings", "quit_here")

# One entry in the bar for each pair of keys.
MOVE = Binding.Group("Move", compact=True)
DETAILS = Binding.Group("Scroll", compact=True)

MOVE_UP, MOVE_DOWN = "move_favorite(-1)", "move_favorite(1)"
DETAILS_UP, DETAILS_DOWN = "scroll_details(-1)", "scroll_details(1)"

# The panel's groups, by the bindings' actions.
GROUPS: dict[str, tuple[str, ...]] = {
    "Agents": ("add_agent", "add_command", "stop"),
    "Workspace": ("open", "go_to", "utility", "close_ws", "close_inactive", "reveal", "teardown"),
    "List": (
        "expand",
        "collapse",
        "toggle_fold",
        "favorite",
        MOVE_UP,
        MOVE_DOWN,
        "filter",
        "clear_filter",
        "rescan",
        DETAILS_DOWN,
        DETAILS_UP,
    ),
    "App": ("keys", "settings", "upgrades", "command_palette", "quit_here"),
}


# The panel's last group: what the mouse does in the project list (DEC-45).
MOUSE = (
    ("click", "Select a project; on ▸ or ▾, unfold or fold it"),
    ("double click", "Build the project's workspace, as enter does"),
)
