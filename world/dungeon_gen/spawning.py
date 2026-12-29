"""Enemy, item and interactable spawning."""

from __future__ import annotations

import random
from collections import Counter
from dataclasses import asdict

from data.enemies import EnemyDef
from data.hazards import HAZARDS
from data.interactables import FLOOR_INTERACTABLES, interactable_by_name
from data.items import ITEMS, pick_item, pick_loot
from game.entity import Entity
from game.factories import build_enemy, build_item_entity
from world.dungeon_gen.rooms import RectRoom, _near_exit, _random_room_pos, _room_wall_positions
from world.game_map import GameMap
from world.grid import NEIGHBOURS_8, walkable

MAX_ENEMIES_PER_ROOM = 3
MAX_ENEMIES_PER_LEVEL = 12


def _can_spawn_at(
    game_map: GameMap,
    x: int,
    y: int,
    exit_pos: tuple[int, int] | None,
    *,
    allow_non_blocking: bool = False,
) -> bool:
    """Return True if something may be spawned on (x, y).

    The tile must be walkable floor away from the exit with nothing blocking
    it. Items and furnishings also need the tile clear of other non-blocking
    entities; enemies (``allow_non_blocking``) may stand on those.
    """
    if not game_map.in_bounds(x, y) or not game_map.tiles["walkable"][x, y]:
        return False
    if _near_exit(x, y, exit_pos) or game_map.get_blocking_entity(x, y) or game_map.is_sealed_off(x, y):
        return False
    return allow_non_blocking or not game_map.get_non_blocking_entity_at(x, y)


def _make_interactable(
    x: int,
    y: int,
    char: str,
    color: tuple[int, int, int],
    name: str,
    hazard: dict | None,
    loot: dict | None,
) -> Entity:
    """Build a searchable furnishing (locker, console, crate) with an optional hazard and loot."""
    return Entity(
        x=x,
        y=y,
        char=char,
        color=color,
        name=name,
        blocks_movement=False,
        interactable={"kind": name.lower(), "hazard": hazard, "loot": loot},
    )


# How far from the first member of a group the rest may spawn.
_GROUP_SPREAD = 2


def _spawn_enemies(
    room: RectRoom,
    game_map: GameMap,
    rng: random.Random,
    max_enemies: int = 2,
    exit_pos: tuple[int, int] | None = None,
    remaining: int | None = None,
    pool: list[EnemyDef] | None = None,
) -> int:
    """Spawn creatures drawn from *pool* into *room*; returns how many.

    Up to ``max_enemies`` encounters, each one creature or a whole group (a
    swarm, a pack). However they come, the room never holds more than
    ``MAX_ENEMIES_PER_ROOM`` creatures, nor the level more than *remaining*.
    """
    if not pool:
        return 0
    budget = MAX_ENEMIES_PER_ROOM if remaining is None else min(MAX_ENEMIES_PER_ROOM, remaining)
    spawned = 0
    for _ in range(rng.randint(0, min(max_enemies, budget))):
        if spawned >= budget:
            break
        x, y = _random_room_pos(room, rng)
        if not _can_spawn_at(game_map, x, y, exit_pos, allow_non_blocking=True):
            continue
        present = _species_count(game_map)
        available = [c for c in pool if room_for(c, present) > 0]
        if not available:
            break
        defn = rng.choices(available, weights=[c.spawn_weight for c in available])[0]
        if defn.realm == "space":
            # Space dwellers cling to the outside of the hull rather than the room.
            edge = _hull_edge(game_map)
            if not edge:
                continue
            x, y = rng.choice(edge)
        size = min(rng.randint(*defn.group), budget - spawned, room_for(defn, present))
        spawned += _spawn_group(defn, size, (x, y), game_map, rng, exit_pos)
    return spawned


def _fits_on_floor(game_map: GameMap, spot: tuple[int, int], exit_pos: tuple[int, int] | None) -> bool:
    return _can_spawn_at(game_map, *spot, exit_pos, allow_non_blocking=True)


def _fits_in_space(game_map: GameMap, spot: tuple[int, int], exit_pos: tuple[int, int] | None) -> bool:
    from world import tile_types

    x, y = spot
    return (
        game_map.in_bounds(x, y)
        and int(game_map.tiles["tile_id"][x, y]) == int(tile_types.space["tile_id"])
        and not game_map.get_blocking_entity(x, y)
    )


