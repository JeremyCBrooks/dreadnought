"""Sealed rooms: a side room bolted from the corridor, with the best things aboard in it (see docs/design)."""

from __future__ import annotations

import json
import random
from collections import Counter, deque
from dataclasses import replace
from functools import cache

import numpy as np
import pytest
import tcod.event
import tcod.map

from data.enemies import COMMUNITIES, enemy_by_name
from data.items import TRADE_VALUES, item_by_name
from data.seals import (
    ALIVE,
    BASIC_READINGS,
    CAPTIVE,
    DOOR_CLUES,
    FULL_READINGS,
    HOARD,
    MALFUNCTION,
    MOVING,
    NOTHING,
    PROBE_OBJECTS,
    PROBES,
    QUARANTINE,
    STORIES,
    STORY_BY_NAME,
    TRACES,
)
from engine.game_state import Engine
from engine.message_log import MessageLog
from game.actions import BumpAction, InvestigateAction, ScanAction, ToggleDoorAction
from game.consumables import HULL_PATCH_RANGE, _breach_in_reach
from game.entity import Entity, Fighter
from game.helpers import chebyshev, is_diagonal_blocked, is_door_closed
from game.suit import Suit
from game.turn import advance_turn
from tests.conftest import FakeEvent, MockEngine, enter_ship, make_arena, make_creature, make_scanner, new_game
from ui.caution_state import CautionState
from ui.sealed_door_state import SealedDoorState
from ui.tactical_state import TacticalState
from web.save_load import dict_to_engine, engine_to_dict
from world import tile_types
from world.dungeon_gen import generate_dungeon, respawn_creatures
from world.dungeon_gen.seals import PRIZES
from world.galaxy import Location

K = tcod.event.KeySym
PATCH = "Hull Patch"
SEEDS = range(60)
SEALED, CLOSED, OPEN = (
    int(t["tile_id"]) for t in (tile_types.door_sealed, tile_types.door_closed, tile_types.door_open)
)


@cache
def _derelict(seed: int, sealed: bool = True, nav_unit: bool = False, depth: int = 2):
    """A generated derelict at the size the game uses. Shared between tests: look, don't touch."""
    return _fresh_derelict(seed, sealed=sealed, has_nav_unit=nav_unit, depth=depth)


def _fresh_derelict(seed: int, **options):
    return generate_dungeon(width=120, height=42, seed=seed, loc_type="derelict", **options)


def _sealed_derelicts(**options):
    """(seed, game_map, rooms, exit_pos) of every derelict in SEEDS that has a sealed room."""
    for seed in SEEDS:
        game_map, rooms, exit_pos = _derelict(seed, **options)
        if game_map.seal is not None:
            yield seed, game_map, rooms, exit_pos


def _reach(game_map, start, *, through_seal: bool = False) -> set[tuple[int, int]]:
    """Everywhere a player can walk to from *start*, opening ordinary doors, and sealed ones if they may."""

    def enterable(x: int, y: int) -> bool:
        if game_map.is_walkable(x, y) or is_door_closed(game_map, x, y):
            return True
        return through_seal and game_map.in_bounds(x, y) and int(game_map.tiles["tile_id"][x, y]) == SEALED

    seen, queue = {start}, deque([start])
    while queue:
        x, y = queue.popleft()
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                there = (x + dx, y + dy)
                if there in seen or not enterable(*there):
                    continue
                if dx and dy and is_diagonal_blocked(game_map, x, y, dx, dy):
                    continue
                seen.add(there)
                queue.append(there)
    return seen


def _containers(game_map) -> list[Entity]:
    return [e for e in game_map.entities if e.interactable and e.fighter is None]


def _loot(entities) -> list[str]:
    return [e.interactable["loot"]["name"] for e in entities if e.interactable["loot"]]


def _worth(name: str) -> int:
    return TRADE_VALUES.get(name, 0)


def _inside(game_map, exit_pos) -> set[tuple[int, int]]:
    return _reach(game_map, exit_pos, through_seal=True) - _reach(game_map, exit_pos) - {game_map.seal.door}


# ---------------------------------------------------------------------------
# Where the seal goes
# ---------------------------------------------------------------------------


class TestWhichRoom:
    def test_most_derelicts_have_one(self):
        assert sum(1 for _ in _sealed_derelicts()) >= 0.8 * len(SEEDS)

    def test_its_door_is_the_only_way_in(self):
        for seed, game_map, _, exit_pos in _sealed_derelicts():
            assert int(game_map.tiles["tile_id"][game_map.seal.door]) == SEALED
            assert tuple(game_map.seal.room.center) in _inside(game_map, exit_pos), f"seed {seed}"

    def test_there_is_exactly_one_sealed_door(self):
        for seed, game_map, _, _ in _sealed_derelicts():
            assert int((game_map.tiles["tile_id"] == SEALED).sum()) == 1, f"seed {seed}"

    def test_nothing_the_run_needs_is_behind_it(self):
        core = int(tile_types.reactor_core["tile_id"])
        for seed, game_map, rooms, exit_pos in _sealed_derelicts(nav_unit=True):
            room, inside = game_map.seal.room, _inside(game_map, exit_pos)
            assert room is not rooms[0] and room.label not in ("bridge", "engine_room"), f"seed {seed}"
            assert exit_pos not in inside
            for x, y in inside:
                beside = game_map.tiles["tile_id"][x - 1 : x + 2, y - 1 : y + 2]
                assert not (beside == core).any(), f"seed {seed}"

    def test_the_navigation_unit_is_found_without_opening_it(self):
        for seed, game_map, _, exit_pos in _sealed_derelicts(nav_unit=True):
            (holder,) = [e for e in _containers(game_map) if (e.interactable["loot"] or {}).get("type") == "nav_unit"]
            assert (holder.x, holder.y) in _reach(game_map, exit_pos), f"seed {seed}"

    def test_the_rest_of_the_ship_can_still_be_walked(self):
        for seed, game_map, _, exit_pos in _sealed_derelicts():
            everywhere = _reach(game_map, exit_pos, through_seal=True)
            open_ship = _reach(_derelict(seed, sealed=False)[0], exit_pos)
            assert everywhere == open_ship, f"seed {seed}"
            assert _reach(game_map, exit_pos) | _inside(game_map, exit_pos) | {game_map.seal.door} == everywhere

    def test_opening_it_never_lets_the_corridors_air_into_a_vented_room(self):
        """That would drag the player in, off their feet: only an airless corridor may lie outside an airless room."""
        for seed, game_map, _, exit_pos in _sealed_derelicts():
            airless = game_map.airless_tiles()
            x, y = game_map.seal.door
            inside = _inside(game_map, exit_pos)
            beside = [p for p in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)) if game_map.is_walkable(*p)]
            room_side = [p for p in beside if p in inside]
            corridor = [p for p in beside if p not in inside]
            assert room_side and corridor, f"seed {seed}"
            if any(airless[p] for p in room_side):
                assert all(airless[p] for p in corridor), f"seed {seed}"

    def test_nobody_can_look_in(self):
        """With real line of sight: windows are two tiles deep, and holes in the plating let sight in too."""
        for seed, game_map, _, exit_pos in _sealed_derelicts():
            room = np.zeros((game_map.width, game_map.height), dtype=bool)
            room[tuple(zip(*game_map.seal.inside, strict=True))] = True
            for tile in _reach(game_map, exit_pos):
                in_view = tcod.map.compute_fov(game_map.tiles["transparent"], tile, radius=0)
                assert not (in_view & room).any(), f"seed {seed} from {tile}"

    def test_the_room_always_has_air(self):
        for seed, game_map, _, _ in _sealed_derelicts():
            airless = game_map.airless_tiles()
            assert not any(airless[tile] for tile in game_map.seal.inside), f"seed {seed}"

    @pytest.mark.parametrize("way_out", [tile_types.airlock_floor, tile_types.hull_breach], ids=["airlock", "breach"])
    def test_a_room_with_another_way_out_is_never_chosen(self, way_out):
        from world.dungeon_gen.seals import _sealable_rooms

        sealable = frozenset({"crew_quarters", "cargo"})
        seed = next(seed for seed, _, _, _ in _sealed_derelicts())
        game_map, rooms, exit_pos = _fresh_derelict(seed, sealed=False, depth=2)
        before = _sealable_rooms(game_map, rooms, exit_pos, sealable)
        assert before
        game_map.tiles[next(iter(before[0].inside))] = way_out
        assert before[0].door not in [site.door for site in _sealable_rooms(game_map, rooms, exit_pos, sealable)]

    def test_nothing_is_mounted_on_the_door(self):
        for seed, game_map, _, _ in _sealed_derelicts():
            assert not [e for e in game_map.entities if (e.x, e.y) == game_map.seal.door], f"seed {seed}"

    def test_airlocks_still_open_onto_space(self):
        """These seeds had a room beside an airlock, whose way out was plated over with the windows."""
        space = int(tile_types.space["tile_id"])
        for seed in (*SEEDS, 192, 321, 514, 726, 1131, 1308, 2143):
            game_map, _, _ = _fresh_derelict(seed, sealed=True, depth=seed % 7)
            for airlock in game_map.airlocks:
                x, y = airlock["exterior_door"]
                around = [(x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)]
                assert space in [int(game_map.tiles["tile_id"][tile]) for tile in around], f"seed {seed}"

    def test_the_same_seed_seals_the_same_room(self):
        for seed in range(6):
            again, _, _ = _fresh_derelict(seed, sealed=True, depth=2)
            first = _derelict(seed)[0]
            assert (again.seal is None) == (first.seal is None)
            if first.seal is not None:
                assert again.seal.door == first.seal.door
                assert _loot(_containers(again)) == _loot(_containers(first))


