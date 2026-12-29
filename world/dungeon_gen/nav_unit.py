"""Where a derelict keeps its navigation unit: far enough in that finding it means exploring the ship."""

from __future__ import annotations

import random

from world import tile_types
from world.dungeon_gen.rooms import Pos, RectRoom
from world.dungeon_gen.spawning import _make_interactable
from world.game_map import GameMap
from world.grid import NEIGHBOURS_8, bfs, walkable

# Fewest steps from the exit to the unit, on any ship big enough to allow it.
NAV_UNIT_MIN_STEPS = 20

_TERMINAL = ("&", (0, 255, 200), "Nav Terminal")
_NAV_UNIT_LOOT = {"char": "\u2302", "color": [0, 255, 200], "name": "Navigation Unit", "type": "nav_unit", "value": 1}


def _steps_from(game_map: GameMap, start: Pos) -> dict[Pos, int]:
    """Steps from *start* to every tile that can be walked to, opening doors on the way."""
    standable = walkable(game_map)
    closed_id = int(tile_types.door_closed["tile_id"])
    tile_ids = game_map.tiles["tile_id"]

    def enterable(x: int, y: int) -> bool:
        return standable(x, y) or (game_map.in_bounds(x, y) and int(tile_ids[x, y]) == closed_id)

    steps, _ = bfs([start], enterable, steps=NEIGHBOURS_8)
    return steps


def _pick_spot(game_map: GameMap, rooms: list[RectRoom], exit_pos: Pos, rng: random.Random) -> Pos | None:
    """A tile in a random room far from the exit or, on a ship with none, the farthest tile there is."""
    steps = _steps_from(game_map, exit_pos)
    taken = {(e.x, e.y) for e in game_map.entities}
    standable = walkable(game_map)
    inside = [
        [
            (x, y)
            for x in range(room.x1 + 1, room.x2)
            for y in range(room.y1 + 1, room.y2)
            if (x, y) in steps and (x, y) != exit_pos and standable(x, y)
        ]
        for room in rooms
    ]
    free = [[spot for spot in spots if spot not in taken] for spots in inside]
    # The entrance is never far enough, however big it is.
    far = [distant for spots in free[1:] if (distant := [s for s in spots if steps[s] >= NAV_UNIT_MIN_STEPS])]
    if far:
        return rng.choice(rng.choice(far))
    # Sharing a tile with a furnishing beats leaving a ship without its unit.
    fallback = [s for spots in free for s in spots] or [s for spots in inside for s in spots]
    return max(fallback, key=steps.__getitem__, default=None)


def place_nav_unit(game_map: GameMap, rooms: list[RectRoom], exit_pos: Pos, seed: int | None) -> None:
    """Install a terminal holding the navigation unit somewhere the player has to walk to.

    Draws from its own random stream, so holding a unit changes nothing else about a ship.
    """
    rng = random.Random(f"nav_unit:{seed}" if seed is not None else None)
    spot = _pick_spot(game_map, rooms, exit_pos, rng)
    if spot is not None:
        game_map.entities.append(_make_interactable(*spot, *_TERMINAL, hazard=None, loot=dict(_NAV_UNIT_LOOT)))
