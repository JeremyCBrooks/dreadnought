"""Modal dialog for an action the player may not have meant (see game.caution)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ui.confirm_dialog import ConfirmDialogState, DialogLine

if TYPE_CHECKING:
    from engine.game_state import Engine
    from game.caution import Caution


class CautionState(ConfirmDialogState):
    """ENTER goes ahead with the action, on the mission underneath; ESC thinks better of it."""

    confirm_label = "[ENTER] Do it anyway"
    cancel_label = "[ESC] Think better of it"
    opened_by_steering = True

    def __init__(self, caution: Caution) -> None:
        self.caution = caution
        self.title = caution.title

    def body(self, engine: Engine) -> list[DialogLine]:
        from data.colors import GRAY

        return [(line, GRAY) for line in self.caution.lines]

    def on_confirm(self, engine: Engine) -> None:
        engine.pop_state()
        self.caution.action.confirmed = True
        engine.current_state.act(engine, self.caution.action)
