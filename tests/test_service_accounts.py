"""A medic's supplies and a trader's credit belong to the place, so leaving and coming back changes neither."""

from __future__ import annotations

import json
import random

import pytest

from data.enemies import ENEMIES, enemy_by_name
from engine.game_state import Engine
from game.creatures import offer_service, restore_accounts
from game.factories import build_enemy, build_item_entity
from tests.conftest import find_location, make_arena, new_game
from ui.tactical_state import TacticalState
from web.save_load import dict_to_engine, engine_to_dict


def _keeper(engine, species: str):
    """The *species* living here, moving one in if this visit's draw left it out."""
    found = next((e for e in engine.game_map.entities if e.name == species), None)
    if found is None:
        x, y = engine.player.x, engine.player.y
        found = build_enemy(enemy_by_name(species), x, y, random.Random(0))
        engine.game_map.entities.append(found)
        engine.game_map.invalidate_entity_index()
        restore_accounts(engine.game_map, engine.current_state.location.accounts)
    return found


def _visit(engine, location):
    engine.push_state(TacticalState(location=location, depth=0))


def _heal_once(engine, medic) -> int:
    engine.player.fighter.hp = 1
    offer_service(engine, medic)
    return engine.player.fighter.hp - 1


def _sell(engine, trader, name: str = "Med-kit") -> None:
    from data.items import item_definition
    from ui.trade_state import TradeState

    engine.player.inventory.append(build_item_entity(item_definition(name)))
    TradeState(trader).sell(engine, len(engine.player.inventory) - 1)


def _reload(engine) -> Engine:
    fresh = Engine()
    dict_to_engine(json.loads(json.dumps(engine_to_dict(engine))), fresh)
    return fresh


def test_a_medic_does_not_restock_between_visits():
    engine, _ = new_game(1)
    station = find_location(engine, "starbase")
    healed = 0
    for _ in range(6):
        _visit(engine, station)
        healed += _heal_once(engine, _keeper(engine, "Medic Drone"))
        engine.pop_state()
    service = enemy_by_name("Medic Drone").service
    assert healed == service.uses * service.strength


def test_credit_is_still_there_on_the_next_visit():
    engine, _ = new_game(1)
    station = find_location(engine, "starbase")
    _visit(engine, station)
    _sell(engine, _keeper(engine, "Trader Bot"))
    credit = _keeper(engine, "Trader Bot").ai_config["credit"]
    engine.pop_state()
    _visit(engine, station)
    assert credit > 0
    assert _keeper(engine, "Trader Bot").ai_config["credit"] == credit


def test_spent_credit_does_not_come_back():
    from ui.trade_state import TradeState

    engine, _ = new_game(1)
    station = find_location(engine, "starbase")
    _visit(engine, station)
    trader = _keeper(engine, "Trader Bot")
    _sell(engine, trader)
    TradeState(trader).buy(engine, trader.ai_config["stock"].index("Med-kit"))
    engine.pop_state()
    _visit(engine, station)
    assert _keeper(engine, "Trader Bot").ai_config["credit"] == 0


def test_killing_the_medic_does_not_bring_a_restocked_one():
    engine, _ = new_game(1)
    station = find_location(engine, "starbase")
    _visit(engine, station)
    medic = _keeper(engine, "Medic Drone")
    for _ in range(enemy_by_name("Medic Drone").service.uses):
        _heal_once(engine, medic)
    engine.game_map.entities.remove(medic)
    engine.game_map.invalidate_entity_index()
    engine.pop_state()
    _visit(engine, station)
    assert _heal_once(engine, _keeper(engine, "Medic Drone")) == 0


@pytest.mark.parametrize("leave_first", [True, False], ids=["saved at the helm", "saved mid-mission"])
def test_a_reload_keeps_supplies_and_credit(leave_first):
    engine, _ = new_game(1)
    station = find_location(engine, "starbase")
    _visit(engine, station)
    _heal_once(engine, _keeper(engine, "Medic Drone"))
    _sell(engine, _keeper(engine, "Trader Bot"))
    charges = _keeper(engine, "Medic Drone").ai_config["charges"]
    credit = _keeper(engine, "Trader Bot").ai_config["credit"]
    if leave_first:
        engine.pop_state()

    loaded = _reload(engine)
    _visit(loaded, find_location(loaded, "starbase"))

    assert _keeper(loaded, "Medic Drone").ai_config["charges"] == charges < enemy_by_name("Medic Drone").service.uses
    assert _keeper(loaded, "Trader Bot").ai_config["credit"] == credit > 0


def test_a_save_from_before_accounts_were_kept_still_loads():
    engine, _ = new_game(1)
    data = json.loads(json.dumps(engine_to_dict(engine)))
    for system in data["galaxy"]["systems"].values():
        for location in system["locations"]:
            location.pop("accounts", None)
    loaded = Engine()
    dict_to_engine(data, loaded)
    _visit(loaded, find_location(loaded, "starbase"))
    assert _keeper(loaded, "Medic Drone").ai_config["charges"] == enemy_by_name("Medic Drone").service.uses


def test_each_place_keeps_its_own_accounts():
    engine, _ = new_game(1)
    station, colony = find_location(engine, "starbase"), find_location(engine, "colony")
    _visit(engine, station)
    _heal_once(engine, _keeper(engine, "Medic Drone"))
    engine.pop_state()
    _visit(engine, colony)
    assert _keeper(engine, "Medic Drone").ai_config["charges"] == enemy_by_name("Medic Drone").service.uses


def test_restoring_accounts_leaves_other_creatures_alone():
    game_map = make_arena()
    rat = build_enemy(enemy_by_name("Rat"), 2, 2, random.Random(0))
    game_map.entities.append(rat)
    before = dict(rat.ai_config)
    restore_accounts(game_map, {"Medic Drone": {"charges": 0}})
    assert rat.ai_config == before


def test_a_place_never_holds_two_creatures_sharing_an_account():
    """Accounts are kept per species, so a species that keeps one must be alone of its kind."""
    for enemy in ENEMIES:
        if enemy.service is not None:
            assert enemy.max_per_place == 1, enemy.name
