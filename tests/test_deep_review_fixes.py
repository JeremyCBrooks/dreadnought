"""Fixes for the issues found in the deep review of December 2026."""

from __future__ import annotations

import asyncio
import json
import random

import pytest
import tcod.event

from data.enemies import enemy_by_name
from engine.game_state import Engine
from game.actions import InteractAction, ScanAction, ToggleSwitchAction
from game.entity import Entity, Fighter
from game.factories import build_enemy, build_item_entity
from tests.conftest import (
    MockEngine,
    dock_pirates,
    enter_mission,
    enter_ship,
    make_arena,
    make_scanner,
    new_game,
)
from ui.game_over_state import FADE_IN_DURATION, GameOverState
from ui.tactical_state import TacticalState
from web.key_map import WebKeyEvent, mod_flags
from web.save_load import dict_to_engine, engine_to_dict
from world import tile_types
from world.dungeon_gen import generate_dungeon
from world.galaxy import Galaxy

K = tcod.event.KeySym

NAV_UNIT = {"char": "⌂", "color": (0, 255, 200), "name": "Navigation Unit", "type": "nav_unit", "value": 1}
MEDKIT = {"char": "!", "color": (0, 255, 100), "name": "Med-kit", "type": "heal", "value": 5}


def _container(x: int, y: int, name: str, loot: dict | None, hazard: dict | None = None) -> Entity:
    furnishing = {"kind": name.lower(), "hazard": hazard, "loot": loot}
    return Entity(x=x, y=y, name=name, blocks_movement=False, interactable=furnishing)


def _reload(engine: Engine) -> Engine:
    loaded = Engine()
    dict_to_engine(json.loads(json.dumps(engine_to_dict(engine))), loaded)
    return loaded


# ---------------------------------------------------------------------------
# 1. A scavenger never makes off with what the run depends on
# ---------------------------------------------------------------------------


class TestScavengersLeaveMissionItems:
    def _scavenger_among(self, *things: Entity):
        game_map = make_arena(20, 12)
        player = Entity(x=2, y=2, name="Player", fighter=Fighter(20, 20, 0, 1))
        scavenger = build_enemy(enemy_by_name("Rival Scavenger"), 14, 8, random.Random(0))
        scavenger.inventory = []
        game_map.entities += [player, scavenger, *things]
        engine = MockEngine(game_map, player)
        for _ in range(40):
            scavenger.ai.perform(scavenger, engine)
        return game_map, scavenger

    def test_a_terminal_holding_a_navigation_unit_is_left_alone(self):
        terminal = _container(13, 8, "Nav Terminal", dict(NAV_UNIT))
        game_map, scavenger = self._scavenger_among(terminal)
        assert terminal in game_map.entities
        assert scavenger.inventory == []

    def test_a_loose_navigation_unit_is_left_alone(self):
        unit = build_item_entity(NAV_UNIT, 13, 8)
        game_map, scavenger = self._scavenger_among(unit)
        assert unit in game_map.entities
        assert scavenger.inventory == []

    def test_everything_else_is_still_taken(self):
        """A unit close by must not hold it up either."""
        terminal = _container(13, 8, "Nav Terminal", dict(NAV_UNIT))
        crate, loose = _container(10, 5, "Crate", dict(MEDKIT)), build_item_entity(MEDKIT, 8, 8)
        game_map, scavenger = self._scavenger_among(terminal, crate, loose)
        assert crate not in game_map.entities
        assert [item.name for item in scavenger.inventory] == ["Med-kit", "Med-kit"]


# ---------------------------------------------------------------------------
# 2. A browser or window shortcut is not a move
# ---------------------------------------------------------------------------


def _play(engine: Engine, *events: WebKeyEvent) -> None:
    """Feed *events* through the loop the server runs."""

    async def discard(_frame: dict) -> None:
        pass

    async def run() -> None:
        queue: asyncio.Queue = asyncio.Queue()
        for event in (*events, None):
            queue.put_nowait(event)
        await engine.run_async(discard, queue)

    asyncio.run(run())


