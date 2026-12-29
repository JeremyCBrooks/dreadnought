"""One world tick after a player action: hazards, decompression, drift, enemies."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING

from game.death import die
from game.environment import (
    CLING_DAMAGE,
    apply_environment_tick,
    apply_environment_tick_entity,
    bfs_toward_breach,
    exposure_next_turn,
    process_decompression_step,
    trigger_decompression,
)
from game.epitaph import epitaph, hurt_player, kill_player
from game.hazards import apply_dot_effects, sickness_next_turn

if TYPE_CHECKING:
    from engine.game_state import Engine
    from game.entity import Entity

_RED = (255, 0, 0)
_GREY = (200, 200, 200)
_VOID = (180, 100, 255)

LOST_TO_VOID = "Lost to the void"
_DECOMPRESSED = "Crushed by explosive decompression"


def advance_turn(engine: Engine) -> str | None:
    """Advance the world one tick. Returns the player's epitaph if they died during it, else None."""
    engine.turn_counter += 1
    game_map = engine.game_map
    game_map.invalidate_entity_index()
    game_map.clear_fov_cache()

    apply_environment_tick(engine)
    apply_dot_effects(engine)
    if engine.player.fighter.hp <= 0:
        return epitaph(engine)

    _process_decompression(engine)
    if engine.player.fighter.hp <= 0:
        return epitaph(engine)

    _drift_player(engine)
    if engine.player.fighter.hp <= 0:
        return epitaph(engine)
    _drift_others(engine)

    game_map.invalidate_entity_index()
    _run_enemies(engine)

    if engine.player.fighter.hp <= 0:
        engine.message_log.add_message("You died.", _RED)
        return epitaph(engine)
    return None


def certain_harm(engine: Engine) -> int:
    """HP that the next turn will cost a player who stays put, whatever else happens in it."""
    import debug

    return 0 if debug.GOD_MODE else exposure_next_turn(engine) + sickness_next_turn(engine)


def lose_to_space(engine: Engine, entity: Entity) -> None:
    """Kill and remove an entity that drifted off the map or into a hull.

    It must end up dead, not merely off the map: rosters that outlive the
    map (boarding pirates) decide who is still a threat by HP. A loose
    mission item is never lost: it fetches up on the nearest floor.
    """
    from game.helpers import is_mission_item, put_down

    die(engine, entity, adrift=True)
    if is_mission_item(entity) and put_down(entity, engine.game_map, entity.x, entity.y):
        engine.message_log.add_message(f"The {entity.name} snags on the wreckage and is dragged back aboard.", _GREY)


def _process_decompression(engine: Engine) -> None:
    """Start any pending decompression, pull tagged entities, and clear those it crushed."""
    game_map = engine.game_map
    game_map.recalculate_hazards()
    pending = game_map.pending_decompression
    if pending:
        game_map.pull_directions = trigger_decompression(engine, pending["breach_sources"], pending["newly_exposed"])
        game_map.pending_decompression = None
    elif game_map.pull_directions is not None:
        # A hole may have been patched since, or a door shut: whatever is still open is where the air goes now.
        game_map.pull_directions, _ = bfs_toward_breach(game_map, game_map.vacuum_sources())

    pull_dirs = game_map.pull_directions
    if pull_dirs is not None:
        for entity in list(game_map.entities):
            if entity.decompression_moves > 0 and "vacuum" not in game_map.get_hazards_at(entity.x, entity.y):
                entity.decompression_moves = 0  # the hole was sealed, or a door shut: there is air here again
            if entity.decompression_moves > 0:
                if entity is engine.player:
                    hurt = partial(hurt_player, engine, cause=_DECOMPRESSED)
                    process_decompression_step(game_map, entity, pull_dirs, hurt, partial(_catch_the_edge, engine))
                else:
                    process_decompression_step(game_map, entity, pull_dirs)
        if not any(e.decompression_moves > 0 for e in game_map.entities):
            game_map.pull_directions = None

    for entity in list(game_map.entities):
        # One that went off as it died may already have finished another.
        if entity is engine.player or entity not in game_map.entities:
            continue
        if entity.fighter and entity.fighter.hp <= 0:
            engine.message_log.add_message(f"The {entity.name} is crushed by the decompression!", _GREY)
            die(engine, entity)


def _catch_the_edge(engine: Engine) -> bool:
    """The player's last chance before being blown into space. False if they are too badly hurt to take it."""
    if engine.player.fighter.hp <= CLING_DAMAGE:
        return False
    hurt_player(engine, CLING_DAMAGE, _DECOMPRESSED)
    engine.message_log.add_message(
        f"The rush of air drags you to the breach. You catch the edge and hang on! (-{CLING_DAMAGE} HP)", _RED
    )
    return True


def _is_space(engine: Engine, x: int, y: int) -> bool:
    from world import tile_types

    return engine.game_map.tiles["tile_id"][x, y] == int(tile_types.space["tile_id"])


def _drift_player(engine: Engine) -> None:
    """Carry a drifting player one tile, which may be the end of them."""
    player = engine.player
    if not player.drifting:
        return
    dx, dy = player.drift_direction
    nx, ny = player.x + dx, player.y + dy
    if not engine.game_map.in_bounds(nx, ny):
        engine.message_log.add_message("You drift beyond reach... lost to the void.", _RED)
        kill_player(engine, LOST_TO_VOID)
        return
    # Only space tiles are passable while drifting
    if not _is_space(engine, nx, ny):
        engine.message_log.add_message("You slam into the hull. The impact is fatal.", _RED)
        kill_player(engine, "Slammed into the hull")
        return
    player.x, player.y = nx, ny
    engine.message_log.add_message("You drift further into space...", _VOID)


def _drift_others(engine: Engine) -> None:
    for entity in list(engine.game_map.entities):
        if entity is engine.player or not entity.drifting:
            continue
        dx, dy = entity.drift_direction
        nx, ny = entity.x + dx, entity.y + dy
        if not engine.game_map.in_bounds(nx, ny):
            lose_to_space(engine, entity)
            continue
        if not _is_space(engine, nx, ny):
            lose_to_space(engine, entity)
            engine.message_log.add_message(f"The {entity.name} slams into the hull!", _GREY)
            continue
        entity.x, entity.y = nx, ny


def _run_enemies(engine: Engine) -> None:
    """Enemy AI turns, then per-tile hazard damage for whoever is still standing."""
    import debug

    if not debug.DISABLE_ENEMY_AI:
        for entity in list(engine.game_map.entities):
            if entity is engine.player:
                continue
            if entity.ai and entity.fighter and entity.fighter.hp > 0:
                entity.ai.perform(entity, engine)

    for entity in list(engine.game_map.entities):
        if entity is engine.player:
            continue
        if entity.fighter and entity.fighter.hp > 0:
            apply_environment_tick_entity(engine, entity)