class TestWhatSealingLeavesAlone:
    @pytest.mark.parametrize("seed", [123, 174, 266, *range(0, 60, 4)])
    def test_no_hole_in_the_hull_is_walled_up(self, seed):
        """Covering the windows of a room must not cover the way out of a breach beside it."""
        game_map, _, _ = _fresh_derelict(seed, sealed=True, breached=True, depth=2)
        space = int(tile_types.space["tile_id"])
        assert game_map.hull_breaches
        for x, y in game_map.hull_breaches:
            beside = ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1))
            assert space in [int(game_map.tiles["tile_id"][tile]) for tile in beside]

    @pytest.mark.parametrize("seed", [93, 116, 216, 1352, *range(0, 60, 4)])
    def test_the_only_patches_aboard_are_never_locked_in(self, seed):
        """Somebody in there may need one before the door is opened."""
        game_map, _, _ = _fresh_derelict(seed, sealed=True, depth=2)
        patches = [
            (e.x, e.y)
            for e in game_map.entities
            if ((e.interactable or {}).get("loot") or e.item or {}).get("type") == "hull_repair"
        ]
        assert not patches or game_map.seal is None or any(spot not in game_map.seal.inside for spot in patches)


class TestWhereThereIsNone:
    def test_unless_asked_for(self):
        assert _derelict(3, sealed=False)[0].seal is None

    @pytest.mark.parametrize("loc_type", ["starbase", "colony", "asteroid"])
    def test_in_other_kinds_of_place(self, loc_type):
        for seed in range(4):
            game_map, _, _ = generate_dungeon(width=120, height=42, seed=seed, loc_type=loc_type, sealed=True)
            assert game_map.seal is None
            assert not (game_map.tiles["tile_id"] == SEALED).any()

    def test_aboard_the_players_ship_or_a_wreck(self):
        from game.wreck import WreckRecord, build_wreck_map

        for seed in range(1, 6):
            engine, _ = new_game(seed)
            enter_ship(engine)
            assert not (engine.game_map.tiles["tile_id"] == SEALED).any()
            assert not (build_wreck_map(WreckRecord(ship_seed=seed))[0].tiles["tile_id"] == SEALED).any()

    def test_aboard_the_dreadnought(self):
        for i in range(8):
            engine, _ = new_game(1)
            location = Location(f"Hulk {i}", "derelict", environment={"vacuum": 1})
            location.is_dreadnought = True
            engine.push_state(TacticalState(location=location, depth=3))
            assert engine.game_map.seal is None


# ---------------------------------------------------------------------------
# What is inside
# ---------------------------------------------------------------------------


class TestThePrize:
    def test_the_best_things_in_any_container_are_in_there(self):
        for seed, game_map, _, exit_pos in _sealed_derelicts():
            inside = _inside(game_map, exit_pos)
            everything = sorted((_worth(name) for name in _loot(_containers(game_map)) if name != PATCH), reverse=True)
            held = [e for e in _containers(game_map) if (e.x, e.y) in inside]
            prize = sorted((_worth(name) for name in _loot(held) if name != PATCH), reverse=True)
            assert prize[:PRIZES] == everything[:PRIZES], f"seed {seed}"

    def test_a_hull_patch_is_never_locked_away(self):
        """Somebody in there may need it on this side of the door. So for every story, or its absence would tell."""
        outside_before = 0
        for seed, game_map, _, _ in _sealed_derelicts():
            for before in _containers(_derelict(seed, sealed=False)[0]):
                spot = (before.x, before.y)
                if spot in game_map.seal.inside or _loot([before]) != [PATCH]:
                    continue
                outside_before += 1
                (after,) = [e for e in _containers(game_map) if (e.x, e.y) == spot]
                assert _loot([after]) == [PATCH], f"seed {seed}"
        assert outside_before >= 10

    def test_it_was_moved_there_not_added(self):
        for seed, game_map, _, _ in _sealed_derelicts():
            before = _derelict(seed, sealed=False)[0]
            assert Counter(_loot(_containers(game_map))) == Counter(_loot(_containers(before))), f"seed {seed}"
            assert [e.name for e in game_map.entities if e.item] == [e.name for e in before.entities if e.item]

    def test_it_cannot_be_reached_from_outside(self):
        for seed, game_map, _, exit_pos in _sealed_derelicts():
            outside, inside = _reach(game_map, exit_pos), _inside(game_map, exit_pos)
            for holder in (e for e in _containers(game_map) if (e.x, e.y) in inside):
                around = {(holder.x + dx, holder.y + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
                assert not around & outside, f"seed {seed}: {holder}"

    def test_nobody_lives_in_there(self):
        for seed, game_map, _, exit_pos in _sealed_derelicts():
            inside = _inside(game_map, exit_pos)
            assert not [e for e in game_map.entities if e.ai and (e.x, e.y) in inside], f"seed {seed}"

    def test_nobody_moves_in_until_it_is_opened(self):
        game_map, rooms, exit_pos = _fresh_derelict(next(_sealed_derelicts())[0], sealed=True, depth=2)
        inside = _inside(game_map, exit_pos)

        def residents() -> int:
            found = 0
            for seed in range(30):
                respawn_creatures(game_map, rooms, max_enemies=3, max_total_enemies=60, seed=seed, depth=2)
                found += sum(1 for e in game_map.entities if e.ai and (e.x, e.y) in inside)
            return found

        assert residents() == 0
        game_map.tiles[game_map.seal.door] = tile_types.door_open
        assert residents() > 0


# ---------------------------------------------------------------------------
# The door
# ---------------------------------------------------------------------------


def _at_a_sealed_door(*, corridor_air: bool = True, room_air: bool = True):
    """The player at (5, 5) in a corridor, a sealed door above them at (5, 4) and the room behind it."""
    game_map = make_arena(12, 10)
    game_map.tiles[:, 4] = tile_types.wall
    game_map.tiles[5, 4] = tile_types.door_sealed
    if not corridor_air:
        game_map.open_hull_breach(1, 6)
    if not room_air:
        game_map.open_hull_breach(1, 2)
    game_map.recalculate_hazards()
    player = Entity(x=5, y=5, name="Player", fighter=Fighter(10, 10, 0, 1))
    game_map.entities.append(player)
    engine = MockEngine(game_map, player, environment={"vacuum": 1})
    game_map.update_fov(5, 5)
    return engine


def _door(engine) -> int:
    return int(engine.game_map.tiles["tile_id"][5, 4])


class TestTheDoor:
    def test_it_shuts_out_sight_and_steps(self):
        engine = _at_a_sealed_door()
        assert not engine.game_map.visible[5, 3]
        assert BumpAction(0, -1).perform(engine, engine.player) == 0
        assert (engine.player.x, engine.player.y) == (5, 5)

    def test_it_holds_the_air(self):
        assert not _at_a_sealed_door(corridor_air=False).game_map.airless_tiles()[5, 3]

    def test_it_cannot_be_passed_at_an_angle(self):
        assert is_diagonal_blocked(_at_a_sealed_door().game_map, 5, 5, 1, -1)

    def test_its_pressure_light_works(self):
        assert _at_a_sealed_door(corridor_air=False).game_map.airtight_doors()[5, 4]
        assert not _at_a_sealed_door().game_map.airtight_doors()[5, 4]

    def test_looking_at_it_says_what_it_is_and_what_to_do(self):
        text = " ".join(line for line, _ in _at_a_sealed_door().game_map.describe_at(5, 4))
        assert "Sealed Door" in text and "this side" in text and "[e]" in text

    def test_an_ordinary_door_never_claims_to_be_sealed(self):
        _, flavours = tile_types.TILE_FLAVORS[CLOSED]
        assert not [line for line in flavours if "seal" in line.lower() or "bolt" in line.lower()]

    def test_it_does_not_rely_on_colour(self):
        assert tile_types.door_sealed["light"]["ch"] not in (
            tile_types.door_closed["light"]["ch"],
            tile_types.airlock_ext_closed["light"]["ch"],
            tile_types.wall["light"]["ch"],
        )

    @pytest.mark.parametrize("species", ["Pirate", "Security Drone", "Rat"])
    def test_no_creature_gets_through(self, species):
        engine = _at_a_sealed_door()
        engine.player.x, engine.player.y = 5, 2
        hunter = make_creature(x=5, y=6, name=species, ai_config={"can_open_doors": True, "move_speed": 8})
        hunter.ai_state, hunter.ai_target = "hunting", (5, 2)
        engine.game_map.entities.append(hunter)
        for _ in range(30):
            hunter.ai.perform(hunter, engine)
        assert _door(engine) == SEALED
        assert hunter.y >= 5


class TestDrawingTheBolt:
    def test_it_takes_one_turn_and_leaves_an_ordinary_door(self):
        engine = _at_a_sealed_door()
        assert ToggleDoorAction(0, -1).perform(engine, engine.player) == 1
        assert _door(engine) == OPEN
        assert any("bolt" in text for text, _ in engine.message_log.messages)
        assert ToggleDoorAction(0, -1).perform(engine, engine.player) == 1
        assert _door(engine) == CLOSED

    def test_the_interact_key_finds_it(self):
        assert (0, -1, "sealed") in TacticalState._adjacent_interact_dirs(_at_a_sealed_door())

    def test_venting_the_room_is_asked_about_first(self):
        engine = _at_a_sealed_door(corridor_air=False)
        assert ToggleDoorAction(0, -1).perform(engine, engine.player) == 0
        assert _door(engine) == SEALED
        kind, caution = engine.screen_request
        assert kind == "caution" and "breathe" in " ".join(caution.lines)

    def test_saying_yes_opens_it(self):
        engine = _at_a_sealed_door(corridor_air=False)
        action = ToggleDoorAction(0, -1)
        action.confirmed = True
        assert action.perform(engine, engine.player) == 1
        assert _door(engine) == OPEN
        assert engine.game_map.airless_tiles()[5, 3]

    @pytest.mark.parametrize("air", [True, False])
    def test_nothing_is_asked_where_no_air_is_lost(self, air):
        engine = _at_a_sealed_door(corridor_air=air, room_air=air)
        assert ToggleDoorAction(0, -1).perform(engine, engine.player) == 1

    def test_the_rush_of_air_is_still_warned_about(self):
        """Patch the corridor of a room with its own hole and it is the player who would be dragged in."""
        engine = _at_a_sealed_door(corridor_air=True, room_air=False)
        assert ToggleDoorAction(0, -1).perform(engine, engine.player) == 0
        assert "drag" in " ".join(engine.screen_request[1].lines)


# ---------------------------------------------------------------------------
# In play, and after a reload
# ---------------------------------------------------------------------------


def _reload(engine) -> Engine:
    loaded = Engine()
    dict_to_engine(json.loads(json.dumps(engine_to_dict(engine))), loaded)
    return loaded


def _board(engine, name: str) -> TacticalState:
    location = next(loc for s in engine.galaxy.systems.values() for loc in s.locations if loc.name == name)
    state = TacticalState(location=location, depth=2)
    engine.push_state(state)
    engine.game_map.entities[:] = [e for e in engine.game_map.entities if e.ai is None]
    engine.game_map.invalidate_entity_index()
    return state


def _aboard_a_sealed_derelict():
    """(engine, location name), with the player outside the sealed door and no one else aboard."""
    for seed in range(1, 30):
        engine, _ = new_game(seed)
        for system in engine.galaxy.systems.values():
            for location in system.locations:
                if location.loc_type != "derelict":
                    continue
                _board(engine, location.name)
                if engine.game_map.seal is not None:
                    _stand_outside(engine)
                    return engine, location.name
                engine.pop_state()
    pytest.fail("no derelict here has a sealed room")


def _stand_outside(engine) -> None:
    game_map, (x, y) = engine.game_map, engine.game_map.seal.door
    outside = _reach(game_map, engine.current_state.exit_pos)
    spot = next(p for p in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)) if p in outside)
    engine.player.x, engine.player.y = spot
    game_map.invalidate_entity_index()