class TestShortcuts:
    @pytest.mark.parametrize("held", ["ctrl", "alt", "meta"])
    def test_a_move_key_pressed_with_a_modifier_costs_no_turn(self, held):
        engine, _ = new_game(1)
        enter_mission(engine)
        mod = mod_flags(**{"shift": False, "ctrl": False, "alt": False, "meta": False, held: True})
        before = (engine.player.x, engine.player.y, engine.turn_counter)
        _play(engine, *(WebKeyEvent(sym=sym, mod=mod, type="keydown") for sym in (K.L, K.K, K.J, K.H, K.LEFT)))
        assert (engine.player.x, engine.player.y, engine.turn_counter) == before

    def test_letting_go_of_ctrl_first_does_not_turn_a_copy_into_a_command(self):
        """Other keys act on release: Ctrl+C must not open the cargo hold."""
        engine, strategic = new_game(1)
        ctrl = mod_flags(shift=False, ctrl=True, alt=False)
        _play(engine, WebKeyEvent(sym=K.C, mod=ctrl, type="keydown"), WebKeyEvent(sym=K.C, type="keyup"))
        assert engine.current_state is strategic

    def test_the_key_works_again_afterwards(self):
        """The release never arrives when the shortcut moved the focus elsewhere."""
        engine, strategic = new_game(1)
        ctrl = mod_flags(shift=False, ctrl=True, alt=False)
        _play(
            engine,
            WebKeyEvent(sym=K.C, mod=ctrl, type="keydown"),
            WebKeyEvent(sym=K.C, type="keydown"),
            WebKeyEvent(sym=K.C, type="keyup"),
        )
        assert engine.current_state is not strategic

    def test_shift_is_not_a_shortcut(self):
        engine, _ = new_game(1)
        state = enter_mission(engine)
        shift = mod_flags(shift=True, ctrl=False, alt=False)
        _play(engine, WebKeyEvent(sym=K.Q, mod=shift, type="keydown"), WebKeyEvent(sym=K.Q, mod=shift, type="keyup"))
        assert engine.current_state is not state


# ---------------------------------------------------------------------------
# 4. An asteroid briefed as airless has no air in places
# ---------------------------------------------------------------------------


class TestAsteroidVacuum:
    @pytest.mark.parametrize("first_seed", range(0, 60, 15))
    def test_the_briefing_matches_the_rock(self, first_seed):
        for galaxy_seed in range(first_seed, first_seed + 15):
            for system in Galaxy(seed=galaxy_seed).systems.values():
                for i, loc in enumerate(system.locations):
                    if loc.loc_type != "asteroid":
                        continue
                    game_map, _, exit_pos = generate_dungeon(
                        width=120, height=42, seed=galaxy_seed * 100 + i, loc_type="asteroid"
                    )
                    airless = game_map.airless_tiles() & game_map.tiles["walkable"]
                    assert airless[exit_pos] == ("vacuum" in loc.environment), (galaxy_seed, loc.name)

    def test_every_breach_is_a_hole_onto_space(self):
        breach_id, space_id = int(tile_types.hull_breach["tile_id"]), int(tile_types.space["tile_id"])
        for seed in range(60):
            game_map, _, _ = generate_dungeon(width=120, height=42, seed=seed, loc_type="asteroid")
            assert game_map.hull_breaches, f"seed {seed}"
            for x, y in game_map.hull_breaches:
                ids = game_map.tiles["tile_id"]
                assert ids[x, y] == breach_id, f"seed {seed}"
                beside = [(x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)]
                assert any(game_map.in_bounds(*p) and ids[p] == space_id for p in beside), f"seed {seed}"


# ---------------------------------------------------------------------------
# 5. A scan paid for once stays paid for
# ---------------------------------------------------------------------------


