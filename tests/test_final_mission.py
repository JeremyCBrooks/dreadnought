"""The Dreadnought is a different ship every game, held by a garrison that can be worn down but never replaced."""

from __future__ import annotations

import json

import numpy as np
import pytest

from data.regions import region_at, region_of
from engine.game_state import Engine
from tests.conftest import new_game
from ui.tactical_state import TacticalState
from web.save_load import dict_to_engine, engine_to_dict
from world.galaxy import Location


def _at_the_dreadnought(seed: int = 1):
    engine, _ = new_game(seed)
    galaxy = engine.galaxy
    galaxy.spawn_dreadnought()
    system = galaxy.systems[galaxy.dreadnought_system]
    galaxy.current_system = system.name
    return engine, system.locations[0]


def _board(engine, location) -> TacticalState:
    state = TacticalState(location=location, depth=location.depth)
    engine.push_state(state)
    return state


def _guards(engine) -> list:
    return [e for e in engine.game_map.entities if e.ai]


def _tiles(seed: int, location=None) -> np.ndarray:
    engine, dreadnought = _at_the_dreadnought(seed)
    _board(engine, location or dreadnought)
    return engine.game_map.tiles["tile_id"].copy()


class TestADifferentShipEveryGame:
    def test_two_games_two_dreadnoughts(self):
        assert not np.array_equal(_tiles(1), _tiles(2))

    def test_the_same_game_always_has_the_same_one(self):
        assert np.array_equal(_tiles(1), _tiles(1))

    def test_so_do_ordinary_places_that_share_a_name(self):
        hulk = Location("Hulk", "derelict")
        assert not np.array_equal(_tiles(1, hulk), _tiles(2, hulk))

    @pytest.mark.parametrize("seed", range(1, 9))
    def test_its_core_is_always_there(self, seed):
        from world import tile_types

        assert (_tiles(seed) == int(tile_types.reactor_core["tile_id"])).any()


class TestTheGarrison:
    def test_it_does_not_depend_on_how_far_out_the_ship_was_found(self):
        near, far = Location("The Dreadnought", "derelict", depth=2), Location("The Dreadnought", "derelict", depth=9)
        near.is_dreadnought = far.is_dreadnought = True
        assert region_of(near, 2) is region_of(far, 9)

    def test_everywhere_else_it_does(self):
        assert region_of(Location("Hulk", "derelict"), 5) is region_at(5)

    def test_the_dead_stay_dead_and_nobody_new_turns_up(self):
        engine, dreadnought = _at_the_dreadnought()
        _board(engine, dreadnought)
        fallen, *survivors = _guards(engine)
        engine.game_map.entities.remove(fallen)
        engine.pop_state()
        _board(engine, dreadnought)
        assert {id(e) for e in _guards(engine)} == {id(e) for e in survivors}

    def test_a_save_remembers_the_dead(self):
        engine, dreadnought = _at_the_dreadnought()
        _board(engine, dreadnought)
        before = len(_guards(engine))
        for fallen in _guards(engine)[:3]:
            engine.game_map.entities.remove(fallen)
        engine.pop_state()
        loaded = Engine()
        dict_to_engine(json.loads(json.dumps(engine_to_dict(engine))), loaded)
        galaxy = loaded.galaxy
        _board(loaded, galaxy.systems[galaxy.dreadnought_system].locations[0])
        assert len(_guards(loaded)) == before - 3

    def test_an_ordinary_place_is_lived_in_again(self):
        engine, _ = new_game(1)
        place = next(
            loc for i in range(50) for loc in [Location(f"Hulk {i}", "derelict", depth=4)] if _populated(engine, loc)
        )
        _board(engine, place)
        for creature in _guards(engine):
            engine.game_map.entities.remove(creature)
        engine.pop_state()
        _board(engine, place)
        assert _guards(engine)


def _populated(engine, location) -> bool:
    _board(engine, location)
    count = len(_guards(engine))
    engine.pop_state()
    return count >= 5


def test_the_briefing_says_the_guards_are_not_replaced():
    from game.creatures import community_of

    _, dreadnought = _at_the_dreadnought()
    assert "not replaced" in community_of(dreadnought).report