def _open_up(engine) -> None:
    """Draw the bolt with the keys a player uses, saying yes if asked."""
    x, y = engine.game_map.seal.door
    state = engine.current_state
    state.ev_key(engine, FakeEvent(K.E))
    if state._interact_pending:
        step = {(1, 0): K.RIGHT, (-1, 0): K.LEFT, (0, 1): K.DOWN, (0, -1): K.UP}
        state.ev_key(engine, FakeEvent(step[(x - engine.player.x, y - engine.player.y)]))
    assert isinstance(engine.current_state, SealedDoorState)
    engine.current_state.ev_key(engine, FakeEvent(K.O))
    if isinstance(engine.current_state, CautionState):
        engine.current_state.ev_key(engine, FakeEvent(K.RETURN))
    assert isinstance(engine.current_state, TacticalState)


class TestInPlay:
    def test_a_real_derelict_can_be_opened_and_robbed(self):
        from game.actions import InteractAction

        engine, _ = _aboard_a_sealed_derelict()
        door = engine.game_map.seal.door
        inside = _inside(engine.game_map, engine.current_state.exit_pos)
        turn = engine.turn_counter
        _open_up(engine)
        assert int(engine.game_map.tiles["tile_id"][door]) == OPEN
        assert engine.turn_counter == turn + 1
        advance_turn(engine)
        holder = next(e for e in _containers(engine.game_map) if (e.x, e.y) in inside and e.interactable["loot"])
        holder.interactable["hazard"] = None
        name = holder.interactable["loot"]["name"]
        step = next(p for p in ((1, 0), (-1, 0), (0, 1), (0, -1)) if (holder.x + p[0], holder.y + p[1]) in inside)
        engine.player.x, engine.player.y = holder.x + step[0], holder.y + step[1]
        engine.game_map.invalidate_entity_index()
        assert InteractAction(-step[0], -step[1]).perform(engine, engine.player)
        assert name in [i.name for i in engine.player.inventory]

    @pytest.mark.parametrize("reloaded", [False, True])
    def test_an_opened_room_stays_open(self, reloaded):
        engine, name = _aboard_a_sealed_derelict()
        door = engine.game_map.seal.door
        _open_up(engine)
        engine.pop_state()
        if reloaded:
            engine = _reload(engine)
        _board(engine, name)
        assert int(engine.game_map.tiles["tile_id"][door]) == OPEN

    @pytest.mark.parametrize("reloaded", [False, True])
    def test_a_room_left_alone_stays_sealed_with_the_same_prize(self, reloaded):
        engine, name = _aboard_a_sealed_derelict()
        door, prize = engine.game_map.seal.door, _loot(_containers(engine.game_map))
        engine.pop_state()
        if reloaded:
            engine = _reload(engine)
        _board(engine, name)
        assert engine.game_map.seal.door == door
        assert int(engine.game_map.tiles["tile_id"][door]) == SEALED
        assert _loot(_containers(engine.game_map)) == prize

    @pytest.mark.parametrize("reloaded", [False, True])
    def test_a_prize_taken_does_not_come_back(self, reloaded):
        engine, name = _aboard_a_sealed_derelict()
        inside = _inside(engine.game_map, engine.current_state.exit_pos)
        _open_up(engine)
        taken = next(e for e in _containers(engine.game_map) if (e.x, e.y) in inside and e.interactable["loot"])
        engine.game_map.entities.remove(taken)
        left = _loot(_containers(engine.game_map))
        engine.pop_state()
        if reloaded:
            engine = _reload(engine)
        _board(engine, name)
        assert _loot(_containers(engine.game_map)) == left


# ---------------------------------------------------------------------------
# Clues: what they say, and that they never lie
# ---------------------------------------------------------------------------

DANGEROUS, HARMLESS = {QUARANTINE, MALFUNCTION}, {CAPTIVE, HOARD}
EVERY_STORY = DANGEROUS | HARMLESS


class TestTheClueTables:
    def test_every_door_clue_leaves_one_dangerous_story_and_one_harmless_one(self):
        for clue in DOOR_CLUES:
            assert len(clue.fits & DANGEROUS) == 1 and len(clue.fits & HARMLESS) == 1, clue.text

    def test_there_is_a_choice_of_wording_for_every_clue(self):
        for story in EVERY_STORY:
            assert len([c for c in DOOR_CLUES if story in c.fits]) >= 3
            assert {t.shape for t in TRACES if t.rules_out == story} == {"trail", "patch"}
            assert {p.source for p in PROBES if p.rules_out == story} == {"body", "terminal", "listen"}

    def test_what_a_scan_tells_apart(self):
        readings = {name: STORY_BY_NAME[name].reading for name in EVERY_STORY}
        assert readings[QUARANTINE] == readings[CAPTIVE]  # a scan alone never tells friend from foe
        assert len({readings[QUARANTINE], readings[MALFUNCTION], readings[HOARD]}) == 3
        for clue in DOOR_CLUES:
            assert len({readings[story] for story in clue.fits}) == 2, "a full scan and the door settle it"

    def test_occupants_suit_their_story(self):
        for depth in range(7):
            for species in STORY_BY_NAME[QUARANTINE].species_at(depth):
                assert enemy_by_name(species).organic
            for species in STORY_BY_NAME[MALFUNCTION].species_at(depth):
                assert not enemy_by_name(species).organic
            for story in (QUARANTINE, MALFUNCTION):
                for species in STORY_BY_NAME[story].species_at(depth):
                    creature = enemy_by_name(species)
                    assert creature.min_depth <= depth and creature.temperament == "hostile"

    def test_the_text_fits_the_screen(self):
        texts = [c.text for c in DOOR_CLUES] + [p.finding for p in PROBES]
        texts += [line for trace in TRACES for line in (trace.notice, trace.meaning)]
        assert max(map(len, texts)) <= 110


