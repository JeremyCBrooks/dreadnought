"""Asking the player before they do something they could regret and not take back."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.game_state import Engine
    from game.actions import Action
    from game.entity import Entity


@dataclass(frozen=True, slots=True)
class Caution:
    """A question for the player: what they were about to do, and what could come of it."""

    title: str
    lines: tuple[str, ...]
    action: Action


def held_back(engine: Engine, entity: Entity, action: Action, title: str, *lines: str) -> bool:
    """True if *action* must wait until the player has confirmed it, in which case they are now being asked.

    Creatures are never asked, nor is a player who has already said yes.
    """
    if entity is not engine.player or action.confirmed:
        return False
    engine.screen_request = ("caution", Caution(title, lines, action))
    return True
