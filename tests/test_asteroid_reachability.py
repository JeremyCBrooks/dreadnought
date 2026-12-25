"""Everywhere on an asteroid can be walked to from the hatch, and the caverns still have rough edges."""

from __future__ import annotations

import numpy as np
import pytest

from world import tile_types
from world.dungeon_gen import generate_dungeon
from world.game_map import GameMap
from world.grid import NEIGHBOURS_8, bfs, flood_fill_walkable, walkable

# Seeds whose later caverns used to wall off tunnels dug earlier, by map size.
_ONCE_CUT_OFF = [(1966, (80, 45)), (1966, (100, 60)), (662, (80, 45)), (662, (100, 60))]


def _asteroid(seed: int, size: tuple[int, int] = (80, 45)):
    return generate_dungeon(width=size[0], height=size[1], seed=seed, loc_type="asteroid", depth=2)


def _cut_off(game_map: GameMap, start: tuple[int, int]) -> np.ndarray:
    """Walkable tiles the player can't get to from *start*, stepping diagonally as they may."""
    return game_map.tiles["walkable"] & ~flood_fill_walkable(game_map, [start], steps=NEIGHBOURS_8)


@pytest.mark.parametrize(("seed", "size"), _ONCE_CUT_OFF)
def test_a_new_cavern_never_walls_off_an_older_tunnel(seed, size):
    game_map, _, exit_pos = _asteroid(seed, size)
    assert not _cut_off(game_map, exit_pos).any()


def test_no_asteroid_has_a_cut_off_corner():
    bad = []
    for seed in range(300):
        game_map, _, exit_pos = _asteroid(seed)
        if _cut_off(game_map, exit_pos).any():
            bad.append(seed)
    assert bad == []


def test_nothing_is_left_where_the_player_cannot_go():
    """A wall furnishing sits in the rock, so it needs a reachable tile beside it."""
    for seed in range(100):
        game_map, _, exit_pos = _asteroid(seed)
        reachable = flood_fill_walkable(game_map, [exit_pos], steps=NEIGHBOURS_8)
        for entity in game_map.entities:
            beside = reachable[max(entity.x - 1, 0) : entity.x + 2, max(entity.y - 1, 0) : entity.y + 2]
            assert reachable[entity.x, entity.y] or (entity.interactable and beside.any()), (seed, entity)


def test_caverns_keep_their_rough_edges():
    rough = 0
    for seed in range(20):
        game_map, rooms, _ = _asteroid(seed)
        rock = int(tile_types.rock_wall["tile_id"])
        rough += sum(bool((game_map.tiles["tile_id"][room.inner] == rock).any()) for room in rooms)
    assert rough > 60


class TestSearchSteps:
    """Hazards spread through sides only; walking may also cut corners."""

    @staticmethod
    def _corner_to_corner() -> GameMap:
        game_map = GameMap(4, 4)
        game_map.tiles[1, 1] = tile_types.floor
        game_map.tiles[2, 2] = tile_types.floor
        return game_map

    def test_a_search_does_not_cut_corners_unless_told_to(self):
        game_map = self._corner_to_corner()
        assert not flood_fill_walkable(game_map, [(1, 1)])[2, 2]
        assert (2, 2) not in bfs([(1, 1)], walkable(game_map))[0]

    def test_a_search_with_diagonal_steps_does(self):
        game_map = self._corner_to_corner()
        assert flood_fill_walkable(game_map, [(1, 1)], steps=NEIGHBOURS_8)[2, 2]