class TestCluesAboard:
    def test_they_never_lie(self):
        for seed, game_map, _, _ in _sealed_derelicts():
            seal = game_map.seal
            assert seal.story in seal.door_clue.fits, f"seed {seed}"
            assert seal.trace.form.rules_out != seal.story, f"seed {seed}"
            assert seal.probe.form.rules_out != seal.story, f"seed {seed}"

    def test_the_trace_and_the_probe_rule_out_different_stories(self):
        for seed, game_map, _, _ in _sealed_derelicts():
            assert game_map.seal.trace.form.rules_out != game_map.seal.probe.form.rules_out, f"seed {seed}"

    def test_every_story_told_turns_up(self):
        told = Counter(game_map.seal.story for _, game_map, _, _ in _sealed_derelicts())
        assert set(told) == {s.name for s in STORIES if s.weight}
        assert min(told.values()) >= 4

    def test_who_is_inside_suits_the_story(self):
        for _, game_map, _, _ in _sealed_derelicts():
            seal = game_map.seal
            species = STORY_BY_NAME[seal.story].species_at(2)
            assert seal.occupant in species if species else seal.occupant is None

    def test_everything_to_find_can_be_walked_to(self):
        for seed, game_map, _, exit_pos in _sealed_derelicts():
            reach = _reach(game_map, exit_pos)
            assert game_map.seal.trace.tiles and set(game_map.seal.trace.tiles) <= reach, f"seed {seed}"
            spot = game_map.seal.probe.spot
            if spot is not None:
                assert spot in reach and spot != exit_pos, f"seed {seed}"
                (thing,) = [e for e in game_map.entities if (e.x, e.y) == spot]
                assert not thing.item and not thing.interactable and not thing.blocks_movement

    def test_the_trace_leads_to_the_door(self):
        for seed, game_map, _, _ in _sealed_derelicts():
            x, y = game_map.seal.door
            assert any(max(abs(tx - x), abs(ty - y)) == 1 for tx, ty in game_map.seal.trace.tiles), f"seed {seed}"

    def test_they_show_on_the_deck(self):
        plain = int(tile_types.floor["light"]["ch"])
        for seed, game_map, _, _ in _sealed_derelicts():
            form = game_map.seal.trace.form
            shown = {chr(int(game_map.tiles["light"]["ch"][tile])) for tile in game_map.seal.trace.tiles}
            assert shown & set(form.chars), f"seed {seed}"
            assert shown <= {*form.chars, chr(plain)} or form.shape == "trail"


# ---------------------------------------------------------------------------
# Finding things out
# ---------------------------------------------------------------------------


def _log(engine) -> str:
    return "\n".join(text for text, _ in engine.message_log.messages)


def _look(engine, spot) -> str:
    engine.game_map.explored[spot] = engine.game_map.visible[spot] = engine.game_map.in_sight[spot] = True
    return "\n".join(text for text, _ in engine.game_map.describe_at(*spot))


def _aboard_with(source: str | None = None, story: str | None = None, *, room_air: bool = False):
    """Like _aboard_a_sealed_derelict, but with a particular thing to investigate or story behind the door."""
    for i in range(80):
        engine, _ = _shared_game()
        location = Location(f"Hulk {i}", "derelict", environment={"vacuum": 1})
        engine.galaxy.systems[engine.galaxy.home_system].locations.append(location)
        _board(engine, location.name)
        seal = engine.game_map.seal
        fits = seal and source in (None, seal.probe.form.source) and story in (None, seal.story)
        if fits and not (room_air and engine.game_map.airless_tiles()[tuple(seal.room.center)]):
            _stand_outside(engine)
            return engine, location.name
        engine.pop_state()
    pytest.fail(f"no sealed room with {source or story}")


_GAME: list = []


def _shared_game():
    """One game for all the boarding above: making a galaxy is slow, and nothing there depends on it.

    Whatever an earlier test did aboard a hulk is forgotten.
    """
    if not _GAME or _GAME[0][0].current_state is not _GAME[0][1]:
        _GAME[:] = [new_game(1)]
    engine, _ = _GAME[0]
    home = engine.galaxy.systems[engine.galaxy.home_system]
    home.locations[:] = [loc for loc in home.locations if not loc.name.startswith("Hulk")]
    engine.area_cache.clear()
    engine.message_log = MessageLog()
    return _GAME[0]


class TestNoticing:
    def test_what_comes_into_view_is_mentioned_once(self):
        engine, _ = _aboard_with()
        seal = engine.game_map.seal
        state = engine.current_state
        for _ in range(3):
            state.ev_key(engine, FakeEvent(K.PERIOD))
        assert _log(engine).count(seal.trace.form.notice) == 1

    @pytest.mark.parametrize("source", ["body", "terminal"])
    def test_so_is_the_thing_to_investigate(self, source):
        engine, _ = _aboard_with(source=source)
        _go_beside(engine, engine.game_map.seal.probe.spot)
        for _ in range(3):
            engine.current_state.ev_key(engine, FakeEvent(K.PERIOD))
        assert _log(engine).count(PROBE_OBJECTS[source][3]) == 1

    def test_nothing_is_said_of_what_is_out_of_sight(self):
        engine, _ = _shared_game()
        for i in range(40):
            location = Location(f"Hulk {i}", "derelict", environment={"vacuum": 1})
            engine.galaxy.systems[engine.galaxy.home_system].locations.append(location)
            _board(engine, location.name)
            seal = engine.game_map.seal
            if seal is not None and not any(engine.game_map.visible[tile] for tile in seal.trace.tiles):
                assert seal.trace.form.notice not in _log(engine)
                engine.pop_state()
                return
            engine.pop_state()
            engine.message_log = MessageLog()
        pytest.fail("every trace was in view from the hatch")

    def test_looking_at_the_trace_tells_what_it_means(self):
        engine, _ = _aboard_with()
        trace = engine.game_map.seal.trace
        assert trace.form.meaning in _look(engine, trace.tiles[0])

    def test_looking_at_a_decoration_names_it(self):
        engine, _ = _aboard_with()
        thing = next(e for e in engine.game_map.entities if e.name in ("Bunk", "Footlocker", "Seat", "Cargo Net"))
        assert thing.name in _look(engine, (thing.x, thing.y))


class TestTheDoorRemembers:
    def test_at_first_it_shows_only_its_own_marks(self):
        engine, _ = _aboard_with()
        engine.game_map.seal_findings.clear()
        seal, text = engine.game_map.seal, _look(engine, engine.game_map.seal.door)
        assert seal.door_clue.text in text
        assert seal.trace.form.meaning not in text and seal.probe.form.finding not in text

    def test_it_lists_what_has_been_found(self):
        engine, _ = _aboard_with(source="body")
        seal = engine.game_map.seal
        engine.current_state.ev_key(engine, FakeEvent(K.PERIOD))
        engine.game_map.seal_findings.add("probe")
        text = _look(engine, seal.door)
        assert seal.trace.form.meaning in text and seal.probe.form.finding in text

    @pytest.mark.parametrize("reloaded", [False, True])
    def test_it_still_does_on_a_later_visit(self, reloaded):
        engine, name = _aboard_with(source="body")
        engine.game_map.seal_findings |= {"trace", "probe"}
        finding = engine.game_map.seal.probe.form.finding
        engine.pop_state()
        if reloaded:
            engine = _reload(engine)
        _board(engine, name)
        assert finding in _look(engine, engine.game_map.seal.door)


def _go_beside(engine, spot) -> None:
    reach = _reach(engine.game_map, engine.current_state.exit_pos)
    beside = next(
        (spot[0] + dx, spot[1] + dy)
        for dx in (-1, 0, 1)
        for dy in (-1, 0, 1)
        if (dx or dy)
        and (spot[0] + dx, spot[1] + dy) in reach
        and engine.game_map.is_walkable(spot[0] + dx, spot[1] + dy)
    )
    engine.player.x, engine.player.y = beside
    engine.game_map.invalidate_entity_index()
    engine.game_map.update_fov(*beside)


