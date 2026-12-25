"""Once in a system the ship picks up any navigation unit there, so finding one is a journey and not a lottery."""

from __future__ import annotations

import json

import pytest

from engine.game_state import Engine
from game.actions import InteractAction, PickupAction
from game.salvage import nav_unit_hint
from tests.conftest import new_game, render_collecting
from ui.galaxy_map_state import GalaxyMapState
from ui.strategic_state import StrategicState
from ui.tactical_state import TacticalState
from web.save_load import dict_to_engine, engine_to_dict


def _signal(engine):
    """The nearest place that holds a navigation unit, and its system."""
    galaxy = engine.galaxy
    while True:
        for system in galaxy.systems.values():
            for location in system.locations:
                if location.has_nav_unit:
                    return system, location
        galaxy.arrive_at(min(galaxy._unexplored_frontier))


def _board(engine, system, location) -> TacticalState:
    state = TacticalState(location=location, depth=system.depth)
    engine.push_state(state)
    for creature in [e for e in engine.game_map.entities if e.ai]:
        engine.game_map.entities.remove(creature)
    engine.game_map.invalidate_entity_index()
    return state


def _take_the_unit(engine) -> None:
    player, game_map = engine.player, engine.game_map
    holder = next(
        e for e in game_map.entities if e.interactable and (e.interactable.get("loot") or {}).get("type") == "nav_unit"
    )
    holder.interactable["hazard"] = None
    player.x, player.y = holder.x - 1, holder.y
    assert InteractAction(1, 0).perform(engine, player)
    assert any(item.item["type"] == "nav_unit" for item in player.inventory)


def _heard(engine) -> int:
    return sum("navigation signal" in text for text, _ in engine.message_log.messages)


class TestArriving:
    def test_the_ship_names_the_place(self):
        engine, strategic = new_game(1)
        system, location = _signal(engine)
        strategic._arrive(engine, system.name, interdictable=False)
        assert any("navigation signal" in t and location.name in t for t, _ in engine.message_log.messages)

    def test_silence_means_there_is_none(self):
        engine, strategic = new_game(1)
        quiet = next(s for s in engine.galaxy.systems.values() if not any(loc.has_nav_unit for loc in s.locations))
        strategic._arrive(engine, quiet.name, interdictable=False)
        assert _heard(engine) == 0

    def test_nothing_is_heard_once_the_ship_has_all_it_needs(self):
        engine, strategic = new_game(1)
        system, _ = _signal(engine)
        engine.ship.nav_units = engine.ship.max_nav_units
        strategic._arrive(engine, system.name, interdictable=False)
        assert _heard(engine) == 0


class TestWhereItShows:
    def _printed(self, state, engine) -> str:
        return "\n".join(text for _, _, text, *_ in render_collecting(state, engine))

    def test_in_the_list_of_places(self):
        engine, _ = new_game(1)
        system, _ = _signal(engine)
        engine.galaxy.current_system = system.name
        assert "nav signal" in self._printed(StrategicState(engine.galaxy), engine)

    def test_on_the_galaxy_map_only_for_systems_already_reached(self):
        engine, strategic = new_game(1)
        system, _ = _signal(engine)
        engine.galaxy._unexplored_frontier.add(system.name)
        engine.galaxy.current_system = engine.galaxy.home_system
        galaxy_map = GalaxyMapState(engine.galaxy)

        def marks() -> int:
            return sum(text == "!" for _, _, text, *_ in render_collecting(galaxy_map, engine))

        assert marks() == 0
        engine.galaxy._unexplored_frontier.discard(system.name)
        assert marks() == 1

    def test_the_hint_says_how_they_are_found(self):
        engine, _ = new_game(1)
        assert "signal" in nav_unit_hint(engine)


class TestGoingQuiet:
    def test_a_unit_taken_is_no_longer_heard(self):
        engine, _ = new_game(1)
        system, location = _signal(engine)
        _board(engine, system, location)
        _take_the_unit(engine)
        engine.pop_state()
        assert not location.nav_signal
        assert engine.ship.nav_units == 1

    def test_leaving_without_it_changes_nothing(self):
        engine, _ = new_game(1)
        system, location = _signal(engine)
        _board(engine, system, location)
        engine.pop_state()
        assert location.nav_signal

    def test_one_dropped_somewhere_is_heard_from_there(self):
        engine, _ = new_game(1)
        system, location = _signal(engine)
        _board(engine, system, location)
        _take_the_unit(engine)
        from game.actions import DropAction

        index = next(i for i, e in enumerate(engine.player.inventory) if e.item["type"] == "nav_unit")
        assert DropAction(index).perform(engine, engine.player)
        engine.pop_state()
        assert location.nav_signal
        assert engine.ship.nav_units == 0

    @pytest.mark.parametrize("taken", [True, False])
    def test_a_save_remembers(self, taken):
        engine, _ = new_game(1)
        system, location = _signal(engine)
        _board(engine, system, location)
        if taken:
            _take_the_unit(engine)
        engine.pop_state()
        loaded = Engine()
        dict_to_engine(json.loads(json.dumps(engine_to_dict(engine))), loaded)
        places = [loc for s in loaded.galaxy.systems.values() for loc in s.locations]
        assert next(loc for loc in places if loc.name == location.name).nav_signal is not taken

    def test_the_hermit_does_not_send_you_after_one_you_have(self):
        from game.creatures import _nav_hint
        from tests.conftest import make_creature

        engine, _ = new_game(1)
        system, location = _signal(engine)
        location.nav_signal = False
        _nav_hint(engine, make_creature(name="Hermit"))
        assert location.name not in engine.message_log.messages[-1][0]


def test_picking_one_up_off_the_floor_counts_too():
    engine, _ = new_game(1)
    system, location = _signal(engine)
    _board(engine, system, location)
    _take_the_unit(engine)
    unit = next(e for e in engine.player.inventory if e.item["type"] == "nav_unit")
    engine.player.inventory.remove(unit)
    unit.x, unit.y = engine.player.x, engine.player.y
    engine.game_map.entities.append(unit)
    engine.game_map.invalidate_entity_index()
    while unit not in engine.player.inventory:
        assert PickupAction().perform(engine, engine.player)
    engine.pop_state()
    assert not location.nav_signal
