"""Saves taken in the middle of something must reload to what live play would have led to.

Covers a save while a boarding craft is docked, things left lying at a place,
and a disconnect aboard a wreck, a mission or the player's own ship.
"""

from __future__ import annotations

import json
import random

import pytest

from engine.game_state import Engine
from game.actions import DropAction, PickupAction
from game.entity import Entity
from game.factories import build_enemy
from game.helpers import find_drop_tile
from game.interdiction import current_interdiction, resolve_if_cleared, tile_in_player_ship_region
from tests.conftest import enter_mission, enter_ship, make_heal_item, new_game
from tests.test_pirate_wreck import (
    _CORE_ID,
    _boarded_game,
    _cleared_wreck,
    _extract_core,
    _kill_pirates,
    _pirate_side,
    _visit,
    _wrecks,
)
from ui.game_over_state import GameOverState
from ui.strategic_state import StrategicState
from ui.tactical_state import TacticalState
from web.save_load import dict_to_engine, engine_to_dict, make_death_save_dict
from world import tile_types
from world.galaxy import Location

pytestmark = pytest.mark.usefixtures("pirates_never_miss")

_BREACH_ID = int(tile_types.hull_breach["tile_id"])


def _save(engine) -> dict:
    return json.loads(json.dumps(engine_to_dict(engine)))


def _load(data: dict) -> Engine:
    engine = Engine()
    dict_to_engine(data, engine)
    return engine


def _reload(engine) -> Engine:
    """What a player gets back after the server restarts under them."""
    return _load(_save(engine))


def _location(engine, name: str):
    return next(loc for s in engine.galaxy.systems.values() for loc in s.locations if loc.name == name)


def _mission_item(item_type: str, name: str) -> Entity:
    return Entity(name=name, char="n", blocks_movement=False, item={"type": item_type, "value": 1})


def _nav_unit() -> Entity:
    return _mission_item("nav_unit", "Navigation Unit")


def _dreadnought_core() -> Entity:
    return _mission_item("dreadnought_core", "Dreadnought Core")


def _types_in(items) -> list[str]:
    return [i.item["type"] for i in items if i.item]


def _floor_types(engine) -> list[str]:
    return _types_in(engine.game_map.entities)


# ---------------------------------------------------------------------------
# Hull damage while a boarding craft is docked
# ---------------------------------------------------------------------------


def _mites_chew_on_a_docked_arrival(seed: int):
    """A mite holes the hull on the jump that also brings a boarding craft. None if it could not dock."""
    engine, strategic = new_game(seed)
    engine.ship.fuel = engine.ship.max_fuel = 50
    engine.ship.add_cargo(Entity(name="Scrap", item={"type": "scrap", "value": 1}))
    engine.ship.stowaways = ["Hull Mite"]
    here = engine.galaxy.systems[engine.galaxy.current_system]
    strategic._arrive(engine, next(iter(here.connections)))
    assert engine.ship.hull == engine.ship.max_hull - 1
    return (engine, strategic) if current_interdiction(engine) else None


def _docked_arrivals(seeds=range(1, 21)):
    games = [game for seed in seeds if (game := _mites_chew_on_a_docked_arrival(seed))]
    assert len(games) > 10
    return games


class TestHullDamageWhileDocked:
    def test_the_breach_opens_in_the_players_hull(self):
        for engine, _ in _docked_arrivals():
            (breach,) = engine.ship.game_map.hull_breaches
            assert tile_in_player_ship_region(*breach, engine)

    def test_the_save_loads_with_the_breach_where_it_was(self):
        for engine, _ in _docked_arrivals():
            assert _reload(engine).ship.hull_breach_positions() == engine.ship.hull_breach_positions()

    def test_the_breach_stays_when_the_craft_is_gone(self):
        for engine, strategic in _docked_arrivals():
            before = engine.ship.hull_breach_positions()
            strategic._tear_free(engine, "gone")
            assert engine.ship.game_map.hull_breaches == before
            assert int(engine.ship.game_map.tiles["tile_id"][before[0]]) == _BREACH_ID

    def test_a_breach_patched_while_docked_stays_patched(self):
        engine, strategic = _docked_arrivals()[0]
        (breach,) = engine.ship.game_map.hull_breaches
        assert engine.ship.seal_hull_breach(*breach)
        strategic._tear_free(engine, "gone")
        assert engine.ship.game_map.hull_breaches == []
        assert engine.ship.hull == engine.ship.max_hull


# ---------------------------------------------------------------------------
# Things left at a place
# ---------------------------------------------------------------------------


