"""Finding out why a room was sealed, and meeting whoever is in it (see data.seals)."""

from __future__ import annotations

import random
from typing import TYPE_CHECKING

from data.colors import INTERACT_LOOT, SCAN_MSG, WARNING
from data.seals import BASIC_READINGS, FULL_READINGS, PROBE_OBJECTS, STORY_BY_NAME

if TYPE_CHECKING:
    from engine.game_state import Engine
    from game.entity import Entity
    from world.game_map import GameMap

# What the player can have found out about a sealed room (GameMap.seal_findings).
TRACE, PROBE_SEEN, PROBE, BASIC, FULL = "trace", "probe_seen", "probe", "basic", "full"


def is_shut(game_map: GameMap) -> bool:
    """True if there is a sealed room here that nobody has opened."""
    from world import tile_types

    seal = game_map.seal
    return seal is not None and int(game_map.tiles["tile_id"][seal.door]) == int(tile_types.door_sealed["tile_id"])


# ---- Clues ----


def door_findings(game_map: GameMap) -> list[str]:
    """Everything known about the sealed room: the marks on its door, and what has been found out since."""
    seal, found = game_map.seal, game_map.seal_findings
    reading = STORY_BY_NAME[seal.story].reading
    lines = [seal.door_clue.text]
    if TRACE in found:
        lines.append(seal.trace.form.meaning)
    if PROBE in found:
        lines.append(seal.probe.form.finding)
    if FULL in found:
        lines.append(FULL_READINGS[reading])
    elif BASIC in found:
        lines.append(BASIC_READINGS[reading])
    return lines


def look_at_clue(game_map: GameMap, x: int, y: int) -> list[str]:
    """What a closer look at (x, y) tells of the sealed room."""
    if not is_shut(game_map):
        return []
    seal = game_map.seal
    lines = [seal.trace.form.meaning] if (x, y) in seal.trace.tiles else []
    if (x, y) == seal.probe.spot:
        lines.append(seal.probe.form.finding if PROBE in game_map.seal_findings else "[e] to investigate.")
    return lines


def notice(engine: Engine) -> None:
    """Point out each clue when it first comes into view, so that nobody has to go over the deck with a cursor."""
    game_map = engine.game_map
    if game_map is None or not is_shut(game_map):
        return
    seal, found = game_map.seal, game_map.seal_findings
    if TRACE not in found and any(game_map.visible[tile] for tile in seal.trace.tiles):
        found.add(TRACE)
        engine.message_log.add_message(seal.trace.form.notice, INTERACT_LOOT)
    spot = seal.probe.spot
    if PROBE_SEEN not in found and spot is not None and game_map.visible[spot]:
        found.add(PROBE_SEEN)
        engine.message_log.add_message(PROBE_OBJECTS[seal.probe.form.source][3], INTERACT_LOOT)


def can_listen(game_map: GameMap) -> bool:
    """True if there is something to be heard at the sealed door that has not been heard yet."""
    return is_shut(game_map) and game_map.seal.probe.spot is None and PROBE not in game_map.seal_findings


def can_probe(game_map: GameMap, x: int, y: int) -> bool:
    """True if there is something left to learn within reach of (x, y)."""
    from game.helpers import chebyshev

    if not is_shut(game_map) or PROBE in game_map.seal_findings:
        return False
    return chebyshev(x, y, *(game_map.seal.probe.spot or game_map.seal.door)) <= 1


def learn_from_probe(engine: Engine) -> None:
    """Take in what the thing by the door, or a sound from behind it, has to tell."""
    game_map = engine.game_map
    if PROBE not in game_map.seal_findings:
        game_map.seal_findings.add(PROBE)
        engine.message_log.add_message(game_map.seal.probe.form.finding, INTERACT_LOOT)


def threat_in_sight(engine: Engine) -> Entity | None:
    """A creature the player can see that is awake and would attack them."""
    from game.creatures import is_target, temperament_of

    return next(
        (
            e
            for e in engine.game_map.entities
            if e.ai is not None
            and is_target(e)
            and e.ai_state != "sleeping"
            and temperament_of(e).attacks_on_sight
            and engine.game_map.visible[e.x, e.y]
        ),
        None,
    )


def scan_seal(engine: Engine, x: int, y: int, scan_range: int, tier: int) -> None:
    """What a scan from (x, y) makes of the sealed room: all there is to learn in plain view, a little through walls."""
    from game.helpers import chebyshev

    game_map = engine.game_map
    if not is_shut(game_map):
        return
    seal, found = game_map.seal, game_map.seal_findings
    probed = seal.probe.spot or seal.door
    if game_map.visible[probed] and chebyshev(x, y, *probed) <= scan_range:
        learn_from_probe(engine)
    if min(chebyshev(x, y, *tile) for tile in seal.inside) > scan_range:
        return
    level, readings = (FULL, FULL_READINGS) if tier >= 2 else (BASIC, BASIC_READINGS)
    if level not in found and FULL not in found:
        found.add(level)
        engine.message_log.add_message(readings[STORY_BY_NAME[seal.story].reading], SCAN_MSG)


# ---- The occupant ----


def occupant_of(game_map: GameMap) -> Entity | None:
    """Whoever was sealed in here, if they are out of hiding and still alive."""
    return next(
        (e for e in game_map.entities if e.ai is not None and e.ai_config.get("sealed_in") and e.fighter.hp > 0), None
    )


def occupy(game_map: GameMap, rng: random.Random) -> Entity | None:
    """Put the occupant in the sealed room, as far from its door as there is space. Returns it, if there is one.

    Called when the bolt is drawn: until then nobody is there to wake, be
    seen, or be replaced along with the rest of a place's creatures.
    """
    from data.enemies import enemy_by_name
    from game.creatures import make_immune
    from game.factories import build_enemy
    from game.helpers import chebyshev

    seal = game_map.seal
    if seal is None or seal.occupant is None:
        return None
    free = [t for t in sorted(seal.inside) if game_map.is_walkable(*t) and not game_map.get_blocking_entity(*t)]
    if not free:
        return None
    occupant = build_enemy(enemy_by_name(seal.occupant), *max(free, key=lambda t: chebyshev(*t, *seal.door)), rng)
    occupant.ai_state = "wandering"
    # It has lasted this long in there: neither the vacuum nor the rush of air gets rid of it.
    occupant.ai_config["sealed_in"] = True
    make_immune(occupant, "vacuum")
    game_map.entities.append(occupant)
    game_map.invalidate_entity_index()
    return occupant


def warn_of_occupant(engine: Engine, occupant: Entity | None) -> None:
    """Say so if there was somebody behind the door that has just opened."""
    if occupant is not None:
        engine.message_log.add_message("Something moves in there!", WARNING)
