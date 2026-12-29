"""Sealed rooms: a side room somebody bolted from the corridor, where the best things aboard are kept.

See docs/design/sealed-rooms.md.
"""

from __future__ import annotations

import random
from dataclasses import dataclass

import numpy as np

from data.interactables import interactable_by_name
from data.items import TRADE_VALUES
from game.entity import Entity
from world import tile_types
from world.dungeon_gen.rooms import Pos, RectRoom
from world.dungeon_gen.spawning import _make_interactable
from world.game_map import GameMap
from world.grid import CARDINALS, NEIGHBOURS_8, bfs, walkable

# How many of the most valuable things aboard are kept in a sealed room.
PRIZES = 3
# Anything smaller is a cupboard, not a room.
_MIN_TILES = 6


@dataclass(frozen=True, slots=True)
class Seal:
    """A room behind a sealed door, and every tile that can only be reached through that door."""

    door: Pos
    room: RectRoom
    inside: frozenset[Pos]


def place_seal(
    game_map: GameMap,
    rooms: list[RectRoom],
    exit_pos: Pos,
    sealable: frozenset[str],
    wall_tile: np.ndarray,
    seed: int | None,
) -> None:
    """Seal one of the *rooms* with a *sealable* label, if a single door cuts any of them off from the exit.

    Draws from its own random stream, and changes nothing about the place but
    the door, the windows it could be seen through and which containers hold what.
    """
    rng = random.Random(f"seal:{seed}" if seed is not None else None)
    choices = _sealable_rooms(game_map, rooms, exit_pos, sealable)
    if not choices:
        return
    seal = rng.choice(choices)
    game_map.tiles[seal.door] = tile_types.door_sealed
    game_map.seal = seal
    _plate_windows(game_map, seal, _reach(game_map, exit_pos, seal.door), wall_tile)
    _move_prize(game_map, seal, rng)


def _reach(game_map: GameMap, start: Pos, shut: Pos) -> dict[Pos, int]:
    """Every tile that can be walked to from *start*, opening any door but the one at *shut*."""
    standable = walkable(game_map)
    tile_ids, closed_id = game_map.tiles["tile_id"], int(tile_types.door_closed["tile_id"])

    def enterable(x: int, y: int) -> bool:
        if (x, y) == shut:
            return False
        return standable(x, y) or (game_map.in_bounds(x, y) and int(tile_ids[x, y]) == closed_id)

    reached, _ = bfs([start], enterable, steps=NEIGHBOURS_8)
    return reached


def _sealable_rooms(game_map: GameMap, rooms: list[RectRoom], exit_pos: Pos, sealable: frozenset[str]) -> list[Seal]:
    """Every way to seal a room of this place."""
    tile_ids = game_map.tiles["tile_id"]
    airlock_id = int(tile_types.airlock_floor["tile_id"])
    airless = game_map.airless_tiles()
    standable = walkable(game_map)
    occupied = {(e.x, e.y) for e in game_map.entities}
    seals: list[Seal] = []
    for x, y in np.argwhere(tile_ids == int(tile_types.door_closed["tile_id"])).tolist():
        door = (x, y)
        if door in occupied:
            continue
        beside = [(x + dx, y + dy) for dx, dy in CARDINALS if standable(x + dx, y + dy)]
        outside = _reach(game_map, exit_pos, door)
        corridor = [tile for tile in beside if tile in outside]
        room_side = [tile for tile in beside if tile not in outside]
        if not corridor or not room_side:
            continue
        inside = frozenset(_reach(game_map, room_side[0], door))
        shut_in = [r for r in rooms if any((i, j) in inside for i in _span(r.x1, r.x2) for j in _span(r.y1, r.y2))]
        if len(inside) < _MIN_TILES or len(shut_in) != 1 or shut_in[0].label not in sealable:
            continue
        if any(int(tile_ids[tile]) == airlock_id for tile in inside):
            continue  # another way out
        if airless[room_side[0]] and not airless[corridor[0]]:
            continue  # opening it would drag the player in
        seals.append(Seal(door, shut_in[0], inside))
    return seals


def _span(low: int, high: int) -> range:
    """The coordinates strictly between two walls."""
    return range(low + 1, high)


def _plate_windows(game_map: GameMap, seal: Seal, outside: dict[Pos, int], wall_tile: np.ndarray) -> None:
    """Cover every window through which somebody aboard could look into the sealed room."""
    window_id = int(tile_types.structure_window["tile_id"])
    for x, y in np.argwhere(game_map.tiles["tile_id"] == window_id).tolist():
        around = [(x + dx, y + dy) for dx, dy in NEIGHBOURS_8]
        if any(tile in seal.inside for tile in around) and any(tile in outside for tile in around):
            game_map.tiles[x, y] = wall_tile


def _worth(container: Entity) -> int:
    loot = container.interactable["loot"]
    return TRADE_VALUES.get(loot["name"], 0) if loot else -1


def _move_prize(game_map: GameMap, seal: Seal, rng: random.Random) -> None:
    """Swap the most valuable things in any container aboard into the containers of the sealed room."""
    holders = [e for e in game_map.entities if e.interactable and e.fighter is None]
    sealed_in = [e for e in holders if (e.x, e.y) in seal.inside]
    missing = PRIZES - len(sealed_in)
    if missing > 0:
        crates = _add_crates(game_map, seal, missing, rng)
        holders += crates
        sealed_in += crates
    prizes = [e for e in sorted(holders, key=_worth, reverse=True) if e.interactable["loot"]][:PRIZES]
    spare = [e for e in sealed_in if e not in prizes]
    for holder in (e for e in prizes if e not in sealed_in):
        if not spare:
            break
        other = spare.pop()
        holder.interactable["loot"], other.interactable["loot"] = (
            other.interactable["loot"],
            holder.interactable["loot"],
        )


def _add_crates(game_map: GameMap, seal: Seal, count: int, rng: random.Random) -> list[Entity]:
    """Put up to *count* empty crates in the sealed room, clear of its door."""
    taken = {(e.x, e.y) for e in game_map.entities}
    standable = walkable(game_map)
    clear = [
        (x, y)
        for x, y in sorted(seal.inside)
        if standable(x, y) and (x, y) not in taken and max(abs(x - seal.door[0]), abs(y - seal.door[1])) > 1
    ]
    crate = interactable_by_name("Crate")
    crates = [
        _make_interactable(x, y, crate.char, crate.color, crate.name, hazard=None, loot=None)
        for x, y in rng.sample(clear, min(count, len(clear)))
    ]
    game_map.entities += crates
    return crates
