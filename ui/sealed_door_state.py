"""What to do about a sealed door: listen at it, draw the bolt, or leave it be."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ui.confirm_dialog import ConfirmDialogState, DialogLine

if TYPE_CHECKING:
    from engine.game_state import Engine


class SealedDoorState(ConfirmDialogState):
    """Shows everything known about the room, so that nobody opens it by accident or has to take notes.

    None of its keys may be a movement key: held a moment too long, it would walk the player off.
    """

    title = "BOLTED FROM THIS SIDE"

    def __init__(self, dx: int, dy: int) -> None:
        self.dx = dx
        self.dy = dy

    def body(self, engine: Engine) -> list[DialogLine]:
        from data.colors import NEUTRAL
        from game.seals import door_findings

        return [(line, NEUTRAL) for line in door_findings(engine.game_map)] if engine.game_map.seal else []

    def choices(self, engine: Engine) -> list[DialogLine]:
        from data.colors import GRAY
        from game.actions import InvestigateAction
        from game.seals import can_listen

        listen = (
            [(f"[P] Put your ear to it and listen ({InvestigateAction.TURNS} turns)", GRAY)]
            if can_listen(engine.game_map)
            else []
        )
        return [*listen, ("[O] Draw the bolt", GRAY), ("[ESC] Leave it", GRAY)]

    def ev_key(self, engine: Engine, event: Any) -> bool:
        import tcod.event

        from engine.keys import cancel_keys
        from game.actions import InvestigateAction, ToggleDoorAction
        from game.seals import can_listen

        K = tcod.event.KeySym
        if event.sym in cancel_keys():
            engine.pop_state()
        elif event.sym == K.O:
            engine.pop_state()
            engine.current_state.act(engine, ToggleDoorAction(self.dx, self.dy))
        elif event.sym == K.P and can_listen(engine.game_map):
            engine.pop_state()
            engine.current_state.act(engine, InvestigateAction())
        return True  # consume all other keys
