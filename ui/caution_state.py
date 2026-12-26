"""Modal dialog for an action the player may not have meant (see game.caution)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ui.confirm_dialog import ConfirmDialogState, DialogLine

if TYPE_CHECKING:
    from engine.game_state import Engine
    from game.caution import Caution


class CautionState(ConfirmDialogState):
    """Goes ahead with the action, on the mission underneath, or thinks better of it.

    The key that asked for the action is never one that confirms it.
    """

    def __init__(self, caution: Caution) -> None:
        self.caution = caution
        self.title = caution.title
        self.opened_by_steering = caution.action.steers
        yes, no = ("ENTER", "ESC") if self.opened_by_steering else ("Y", "N")
        self.confirm_label = f"[{yes}] Do it anyway"
        self.cancel_label = f"[{no}] Think better of it"

    def body(self, engine: Engine) -> list[DialogLine]:
        from data.colors import GRAY

        return [(line, GRAY) for line in self.caution.lines]

    def on_confirm(self, engine: Engine) -> None:
        engine.pop_state()
        self.caution.action.confirmed = True
        engine.current_state.act(engine, self.caution.action)