class TestInvestigating:
    @pytest.mark.parametrize("source", ["body", "terminal"])
    def test_a_thing_near_the_door_takes_three_turns(self, source):
        engine, _ = _aboard_with(source=source)
        probe = engine.game_map.seal.probe
        _go_beside(engine, probe.spot)
        turn = engine.turn_counter
        dirs = [d for d in TacticalState._adjacent_interact_dirs(engine) if d[2] == "probe"]
        assert dirs == [(probe.spot[0] - engine.player.x, probe.spot[1] - engine.player.y, "probe")]
        engine.current_state.act(engine, InvestigateAction())
        assert engine.turn_counter == turn + 3
        assert probe.form.finding in _log(engine)

    def test_there_is_nothing_more_to_learn_from_it_afterwards(self):
        engine, _ = _aboard_with(source="body")
        _go_beside(engine, engine.game_map.seal.probe.spot)
        engine.current_state.act(engine, InvestigateAction())
        assert not [d for d in TacticalState._adjacent_interact_dirs(engine) if d[2] == "probe"]

    def test_listening_is_offered_at_the_door(self):
        engine, _ = _aboard_with(source="listen")
        state, turn = engine.current_state, engine.turn_counter
        door = engine.game_map.seal.door
        state._perform_interact(engine, door[0] - engine.player.x, door[1] - engine.player.y, "sealed")
        assert any("listen" in text for text, _ in engine.current_state.choices(engine))
        engine.current_state.ev_key(engine, FakeEvent(K.P))
        assert engine.current_state is state
        assert engine.turn_counter == turn + 3
        assert engine.game_map.seal.probe.form.finding in _log(engine)
        assert int(engine.game_map.tiles["tile_id"][door]) == SEALED

    def test_listening_is_not_offered_where_there_is_nothing_to_hear(self):
        engine, _ = _aboard_with(source="body")
        door = engine.game_map.seal.door
        engine.current_state._perform_interact(engine, door[0] - engine.player.x, door[1] - engine.player.y, "sealed")
        assert not any("listen" in text for text, _ in engine.current_state.choices(engine))
        engine.current_state.ev_key(engine, FakeEvent(K.P))
        assert isinstance(engine.current_state, SealedDoorState)
        engine.current_state.ev_key(engine, FakeEvent(K.ESCAPE))
        assert int(engine.game_map.tiles["tile_id"][door]) == SEALED

    def test_a_threat_in_sight_stops_it_and_nothing_is_lost(self):
        engine, _ = _aboard_with(source="body")
        probe = engine.game_map.seal.probe
        _go_beside(engine, probe.spot)
        foe = make_creature(x=engine.player.x, y=engine.player.y, name="Pirate", ai_config={"temperament": "hostile"})
        foe.x, foe.y = next(
            tile
            for tile in _reach(engine.game_map, (engine.player.x, engine.player.y))
            if engine.game_map.visible[tile]
            and engine.game_map.is_walkable(*tile)
            and 3 <= max(abs(tile[0] - engine.player.x), abs(tile[1] - engine.player.y))
        )
        engine.game_map.entities.append(foe)
        engine.game_map.invalidate_entity_index()
        turn = engine.turn_counter
        engine.current_state.act(engine, InvestigateAction())
        assert engine.turn_counter == turn
        assert probe.form.finding not in _log(engine)
        engine.game_map.entities.remove(foe)
        engine.game_map.invalidate_entity_index()
        engine.current_state.act(engine, InvestigateAction())
        assert probe.form.finding in _log(engine)


class TestScanning:
    def _scan(self, engine, tier: int, scan_range: int = 14) -> None:
        engine.game_map.update_fov(engine.player.x, engine.player.y)
        assert ScanAction(scanner=make_scanner(tier=tier, scan_range=scan_range)).perform(engine, engine.player)

    def test_it_investigates_everything_in_view_in_one_go(self):
        for source in ("body", "listen"):
            engine, _ = _aboard_with(source=source)
            probe = engine.game_map.seal.probe
            if probe.spot is not None:
                _go_beside(engine, probe.spot)
            self._scan(engine, tier=1)
            assert probe.form.finding in _log(engine)

    def test_what_is_out_of_view_keeps_its_secret(self):
        engine, _ = _aboard_with(source="body")
        probe = engine.game_map.seal.probe
        engine.game_map.in_sight[:] = False
        assert ScanAction(scanner=make_scanner(tier=3, scan_range=20)).perform(engine, engine.player)
        assert probe.form.finding not in _log(engine)

    @pytest.mark.parametrize(
        ("story", "basic", "full"),
        [
            (QUARANTINE, "something in", "something alive"),
            (CAPTIVE, "something in", "something alive"),
            (MALFUNCTION, "something in", "something moving"),
            (HOARD, "nothing in", "nothing in"),
        ],
    )
    def test_how_much_comes_through_the_wall_depends_on_the_scanner(self, story, basic, full):
        for tier, expected in ((1, basic), (2, full), (3, full)):
            engine, _ = _aboard_with(story=story)
            self._scan(engine, tier=tier)
            assert expected in _log(engine)
            if tier == 1:
                assert "alive" not in _log(engine) and "life signs" not in _log(engine)
            occupant = engine.game_map.seal.occupant
            assert occupant is None or occupant not in _log(engine)

    def test_what_a_scan_cannot_place_it_says_so(self):
        """It lists whatever it finds, and whoever is in there is not on the list."""
        for reading in (*BASIC_READINGS.items(), *FULL_READINGS.items()):
            assert ("cannot place it" in reading[1]) == (reading[0] != NOTHING)

    def test_a_basic_scan_does_not_mean_the_crates(self):
        assert all("besides what is stored" in BASIC_READINGS[reading] for reading in (ALIVE, MOVING))

    def test_a_room_out_of_range_is_not_read(self):
        engine, _ = _aboard_with(story=QUARANTINE)
        engine.player.x, engine.player.y = engine.current_state.exit_pos
        self._scan(engine, tier=3, scan_range=3)
        assert "sealed room" not in _log(engine)


# ---------------------------------------------------------------------------
# Who is inside
# ---------------------------------------------------------------------------


def _occupants(engine) -> list[Entity]:
    return [e for e in engine.game_map.entities if e.ai and e.ai_config.get("sealed_in")]


class TestTheOccupant:
    def test_nobody_is_there_until_the_bolt_is_drawn(self):
        engine, _ = _aboard_with(story=QUARANTINE)
        inside = engine.game_map.seal.inside
        assert not [e for e in engine.game_map.entities if e.ai]
        _open_up(engine)
        (occupant,) = _occupants(engine)
        assert occupant.ai_config["species"] == engine.game_map.seal.occupant
        assert (occupant.x, occupant.y) in inside | {engine.game_map.seal.door}

    def test_a_hoard_is_only_a_hoard(self):
        engine, _ = _aboard_with(story=HOARD)
        _open_up(engine)
        assert not _occupants(engine)

    @pytest.mark.parametrize("story", [QUARANTINE, MALFUNCTION])
    def test_letting_the_air_out_does_not_deal_with_it(self, story):
        """Or the best play would always be to open the door and wait."""
        from game.environment import apply_environment_tick_entity
        from game.turn import _process_decompression

        engine, _ = _aboard_with(story=story)
        engine.player.fighter.hp = engine.player.fighter.max_hp = 500
        engine.game_map.open_hull_breach(*_a_hull_tile_near(engine))
        _open_up(engine)
        (occupant,) = _occupants(engine)
        engine.player.x, engine.player.y = engine.current_state.exit_pos
        engine.game_map.invalidate_entity_index()
        for _ in range(20):
            _process_decompression(engine)
            apply_environment_tick_entity(engine, occupant)
        assert occupant.fighter.hp == occupant.fighter.max_hp

    @pytest.mark.parametrize("reloaded", [False, True])
    def test_left_alive_it_is_still_in_there(self, reloaded):
        engine, name = _aboard_with(story=MALFUNCTION)
        species, inside = engine.game_map.seal.occupant, engine.game_map.seal.inside
        _open_up(engine)
        _occupants(engine)[0].fighter.hp = 1
        engine.pop_state()
        if reloaded:
            engine = _reload(engine)
        location = next(loc for s in engine.galaxy.systems.values() for loc in s.locations if loc.name == name)
        engine.push_state(TacticalState(location=location, depth=2))
        (occupant,) = _occupants(engine)
        assert occupant.ai_config["species"] == species
        assert (occupant.x, occupant.y) in inside
        assert occupant.fighter.hp == occupant.fighter.max_hp

    @pytest.mark.parametrize("reloaded", [False, True])
    def test_once_dead_it_stays_dead(self, reloaded):
        from game.death import die

        engine, name = _aboard_with(story=QUARANTINE)
        _open_up(engine)
        die(engine, _occupants(engine)[0])
        engine.pop_state()
        if reloaded:
            engine = _reload(engine)
        location = next(loc for s in engine.galaxy.systems.values() for loc in s.locations if loc.name == name)
        engine.push_state(TacticalState(location=location, depth=2))
        assert not _occupants(engine)

    def test_the_warning_gives_nothing_away(self):
        warnings = set()
        for story in (QUARANTINE, MALFUNCTION, CAPTIVE, HOARD):
            engine, _ = _aboard_with(story=story, room_air=True)
            engine.game_map.open_hull_breach(*_a_hull_tile_near(engine))
            engine.game_map.recalculate_hazards()
            door = engine.game_map.seal.door
            ToggleDoorAction(door[0] - engine.player.x, door[1] - engine.player.y).perform(engine, engine.player)
            assert engine.screen_request is not None, story
            warnings.add((engine.screen_request[1].title, engine.screen_request[1].lines))
            engine.screen_request = None
        assert len(warnings) == 1


def _a_hull_tile_near(engine) -> tuple[int, int]:
    """Where to hole the hull so that the player's side of the sealed door has no air, if it still has some."""
    from world.dungeon_gen.hull import hull_breach_candidates

    game_map = engine.game_map
    corridor = _reach(game_map, (engine.player.x, engine.player.y))
    return next(
        (x, y)
        for x, y in hull_breach_candidates(game_map, game_map.hull_tile)
        if any((x + dx, y + dy) in corridor for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)))
    )


