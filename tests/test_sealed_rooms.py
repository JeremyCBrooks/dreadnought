"""Sealed rooms: a side room bolted from the corridor, with the best things aboard in it (see docs/design)."""

from __future__ import annotations

import json
from collections import Counter, deque
from functools import cache

import numpy as np
import pytest
import tcod.event

from data.items import TRADE_VALUES
from engine.game_state import Engine
from game.actions import BumpAction, ToggleDoorAction
from game.entity import Entity, Fighter
from game.helpers import is_diagonal_blocked, is_door_closed
from game.turn import advance_turn
from tests.conftest import FakeEvent, MockEngine, enter_ship, make_arena, make_creature, new_game
from ui.caution_state import CautionState
from ui.tactical_state import TacticalState
from web.save_load import dict_to_engine, engine_to_dict
from world import tile_types
from world.dungeon_gen import generate_dungeon, respawn_creatures
from world.dungeon_gen.seals import PRIZES
from world.galaxy import Location

K = tcod.event.KeySym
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
        window = int(tile_types.structure_window["tile_id"])
        for seed, game_map, _, exit_pos in _sealed_derelicts():
            outside, inside = _reach(game_map, exit_pos), _inside(game_map, exit_pos)
            for x, y in np.argwhere(game_map.tiles["tile_id"] == window).tolist():
                around = {(x + dx, y + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
                assert not (around & inside and around & outside), f"seed {seed} at {(x, y)}"

    def test_nothing_is_mounted_on_the_door(self):
        for seed, game_map, _, _ in _sealed_derelicts():
            assert not [e for e in game_map.entities if (e.x, e.y) == game_map.seal.door], f"seed {seed}"

    def test_the_same_seed_seals_the_same_room(self):
        for seed in range(6):
            again, _, _ = _fresh_derelict(seed, sealed=True, depth=2)
            first = _derelict(seed)[0]
            assert (again.seal is None) == (first.seal is None)
            if first.seal is not None:
                assert again.seal.door == first.seal.door
                assert _loot(_containers(again)) == _loot(_containers(first))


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
            everything = sorted((_worth(name) for name in _loot(_containers(game_map))), reverse=True)
            held = [e for e in _containers(game_map) if (e.x, e.y) in inside]
            prize = sorted((_worth(name) for name in _loot(held)), reverse=True)
            assert prize[:PRIZES] == everything[:PRIZES], f"seed {seed}"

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
        assert (0, -1, "door") in TacticalState._adjacent_interact_dirs(_at_a_sealed_door())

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
    if isinstance(engine.current_state, CautionState):
        engine.current_state.ev_key(engine, FakeEvent(K.Y))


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