def _mission_site(seed: int = 1):
    engine, _ = new_game(seed)
    location = engine.galaxy.systems[engine.galaxy.home_system].locations[0]
    engine.push_state(TacticalState(location=location, depth=2))
    return engine, location


def _drop(engine, item: Entity) -> None:
    engine.player.inventory.append(item)
    assert DropAction(engine.player.inventory.index(item)).perform(engine, engine.player)


def _give_to_creature(engine, item: Entity, *, stolen: bool) -> Entity:
    from data.enemies import enemy_by_name

    holder = build_enemy(enemy_by_name("Pirate"), engine.player.x, engine.player.y, random.Random(0))
    holder.inventory = [item]
    if stolen:
        holder.stolen_loot = [item]
    engine.game_map.entities.append(holder)
    return holder


def _revisit(engine, name: str, depth: int = 2) -> None:
    engine.push_state(TacticalState(location=_location(engine, name), depth=depth))


class TestThingsLeftBehind:
    @pytest.mark.parametrize("still_there", [True, False], ids=["disconnect", "left by the hatch"])
    def test_a_dropped_item_is_still_there_after_a_reload(self, still_there):
        engine, location = _mission_site()
        _drop(engine, _nav_unit())
        spot = next((e.x, e.y) for e in engine.game_map.entities if e.item and e.item["type"] == "nav_unit")
        if not still_there:
            engine.pop_state()
        engine = _reload(engine)
        _revisit(engine, location.name)
        assert [(e.x, e.y) for e in engine.game_map.entities if e.item and e.item["type"] == "nav_unit"] == [spot]

    @pytest.mark.parametrize("stolen", [True, False], ids=["stolen", "scavenged"])
    def test_a_mission_item_a_creature_holds_is_on_the_floor_after_a_reload(self, stolen):
        engine, location = _mission_site()
        _give_to_creature(engine, _nav_unit(), stolen=stolen)
        engine = _reload(engine)
        _revisit(engine, location.name)
        assert _floor_types(engine).count("nav_unit") == 1

    def test_stolen_goods_come_back_but_a_creatures_own_kit_does_not(self):
        engine, location = _mission_site()
        for name, stolen in (("Your Medkit", True), ("Its Medkit", False)):
            _give_to_creature(engine, make_heal_item(name), stolen=stolen)
        engine = _reload(engine)
        _revisit(engine, location.name)
        names = [e.name for e in engine.game_map.entities if e.item]
        assert names.count("Your Medkit") == 1
        assert "Its Medkit" not in names

    def test_an_item_is_not_duplicated_by_repeated_reloads(self):
        engine, location = _mission_site()
        _drop(engine, _nav_unit())
        generated = len([e for e in engine.game_map.entities if e.item])
        for _ in range(3):
            engine = _reload(engine)
            _revisit(engine, location.name)
        assert len([e for e in engine.game_map.entities if e.item]) == generated

    def test_an_item_picked_up_again_does_not_come_back(self):
        engine, location = _mission_site()
        _drop(engine, _nav_unit())
        engine = _reload(engine)
        _revisit(engine, location.name)
        item = next(e for e in engine.game_map.entities if e.item and e.item["type"] == "nav_unit")
        engine.game_map.entities.remove(item)
        engine = _reload(engine)
        _revisit(engine, location.name)
        assert "nav_unit" not in _floor_types(engine)

    def test_saving_leaves_the_holder_and_the_floor_alone(self):
        engine, _ = _mission_site()
        unit = _nav_unit()
        thief = _give_to_creature(engine, unit, stolen=True)
        before = list(engine.game_map.entities)
        _save(engine)
        assert engine.game_map.entities == before
        assert thief.inventory == [unit] and thief.stolen_loot == [unit]

    def test_a_dropped_item_survives_the_systems_depth_changing(self):
        engine, location = _mission_site()
        _drop(engine, _nav_unit())
        engine.pop_state()
        _revisit(engine, location.name, depth=1)
        assert _floor_types(engine).count("nav_unit") == 1

    def test_a_dropped_item_on_a_wreck_survives_a_reload(self):
        engine, _, wreck, _, _ = _cleared_wreck()
        _visit(engine, wreck)
        _drop(engine, _nav_unit())
        engine = _reload(engine)
        _visit(engine, _location(engine, wreck.name))
        assert _floor_types(engine).count("nav_unit") == 1


