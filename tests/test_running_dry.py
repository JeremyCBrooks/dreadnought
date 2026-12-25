"""An empty tank is a bad place to be, so the game says what it means before the ship is set adrift."""

from __future__ import annotations

import tcod.event

from data.enemies import COMMUNITIES
from game.creatures import threat_level
from game.entity import Entity
from tests.conftest import FakeEvent, new_game
from ui.adrift_state import AdriftState

_ENTER, _ESC = tcod.event.KeySym.RETURN, tcod.event.KeySym.ESCAPE


def _out_of_fuel(cargo: tuple[Entity, ...] = ()):
    """A new game at the helm with an empty tank, just after trying to jump."""
    engine, strategic = new_game(1)
    engine.ship.fuel = 0
    engine.ship.cargo[:] = cargo
    strategic.focus = "navigation"
    _steer(engine, strategic)
    return engine, strategic


def _steer(engine, strategic) -> None:
    from tests.conftest import key_for

    direction = next(iter(strategic._connection_by_direction()))
    engine.current_state.ev_key(engine, FakeEvent(key_for(direction)))


def _text(engine) -> str:
    return " ".join(line for line, _ in engine.current_state.body(engine))


class TestBeingAsked:
    def test_nothing_happens_until_the_player_agrees(self):
        engine, _ = _out_of_fuel((Entity(name="Scrap", item={"type": "scrap", "value": 1}),))
        assert isinstance(engine.current_state, AdriftState)
        assert engine.galaxy.current_system == engine.galaxy.home_system
        assert len(engine.ship.cargo) == 1

    def test_thinking_better_of_it_costs_nothing(self):
        engine, strategic = _out_of_fuel()
        engine.current_state.ev_key(engine, FakeEvent(_ESC))
        assert engine.current_state is strategic
        assert engine.galaxy.current_system == engine.galaxy.home_system
        assert engine.ship.hull == engine.ship.max_hull

    def test_agreeing_sets_the_ship_adrift(self):
        engine, _ = _out_of_fuel()
        engine.current_state.ev_key(engine, FakeEvent(_ENTER))
        assert engine.galaxy.current_system != engine.galaxy.home_system

    def test_a_ship_with_fuel_is_not_asked(self):
        engine, strategic = new_game(1)
        strategic.focus = "navigation"
        _steer(engine, strategic)
        assert not isinstance(engine.current_state, AdriftState)
        assert engine.galaxy.current_system != engine.galaxy.home_system

    def test_nor_is_one_with_a_fuel_cell_in_the_hold(self):
        engine, _ = _out_of_fuel((Entity(name="Fuel Cell", item={"type": "fuel", "value": 2}),))
        assert not isinstance(engine.current_state, AdriftState)
        assert engine.galaxy.current_system != engine.galaxy.home_system


class TestWhatItSays:
    def test_that_there_is_no_choosing_where(self):
        assert "no say in where" in _text(_out_of_fuel()[0])

    def test_that_cargo_will_be_lost(self):
        text = _text(_out_of_fuel((Entity(name="Scrap", item={"type": "scrap", "value": 1}),))[0])
        assert "hold" in text and "hull" not in text

    def test_that_an_empty_hold_costs_hull(self):
        engine, _ = _out_of_fuel()
        assert f"leaving {engine.ship.max_hull - 1}/{engine.ship.max_hull}" in _text(engine)

    def test_that_it_would_be_the_end(self):
        engine, _ = _out_of_fuel()
        engine.ship.hull = 1
        assert "DESTROY YOUR SHIP" in _text(engine)

    def test_that_the_core_could_go(self):
        core = Entity(name="Dreadnought Core", item={"type": "dreadnought_core", "value": 99})
        assert "Dreadnought core" in _text(_out_of_fuel((core,))[0])

    def test_that_fuel_may_be_found_here_while_there_is_somewhere_to_look(self):
        engine, _ = _out_of_fuel()
        assert "not yet searched" in _text(engine)
        for location in engine.galaxy.systems[engine.galaxy.current_system].locations:
            location.visited = True
        assert "not yet searched" not in _text(engine)


def test_arriving_on_the_last_of_the_fuel_is_announced():
    engine, strategic = new_game(1)
    dest = next(iter(strategic.galaxy.systems[strategic.galaxy.current_system].connections))
    strategic._arrive(engine, dest, interdictable=False)
    assert not any("tank is empty" in text for text, _ in engine.message_log.messages)
    engine.ship.fuel = 0
    strategic._arrive(engine, dest, interdictable=False)
    assert any("tank is empty" in text for text, _ in engine.message_log.messages)


def test_the_places_that_kill_newcomers_say_so():
    """Pirate lairs near home killed about a third of simulated newcomers; nothing rated lower came close."""
    pirates = {"Pirate hideout", "Pirate den", "Raided"}
    for communities in COMMUNITIES.values():
        for community in communities:
            if community.min_depth == 0 and community.report and community.name != "Dreadnought guardians":
                assert (threat_level(community, 0) == "HIGH") is (community.name in pirates), community.name


def _fuel_cell() -> Entity:
    return Entity(name="Fuel Cell", item={"type": "fuel", "value": 2})


class TestFuelInTheHold:
    def test_it_does_not_slip_the_clamps_of_a_boarding_craft(self):
        """The ship once flew off still attached, and the next boarding made a save that could not be loaded."""
        from tests.conftest import dock_pirates
        from ui.break_away_state import BreakAwayState

        engine, strategic = new_game(1)
        interdiction = dock_pirates(engine)
        engine.ship.fuel = 0
        engine.ship.cargo[:] = [_fuel_cell()]
        strategic.focus = "navigation"
        _steer(engine, strategic)
        assert isinstance(engine.current_state, BreakAwayState)
        assert engine.galaxy.current_system == engine.galaxy.home_system
        engine.current_state.ev_key(engine, FakeEvent(_ENTER))
        assert engine.galaxy.current_system != engine.galaxy.home_system
        assert interdiction.resolved
        assert engine.ship.game_map is not interdiction.composite_map

    def test_it_is_burned_on_arrival_instead_of_a_false_alarm(self):
        engine, strategic = new_game(1)
        engine.ship.fuel = 0
        engine.ship.cargo[:] = [_fuel_cell()]
        dest = next(iter(strategic.galaxy.systems[strategic.galaxy.current_system].connections))
        strategic._arrive(engine, dest, interdictable=False)
        assert engine.ship.fuel == 2 and not engine.ship.cargo
        assert not any("tank is empty" in text for text, _ in engine.message_log.messages)
