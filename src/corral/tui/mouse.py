"""Textual's widgets that act on a click, answering only the left button:
terminals use the others to paste or for a menu (DEC-45). Use these instead of
Textual's own."""

from __future__ import annotations

from textual import widgets
from textual.app import ComposeResult
from textual.events import Click, MouseEvent
from textual.widgets import _footer
from textual.widgets.selection_list import SelectionType

LEFT_BUTTON = 1


def left_only(event: MouseEvent) -> bool:
    """Whether the left button made the event. Any other button's event ends
    here: neither the widget's own handler nor its containers get it."""
    if event.button == LEFT_BUTTON:
        return True
    event.prevent_default()
    event.stop()
    return False


class Button(widgets.Button):
    def on_click(self, event: MouseEvent) -> None:
        left_only(event)


class OptionList(widgets.OptionList):
    def on_click(self, event: Click) -> None:
        left_only(event)


class SelectionList(widgets.SelectionList[SelectionType]):
    def on_click(self, event: MouseEvent) -> None:
        left_only(event)


class Switch(widgets.Switch):
    def on_click(self, event: MouseEvent) -> None:
        left_only(event)


class FooterKey(_footer.FooterKey):
    def on_mouse_down(self, event: MouseEvent) -> None:  # ty: ignore[incompatible-method-override]
        left_only(event)  # Textual's own handler, called next, presses the key


class Footer(widgets.Footer):
    def compose(self) -> ComposeResult:
        for child in super().compose():
            if type(child) is _footer.FooterKey:
                # Textual's footer has no hook for the class of its keys.
                child.__class__ = FooterKey
            yield child