class TestScansOutliveAReload:
    TRAP = {"type": "explosive", "damage": 3, "equipment_damage": False}

    def _scan_a_trap(self, engine) -> tuple[int, int]:
        """Trap a furnishing, stand beside it and scan it. Returns where it is."""
        furnishing = next(
            e
            for e in engine.game_map.entities
            if e.interactable and e.fighter is None and engine.game_map.is_walkable(e.x, e.y)
        )
        furnishing.interactable["hazard"] = dict(self.TRAP)
        engine.player.x, engine.player.y = furnishing.x + 1, furnishing.y
        assert ScanAction(scanner=make_scanner(scan_range=1)).perform(engine, engine.player)
        assert furnishing.interactable["scanned"]
        return furnishing.x, furnishing.y

    @staticmethod
    def _scanned(engine) -> set[tuple[int, int]]:
        return {(e.x, e.y) for e in engine.game_map.entities if (e.interactable or {}).get("scanned")}

    def test_at_a_location(self):
        engine, _ = new_game(1)
        state = enter_mission(engine, "derelict")
        spot = self._scan_a_trap(engine)
        scanned = self._scanned(engine)
        loaded = _reload(engine)
        location = next(
            loc for s in loaded.galaxy.systems.values() for loc in s.locations if loc.name == state.location.name
        )
        loaded.push_state(TacticalState(location=location, depth=0))
        assert spot in scanned
        assert self._scanned(loaded) == scanned

    def test_the_trap_really_stays_quiet(self):
        engine, _ = new_game(1)
        state = enter_mission(engine, "derelict")
        spot = self._scan_a_trap(engine)
        loaded = _reload(engine)
        location = next(
            loc for s in loaded.galaxy.systems.values() for loc in s.locations if loc.name == state.location.name
        )
        loaded.push_state(TacticalState(location=location, depth=0))
        furnishing = next(e for e in loaded.game_map.entities if e.interactable and (e.x, e.y) == spot)
        furnishing.interactable["hazard"] = dict(self.TRAP)
        loaded.player.x, loaded.player.y = spot[0] + 1, spot[1]
        hp = loaded.player.fighter.hp
        assert InteractAction(-1, 0).perform(loaded, loaded.player)
        assert loaded.player.fighter.hp == hp

    def test_aboard_the_ship(self):
        engine, _ = new_game(1)
        enter_ship(engine)
        self._scan_a_trap(engine)
        scanned = self._scanned(engine)
        loaded = _reload(engine)
        enter_ship(loaded)
        assert self._scanned(loaded) == scanned

    def test_on_a_wreck(self):
        from game.wreck import WreckRecord, build_wreck_map
        from web.save_load import _wreck_from_dict, _wreck_to_dict

        record = WreckRecord(ship_seed=5)
        game_map, _, _ = build_wreck_map(record)
        furnishing = next(e for e in game_map.entities if e.interactable)
        furnishing.interactable["scanned"] = True
        record.refresh(game_map)
        rebuilt, _, _ = build_wreck_map(_wreck_from_dict(json.loads(json.dumps(_wreck_to_dict(record)))))
        scanned = [(e.x, e.y) for e in rebuilt.entities if (e.interactable or {}).get("scanned")]
        assert scanned == [(furnishing.x, furnishing.y)]


# ---------------------------------------------------------------------------
# 6. A holed ship is as airless with pirates docked as without
# ---------------------------------------------------------------------------


class TestVacuumWhileDocked:
    @staticmethod
    def _docked_without_an_airlock():
        for seed in range(1, 60):
            engine, _ = new_game(seed)
            engine.ship.damage_hull(1, random.Random(seed))
            dock_pirates(engine)
            enter_ship(engine)
            if engine.game_map.hull_breaches and not engine.game_map.airlocks:
                return engine
        pytest.fail("no docking here used up every airlock")

    def test_the_vented_rooms_use_up_oxygen(self):
        from game.environment import apply_environment_tick

        engine = self._docked_without_an_airlock()
        engine.game_map.recalculate_hazards()
        vented = engine.game_map.hazard_overlays["vacuum"] & engine.game_map.tiles["walkable"]
        engine.player.x, engine.player.y = (int(v) for v in next(zip(*vented.nonzero(), strict=True)))
        before = engine.suit.current_pools["vacuum"]
        for _ in range(8):
            apply_environment_tick(engine)
        assert engine.suit.current_pools["vacuum"] < before

    def test_a_ship_that_cannot_leak_is_still_simply_pressurised(self):
        engine, _ = new_game(1)
        engine.ship.game_map.airlocks.clear()
        enter_ship(engine)
        assert not engine.environment