# ---------------------------------------------------------------------------
# The captive
# ---------------------------------------------------------------------------


def _let_the_air_out(engine) -> None:
    engine.game_map.open_hull_breach(*_a_hull_tile_near(engine))
    engine.game_map.recalculate_hazards()


def _patch_everything(engine) -> None:
    """Seal every breach that is not in the sealed room itself, as Hull Patches would."""
    game_map = engine.game_map
    for breach in list(game_map.hull_breaches):
        game_map.seal_hull_breach(*breach, game_map.hull_tile)
    game_map.recalculate_hazards()


def _breathe(engine, turns: int) -> None:
    """Let the air do its work, with nobody taking a step."""
    from game.environment import apply_environment_tick_entity
    from game.turn import _process_decompression

    for _ in range(turns):
        _process_decompression(engine)
        for creature in [e for e in engine.game_map.entities if e.ai]:
            apply_environment_tick_entity(engine, creature)


def _freed(*, patched: bool = True):
    """(engine, location name, captive) just after the bolt was drawn, with or without air in the corridor."""
    engine, name = _aboard_with(story=CAPTIVE)
    if patched:
        _patch_everything(engine)
    else:
        _let_the_air_out(engine)
    _open_up(engine)
    return engine, name, next((e for e in engine.game_map.entities if e.name == "Captive"), None)


def _beside(engine, creature) -> tuple[int, int]:
    """Stand the player next to *creature*. Returns the way to it."""
    dx, dy = next(
        (dx, dy)
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))
        if engine.game_map.is_walkable(creature.x - dx, creature.y - dy)
    )
    engine.player.x, engine.player.y = creature.x - dx, creature.y - dy
    engine.game_map.invalidate_entity_index()
    return dx, dy


class TestTheCaptive:
    def test_they_are_only_shut_in_where_they_can_breathe(self):
        found = 0
        for seed, game_map, _, exit_pos in _sealed_derelicts():
            if game_map.seal.story == CAPTIVE:
                found += 1
                airless = game_map.airless_tiles()
                assert not any(airless[tile] for tile in game_map.seal.inside if game_map.is_walkable(*tile)), seed
        assert found >= 4

    def test_one_hull_patch_is_enough_to_save_them(self):
        """Whoever works out that somebody is in there must be able to do something about it."""
        charges = item_by_name("Hull Patch").value
        for seed, shared, _, _ in _sealed_derelicts():
            if shared.seal.story != CAPTIVE:
                continue
            game_map, _, exit_pos = _fresh_derelict(seed, sealed=True, depth=2)  # one of its own to patch
            reach = _reach(game_map, exit_pos)
            x, y = game_map.seal.door
            outside = next(t for t in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)) if t in reach)
            in_reach = {_breach_in_reach(game_map, Entity(x=tx, y=ty), HULL_PATCH_RANGE) for tx, ty in reach} - {None}
            used = 0
            for breach in sorted(in_reach, key=lambda b: chebyshev(*b, *outside)):
                if not game_map.airless_tiles()[outside]:
                    break
                game_map.seal_hull_breach(*breach, game_map.hull_tile)
                game_map.recalculate_hazards()
                used += 1
            assert not game_map.airless_tiles()[outside] and used <= charges, f"seed {seed}: {used} patches"

    def test_it_is_always_a_person(self):
        """A cat does not knock three times, and a clue never lies."""
        assert {s for depth in range(7) for s in STORY_BY_NAME[CAPTIVE].species_at(depth)} == {"Captive"}

    def test_they_mean_no_harm(self):
        captive = enemy_by_name("Captive")
        assert captive.temperament == "docile" and captive.organic and not captive.loot_table

    def test_they_live_if_the_corridor_has_air(self):
        engine, _, captive = _freed()
        _breathe(engine, 20)
        assert captive in engine.game_map.entities
        assert captive.fighter.hp == captive.fighter.max_hp

    def test_they_suffocate_if_the_room_is_vented(self):
        engine, _, captive = _freed(patched=False)
        _breathe(engine, 10)
        assert captive is None or captive not in engine.game_map.entities
        assert not [e for e in engine.game_map.entities if e.name == "Captive"]

    def test_the_log_does_not_call_them_a_threat(self):
        engine, _, _ = _freed()
        assert "Someone is in there" in _log(engine)
        assert "Something moves" not in _log(engine)

    def test_they_reward_whoever_lets_them_out_once(self):
        from game.actions import InteractAction

        engine, _, captive = _freed()
        gift = engine.game_map.seal.gift
        engine.player.inventory.clear()
        step = _beside(engine, captive)
        assert InteractAction(*step).perform(engine, engine.player) == 1
        assert [i.name for i in engine.player.inventory] == [gift]
        InteractAction(*step).perform(engine, engine.player)
        assert [i.name for i in engine.player.inventory] == [gift]

    def test_a_full_pack_can_be_emptied_first(self):
        from game.actions import InteractAction

        engine, _, captive = _freed()
        engine.player.max_inventory = 0
        engine.player.inventory.clear()
        step = _beside(engine, captive)
        assert InteractAction(*step).perform(engine, engine.player) == 0
        engine.player.max_inventory = 10
        assert InteractAction(*step).perform(engine, engine.player) == 1
        assert [i.name for i in engine.player.inventory] == [engine.game_map.seal.gift]

    def test_the_dead_give_nothing(self):
        engine, _, _ = _freed(patched=False)
        before = Counter(e.name for e in engine.game_map.entities if e.item)
        _breathe(engine, 10)
        after = Counter(e.name for e in engine.game_map.entities if e.item)
        assert not after - before

    def test_the_gift_is_from_further_out(self):
        for depth in (0, 2, 4):
            for seed, game_map, _, _ in _sealed_derelicts(depth=depth):
                gift = game_map.seal.gift
                assert (gift is not None) == (game_map.seal.story == CAPTIVE), f"seed {seed}"
                if gift is not None:
                    assert 0 < item_by_name(gift).min_depth <= depth + 2

    @pytest.mark.parametrize("reloaded", [False, True])
    def test_left_unthanked_they_are_still_there(self, reloaded):
        engine, name, _ = _freed()
        gift = engine.game_map.seal.gift
        engine.pop_state()
        if reloaded:
            engine = _reload(engine)
        location = next(loc for s in engine.galaxy.systems.values() for loc in s.locations if loc.name == name)
        engine.push_state(TacticalState(location=location, depth=2))
        assert [e.name for e in _occupants(engine)] == ["Captive"]
        assert engine.game_map.seal.gift == gift

    @pytest.mark.parametrize("reloaded", [False, True])
    def test_left_without_air_they_are_not_there_to_come_back_to(self, reloaded):
        engine, name, captive = _freed()
        _let_the_air_out(engine)
        assert engine.game_map.airless_tiles()[captive.x, captive.y] and captive.fighter.hp > 0
        engine.pop_state()
        if reloaded:
            engine = _reload(engine)
        location = next(loc for s in engine.galaxy.systems.values() for loc in s.locations if loc.name == name)
        engine.push_state(TacticalState(location=location, depth=2))
        assert not [e for e in engine.game_map.entities if e.name == "Captive"]

    @pytest.mark.parametrize("reloaded", [False, True])
    def test_once_thanked_they_move_on(self, reloaded):
        from game.actions import InteractAction

        engine, name, captive = _freed()
        engine.player.inventory.clear()
        InteractAction(*_beside(engine, captive)).perform(engine, engine.player)
        engine.pop_state()
        if reloaded:
            engine = _reload(engine)
        location = next(loc for s in engine.galaxy.systems.values() for loc in s.locations if loc.name == name)
        engine.push_state(TacticalState(location=location, depth=2))
        assert not [e for e in engine.game_map.entities if e.name == "Captive"]

    @pytest.mark.parametrize("reloaded", [False, True])
    def test_they_do_not_forget_being_attacked(self, reloaded):
        from game.actions import InteractAction
        from game.creatures import provoke

        engine, name, captive = _freed()
        captive.fighter.hp -= 1
        provoke(engine, captive)
        engine.pop_state()
        if reloaded:
            engine = _reload(engine)
        location = next(loc for s in engine.galaxy.systems.values() for loc in s.locations if loc.name == name)
        engine.push_state(TacticalState(location=location, depth=2))
        engine.player.inventory.clear()
        (captive,) = _occupants(engine)
        assert InteractAction(*_beside(engine, captive)).perform(engine, engine.player) == 0
        assert engine.player.inventory == []

    def test_they_live_nowhere_else(self):
        assert not [c.name for places in COMMUNITIES.values() for c in places if "Captive" in c.members]


# ---------------------------------------------------------------------------
# Found in review
# ---------------------------------------------------------------------------


def _panel_text(engine) -> str:
    """The text of the side panel, line after line."""
    from tests.conftest import render_collecting

    printed = render_collecting(engine.current_state, engine)
    return " ".join(string for _, _, string, _ in sorted(printed, key=lambda line: (line[0], line[1])))


