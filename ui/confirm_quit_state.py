"""Modal confirmation dialog for quitting the game."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ui.confirm_dialog import ConfirmDialogState, DialogLine

if TYPE_CHECKING:
    from engine.game_state import Engine


class ConfirmQuitState(ConfirmDialogState):
    """Pushed onto the stack to confirm quit. Y exits, N/ESC returns."""

    def __init__(self, abandon: bool = False) -> None:
        self.abandon = abandon
        self.title = "Abandon mission?" if abandon else "Quit game?"
        self.confirm_label = "[Y] Yes, abandon" if abandon else "[Y] Yes, exit"

    def body(self, engine: Engine) -> list[DialogLine]:
        """Say what confirming costs: the whole run, and on the server the save with it."""
        from data.colors import GRAY, HP_RED

        if self.abandon:
            return [("This ends the whole run, not just the mission.", HP_RED)]
        if engine.on_quit:
            return [
                ("Your save will be deleted permanently.", HP_RED),
                ("To keep it, close this tab instead.", GRAY),
            ]
        return [("This run will be lost.", HP_RED)]

    def on_confirm(self, engine: Engine) -> None:
        if self.abandon:
            from ui.game_over_state import GameOverState

            engine.switch_state(GameOverState(victory=False, title="MISSION ABANDONED"))
            return
        if engine.on_quit:
            engine.on_quit()
            return
        raise SystemExit
