"""Mission items (nav units, the Dreadnought core) can never be destroyed or put out of the player's reach."""

from __future__ import annotations

import random

import pytest

from data.enemies import enemy_by_name
from game.actions import MeleeAction
from game.entity import Entity, Fighter
from game.factories import build_enemy
from game.loadout import Loadout
from game.turn import advance_turn
from tests.conftest import force_rng, make_arena, make_creature, make_engine, make_heal_item
from world import tile_types

MISSION_TYPES = ("nav_unit", "dreadnought_core")


def _mission_item(item_type: str = "nav_unit", x: int = 0, y: int = 0) -> Entity:
    return Entity(x=x, y=y, name="Mission Thing", blocks_movement=False, item={"type": item_type, "value": 1})


# ---- Theft ----


def _pickpocketed(*pack: Entity):
    """The player after a pirate's hit that steals something if anything can be stolen."""
    engine = make_engine()
    player = engine.player
    player.loadout = Loadout()
    player.inventory.extend(pack)
    pirate = build_enemy(enemy_by_name("Pirate"), 4, 5, random.Random(0))
    pirate.inventory = []
    engine.game_map.entities.append(pirate)
    force_rng(engine, 0.0)
    MeleeAction(player).perform(engine, pirate)
    return engine, player, pirate


@pytest.mark.parametrize("item_type", MISSION_TYPES)
def test_a_mission_item_cannot_be_stolen(item_type):
    item = _mission_item(item_type)
    engine, player, pirate = _pickpocketed(item)
    assert player.inventory == [item]
    assert pirate.inventory == []
    assert not any("snatches" in text for text, _ in engine.message_log.messages)


def test_a_thief_takes_something_else_instead():
    item, medkit = _mission_item(), make_heal_item()
    _, player, pirate = _pickpocketed(item, medkit)
    assert player.inventory == [item]
    assert pirate.inventory == [medkit]


# ---- The carrier is killed ----


def _killed_in_a_cluttered_corridor(*carried: Entity):
    """Kill a carrier whose own tile and every tile around it already hold an item."""
    engine = make_engine()
    gm = engine.game_map
    carrier = make_creature(x=5, y=4, hp=1)
    carrier.inventory = list(carried)
    gm.entities.append(carrier)
    for x in range(4, 7):
        for y in range(3, 6):
            litter = make_heal_item()
            litter.x, litter.y = x, y
            gm.entities.append(litter)
    MeleeAction(carrier).perform(engine, engine.player)
    assert carrier not in gm.entities
    return engine


@pytest.mark.parametrize("item_type", MISSION_TYPES)
def test_a_killed_carrier_drops_it_even_where_the_floor_is_full(item_type):
    item = _mission_item(item_type)
    engine = _killed_in_a_cluttered_corridor(item)
    assert engine.game_map.entities.count(item) == 1
    assert engine.game_map.is_walkable(item.x, item.y)


def test_ordinary_loot_is_dropped_once():
    engine = make_engine()
    medkit = make_heal_item()
    carrier = make_creature(x=5, y=4, hp=1)
    carrier.inventory = [medkit]
    engine.game_map.entities.append(carrier)
    MeleeAction(carrier).perform(engine, engine.player)
    assert engine.game_map.entities.count(medkit) == 1


# ---- Blown out through a breach ----


def _adrift(item: Entity, direction: tuple[int, int]):
    """An arena floating in space, with *item* already outside and drifting."""
    engine = make_engine()
    gm = make_arena(20, 12)
    gm.tiles[14:, :] = tile_types.space
    gm.tiles[13, 1:11] = tile_types.wall
    gm.has_space = True
    engine.game_map = gm
    engine.player.fighter = Fighter(50, 50, 0, 1)
    gm.entities.append(engine.player)
    item.x, item.y = 17, 5
    item.drifting, item.drift_direction = True, direction
    gm.entities.append(item)
    for _ in range(10):
        advance_turn(engine)
    return engine


@pytest.mark.parametrize("direction", [(1, 0), (-1, 0)], ids=["off the map", "into the hull"])
@pytest.mark.parametrize("item_type", MISSION_TYPES)
def test_a_loose_mission_item_lost_to_space_ends_up_back_on_the_floor(item_type, direction):
    item = _mission_item(item_type)
    engine = _adrift(item, direction)
    assert engine.game_map.entities.count(item) == 1
    assert engine.game_map.is_walkable(item.x, item.y)
    assert (item.drifting, item.decompression_moves) == (False, 0)
    assert any("Mission Thing" in text and "back aboard" in text for text, _ in engine.message_log.messages)


@pytest.mark.parametrize("direction", [(1, 0), (-1, 0)], ids=["off the map", "into the hull"])
def test_an_ordinary_item_lost_to_space_is_gone(direction):
    medkit = make_heal_item()
    engine = _adrift(medkit, direction)
    assert medkit not in engine.game_map.entities