class TestItemsThePlaceWasGeneratedWith:
    """Picked up, used or moved, then left there again: a reload must not bring back the original."""

    @staticmethod
    def _found_item():
        """A mission somewhere with an item that wears lying on the floor since it was generated."""
        for seed in range(1, 30):
            engine, location = _mission_site(seed)
            item = next((e for e in engine.game_map.entities if e.item and "durability" in e.item), None)
            if item is not None:
                return engine, location, item
        raise AssertionError("no such item anywhere")

    @staticmethod
    def _floor(engine) -> list[tuple]:
        return sorted((e.name, e.x, e.y, sorted(e.item.items())) for e in engine.game_map.entities if e.item)

    def _pick_up(self, engine, item) -> None:
        engine.player.x, engine.player.y = item.x, item.y
        engine.game_map.invalidate_entity_index()
        assert PickupAction().perform(engine, engine.player)
        assert item in engine.player.inventory

    def _put_back(self, engine, item, x: int, y: int) -> None:
        engine.player.x, engine.player.y = x, y
        engine.game_map.invalidate_entity_index()
        assert DropAction(engine.player.inventory.index(item)).perform(engine, engine.player) == 1

    def _after_a_reload(self, engine, location):
        engine = _reload(engine)
        _revisit(engine, location.name)
        return engine

    def test_a_used_item_put_back_where_it_was_found_stays_used(self):
        engine, location, item = self._found_item()
        x, y = item.x, item.y
        self._pick_up(engine, item)
        item.item["durability"] -= 1
        self._put_back(engine, item, x, y)
        assert (item.x, item.y) == (x, y)
        floor = self._floor(engine)
        for _ in range(2):  # once from the live game, once from a game that was itself loaded
            engine = self._after_a_reload(engine, location)
            assert self._floor(engine) == floor

    def test_an_item_moved_to_another_spot_stays_there(self):
        engine, location, item = self._found_item()
        self._pick_up(engine, item)
        x, y = find_drop_tile(engine.game_map, *_other_room_centre(engine, item))
        self._put_back(engine, item, x, y)
        floor = self._floor(engine)
        assert self._floor(self._after_a_reload(engine, location)) == floor

    def test_an_item_taken_away_does_not_come_back(self):
        engine, location, item = self._found_item()
        self._pick_up(engine, item)
        floor = self._floor(engine)
        assert self._floor(self._after_a_reload(engine, location)) == floor

    def test_an_untouched_item_is_not_recorded(self):
        engine, location, _ = self._found_item()
        floor = self._floor(engine)
        data = _save(engine)
        assert _location(_load(data), location.name).left_items == []
        assert self._floor(self._after_a_reload(engine, location)) == floor


def _other_room_centre(engine, item: Entity) -> tuple[int, int]:
    """The room centre furthest from *item*."""
    rooms = next(entry["rooms"] for entry in engine.area_cache.values() if entry["game_map"] is engine.game_map)
    return max((room.center for room in rooms), key=lambda c: abs(c[0] - item.x) + abs(c[1] - item.y))


def _creatures(engine) -> list[Entity]:
    return [e for e in engine.game_map.entities if e.ai is not None]


class TestCreaturesAfterAReload:
    """A revisit finds the place lived in again, reload or not."""

    def _visited(self, times: int):
        engine, location = _mission_site()
        generated = len(_creatures(engine))
        assert generated
        for _ in range(times - 1):
            engine.pop_state()
            _revisit(engine, location.name)
        return engine, location, generated

    @pytest.mark.parametrize("visits", [1, 2, 3])
    def test_a_place_is_populated_however_often_it_was_visited(self, visits):
        engine, location, generated = self._visited(visits)
        engine.pop_state()
        engine = _reload(engine)
        _revisit(engine, location.name)
        assert len(_creatures(engine)) == generated

    def test_killing_everything_does_not_empty_it_for_good(self):
        engine, location, generated = self._visited(1)
        for creature in _creatures(engine):
            engine.game_map.entities.remove(creature)
        engine = _reload(engine)
        _revisit(engine, location.name)
        assert len(_creatures(engine)) == generated

    def test_searched_furnishings_stay_gone_when_the_creatures_come_back(self):
        engine, location, _ = self._visited(2)
        searched = next(e for e in engine.game_map.entities if e.interactable and e.ai is None)
        engine.game_map.entities.remove(searched)
        left = sorted((e.x, e.y, e.name) for e in engine.game_map.entities if e.interactable and e.ai is None)
        engine = _reload(engine)
        _revisit(engine, location.name)
        assert left == sorted((e.x, e.y, e.name) for e in engine.game_map.entities if e.interactable and e.ai is None)


