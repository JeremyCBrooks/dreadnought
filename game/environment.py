"""Environment hazard system: per-turn resource drain and damage."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

import numpy as np

from data.colors import HAZARD_ENV_DAMAGE, NEUTRAL
from game.epitaph import hurt_player
from game.hazards import apply_hp_damage
from game.helpers import with_article
from world.grid import bfs, walkable

if TYPE_CHECKING:
    from engine.game_state import Engine
    from game.entity import Entity
    from game.suit import Suit
    from world.game_map import GameMap

# Environment types that modify gameplay but don't deal damage per tick.
NON_DAMAGING_HAZARDS = {"low_gravity"}

# Hazards that apply globally (not per-tile).
GLOBAL_HAZARDS = {"low_gravity"}

# Hazards that are purely spatial: they ONLY apply where an overlay marks
# affected tiles.  If the overlay doesn't exist (no active sources) the
# hazard has no effect - it never falls back to global application.
SPATIAL_HAZARDS = {"vacuum"}


def has_low_gravity(engine: Engine) -> bool:
    """Return True if the current environment has active low gravity."""
    env = getattr(engine, "environment", None)
    if not env:
        return False
    return env.get("low_gravity", 0) > 0


# ---------------------------------------------------------------------------
# Explosive decompression
# ---------------------------------------------------------------------------

DECOMPRESSION_RANGE = 10
DECOMPRESSION_TILES_PER_STEP = 3
# HP the player gives up to catch the edge of a breach instead of being blown out of it.
CLING_DAMAGE = 4
# Most HP being slammed into something costs.
MAX_SLAM_DAMAGE = 3


def drags_out(game_map: GameMap, door: tuple[int, int], standing: tuple[int, int]) -> bool:
    """True if opening the closed *door* would drag whoever is at *standing* all the way out into space.

    That is through a breach the door leads to, or through the door itself if
    it is the outer one of an airlock.
    """
    from world import tile_types

    game_map.recalculate_hazards()
    vacuum = game_map.hazard_overlays.get("vacuum")
    if vacuum is not None and vacuum[standing]:
        return False  # no air on this side to rush out
    ways_out = game_map.vacuum_sources()
    if int(game_map.tiles["tile_id"][door]) == int(tile_types.airlock_ext_closed["tile_id"]):
        ways_out.append(door)
    clear = walkable(game_map)
    distance, _ = bfs(ways_out, lambda x, y: (x, y) == door or clear(x, y), max_distance=DECOMPRESSION_RANGE - 1)
    return standing in distance


def bfs_toward_breach(
    game_map: GameMap,
    sources: list[tuple[int, int]],
    max_distance: int | None = None,
) -> tuple[dict[tuple[int, int], tuple[int, int]], dict[tuple[int, int], int]]:
    """BFS from breach *sources*, returning pull-direction and distance for each
    reachable tile.

    Returns ``(pull_dirs, distances)`` where:
    - ``pull_dirs``: ``{(x, y): (dx, dy)}`` direction to move toward nearest
      breach source (following walkable corridors).
    - ``distances``: ``{(x, y): int}`` BFS distance from nearest breach source.
    """
    starts = [s for s in sources if game_map.in_bounds(*s)]
    dist, parent = bfs(starts, walkable(game_map), max_distance=max_distance)
    # Pull direction: one step back along the search, toward the breach.
    # Source tiles have none (the entity is already at the breach).
    pull_dirs = {
        pos: (0, 0) if origin is None else (origin[0] - pos[0], origin[1] - pos[1]) for pos, origin in parent.items()
    }
    return pull_dirs, dist


def _find_pressure_boundary(
    game_map: GameMap,
    newly_exposed: np.ndarray,
    vacuum_overlay: np.ndarray | None,
) -> list[tuple[int, int]]:
    """Find tiles at the pressure boundary: newly-exposed tiles adjacent to
    old vacuum (the opening where air starts rushing through)."""
    if vacuum_overlay is None:
        return []

    old_vacuum = vacuum_overlay & ~newly_exposed
    boundary: list[tuple[int, int]] = []
    xs, ys = np.where(newly_exposed)
    for i in range(len(xs)):
        x, y = int(xs[i]), int(ys[i])
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nx, ny = x + dx, y + dy
            if game_map.in_bounds(nx, ny) and old_vacuum[nx, ny]:
                boundary.append((x, y))
                break
    return boundary


def _bfs_decompression_reach(
    game_map: GameMap,
    boundary: list[tuple[int, int]],
    old_vacuum: np.ndarray,
    max_distance: int = DECOMPRESSION_RANGE,
) -> dict[tuple[int, int], int]:
    """BFS from pressure boundary into the pressurized side.

    Returns ``{(x, y): distance}`` for tiles within *max_distance* of the
    boundary, excluding tiles that were already vacuum.
    """
    pressurised = walkable(game_map)
    # Don't expand into old vacuum (already depressurized)
    dist, _ = bfs(boundary, lambda x, y: pressurised(x, y) and not old_vacuum[x, y], max_distance=max_distance)
    return dist


def _can_be_dragged(entity: Entity) -> bool:
    """True for loose items and for creatures, unless they are fixed in place or pass for something that is."""
    from game.creatures import is_disguised

    if entity.fighter is None:
        return entity.item is not None
    config = entity.ai_config or {}
    return not is_disguised(entity) and config.get("move_speed") != 0 and not config.get("braced")


def trigger_decompression(
    engine: Engine,
    breach_sources: list[tuple[int, int]],
    newly_exposed: np.ndarray,
) -> dict[tuple[int, int], tuple[int, int]]:
    """Tag entities in decompression range for pull toward breach.

    Air flows from the pressurized side through the opening (pressure
    boundary) across the vacuum area and out the breach.  Range is measured
    from the **opening**, not the breach - an entity 3 tiles from a door is
    affected even if the breach is 20 tiles away on the far side.

    Returns the pull-direction map so callers can store it for subsequent
    ``process_decompression_step`` calls.
    """
    game_map = engine.game_map
    vacuum_overlay = game_map.hazard_overlays.get("vacuum")

    # Pull directions: unlimited BFS from breach through all walkable tiles
    pull_dirs, breach_dist = bfs_toward_breach(game_map, breach_sources)

    # Range limiting: BFS from pressure boundary into pressurized side
    boundary = _find_pressure_boundary(game_map, newly_exposed, vacuum_overlay)
    old_vacuum = (vacuum_overlay & ~newly_exposed) if vacuum_overlay is not None else None
    if old_vacuum is not None and boundary:
        reach = _bfs_decompression_reach(game_map, boundary, old_vacuum)
    else:
        # No pressure boundary (direct opening to space, or first event).
        # Fall back to range from breach source.
        reach = {pos: d for pos, d in breach_dist.items() if d <= DECOMPRESSION_RANGE}

    tagged = 0
    for entity in list(game_map.entities):
        if not _can_be_dragged(entity):
            continue
        # Skip entities already in vacuum (no pressure differential)
        if vacuum_overlay is not None and vacuum_overlay[entity.x, entity.y] and not newly_exposed[entity.x, entity.y]:
            continue
        pos = (entity.x, entity.y)
        # Must be within decompression range of the pressure boundary
        if pos not in reach:
            continue
        # Must have a valid pull direction toward breach
        if pos not in pull_dirs or pull_dirs[pos] == (0, 0):
            continue

        # Enough moves to reach breach + 1 to exit into space
        entity.decompression_moves = min(breach_dist.get(pos, 0) + 1, DECOMPRESSION_RANGE)
        entity.decompression_direction = pull_dirs[pos]
        tagged += 1

    if tagged:
        engine.message_log.add_message(
            "EXPLOSIVE DECOMPRESSION!",
            (255, 50, 50),
        )
    return pull_dirs


def process_decompression_step(
    game_map: GameMap,
    entity: Entity,
    pull_directions: dict[tuple[int, int], tuple[int, int]],
    hurt: Callable[[int], None] | None = None,
    hold_on: Callable[[], bool] | None = None,
) -> None:
    """Move *entity* up to DECOMPRESSION_TILES_PER_STEP tiles toward breach.

    Being slammed into something costs 1 HP per move it had left, up to
    ``MAX_SLAM_DAMAGE``, taken with *hurt* if given (the player's losses are
    accounted for: see game.epitaph). At the brink of space *hold_on* is its
    chance to stay put.
    """
    from world import tile_types

    space_tid = int(tile_types.space["tile_id"])

    def slam() -> None:
        damage = min(entity.decompression_moves, MAX_SLAM_DAMAGE)
        if hurt is not None:
            hurt(damage)
        elif entity.fighter:
            apply_hp_damage(entity.fighter, damage)
        entity.decompression_moves = 0

    for _ in range(DECOMPRESSION_TILES_PER_STEP):
        if entity.decompression_moves <= 0:
            break

        pos = (entity.x, entity.y)
        direction = pull_directions.get(pos, entity.decompression_direction)
        if direction == (0, 0):
            # At breach source - find adjacent space tile to blow entity out
            for adx, ady in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                ax, ay = entity.x + adx, entity.y + ady
                if game_map.in_bounds(ax, ay) and game_map.tiles["tile_id"][ax, ay] == space_tid:
                    direction = (adx, ady)
                    break
            else:
                direction = entity.decompression_direction
        if direction == (0, 0):
            entity.decompression_moves = 0
            break

        dx, dy = direction
        nx, ny = entity.x + dx, entity.y + dy

        # Check bounds first
        if not game_map.in_bounds(nx, ny):
            slam()
            break

        # Allow decompression to blow entity into space
        if game_map.tiles["tile_id"][nx, ny] == space_tid:
            if hold_on is not None and hold_on():
                entity.decompression_moves = 0
                break
            entity.x = nx
            entity.y = ny
            entity.drifting = True
            entity.drift_direction = direction
            entity.decompression_moves = 0
            game_map.invalidate_entity_index()
            break

        if not game_map.tiles["walkable"][nx, ny]:
            # Try perpendicular slide
            slid = False
            for sdx, sdy in ((dy, dx), (-dy, -dx)):
                snx, sny = entity.x + sdx, entity.y + sdy
                if (
                    game_map.in_bounds(snx, sny)
                    and game_map.tiles["walkable"][snx, sny]
                    and not game_map.get_blocking_entity(snx, sny)
                ):
                    entity.x = snx
                    entity.y = sny
                    entity.decompression_moves -= 1
                    game_map.invalidate_entity_index()
                    slid = True
                    break
            if not slid:
                slam()
            continue

        # Check for blocking entity
        blocker = game_map.get_blocking_entity(nx, ny)
        if blocker and blocker is not entity:
            slam()
            break

        # Move
        entity.x = nx
        entity.y = ny
        entity.decompression_moves -= 1
        game_map.invalidate_entity_index()


def _affects_tile(
    game_map: GameMap,
    hazard_type: str,
    x: int,
    y: int,
) -> bool:
    """Return True if *hazard_type* affects the tile at (*x*, *y*).

    Global hazards always affect every tile.  Spatial hazards require an
    overlay with the tile marked.  Other hazards fall back to global when
    no overlay exists.
    """
    if hazard_type in GLOBAL_HAZARDS:
        return True
    overlay = game_map.hazard_overlays.get(hazard_type)
    if overlay is not None:
        return bool(overlay[x, y])
    # Spatial hazards require an overlay; no overlay = no effect.
    return hazard_type not in SPATIAL_HAZARDS


def _exposure(hazard_type: str, suit: Suit) -> str:
    """The cause of a death from *hazard_type*, pointing out a suit that was never any use against it."""
    cause = "Suffocated in the vacuum" if hazard_type == "vacuum" else f"Killed by the {hazard_type.replace('_', ' ')}"
    if hazard_type in suit.resistances:
        return cause
    lacks = "carries no oxygen" if hazard_type == "vacuum" else "is no protection"
    return f"{cause} in {with_article(suit.name)}, which {lacks}"


def _hazards_here(engine: Engine) -> list[str]:
    """The hazards that do damage where the player stands."""
    engine.game_map.recalculate_hazards()
    return [
        hazard_type
        for hazard_type, severity in (engine.environment or {}).items()
        if hazard_type not in NON_DAMAGING_HAZARDS
        and severity > 0
        and _affects_tile(engine.game_map, hazard_type, engine.player.x, engine.player.y)
    ]


def exposure_next_turn(engine: Engine) -> int:
    """HP that apply_environment_tick is about to take from a player who stays where they are."""
    if engine.suit is None:
        return 0
    return sum(not engine.suit.has_protection(hazard_type) for hazard_type in _hazards_here(engine))


def apply_environment_tick(engine: Engine) -> None:
    """Apply one turn of environment effects to the player.

    Per-tile hazards (e.g. vacuum) only affect the player if the overlay
    marks their position.  Global hazards (e.g. low_gravity) always apply.
    """
    if not engine.player or not engine.player.fighter:
        return
    suit = engine.suit
    if not engine.environment or not suit:
        return

    import debug

    for hazard_type in _hazards_here(engine):
        if debug.DISABLE_OXYGEN:
            if suit.has_protection(hazard_type):
                continue
        elif suit.drain_pool(hazard_type):
            continue
        # No resistance or pool depleted: deal 1 HP per turn
        if debug.GOD_MODE:
            continue
        hurt_player(engine, 1, _exposure(hazard_type, suit))
        engine.message_log.add_message(
            f"WARNING: {hazard_type.replace('_', ' ').title()}! Taking damage!",
            HAZARD_ENV_DAMAGE,
        )


def apply_environment_tick_entity(engine: Engine, entity: Entity) -> None:
    """Apply per-tile hazard damage to a non-player entity (enemies have no suit).

    Non-organic entities (bots, drones) are immune to vacuum, and any
    creature may be immune to more (see game.creatures.is_immune).
    """
    from game.creatures import is_immune

    if not entity.fighter or entity.fighter.hp <= 0:
        return
    if entity is engine.player:
        return

    env = engine.environment
    if not env:
        return

    engine.game_map.recalculate_hazards()
    ex, ey = entity.x, entity.y

    for hazard_type, severity in env.items():
        if hazard_type in NON_DAMAGING_HAZARDS:
            continue
        if severity <= 0:
            continue
        if is_immune(entity, hazard_type):
            continue
        if not _affects_tile(engine.game_map, hazard_type, ex, ey):
            continue

        apply_hp_damage(entity.fighter, 1)
        if entity.fighter.hp <= 0:
            break

    if entity.fighter.hp <= 0:
        engine.message_log.add_message(
            f"The {entity.name} succumbs to the environment!",
            NEUTRAL,
        )
        from game.death import die

        die(engine, entity)