def _hull_edge(game_map: GameMap) -> list[tuple[int, int]]:
    """Open-space tiles touching the outside of the hull."""
    import numpy as np

    from world import tile_types

    space = game_map.tiles["tile_id"] == int(tile_types.space["tile_id"])
    solid = np.pad(~space, 1, constant_values=False)
    w, h = space.shape
    touching = np.zeros_like(space)
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            if dx or dy:
                touching |= solid[1 + dx : 1 + dx + w, 1 + dy : 1 + dy + h]
    xs, ys = np.nonzero(space & touching)
    return list(zip(xs.tolist(), ys.tolist(), strict=True))


def _species_count(game_map: GameMap) -> Counter:
    return Counter(e.ai_config.get("species") for e in game_map.entities if e.ai is not None)


def room_for(defn: EnemyDef, present: Counter) -> int:
    """How many more of *defn* a place can take, given who is *present* already."""
    if defn.max_per_place is None:
        return MAX_ENEMIES_PER_LEVEL
    return max(0, defn.max_per_place - present[defn.name])


def _spawn_group(
    defn: EnemyDef,
    size: int,
    leader_at: tuple[int, int],
    game_map: GameMap,
    rng: random.Random,
    exit_pos: tuple[int, int] | None,
) -> int:
    """Place *size* creatures of *defn*: the first at *leader_at*, the rest close by."""
    lx, ly = leader_at
    nearby = [
        (lx + dx, ly + dy)
        for dx in range(-_GROUP_SPREAD, _GROUP_SPREAD + 1)
        for dy in range(-_GROUP_SPREAD, _GROUP_SPREAD + 1)
        if (dx, dy) != (0, 0)
    ]
    rng.shuffle(nearby)
    spots = iter([leader_at, *nearby])
    fits = _fits_in_space if defn.realm == "space" else _fits_on_floor
    placed = 0
    while placed < size:
        spot = next((p for p in spots if fits(game_map, p, exit_pos)), None)
        if spot is None:
            break
        game_map.entities.append(build_enemy(defn, *spot, rng))
        placed += 1
    return placed


def _spawn_items(
    room: RectRoom,
    game_map: GameMap,
    rng: random.Random,
    max_items: int = 1,
    exit_pos: tuple[int, int] | None = None,
    depth: int = 0,
) -> None:
    for _ in range(rng.randint(0, max_items)):
        x, y = _random_room_pos(room, rng)
        if not _can_spawn_at(game_map, x, y, exit_pos):
            continue
        defn = pick_item(rng, depth, ITEMS)
        game_map.entities.append(build_item_entity(defn, x, y))


def _is_solid_wall(game_map: GameMap, x: int, y: int) -> bool:
    """True for a wall something can be mounted on: not a window, nor a door."""
    from world.tile_types import SHUT_DOOR_IDS

    tile = game_map.tiles[x, y]
    return not tile["walkable"] and not tile["transparent"] and int(tile["tile_id"]) not in SHUT_DOOR_IDS


def _spawn_interactables(
    room: RectRoom,
    game_map: GameMap,
    rng: random.Random,
    count: int = 1,
    hazard_chance: float = 0.2,
    wall_interactable_name: str | None = None,
    exit_pos: tuple[int, int] | None = None,
    depth: int = 0,
) -> None:
    floor_pool = list(FLOOR_INTERACTABLES)
    wall_defn = interactable_by_name(wall_interactable_name) if wall_interactable_name else None
    pool = floor_pool + ([wall_defn] if wall_defn else [])
    if not pool:
        return

    for _ in range(count):
        defn = rng.choice(pool)
        ch, color, name = defn.char, defn.color, defn.name
        is_wall = defn.placement == "wall"

        if is_wall:
            standable = walkable(game_map)
            candidates = [
                (wx, wy)
                for wx, wy in _room_wall_positions(room)
                if game_map.in_bounds(wx, wy)
                and _is_solid_wall(game_map, wx, wy)
                # A rough cavern wall can be thick: it must be within reach of somewhere to stand.
                and any(standable(wx + dx, wy + dy) for dx, dy in NEIGHBOURS_8)
                and not game_map.get_non_blocking_entity_at(wx, wy)
                and not _near_exit(wx, wy, exit_pos)
            ]
            if not candidates:
                continue
            x, y = rng.choice(candidates)
        else:
            x, y = _random_room_pos(room, rng)
            if not _can_spawn_at(game_map, x, y, exit_pos):
                continue

        hazard = None
        if rng.random() < hazard_chance:
            hazard = asdict(rng.choice(HAZARDS))
        loot = pick_loot(rng, depth) if rng.random() < 0.6 else None
        game_map.entities.append(_make_interactable(x, y, ch, color, name, hazard, loot))
