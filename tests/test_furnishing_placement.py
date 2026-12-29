"""Wall furnishings hang on walls, and what lives in a place leaves its mark there."""

from __future__ import annotations

from functools import cache

import numpy as np
import pytest

from game.creatures import temperament_of
from game.helpers import chebyshev
from world import tile_types
from world.dungeon_gen import generate_dungeon

PLACES = ("derelict", "starbase", "colony", "asteroid")


@cache
def _places(loc_type: str):
    """Shared between tests: look, don't touch."""
    options = {"sealed": True} if loc_type == "derelict" else {}
    return [
        generate_dungeon(width=120, height=42, seed=seed, loc_type=loc_type, depth=seed % 5, **options)[0]
        for seed in range(50)
    ]


@pytest.mark.parametrize("loc_type", PLACES)
def test_nothing_is_mounted_on_a_door_a_window_a_switch_or_a_hole(loc_type):
    working_parts = {
        int(getattr(tile_types, name)["tile_id"]): name
        for name in (
            "door_closed",
            "door_open",
            "door_sealed",
            "structure_window",
            "airlock_floor",
            "airlock_ext_closed",
            "airlock_switch_off",
            "hull_breach",
            "space",
        )
    }
    for seed, game_map in enumerate(_places(loc_type)):
        for thing in game_map.entities:
            if thing.interactable and thing.ai is None:
                tile = int(game_map.tiles["tile_id"][thing.x, thing.y])
                assert tile not in working_parts, f"seed {seed}: {thing.name} on {working_parts[tile]}"
                assert (
                    game_map.tiles["walkable"][thing.x, thing.y] or not game_map.tiles["transparent"][thing.x, thing.y]
                )


@pytest.mark.parametrize("loc_type", ["derelict", "starbase", "asteroid"])
def test_there_are_still_furnishings_on_the_walls(loc_type):
    on_walls = sum(
        1
        for game_map in _places(loc_type)
        for e in game_map.entities
        if e.interactable and e.ai is None and not game_map.tiles["walkable"][e.x, e.y]
    )
    assert on_walls >= 10


def test_every_airlock_still_has_its_switch():
    for loc_type in ("derelict", "starbase"):
        for seed, game_map in enumerate(_places(loc_type)):
            for airlock in game_map.airlocks:
                assert airlock["switch"] is not None, f"{loc_type} seed {seed}"


def _stained(game_map) -> list[tuple[int, int]]:
    fg = game_map.tiles["light"]["fg"].astype(int)
    floor = game_map.tiles["tile_id"] == int(tile_types.floor["tile_id"])
    red = (fg[..., 0] >= 90) & (fg[..., 1] < 60) & (fg[..., 2] < 60)
    return [tuple(spot) for spot in np.argwhere(floor & red).tolist()]


class TestBloodstainsAboard:
    def test_there_are_some_and_only_where_something_hunts(self):
        ships = 0
        for seed, game_map in enumerate(_places("derelict")):
            traces = set(game_map.seal.trace.tiles) if game_map.seal else set()
            stains = [spot for spot in _stained(game_map) if spot not in traces]
            hunters = [e for e in game_map.entities if e.ai is not None and temperament_of(e).attacks_on_sight]
            ships += bool(stains)
            for x, y in stains:
                assert any(chebyshev(x, y, e.x, e.y) <= 2 for e in hunters), f"seed {seed} at {(x, y)}"
        assert ships >= 10

    def test_none_can_be_taken_for_the_trail_to_a_sealed_room(self):
        for seed, game_map in enumerate(_places("derelict")):
            if game_map.seal is None:
                continue
            for x, y in _stained(game_map):
                if (x, y) not in game_map.seal.trace.tiles:
                    assert chebyshev(x, y, *game_map.seal.door) > 9, f"seed {seed}"

    def test_the_same_seed_stains_the_same_deck(self):
        again = generate_dungeon(width=120, height=42, seed=3, loc_type="derelict", depth=3, sealed=True)[0]
        assert _stained(again) == _stained(_places("derelict")[3])