def _a_free_tile_in_view(engine, at_least: int) -> tuple[int, int]:
    here = (engine.player.x, engine.player.y)
    return next(
        tile
        for tile in sorted(_reach(engine.game_map, here))
        if engine.game_map.in_sight[tile]
        and engine.game_map.is_walkable(*tile)
        and chebyshev(*tile, *here) >= at_least
        and not engine.game_map.get_blocking_entity(*tile)
    )


def _add_foe(engine, at_least: int = 3, **config) -> Entity:
    foe = make_creature(name="Pirate", ai_config={"temperament": "hostile", **config})
    foe.x, foe.y = _a_free_tile_in_view(engine, at_least)
    engine.game_map.entities.append(foe)
    engine.game_map.invalidate_entity_index()
    return foe


class TestThePanel:
    @pytest.mark.parametrize("story", [QUARANTINE, MALFUNCTION, CAPTIVE, HOARD])
    def test_looking_at_the_door_shows_everything_found(self, story):
        from game.seals import door_findings

        for source in ("body", "terminal", "listen"):
            engine, _ = _aboard_with(source=source, story=story)
            engine.game_map.seal_findings |= {"trace", "probe", "full"}
            state, door = engine.current_state, engine.game_map.seal.door
            state.ev_key(engine, FakeEvent(K.X))
            state._look_cursor = door
            _look(engine, door)
            state._update_ground_look(engine)
            findings, text = door_findings(engine.game_map), _panel_text(engine)
            assert len(findings) == 4
            for line in findings:
                assert line in text

    def test_what_is_nearby_never_runs_into_the_key_hints(self):
        from tests.conftest import render_collecting

        engine, _ = _aboard_with()
        engine.game_map.seal_findings |= {"trace", "probe", "full"}
        for _ in range(9):
            _add_foe(engine, at_least=1)
        state = engine.current_state
        state.ev_key(engine, FakeEvent(K.X))
        state._look_cursor = engine.game_map.seal.door
        _look(engine, engine.game_map.seal.door)
        state._update_ground_look(engine)
        assert len(state._ground_lines) >= 4
        places = [(x, y) for x, y, _, _ in render_collecting(state, engine) if x > 0]
        assert len(places) == len(set(places))


class TestReachingTheRightThing:
    def test_somebody_standing_on_a_crate_is_who_you_talk_to(self):
        engine, _, captive = _freed()
        crate = Entity(
            x=captive.x, y=captive.y, name="Crate", interactable={"kind": "crate", "hazard": None, "loot": None}
        )
        crate.blocks_movement = False
        engine.game_map.entities.insert(0, crate)
        engine.game_map.invalidate_entity_index()
        assert engine.game_map.get_interactable_at(captive.x, captive.y) is captive
        engine.game_map.entities.remove(captive)
        engine.game_map.invalidate_entity_index()
        assert engine.game_map.get_interactable_at(captive.x, captive.y) is crate

    def _on_a_clue_beside_a_crate(self):
        engine, _ = _aboard_with(source="body")
        spot = engine.game_map.seal.probe.spot
        engine.player.x, engine.player.y = spot
        beside = next(
            t
            for t in _reach(engine.game_map, spot)
            if chebyshev(*t, *spot) == 1 and not engine.game_map.get_interactable_at(*t)
        )
        loot = {"kind": "crate", "hazard": None, "loot": None}
        crate = Entity(x=beside[0], y=beside[1], name="Crate", blocks_movement=False, interactable=loot)
        engine.game_map.entities.append(crate)
        engine.game_map.invalidate_entity_index()
        engine.game_map.update_fov(*spot)
        return engine, crate

    def test_a_clue_underfoot_can_be_chosen_over_what_is_beside_it(self):
        engine, crate = self._on_a_clue_beside_a_crate()
        assert (0, 0, "probe") in TacticalState._adjacent_interact_dirs(engine)
        engine.current_state.ev_key(engine, FakeEvent(K.E))
        assert "[.]" in _log(engine)
        engine.current_state.ev_key(engine, FakeEvent(K.PERIOD))
        assert engine.game_map.seal.probe.form.finding in _log(engine)
        assert crate in engine.game_map.entities

    def test_here_means_nothing_where_there_is_no_clue(self):
        engine, _ = self._on_a_clue_beside_a_crate()
        engine.game_map.seal_findings.add("probe")
        engine.current_state._interact_pending = True
        turn = engine.turn_counter
        engine.current_state.ev_key(engine, FakeEvent(K.PERIOD))
        assert "Nothing there." in _log(engine) and engine.turn_counter == turn


class TestInvestigatingSafely:
    def _beside_the_body(self):
        engine, _ = _aboard_with(source="body")
        _go_beside(engine, engine.game_map.seal.probe.spot)
        return engine

    def _hurt_each_turn(self, engine, monkeypatch, damage: int) -> None:
        def advance(engine):
            engine.turn_counter += 1
            engine.player.fighter.hp -= damage
            return "Suffocated" if engine.player.fighter.hp <= 0 else None

        monkeypatch.setattr("game.turn.advance_turn", advance)

    def test_it_stops_before_it_would_kill(self, monkeypatch):
        engine = self._beside_the_body()
        state, engine.player.fighter.hp = engine.current_state, 2
        self._hurt_each_turn(engine, monkeypatch, damage=1)
        state.act(engine, InvestigateAction())
        assert engine.player.fighter.hp == 1
        assert engine.current_state is state and state._death_cause is None
        assert "another turn" in _log(engine)

    def _in_the_vacuum(self, *, hp: int, turns_of_air: int):
        engine = self._beside_the_body()
        _let_the_air_out(engine)
        assert engine.game_map.airless_tiles()[engine.player.x, engine.player.y]
        engine.suit = Suit("EVA Suit", {"vacuum": 5})
        engine.suit.current_pools["vacuum"] = 1
        engine.suit._drain_ticks["vacuum"] = Suit.DRAIN_INTERVAL - turns_of_air
        engine.player.fighter.hp = hp
        return engine

    def test_it_stops_before_running_out_of_air_would_kill(self):
        """Nothing has hurt them yet: only what is coming tells that the next turn is one too many."""
        engine = self._in_the_vacuum(hp=1, turns_of_air=1)
        state, turn = engine.current_state, engine.turn_counter
        state.act(engine, InvestigateAction())
        assert engine.turn_counter == turn + 1
        assert engine.player.fighter.hp == 1 and state._death_cause is None
        assert "another turn" in _log(engine)

    def test_running_out_of_air_does_not_stop_somebody_who_can_take_it(self):
        engine = self._in_the_vacuum(hp=3, turns_of_air=1)
        engine.current_state.act(engine, InvestigateAction())
        assert engine.player.fighter.hp == 1
        assert engine.game_map.seal.probe.form.finding in _log(engine)

    def test_it_stops_before_a_sickness_would_kill(self):
        engine = self._in_the_vacuum(hp=3, turns_of_air=1)
        engine.active_effects.append({"type": "radiation", "dot": 1, "remaining": 5, "source": "Crate"})
        engine.current_state.act(engine, InvestigateAction())
        assert engine.player.fighter.hp == 2, "a turn of sickness and one without air would have been the end"
        assert "another turn" in _log(engine)

    def test_dragged_away_it_does_not_say_there_is_nothing_more_to_learn(self, monkeypatch):
        engine = self._beside_the_body()

        def swept_off(engine):
            engine.player.x, engine.player.y = engine.current_state.exit_pos

        monkeypatch.setattr("game.turn.advance_turn", swept_off)
        engine.current_state.act(engine, InvestigateAction())
        assert engine.game_map.seal.probe.form.finding not in _log(engine)
        assert "nothing more to learn" not in _log(engine)
        assert "dragged away" in _log(engine)

    def test_a_steady_drain_does_not_stop_somebody_who_can_take_it(self, monkeypatch):
        engine = self._beside_the_body()
        engine.player.fighter.hp = 5
        self._hurt_each_turn(engine, monkeypatch, damage=1)
        engine.current_state.act(engine, InvestigateAction())
        assert engine.game_map.seal.probe.form.finding in _log(engine)

    def test_the_player_counts_as_caught_up_in_it_after_the_first_turn(self, monkeypatch):
        """So that a gunner who takes aim meanwhile holds it until the player can act (see CreatureAI._has_aimed)."""
        engine, committed = self._beside_the_body(), []
        monkeypatch.setattr("game.turn.advance_turn", lambda engine: committed.append(engine.player_committed))
        engine.current_state.act(engine, InvestigateAction())
        assert committed == [False, True, True]
        assert engine.player_committed is False

    def test_a_threat_that_turns_up_halfway_stops_it(self, monkeypatch):
        engine, turns = self._beside_the_body(), []

        def advance(engine):
            turns.append(1)
            if len(turns) == 1:
                _add_foe(engine)

        monkeypatch.setattr("game.turn.advance_turn", advance)
        engine.current_state.act(engine, InvestigateAction())
        assert len(turns) == 1
        assert engine.game_map.seal.probe.form.finding not in _log(engine)

    def test_looking_says_how_long_it_takes(self):
        engine = self._beside_the_body()
        assert "3 turns" in _look(engine, engine.game_map.seal.probe.spot)