# ---------------------------------------------------------------------------
# 7. An exterior door does not close on what lies in it
# ---------------------------------------------------------------------------


class TestExteriorDoorBlockedByAnItem:
    @staticmethod
    def _open_airlock():
        game_map = make_arena(10, 10)
        game_map.tiles[1, 3] = tile_types.airlock_switch_on
        game_map.tiles[1, 6] = tile_types.airlock_ext_open
        game_map.airlocks.append(
            {"interior_door": (1, 4), "exterior_door": (1, 6), "direction": (0, 1), "switch": (1, 3)}
        )
        player = Entity(x=2, y=3, name="Player", fighter=Fighter(10, 10, 0, 1))
        game_map.entities.append(player)
        return MockEngine(game_map, player), player

    def test_it_stays_open_and_costs_no_turn(self):
        engine, player = self._open_airlock()
        engine.game_map.entities.append(build_item_entity(NAV_UNIT, 1, 6))
        assert ToggleSwitchAction(-1, 0).perform(engine, player) == 0
        assert engine.game_map.is_walkable(1, 6)
        assert int(engine.game_map.tiles["tile_id"][1, 3]) == int(tile_types.airlock_switch_on["tile_id"])
        assert any("blocking the exterior door" in text for text, _ in engine.message_log.messages)

    def test_an_empty_doorway_still_closes(self):
        engine, player = self._open_airlock()
        assert ToggleSwitchAction(-1, 0).perform(engine, player) == 1
        assert not engine.game_map.is_walkable(1, 6)


# ---------------------------------------------------------------------------
# 20. The last screen always ends up saying how to go on
# ---------------------------------------------------------------------------


class TestGameOverPrompt:
    def test_the_fade_is_not_over_until_the_prompt_has_been_drawn(self, monkeypatch):
        from tests.conftest import render_collecting

        now = [100.0]
        monkeypatch.setattr("ui.game_over_state.time.time", lambda: now[0])
        engine, _ = new_game(1)
        state = GameOverState(cause="Lost to the void")
        engine.push_state(state)

        def text() -> str:
            return "\n".join(line for _, _, line, *_ in render_collecting(state, engine))

        now[0] += FADE_IN_DURATION - 0.01
        assert "Press Enter" not in text()
        now[0] += 0.02  # the fade ran out while the frame was on its way
        assert state.needs_animation
        assert "Press Enter" in text()
        assert not state.needs_animation


# ---------------------------------------------------------------------------
# 8. The rush of air spares nobody but what is bolted down
# ---------------------------------------------------------------------------


def _breached_corridor(*things: Entity):
    """A corridor along y=2 with a hole at its right-hand end, about to lose its air with *things* in it."""
    game_map = make_arena(14, 5)
    game_map.tiles[1:13, 1] = tile_types.wall
    game_map.tiles[1:13, 3] = tile_types.wall
    game_map.recalculate_hazards()
    player = Entity(x=1, y=2, name="Player", fighter=Fighter(10, 10, 0, 1))
    game_map.entities += [player, *things]
    engine = MockEngine(game_map, player, environment={"vacuum": 1})
    game_map.tiles[12, 2] = tile_types.hull_breach
    game_map.tiles[13, 2] = tile_types.space
    game_map.has_space = True
    game_map.hull_breaches.append((12, 2))
    game_map.invalidate_hazards()
    game_map.recalculate_hazards()
    return engine


