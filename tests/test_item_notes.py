"""Everything the player can carry says what it is for, wherever it can be looked at."""

from __future__ import annotations

import re

import pytest

from data.items import ITEMS, SCANNERS, item_by_name
from game.entity import Entity
from game.factories import build_item_entity
from game.item_notes import item_note
from game.player_state import starting_snapshot
from game.salvage import unload_mission_salvage
from tests.conftest import new_game, render_collecting
from ui.cargo_state import CargoState
from ui.inventory_state import InventoryState
from ui.tactical_state import TacticalState
from world.galaxy import Location

_CORE = {"type": "reactor_core", "value": 5}


def _note(name: str) -> str:
    return item_note(build_item_entity(item_by_name(name)).item)


def _mission():
    """A mission begun with what every run begins with."""
    engine, _ = new_game(1)
    engine.saved_player = starting_snapshot()
    engine.push_state(TacticalState(location=Location("X", "colony"), depth=0))
    return engine


def _shown(state, engine) -> str:
    text = " ".join(string for _, _, string, *_ in render_collecting(state, engine))
    return re.sub(r"\s+", " ", text)


class TestNotes:
    @pytest.mark.parametrize("definition", [*ITEMS, *SCANNERS], ids=lambda d: d.name)
    def test_everything_has_one(self, definition):
        note = item_note(build_item_entity(definition).item)
        assert len(note) > 10
        assert "{" not in note and "None" not in note

    @pytest.mark.parametrize("kind", ["reactor_core", "dreadnought_core", "nav_unit"])
    def test_so_does_everything_taken_from_a_ship(self, kind):
        assert len(item_note({"type": kind, "value": 5})) > 15

    def test_something_unknown_says_nothing(self):
        assert item_note({"type": "scrap", "value": 1}) == item_note(None) == ""

    def test_the_numbers_are_the_items_own(self):
        assert "5 HP" in _note("Med-kit") and "10 HP" in _note("Trauma Kit")
        assert "2 fuel" in _note("Fuel Cell")
        assert "5 fuel" in item_note(_CORE)
        assert "range 6" in _note("Pulse Rifle")

    def test_damage_is_what_an_unarmoured_target_takes(self):
        from game.loadout import recalc_melee_power

        engine = _mission()
        player = engine.player
        recalc_melee_power(player)
        weapon = next(item for item in player.loadout.all_items() if item.item["type"] == "weapon")
        assert f"{player.fighter.power} damage" in item_note(weapon.item)

    def test_a_fuel_cell_and_a_reactor_core_say_what_they_have_in_common(self):
        for note in (_note("Fuel Cell"), item_note(_CORE)):
            assert "ship" in note and "tank" in note


class TestWhereTheyShow:
    def test_the_inventory_describes_the_selected_item_only(self):
        engine = _mission()
        state = InventoryState()
        engine.push_state(state)
        items = [item for item, _ in state._combined_items(engine)]
        assert len(items) >= 2
        for i, item in enumerate(items):
            state.selected = i
            shown = _shown(state, engine)
            assert item_note(item.item) in shown
            assert sum(item_note(other.item) in shown for other in items) == 1

    def test_the_hold_does_too(self):
        engine, _ = new_game(1)
        engine.ship.cargo[:] = [build_item_entity(item_by_name("Fuel Cell"))]
        state = CargoState()
        engine.push_state(state)
        state._section = 1
        state.selected = 0
        assert _note("Fuel Cell") in _shown(state, engine)

    def test_a_trader_describes_what_is_for_sale(self):
        from tests.conftest import make_creature
        from ui.trade_state import TradeState

        engine = _mission()
        trader = make_creature(name="Trader Bot")
        trader.ai_config = {**(trader.ai_config or {}), "stock": ["Hull Patch"], "credit": 0}
        state = TradeState(trader)
        assert item_note(engine.player.inventory[0].item) in _shown(state, engine)
        state.column = "buy"
        assert _note("Hull Patch") in _shown(state, engine)

    def test_an_empty_pack_is_no_trouble(self):
        engine = _mission()
        engine.player.inventory.clear()
        engine.player.loadout = None
        assert "(empty)" in _shown(InventoryState(), engine)

    def test_looking_at_one_on_the_floor_describes_it(self):
        engine = _mission()
        player = engine.player
        cell = build_item_entity(item_by_name("Fuel Cell"), player.x, player.y)
        engine.game_map.entities.append(cell)
        engine.game_map.invalidate_entity_index()
        lines = [text for text, _ in engine.game_map.describe_at(player.x, player.y)]
        assert _note("Fuel Cell") in lines


class TestNoFuelIsWasted:
    @staticmethod
    def _bring_back(fuel: int):
        engine, strategic = new_game(1)
        engine.ship.fuel = fuel
        pack = [Entity(name="Reactor Core", item=dict(_CORE))]
        unload_mission_salvage(engine, pack)
        assert not pack
        return engine, strategic

    def test_a_core_that_fits_goes_straight_in(self):
        engine, _ = self._bring_back(5)
        assert engine.ship.fuel == 10 and not engine.ship.cargo

    @pytest.mark.parametrize("fuel", [6, 10])
    def test_one_that_does_not_is_kept_and_the_player_told(self, fuel):
        engine, _ = self._bring_back(fuel)
        assert engine.ship.fuel == fuel
        assert [item.name for item in engine.ship.cargo] == ["Reactor Core"]
        text = engine.message_log.messages[-1][0]
        assert "Reactor Core" in text and "hold" in text

    def test_it_is_used_when_the_tank_runs_low(self):
        from game.salvage import refuel_from_hold

        engine, _ = self._bring_back(8)
        engine.ship.fuel = 1
        refuel_from_hold(engine)
        assert engine.ship.fuel == 6 and not engine.ship.cargo

    def test_so_a_ship_with_one_in_the_hold_never_drifts(self):
        from tests.conftest import FakeEvent, key_for
        from ui.adrift_state import AdriftState

        engine, strategic = self._bring_back(10)
        engine.ship.fuel = 0
        strategic.focus = "navigation"
        strategic.ev_key(engine, FakeEvent(key_for(next(iter(strategic._connection_by_direction())))))
        assert not isinstance(engine.current_state, AdriftState)
        assert engine.ship.fuel > 0