class TestAGlowIsNotSight:
    """A scan lights up everything around for a moment, walls or no walls."""

    def _behind_a_wall(self):
        engine, _ = _aboard_with(source="body")
        spot = engine.game_map.seal.probe.spot
        engine.player.x, engine.player.y = next(
            tile
            for tile in sorted(_reach(engine.game_map, spot), key=lambda t: chebyshev(*t, *spot))
            if not tcod.map.compute_fov(engine.game_map.tiles["transparent"], tile, radius=0)[spot]
            and engine.game_map.is_walkable(*tile)
        )
        engine.game_map.invalidate_entity_index()
        engine.game_map.update_fov(engine.player.x, engine.player.y)
        engine.game_map.apply_scan_glow(engine.player.x, engine.player.y, 40)
        assert engine.game_map.visible[spot]
        return engine

    def test_a_second_scan_learns_no_more_than_the_first(self):
        engine = self._behind_a_wall()
        assert ScanAction(scanner=make_scanner(tier=3, scan_range=40)).perform(engine, engine.player)
        assert engine.game_map.seal.probe.form.finding not in _log(engine)

    def test_clues_behind_walls_are_not_noticed(self):
        from game.seals import notice

        engine = self._behind_a_wall()
        engine.game_map.seal_findings.clear()
        notice(engine)
        assert "probe_seen" not in engine.game_map.seal_findings

    def test_looking_reads_no_clue_behind_a_wall(self):
        engine = self._behind_a_wall()
        game_map, seal = engine.game_map, engine.game_map.seal
        game_map.seal_findings |= {"trace", "probe"}
        clues = {seal.door_clue.text, seal.trace.form.meaning, seal.probe.form.finding}
        read = {tile: [] for tile in (seal.door, seal.probe.spot, *seal.trace.tiles)}
        for tile in read:
            assert game_map.visible[tile]
            read[tile] = [text for text, _ in game_map.describe_at(*tile, visible_only=True) if text in clues]
            assert bool(read[tile]) == bool(game_map.in_sight[tile])
        assert not read[seal.probe.spot]

    def test_a_threat_behind_a_wall_does_not_stop_the_work(self):
        from game.seals import threat_in_sight

        engine = self._behind_a_wall()
        foe = make_creature(name="Pirate", ai_config={"temperament": "hostile"})
        foe.x, foe.y = engine.game_map.seal.probe.spot
        engine.game_map.entities.append(foe)
        assert threat_in_sight(engine) is None
        engine.game_map.in_sight[foe.x, foe.y] = True
        assert threat_in_sight(engine) is foe


class TestNothingLandsBehindTheBolt:
    """What is lost to space fetches up on the nearest deck, and what is dropped beside a wall stays on this side."""

    def _land(self, engine) -> list[tuple[int, int]]:
        from game.helpers import put_down

        landed = []
        around = {(x + dx, y + dy) for x, y in engine.game_map.seal.inside for dx in (-2, 0, 2) for dy in (-2, 0, 2)}
        for x, y in sorted(around - engine.game_map.seal.inside):
            unit = Entity(name="Navigation Unit", item={"type": "nav_unit"})
            assert put_down(unit, engine.game_map, x, y)
            landed.append((unit.x, unit.y))
            engine.game_map.entities.remove(unit)
            engine.game_map.invalidate_entity_index()
        return landed

    def test_while_it_is_shut(self):
        engine, _ = _aboard_with()
        assert not set(self._land(engine)) & engine.game_map.seal.inside

    def test_once_it_is_open_it_is_a_room_like_any_other(self):
        engine, _ = _aboard_with(story=HOARD)
        engine.game_map.tiles[engine.game_map.seal.door] = tile_types.door_open
        assert set(self._land(engine)) & engine.game_map.seal.inside


class TestWhatItLeavesBehind:
    def _let_out(self, species: str):
        """An occupant of *species*, just let out into a vented room."""
        from game.seals import occupy

        engine, _ = _aboard_with(story=QUARANTINE)
        engine.game_map.seal = replace(engine.game_map.seal, occupant=species)
        engine.game_map.tiles[engine.game_map.seal.door] = tile_types.door_open
        return engine, occupy(engine.game_map, engine.rng("test"))

    def test_half_a_slime_is_as_tough_as_a_whole_one(self):
        from game.creatures import is_immune, split
        from game.environment import _can_be_dragged

        engine, slime = self._let_out("Acid Slime")
        split(engine, slime)
        (half,) = [e for e in _occupants(engine) if e is not slime]
        assert is_immune(half, "vacuum") and not _can_be_dragged(half)

    def test_the_room_is_not_settled_while_half_of_it_lives(self):
        from game.creatures import split
        from game.death import die
        from game.seals import occupant_of

        engine, slime = self._let_out("Acid Slime")
        split(engine, slime)
        die(engine, slime)
        assert occupant_of(engine.game_map) is not None

    def test_a_brood_is_as_tough_as_its_mother_but_is_not_the_occupant(self):
        from game.creatures import is_immune, tend_brood
        from game.environment import _can_be_dragged

        engine, mother = self._let_out("Brood Mother")
        before = set(map(id, engine.game_map.entities))
        mother.ai_state = "hunting"
        mother.ai_config["brood_timer"] = mother.ai_config["spawns"]["every"] - 1
        tend_brood(engine, mother)
        (young,) = [e for e in engine.game_map.entities if id(e) not in before]
        assert is_immune(young, "vacuum") and not _can_be_dragged(young)
        assert _occupants(engine) == [mother]

    @staticmethod
    def _rivals_of_a_drone_let_out(community, *, returning: bool) -> set[str]:
        from game.seals import occupy

        options = {"loc_type": "derelict", "depth": 4, "community": community.name}
        game_map, rooms, _ = generate_dungeon(120, 42, seed=3, sealed=True, **options)
        game_map.seal = replace(game_map.seal, occupant="Security Drone")
        game_map.tiles[game_map.seal.door] = tile_types.door_open
        occupy(game_map, random.Random(0))
        if returning:
            respawn_creatures(game_map, rooms, seed=1, **options)
        (drone,) = [e for e in game_map.entities if e.ai and e.ai_config.get("sealed_in")]
        return set(drone.ai_config.get("rivals") or ())

    @pytest.mark.parametrize("returning", [False, True])
    def test_it_takes_sides_like_everything_else_aboard(self, returning):
        """A drone shot at by pirates shoots back, though it was not there when they fell out."""
        fought_over = next(c for c in COMMUNITIES["derelict"] if c.sides and "Security Drone" in c.members)
        quiet = next(c for c in COMMUNITIES["derelict"] if c.sides is None)
        (enemies,) = [side for side in fought_over.sides if "Security Drone" not in side]
        assert self._rivals_of_a_drone_let_out(fought_over, returning=returning) == set(enemies)
        assert self._rivals_of_a_drone_let_out(quiet, returning=returning) == set()

    def test_an_ordinary_slime_still_needs_air(self):
        from game.creatures import is_immune, split
        from game.factories import build_enemy

        engine, _ = _aboard_with()
        slime = build_enemy(enemy_by_name("Acid Slime"), *_a_free_tile_in_view(engine, 1), engine.rng("test"))
        engine.game_map.entities.append(slime)
        split(engine, slime)
        (half,) = [e for e in engine.game_map.entities if e.ai and e is not slime]
        assert not is_immune(half, "vacuum")


class TestHonestWords:
    def test_the_door_only_offers_listening_where_there_is_something_to_hear(self):
        engine, _ = _aboard_with(source="body")
        assert "listen" not in _look(engine, engine.game_map.seal.door)
        engine, _ = _aboard_with(source="listen")
        assert "[e] to listen" in _look(engine, engine.game_map.seal.door)
        engine.game_map.seal_findings.add("probe")
        assert "[e] to listen" not in _look(engine, engine.game_map.seal.door)
        assert "draw the bolt" in _look(engine, engine.game_map.seal.door)

    def test_no_answer_on_offer_at_the_door_is_a_movement_key(self):
        """Held a moment too long, it would walk the player off (see KeyRouter)."""
        from engine.keys import is_move_key

        engine, _ = _aboard_with(source="listen")
        door = engine.game_map.seal.door
        engine.current_state._perform_interact(engine, door[0] - engine.player.x, door[1] - engine.player.y, "sealed")
        for text, _ in engine.current_state.choices(engine):
            key = text[text.index("[") + 1 : text.index("]")]
            assert key == "ESC" or not is_move_key(K[key])

    def test_what_a_scan_can_find_out_is_not_told_as_something_the_player_did(self):
        assert not [p.finding for p in PROBES if "You " in p.finding or "you " in p.finding]

    def test_only_a_machine_is_a_malfunction(self):
        species = {s for depth in range(7) for s in STORY_BY_NAME[MALFUNCTION].species_at(depth)}
        assert "Arc Wraith" not in species  # living current: it has nothing to knock with

    def test_a_dead_room_can_still_have_a_call_light(self):
        assert not [t.meaning for t in TRACES if "power to that room" in t.meaning]

    def test_a_quiet_ship_is_not_said_to_be_quiet_behind_its_doors(self):
        for community in COMMUNITIES["derelict"]:
            if community.peaceful:
                assert "corridors" in community.report