class TestWhoIsDraggedOut:
    @staticmethod
    def _dragged(species: str) -> bool:
        from game.turn import _process_decompression

        creature = build_enemy(enemy_by_name(species), 6, 2, random.Random(0))
        engine = _breached_corridor(creature)
        _process_decompression(engine)
        return (creature.x, creature.y) != (6, 2)

    @pytest.mark.parametrize("species", ["Trader", "Medic Drone", "Hermit", "Colonist", "Ship's Cat", "Security Drone"])
    def test_whoever_stands_there_is(self, species):
        assert self._dragged(species)

    @pytest.mark.parametrize("species", ["Sentry Turret", "Brood Mother"])
    def test_what_is_mounted_or_fused_in_place_is_not(self, species):
        assert not self._dragged(species)

    def test_a_disguised_creature_holds_on_like_the_furnishing_it_plays(self):
        from data.interactables import FLOOR_INTERACTABLES
        from game.creatures import disguise_as
        from game.turn import _process_decompression

        mimic = build_enemy(enemy_by_name("Scrap Mimic"), 6, 2, random.Random(0))
        disguise_as(mimic, FLOOR_INTERACTABLES[0])
        engine = _breached_corridor(mimic)
        _process_decompression(engine)
        assert (mimic.x, mimic.y) == (6, 2)


# ---------------------------------------------------------------------------
# 9. Two rooms can lose their air at once
# ---------------------------------------------------------------------------


class TestTwoRoomsVentingAtOnce:
    """An airless corridor with a room above and a room below, each behind a door and with someone in it."""

    def _opened(self, *doors: tuple[int, int]) -> list[bool]:
        from game.turn import _process_decompression

        game_map = make_arena(12, 12)
        game_map.tiles[:, 4] = tile_types.wall
        game_map.tiles[:, 6] = tile_types.wall
        game_map.tiles[5, 4] = game_map.tiles[5, 6] = tile_types.door_closed
        game_map.open_hull_breach(1, 5)
        game_map.recalculate_hazards()
        player = Entity(x=9, y=5, name="Player", fighter=Fighter(10, 10, 0, 1))
        above, below = (build_enemy(enemy_by_name("Colonist"), 5, y, random.Random(0)) for y in (2, 8))
        game_map.entities += [player, above, below]
        for door in doors:  # with the hazards worked out in between, as every frame drawn does
            game_map.tiles[door] = tile_types.door_open
            game_map.invalidate_hazards()
            game_map.recalculate_hazards()
        _process_decompression(MockEngine(game_map, player, environment={"vacuum": 1}))
        return [(above.x, above.y) != (5, 2), (below.x, below.y) != (5, 8)]

    def test_both_are_dragged_out(self):
        assert self._opened((5, 4), (5, 6)) == [True, True]

    def test_a_room_still_shut_keeps_its_air(self):
        assert self._opened((5, 4)) == [True, False]


# ---------------------------------------------------------------------------
# 10. A creature dies the same way whatever kills it
# ---------------------------------------------------------------------------


def _beaten(engine, creature) -> None:
    from game.actions import _apply_damage_and_death

    _apply_damage_and_death(engine, engine.player, creature, 99)


def _suffocated(engine, creature) -> None:
    from game.environment import apply_environment_tick_entity

    engine.environment = {"gas": 1}
    creature.fighter.hp = 1
    apply_environment_tick_entity(engine, creature)


def _crushed(engine, creature) -> None:
    from game.turn import _process_decompression

    creature.fighter.hp = 0
    _process_decompression(engine)


def _blown_up(engine, creature) -> None:
    from game.creatures import detonate

    detonate(engine, creature)