# ---------------------------------------------------------------------------
# Disconnecting where leaving would have done something
# ---------------------------------------------------------------------------


class TestDisconnectAboardAWreck:
    def test_loot_does_not_come_back(self):
        engine, _, wreck, _, _ = _cleared_wreck()
        _visit(engine, wreck)
        xs, ys = (engine.game_map.tiles["tile_id"] == _CORE_ID).nonzero()
        _extract_core(engine, int(xs[0]), int(ys[0]))
        searched = next(e for e in engine.game_map.entities if e.interactable)
        engine.game_map.entities.remove(searched)
        left = len([e for e in engine.game_map.entities if e.interactable])
        engine = _reload(engine)
        _visit(engine, _location(engine, wreck.name))
        assert not (engine.game_map.tiles["tile_id"] == _CORE_ID).any()
        assert len([e for e in engine.game_map.entities if e.interactable]) == left


class TestDisconnectWithSalvageInThePack:
    def _carrying(self, *items: Entity):
        engine, _ = _mission_site()
        engine.player.inventory.extend(items)
        return engine

    def test_the_dreadnought_core_is_stowed_and_wins_the_game_at_home(self):
        engine = self._carrying(_dreadnought_core())
        galaxy = engine.galaxy
        away = next(iter(galaxy.systems[galaxy.home_system].connections))
        galaxy.arrive_at(away)
        galaxy.current_system = away
        engine = _reload(engine)
        assert _types_in(engine.ship.cargo) == ["dreadnought_core"]
        assert engine.saved_player["inventory"] == []
        engine.current_state._arrive(engine, engine.galaxy.home_system)
        assert isinstance(engine.current_state, GameOverState) and engine.current_state.victory

    def test_nav_units_and_fuel_are_handed_over_too(self):
        medkit = make_heal_item()
        engine = self._carrying(_nav_unit(), _mission_item("reactor_core", "Reactor Core"), medkit)
        fuel = engine.ship.fuel
        engine = _reload(engine)
        assert (engine.ship.nav_units, engine.ship.fuel) == (1, fuel + 1)
        assert [i.name for i in engine.saved_player["inventory"]] == [medkit.name]

    def test_the_live_session_keeps_carrying_it(self):
        core = _dreadnought_core()
        engine = self._carrying(core)
        _save(engine)
        assert engine.player.inventory == [core]
        assert engine.ship.cargo == []

    def test_a_core_kept_in_the_pack_at_the_helm_stays_there(self):
        engine = self._carrying()
        engine.pop_state()
        engine.saved_player["inventory"].append(_mission_item("reactor_core", "Reactor Core"))
        assert _types_in(_reload(engine).saved_player["inventory"]) == ["reactor_core"]


class TestDisconnectAboardTheShip:
    def test_stowaways_are_still_aboard(self):
        engine, _ = new_game(1)
        engine.ship.stowaways = ["Hull Mite", "Rat"]
        enter_ship(engine)
        assert sorted(_reload(engine).ship.stowaways) == ["Hull Mite", "Rat"]
        assert engine.ship.stowaways == []  # still out in the hold of the live session

    def test_a_dead_stowaway_is_gone(self):
        engine, _ = new_game(1)
        engine.ship.stowaways = ["Rat"]
        enter_ship(engine)
        rat = next(e for e in engine.game_map.entities if e.ai_config.get("aboard") == "stowaway")
        rat.fighter.hp = 0
        engine.game_map.entities.remove(rat)
        assert _reload(engine).ship.stowaways == []

    def _cleared_but_still_aboard(self):
        engine, _ = _boarded_game()
        enter_ship(engine)
        _extract_core(engine, *_pirate_side(engine, _CORE_ID))
        _kill_pirates(engine)
        return engine

    @pytest.mark.parametrize("noticed", [True, False], ids=["resolved", "killed this turn"])
    def test_a_cleared_craft_becomes_the_same_wreck_as_on_a_normal_exit(self, noticed):
        engine = self._cleared_but_still_aboard()
        if noticed:
            assert resolve_if_cleared(engine)
        loaded = _reload(engine)
        engine.pop_state()
        (expected,), (actual,) = _wrecks(engine), _wrecks(loaded)
        assert (actual.name, actual.visited, actual.wreck) == (expected.name, expected.visited, expected.wreck)

    def test_only_one_wreck_is_ever_left(self):
        engine = self._cleared_but_still_aboard()
        resolve_if_cleared(engine)
        engine = _reload(_reload(engine))
        enter_ship(engine)
        engine = _reload(engine)
        enter_ship(engine)
        engine.pop_state()
        assert len(_wrecks(engine)) == 1

    def test_saving_does_not_leave_a_wreck_in_the_live_session(self):
        engine = self._cleared_but_still_aboard()
        resolve_if_cleared(engine)
        _save(engine)
        assert _wrecks(engine) == []

    def test_a_craft_with_crew_leaves_no_wreck(self):
        engine, _ = _boarded_game()
        enter_ship(engine)
        engine = _reload(engine)
        assert _wrecks(engine) == []
        assert not current_interdiction(engine).resolved
        assert isinstance(engine.current_state, StrategicState)

    @pytest.mark.parametrize("aboard", [True, False], ids=["saved aboard", "saved at the helm"])
    def test_a_craft_cleared_after_a_reload_leaves_one_wreck(self, aboard):
        engine, _ = _boarded_game()
        if aboard:
            enter_ship(engine)
        engine = _reload(engine)
        enter_ship(engine)
        _kill_pirates(engine)
        engine.pop_state()
        for _ in range(2):
            enter_ship(engine)
            engine.pop_state()
        assert len(_wrecks(engine)) == 1


