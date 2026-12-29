"""How a creature dies: the one place that says what it leaves behind, whatever killed it."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.game_state import Engine
    from game.entity import Entity


def die(engine: Engine, creature: Entity, *, adrift: bool = False) -> None:
    """Take a dying *creature* off the map, with everything that follows from it.

    It drops what it carried and leaves a mess, and any death effect hits
    whoever stands beside it. One lost *adrift* in space takes all of that with
    it but the mission items, which always end up within reach. Either way it
    ends at 0 HP: rosters that outlive the map (boarding pirates) go by that.
    """
    from game.creatures import release_death_effect
    from game.gore import place_death_gore
    from game.helpers import drop_belongings

    game_map = engine.game_map
    if creature.fighter is not None:
        creature.fighter.hp = 0
    drop_belongings(creature, game_map)
    if not adrift:
        place_death_gore(game_map, creature)
    if creature in game_map.entities:
        game_map.entities.remove(creature)
    game_map.invalidate_entity_index()
    if not adrift:
        # Last: a blast can kill others, who must find this one already gone.
        release_death_effect(engine, creature)