class TestEveryDeathIsTheSame:
    def _killed(self, kill):
        game_map = make_arena(20, 20)
        player = Entity(x=2, y=2, name="Player", fighter=Fighter(20, 20, 0, 1))
        breacher = build_enemy(enemy_by_name("Breacher"), 10, 10, random.Random(0))
        breacher.inventory = [build_item_entity(MEDKIT), build_item_entity(NAV_UNIT)]
        bystander = build_enemy(enemy_by_name("Warden"), 11, 10, random.Random(0))
        game_map.entities += [player, breacher, bystander]
        engine = MockEngine(game_map, player)
        kill(engine, breacher)
        return engine, breacher, bystander

    @pytest.mark.parametrize("kill", [_beaten, _suffocated, _crushed, _blown_up])
    def test_what_it_leaves(self, kill):
        engine, breacher, bystander = self._killed(kill)
        game_map = engine.game_map
        assert breacher not in game_map.entities and breacher.fighter.hp == 0
        assert {"Med-kit", "Navigation Unit"} <= {e.name for e in game_map.entities if e.item}
        plain = int(tile_types.floor["light"]["ch"])
        assert (game_map.tiles["light"]["ch"][9:12, 9:12] != plain).any(), "no gore"
        assert bystander.fighter.hp < bystander.fighter.max_hp, "its charges did not go off"
        assert game_map.get_blocking_entity(10, 10) is None

    def test_one_blast_setting_off_another_kills_each_once(self):
        from game.turn import _process_decompression

        game_map = make_arena(20, 20)
        player = Entity(x=2, y=2, name="Player", fighter=Fighter(20, 20, 0, 1))
        pair = [build_enemy(enemy_by_name("Breacher"), x, 10, random.Random(0)) for x in (10, 11)]
        for breacher, hp in zip(pair, (0, 1), strict=True):  # the first to go finishes the other
            breacher.fighter.hp = hp
            breacher.inventory = [build_item_entity(MEDKIT)]
        game_map.entities += [player, *pair]
        engine = MockEngine(game_map, player)
        _process_decompression(engine)
        assert [e.name for e in game_map.entities if e.item] == ["Med-kit"] * 2
        assert not any(b in game_map.entities for b in pair)
        assert sum("detonates" in text for text, _ in engine.message_log.messages) == 2
        assert sum("crushed" in text for text, _ in engine.message_log.messages) == 1

    def test_lost_to_space_it_leaves_no_blood_and_harms_nobody(self):
        from game.turn import lose_to_space

        engine, breacher, bystander = self._killed(lose_to_space)
        assert breacher not in engine.game_map.entities and breacher.fighter.hp == 0
        assert bystander.fighter.hp == bystander.fighter.max_hp
        assert "Navigation Unit" in {e.name for e in engine.game_map.entities if e.item}


# ---------------------------------------------------------------------------
# 11. An item put down lies still
# ---------------------------------------------------------------------------


class TestItemsComeToRest:
    @staticmethod
    def _adrift() -> Entity:
        item = build_item_entity(MEDKIT)
        item.drifting, item.drift_direction = True, (1, 0)
        item.decompression_moves, item.decompression_direction = 3, (1, 0)
        return item

    @staticmethod
    def _is_still(item: Entity) -> bool:
        return not item.drifting and item.decompression_moves == 0

    @pytest.mark.parametrize("reloaded", [False, True])
    def test_cargo_swept_up_while_adrift_survives_the_next_visit(self, reloaded):
        from game.turn import advance_turn

        engine, _ = new_game(1)
        engine.ship.add_cargo(self._adrift())
        if reloaded:
            engine = _reload(engine)
        enter_ship(engine)
        for _ in range(3):
            advance_turn(engine)
        assert "Med-kit" in [e.name for e in engine.game_map.entities if e.item]

    def test_dropped_from_the_pack(self):
        from game.actions import DropAction

        game_map = make_arena(10, 10)
        player = Entity(x=2, y=2, name="Player", fighter=Fighter(10, 10, 0, 1))
        item = self._adrift()
        player.inventory.append(item)
        game_map.entities.append(player)
        assert DropAction(0).perform(MockEngine(game_map, player), player)
        assert item in game_map.entities and self._is_still(item)

    def test_dropped_by_the_dying(self):
        from game.helpers import drop_belongings

        game_map = make_arena(10, 10)
        creature = build_enemy(enemy_by_name("Pirate"), 5, 5, random.Random(0))
        item = self._adrift()
        creature.inventory = [item]
        drop_belongings(creature, game_map)
        assert item in game_map.entities and self._is_still(item)