def test_creatures_can_breathe_where_the_players_changes_let_the_air_out():
    """A door left open vents a room for good; whoever lives there after a reload is equipped for it."""
    from game.creatures import is_immune

    checked = 0
    for name in ("Silent Hulk", "Drifting Barge", "Cold Freighter", "Old Tanker"):
        engine, _ = new_game()
        location = Location(name, "derelict", environment={"vacuum": 1})
        engine.galaxy.systems[engine.galaxy.home_system].locations.append(location)
        engine.push_state(TacticalState(location=location, depth=3))
        gm = engine.game_map
        gm.tiles[gm.tiles["tile_id"] == int(tile_types.door_closed["tile_id"])] = tile_types.door_open
        engine.pop_state()
        engine = _reload(engine)
        _revisit(engine, name, depth=3)
        gm = engine.game_map
        gm.recalculate_hazards()
        airless = gm.hazard_overlays["vacuum"]
        in_vacuum = [c for c in _creatures(engine) if airless[c.x, c.y]]
        checked += len(in_vacuum)
        assert [c.name for c in in_vacuum if not is_immune(c, "vacuum")] == []
    assert checked


class TestDriftingOff:
    """Nobody comes back from open space, so losing the connection out there must not bring them back."""

    def _adrift(self):
        from tests.conftest import enter_mission

        engine, _ = new_game(1)
        enter_mission(engine)
        engine.player.drifting = True
        engine.player.drift_direction = (1, 0)
        return engine

    def test_it_is_saved_as_the_death_it_is(self):
        loaded = _reload(self._adrift())
        assert isinstance(loaded.current_state, GameOverState)
        assert loaded.current_state.cause == "Lost to the void"
        assert not loaded.current_state.victory

    def test_with_a_screen_open_over_the_mission_too(self):
        from ui.inventory_state import InventoryState

        engine = self._adrift()
        engine.push_state(InventoryState())
        assert isinstance(_reload(engine).current_state, GameOverState)

    def test_a_death_already_under_way_keeps_its_own_cause(self):
        engine = self._adrift()
        engine.current_state._death_cause = "Slammed into the hull"
        assert _reload(engine).current_state.cause == "Slammed into the hull"

    def test_with_both_feet_on_the_floor_they_are_back_at_the_helm(self):
        engine = self._adrift()
        engine.player.drifting = False
        assert isinstance(_reload(engine).current_state, StrategicState)


class TestADeathThatIsStillFadingOut:
    """Whatever moment the server stops at, the player reads what they would have read had it gone on."""

    @staticmethod
    def _dying(how: str):
        engine, _ = new_game(1)
        state = enter_mission(engine)
        if how == "drifting":
            engine.player.drifting = True
        else:
            state._handle_player_death(engine, "Mauled by a Feral Hound.")
        return engine

    @pytest.mark.parametrize("how", ["killed", "drifting"])
    def test_it_loads_as_a_death_not_as_a_failed_mission(self, how):
        screen = _reload(self._dying(how)).current_state
        assert isinstance(screen, GameOverState)
        assert (screen.title, screen.victory) == ("YOU DIED", False)
        assert screen.cause

    def test_a_mission_ended_by_the_player_is_still_a_failed_mission(self):
        assert _load(make_death_save_dict()).current_state.title == "MISSION FAILED"
